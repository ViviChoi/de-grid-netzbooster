"""SimBench 15-min profile resampling, 168h wind-stress window selection, and Phase 1 exports."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import simbench as sb

from de_grid.config import ProjectConfig
from de_grid.network.builder import AlignedGrid


@dataclass
class StressWeekData:
    """Extracted 168-hour contiguous hourly profiles and metadata for the stress week."""

    start_hour: int
    end_hour: int
    peak_hour_idx: int
    peak_hour_global: int
    timestamps: pd.DatetimeIndex
    summary: pd.DataFrame
    load_p_mw: pd.DataFrame
    load_q_mvar: pd.DataFrame
    sgen_p_mw: pd.DataFrame
    gen_p_mw_profile: pd.DataFrame
    selection_note: str


def _resample_15min_to_hourly(df: pd.DataFrame, steps_per_hour: int = 4) -> pd.DataFrame:
    """Aggregate 15-minute SimBench profiles into contiguous hourly means."""
    n_hours = len(df) // steps_per_hour
    trimmed = df.iloc[: n_hours * steps_per_hour]
    return trimmed.groupby(np.arange(len(trimmed)) // steps_per_hour).mean()


def _radial_pocket_limit_mask(
    grid: AlignedGrid,
    load_h: pd.DataFrame,
    hours: int,
    s_max_pu: float,
) -> pd.Series:
    """Check rolling 168h feasibility against single-circuit radial bus-load bottlenecks."""
    n = grid.network
    # Identify single-line bridge buses whose only connection is a single radial line
    lines = n.c.lines.static
    trafos = n.c.transformers.static
    # Specifically detect radial dead-end pockets fed by a single non-meshed line
    radial_lines = grid.lines[~grid.lines["is_meshed"]]
    if radial_lines.empty:
        return pd.Series(True, index=load_h.index).rolling(hours).min().fillna(0).astype(bool)

    # Map loads by PyPSA bus name and column index in load_h
    load_bus_map = grid.loads_meta["bus"]
    load_pp_map = grid.loads_meta["pp_idx"]
    feasible = pd.Series(True, index=load_h.index)

    # Check every non-meshed bridge component using simple degree-1 leaf peeling on the branch graph
    adj: dict[str, list[tuple[str, float]]] = {b: [] for b in grid.buses.index}
    for _, row in lines.iterrows():
        b0, b1, cap = str(row["bus0"]), str(row["bus1"]), float(row["s_nom"]) * s_max_pu
        adj[b0].append((b1, cap))
        adj[b1].append((b0, cap))
    for _, row in trafos.iterrows():
        b0, b1, cap = str(row["bus0"]), str(row["bus1"]), float(row["s_nom"]) * s_max_pu
        adj[b0].append((b1, cap))
        adj[b1].append((b0, cap))

    # Any bridge cut where one side has 0 generators constrains total pocket load <= bridge s_nom * s_max_pu
    gen_buses = set(grid.generators_meta.loc[grid.generators_meta["p_nom"] > 0.0, "bus"])
    for lname, row in radial_lines.iterrows():
        b0, b1 = str(row["bus0"]), str(row["bus1"])
        cap = float(row["s_nom"]) * s_max_pu
        # BFS from b0 without crossing (b0, b1)
        visited: set[str] = {b0}
        queue = [b0]
        skip = True
        while queue:
            cur = queue.pop()
            for nb, _ in adj[cur]:
                if skip and ((cur == b0 and nb == b1) or (cur == b1 and nb == b0)):
                    continue
                if nb not in visited:
                    visited.add(nb)
                    queue.append(nb)
        comp_a = visited
        comp_b = set(grid.buses.index) - comp_a
        for comp in (comp_a, comp_b):
            if len(comp) < len(grid.buses) // 2 and not (comp & gen_buses):
                pp_cols = [int(load_pp_map[lid]) for lid, b in load_bus_map.items() if b in comp]
                if pp_cols:
                    pocket_series = load_h[pp_cols].sum(axis=1)
                    feasible &= pocket_series <= cap

    roll_ok = feasible.astype(int).rolling(hours).min() == 1
    return roll_ok.fillna(False)


def select_stress_week_window(
    grid: AlignedGrid,
    load_h: pd.DataFrame,
    sgen_h: pd.DataFrame,
    timestamps_h: pd.DatetimeIndex,
    cfg: ProjectConfig,
) -> tuple[int, int, str]:
    """Select (start_hour, peak_hour_idx, note) for the highest N-S wind-stress feasible 168h week."""
    hours = cfg.stress_week.hours
    wind_idx = grid.net.sgen.index[grid.net.sgen["type"].str.contains("wind", case=False, na=False)]
    wind_total = sgen_h[wind_idx].sum(axis=1) * cfg.scaling.wind_scale
    load_total = load_h.sum(axis=1) * cfg.scaling.load_scale
    wind_ratio = wind_total / load_total.clip(lower=1.0)

    feas_roll = _radial_pocket_limit_mask(grid, load_h * cfg.scaling.load_scale, hours, cfg.margins.tight_s_max_pu)
    roll_ratio = wind_ratio.rolling(hours).mean()

    configured_start = cfg.stress_week.start_hour
    configured_end = configured_start + hours - 1
    if (
        0 <= configured_start
        and configured_end < len(load_h)
        and bool(feas_roll.iloc[configured_end])
    ):
        start_h = configured_start
    else:
        # Pick highest wind-to-load stress window among midnight-aligned feasible 168h blocks (or all feasible)
        midnight_mask = pd.Series(timestamps_h.hour == 0, index=load_h.index)
        candidates = roll_ratio[feas_roll & midnight_mask.shift(hours - 1, fill_value=False)]
        if candidates.empty:
            candidates = roll_ratio[feas_roll]
        if candidates.empty:
            candidates = roll_ratio.dropna()
        best_end = int(candidates.idxmax())
        start_h = best_end - hours + 1

    win_wind = wind_total.iloc[start_h : start_h + hours]
    peak_global = int(win_wind.idxmax())
    peak_local = peak_global - start_h
    note = (
        f"Window hours {start_h}..{start_h + hours - 1} "
        f"({timestamps_h[start_h]:%Y-%m-%d %H:%M} to {timestamps_h[start_h + hours - 1]:%Y-%m-%d %H:%M}), "
        f"peak wind at global hour {peak_global} (local idx {peak_local}, {win_wind.loc[peak_global]:.1f} MW), "
        f"mean wind/load ratio {float(wind_ratio.iloc[start_h : start_h + hours].mean()):.4f}."
    )
    return start_h, peak_local, note


def extract_stress_week(grid: AlignedGrid, cfg: ProjectConfig) -> StressWeekData:
    """Extract and resample SimBench profiles for the selected 168h congestion stress week."""
    net = grid.net
    prof: dict[tuple[str, str], pd.DataFrame] = sb.get_absolute_values(
        net, profiles_instead_of_study_cases=True
    )
    steps_per_hour = 60 // cfg.stress_week.resolution_min

    load_p_h = _resample_15min_to_hourly(prof[("load", "p_mw")], steps_per_hour)
    load_q_h = _resample_15min_to_hourly(prof[("load", "q_mvar")], steps_per_hour)
    sgen_p_h = _resample_15min_to_hourly(prof[("sgen", "p_mw")].clip(lower=0.0), steps_per_hour)
    gen_p_h = _resample_15min_to_hourly(prof[("gen", "p_mw")].clip(lower=0.0), steps_per_hour)

    raw_times = pd.to_datetime(net.profiles["load"]["time"], format="%d.%m.%Y %H:%M")
    timestamps_h = pd.DatetimeIndex(raw_times.iloc[::steps_per_hour].iloc[: len(load_p_h)])

    start_h, peak_local, note = select_stress_week_window(
        grid=grid,
        load_h=load_p_h,
        sgen_h=sgen_p_h,
        timestamps_h=timestamps_h,
        cfg=cfg,
    )
    hours = cfg.stress_week.hours
    end_h = start_h + hours - 1
    win_slice = slice(start_h, end_h + 1)
    win_ts = timestamps_h[win_slice]

    # Map columns deterministically from pandapower integer indices to PyPSA element names
    load_col_names = net.load["name"].astype(str).to_numpy()
    sgen_col_names = net.sgen["name"].astype(str).to_numpy()
    gen_col_names = net.gen["name"].astype(str).to_numpy()

    load_p_win = load_p_h.iloc[win_slice][net.load.index].copy() * cfg.scaling.load_scale
    load_p_win.columns = load_col_names
    load_p_win = load_p_win.reindex(columns=grid.loads_meta.index)
    load_p_win.index = pd.Index(range(hours), name="hour_idx")

    load_q_win = load_q_h.iloc[win_slice][net.load.index].copy() * cfg.scaling.load_scale
    load_q_win.columns = load_col_names
    load_q_win = load_q_win.reindex(columns=grid.loads_meta.index)
    load_q_win.index = pd.Index(range(hours), name="hour_idx")

    sgen_p_win = sgen_p_h.iloc[win_slice][net.sgen.index].copy()
    sgen_p_win.columns = sgen_col_names
    wind_names = grid.generators_meta[grid.generators_meta["is_wind"]].index.intersection(sgen_p_win.columns)
    sgen_p_win[wind_names] = sgen_p_win[wind_names] * cfg.scaling.wind_scale
    sgen_p_win.index = pd.Index(range(hours), name="hour_idx")

    gen_p_win = gen_p_h.iloc[win_slice][net.gen.index].copy()
    gen_p_win.columns = gen_col_names
    gen_p_win.index = pd.Index(range(hours), name="hour_idx")

    # Regional and fuel-group hourly summaries
    north_loads = grid.loads_meta.index[grid.loads_meta["region"] == "North"]
    south_loads = grid.loads_meta.index[grid.loads_meta["region"] == "South"]
    sgen_meta = grid.generators_meta[grid.generators_meta["source_table"] == "sgen"]

    onshore_cols = net.sgen.loc[net.sgen["type"].str.lower() == "wind onshore", "name"].astype(str).tolist()
    offshore_cols = net.sgen.loc[net.sgen["type"].str.lower() == "wind offshore", "name"].astype(str).tolist()
    north_wind_cols = sgen_meta.index[sgen_meta["is_wind"] & (sgen_meta["region"] == "North")].tolist()
    south_wind_cols = sgen_meta.index[sgen_meta["is_wind"] & (sgen_meta["region"] == "South")].tolist()
    pv_cols = sgen_meta.index[sgen_meta["fuel_group"] == "solar"].tolist()
    ror_cols = sgen_meta.index[sgen_meta["fuel_group"] == "hydro"].tolist()
    other_sgen_cols = sgen_meta.index[sgen_meta["fuel_group"] == "other"].tolist()
    north_sgen_cols = sgen_meta.index[sgen_meta["region"] == "North"].tolist()

    total_load = load_p_win.sum(axis=1)
    north_load = load_p_win[north_loads].sum(axis=1)
    south_load = load_p_win[south_loads].sum(axis=1)
    wind_onshore = sgen_p_win[onshore_cols].sum(axis=1)
    wind_offshore = sgen_p_win[offshore_cols].sum(axis=1)
    total_wind = wind_onshore + wind_offshore
    north_wind = sgen_p_win[north_wind_cols].sum(axis=1)
    south_wind = sgen_p_win[south_wind_cols].sum(axis=1)
    total_sgen = sgen_p_win.sum(axis=1)
    north_sgen = sgen_p_win[north_sgen_cols].sum(axis=1)

    summary = pd.DataFrame(
        {
            "hour_idx": np.arange(hours, dtype=int),
            "simbench_hour": np.arange(start_h, end_h + 1, dtype=int),
            "timestamp": win_ts,
            "is_peak_wind_hour": np.arange(hours, dtype=int) == peak_local,
            "total_load_mw": total_load.to_numpy(dtype=float),
            "north_load_mw": north_load.to_numpy(dtype=float),
            "south_load_mw": south_load.to_numpy(dtype=float),
            "wind_onshore_mw": wind_onshore.to_numpy(dtype=float),
            "wind_offshore_mw": wind_offshore.to_numpy(dtype=float),
            "total_wind_mw": total_wind.to_numpy(dtype=float),
            "north_wind_mw": north_wind.to_numpy(dtype=float),
            "south_wind_mw": south_wind.to_numpy(dtype=float),
            "pv_mw": sgen_p_win[pv_cols].sum(axis=1).to_numpy(dtype=float),
            "run_of_river_mw": sgen_p_win[ror_cols].sum(axis=1).to_numpy(dtype=float),
            "other_sgen_mw": sgen_p_win[other_sgen_cols].sum(axis=1).to_numpy(dtype=float),
            "total_sgen_mw": total_sgen.to_numpy(dtype=float),
            "north_sgen_minus_load_mw": (north_sgen - north_load).to_numpy(dtype=float),
            "wind_to_load_ratio": (total_wind / total_load.clip(lower=1.0)).to_numpy(dtype=float),
            "wind_scale": np.full(hours, cfg.scaling.wind_scale, dtype=float),
            "load_scale": np.full(hours, cfg.scaling.load_scale, dtype=float),
        }
    )

    return StressWeekData(
        start_hour=start_h,
        end_hour=end_h,
        peak_hour_idx=peak_local,
        peak_hour_global=start_h + peak_local,
        timestamps=win_ts,
        summary=summary,
        load_p_mw=load_p_win,
        load_q_mvar=load_q_win,
        sgen_p_mw=sgen_p_win,
        gen_p_mw_profile=gen_p_win,
        selection_note=note,
    )


def export_phase1_artifacts(
    grid: AlignedGrid,
    sw: StressWeekData,
    out_dir: Path,
) -> dict[str, Path]:
    """Write topology_buses, topology_lines, and stress_week_inputs parquet files."""
    out_dir.mkdir(parents=True, exist_ok=True)

    buses_out = grid.buses.reset_index().rename(columns={"name": "bus_id"})
    if "bus_id" not in buses_out.columns:
        buses_out = buses_out.rename(columns={buses_out.columns[0]: "bus_id"})

    lines_out = grid.lines.reset_index().rename(columns={"name": "line_id"})
    if "line_id" not in lines_out.columns:
        lines_out = lines_out.rename(columns={lines_out.columns[0]: "line_id"})

    p_buses = out_dir / "topology_buses.parquet"
    p_lines = out_dir / "topology_lines.parquet"
    p_week = out_dir / "stress_week_inputs.parquet"

    buses_out.to_parquet(p_buses, index=False)
    lines_out.to_parquet(p_lines, index=False)
    sw.summary.to_parquet(p_week, index=False)

    return {
        "topology_buses": p_buses,
        "topology_lines": p_lines,
        "stress_week_inputs": p_week,
    }
