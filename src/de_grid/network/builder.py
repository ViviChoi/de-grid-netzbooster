"""SimBench EHV topology builder, regionalization, cost mapping, PST setup, and PF alignment."""
from __future__ import annotations

import copy
from dataclasses import dataclass
import json
import math
from typing import Any

import numpy as np
import pandas as pd
import pandapower as pp
import pypsa
import simbench as sb

from de_grid.config import ProjectConfig


_FUEL_GROUP_MAP: dict[str, str] = {
    "wind onshore": "wind",
    "wind offshore": "wind",
    "pv": "solar",
    "run of river": "hydro",
    "lignite": "lignite",
    "hard coal": "hard_coal",
    "gas": "gas",
    "oil": "oil",
    "biomass": "other",
    "waste": "other",
    "mixed": "other",
    "imp0": "other",
    "imp1": "other",
    "slack": "slack",
}


@dataclass
class AlignedGrid:
    """Aligned pandapower + PyPSA EHV grid with deterministic bidirectional mappings."""

    simbench_code: str
    net: Any
    network: pypsa.Network
    buses: pd.DataFrame
    lines: pd.DataFrame
    transformers: pd.DataFrame
    generators_meta: pd.DataFrame
    loads_meta: pd.DataFrame
    pst_names: tuple[str, ...]
    pst_meta: pd.DataFrame
    mappings: dict[str, Any]


def _parse_bus_geojson(net: Any) -> pd.DataFrame:
    """Extract finite (lon, lat) coordinates from pandapower net.bus['geo'] or bus_geodata."""
    if "geo" in net.bus.columns and net.bus["geo"].notna().any():
        coords = net.bus["geo"].map(lambda raw: json.loads(raw)["coordinates"])
        lon = coords.map(lambda c: float(c[0]))
        lat = coords.map(lambda c: float(c[1]))
    elif hasattr(net, "bus_geodata") and not net.bus_geodata.empty:
        lon = net.bus_geodata["x"].reindex(net.bus.index).astype(float)
        lat = net.bus_geodata["y"].reindex(net.bus.index).astype(float)
    else:
        raise ValueError("SimBench network has neither net.bus['geo'] nor bus_geodata")

    if not (np.isfinite(lon.to_numpy()).all() and np.isfinite(lat.to_numpy()).all()):
        raise ValueError("Non-finite bus coordinates encountered while parsing SimBench geo")
    return pd.DataFrame({"x": lon.to_numpy(), "y": lat.to_numpy()}, index=net.bus.index)


def _resolve_bus_switch_map(net: Any, pypsa_buses: pd.Index) -> tuple[dict[int, str], dict[str, list[int]]]:
    """Map all raw pandapower bus indices to merged PyPSA bus names via closed bus-bus switches."""
    bus_switches = net.switch[(net.switch["et"] == "b") & net.switch["closed"]]
    stays = bus_switches["bus"].map(net.bus["name"])
    goes = bus_switches["element"].map(net.bus["name"])
    replace_by_name: dict[str, str] = dict(zip(goes.astype(str), stays.astype(str)))

    def _root(name: str) -> str:
        seen: set[str] = set()
        cur = name
        while cur in replace_by_name and cur not in seen:
            seen.add(cur)
            cur = replace_by_name[cur]
        return cur

    pypsa_set = set(pypsa_buses.astype(str))
    pp_bus_to_pypsa: dict[int, str] = {}
    pypsa_to_pp: dict[str, list[int]] = {b: [] for b in pypsa_buses}
    for pp_idx, raw_name in net.bus["name"].items():
        merged = _root(str(raw_name))
        if merged not in pypsa_set:
            raise KeyError(f"Merged bus '{merged}' (from pp bus {pp_idx}) missing in PyPSA buses")
        pp_bus_to_pypsa[int(pp_idx)] = merged
        pypsa_to_pp[merged].append(int(pp_idx))
    return pp_bus_to_pypsa, pypsa_to_pp


def _select_simbench_code(preferred_code: str) -> str:
    """Return preferred SimBench code if available, otherwise fall back to an EHV code."""
    codes = sb.collect_all_simbench_codes()
    if preferred_code in codes:
        return preferred_code
    return next(c for c in codes if "EHV" in c and "no_sw" not in c)


def _apply_dev002_branch_fixes(n: pypsa.Network, net: Any) -> None:
    """Apply DEV-002 line s_nom and transformer impedance/tap fixes using index alignment."""
    line_snom = pd.Series(
        net.bus.vn_kv.loc[net.line["from_bus"]].to_numpy()
        * net.line["max_i_ka"].to_numpy()
        * math.sqrt(3)
        * net.line["parallel"].to_numpy(),
        index=net.line["name"].astype(str),
    )
    n.c.lines.static["s_nom"] = line_snom.reindex(n.c.lines.static.index)

    z = net.trafo["vk_percent"].to_numpy(dtype=float) / 100.0
    r = net.trafo["vkr_percent"].to_numpy(dtype=float) / 100.0
    sn = net.trafo["sn_mva"].to_numpy(dtype=float)
    par = net.trafo["parallel"].to_numpy(dtype=float)
    g = net.trafo["pfe_kw"].to_numpy(dtype=float) / (1000.0 * sn)
    i0 = net.trafo["i0_percent"].to_numpy(dtype=float) / 100.0

    has_tap = (
        net.trafo["tap_changer_type"].notna().to_numpy()
        if "tap_changer_type" in net.trafo.columns
        else np.zeros(len(net.trafo), dtype=bool)
    )
    tap_delta = np.where(
        has_tap,
        (net.trafo["tap_pos"].fillna(0.0).to_numpy() - net.trafo["tap_neutral"].fillna(0.0).to_numpy())
        * (net.trafo["tap_step_percent"].fillna(0.0).to_numpy() / 100.0),
        0.0,
    )
    nom_ratio = (
        net.trafo["vn_hv_kv"].to_numpy() / net.bus.vn_kv.loc[net.trafo["hv_bus"]].to_numpy()
    ) / (
        net.trafo["vn_lv_kv"].to_numpy() / net.bus.vn_kv.loc[net.trafo["lv_bus"]].to_numpy()
    )
    trafo_df = pd.DataFrame(
        {
            "s_nom": sn * par,
            "r": r,
            "x": np.sqrt(np.maximum(z**2 - r**2, 0.0)),
            "g": g,
            "b": -np.sqrt(np.maximum(i0**2 - g**2, 0.0)),
            "phase_shift": net.trafo["shift_degree"].to_numpy(dtype=float),
            "tap_ratio": nom_ratio * (1.0 + tap_delta),
            "tap_side": np.where(net.trafo["tap_side"].fillna("hv").to_numpy() == "lv", 1, 0),
        },
        index=net.trafo["name"].astype(str),
    )
    t_idx = n.c.transformers.static.index
    n.c.transformers.static["type"] = ""
    for col in trafo_df.columns:
        n.c.transformers.static[col] = trafo_df[col].reindex(t_idx)

    # Re-apply PV voltage setpoints after bus-switch amalgamation (DEV-002)
    for tbl in (net.gen, net.ext_grid):
        for _, row in tbl.iterrows():
            bus_name = n.c.generators.static.loc[row["name"], "bus"]
            n.c.buses.static.loc[bus_name, "v_mag_pu_set"] = float(row["vm_pu"])


def _build_generators_meta(
    net: Any,
    n: pypsa.Network,
    bus_region: pd.Series,
    cfg: ProjectConfig,
) -> pd.DataFrame:
    """Create canonical generator metadata table and configure PyPSA static generator costs/limits."""
    m_costs = cfg.costs.marginal_eur_mwh
    records: list[dict[str, Any]] = []

    for pp_idx, row in net.gen.iterrows():
        raw_type = str(row["type"]).strip().lower()
        fg = _FUEL_GROUP_MAP.get(raw_type, "other")
        p_nom = float(row["max_p_mw"]) if pd.notna(row.get("max_p_mw")) else float(row["p_mw"])
        records.append(
            {
                "name": str(row["name"]),
                "source_table": "gen",
                "pp_idx": int(pp_idx),
                "bus": str(n.c.generators.static.loc[str(row["name"]), "bus"]),
                "fuel_raw": raw_type,
                "fuel_group": fg,
                "p_nom": p_nom,
                "min_p_mw_raw": float(row.get("min_p_mw", 0.0) or 0.0),
                "marginal_cost": float(m_costs.get(fg, m_costs["other"])),
                "is_wind": False,
                "is_res": False,
                "is_redispatchable": True,
                "redispatch_up_cost": cfg.costs.redispatch_up_eur_mwh,
                "redispatch_down_cost": cfg.costs.redispatch_down_eur_mwh,
            }
        )

    for pp_idx, row in net.sgen.iterrows():
        raw_type = str(row["type"]).strip().lower()
        fg = _FUEL_GROUP_MAP.get(raw_type, "other")
        is_wind = fg == "wind"
        is_res = fg in {"wind", "solar", "hydro"}
        base_sn = float(row["sn_mva"]) if pd.notna(row.get("sn_mva")) else float(row["p_mw"])
        p_nom = base_sn * (cfg.scaling.wind_scale if is_wind else 1.0)
        records.append(
            {
                "name": str(row["name"]),
                "source_table": "sgen",
                "pp_idx": int(pp_idx),
                "bus": str(n.c.generators.static.loc[str(row["name"]), "bus"]),
                "fuel_raw": raw_type,
                "fuel_group": fg,
                "p_nom": p_nom,
                "min_p_mw_raw": 0.0,
                "marginal_cost": float(m_costs.get(fg, m_costs["other"])),
                "is_wind": is_wind,
                "is_res": is_res,
                "is_redispatchable": not is_res,
                "redispatch_up_cost": np.nan if is_res else cfg.costs.redispatch_up_eur_mwh,
                "redispatch_down_cost": (
                    cfg.costs.wind_curtailment_eur_mwh
                    if is_res
                    else cfg.costs.redispatch_down_eur_mwh
                ),
            }
        )

    for pp_idx, row in net.ext_grid.iterrows():
        records.append(
            {
                "name": str(row["name"]),
                "source_table": "ext_grid",
                "pp_idx": int(pp_idx),
                "bus": str(n.c.generators.static.loc[str(row["name"]), "bus"]),
                "fuel_raw": "slack",
                "fuel_group": "slack",
                "p_nom": 5000.0,
                "min_p_mw_raw": 0.0,
                "marginal_cost": float(m_costs["slack"]),
                "is_wind": False,
                "is_res": False,
                "is_redispatchable": True,
                "redispatch_up_cost": float(m_costs["slack"]),
                "redispatch_down_cost": cfg.costs.redispatch_down_eur_mwh,
            }
        )

    meta = pd.DataFrame(records).set_index("name").reindex(n.c.generators.static.index)
    meta["region"] = meta["bus"].map(bus_region)
    meta["p_min_pu"] = 0.0

    # Sync back to PyPSA generators static table by exact index alignment
    n.c.generators.static["p_nom"] = meta["p_nom"]
    n.c.generators.static["p_min_pu"] = meta["p_min_pu"]
    n.c.generators.static["marginal_cost"] = meta["marginal_cost"]
    n.c.generators.static["p_set"] = np.nan
    return meta


def _select_pst_names(
    n: pypsa.Network,
    bus_coords: pd.DataFrame,
    cfg: ProjectConfig,
) -> tuple[str, ...]:
    """Resolve or deterministically select 2-3 corridor cycle transformers as PSTs."""
    C_unw = n.cycle_matrix(apply_weights=False)
    t_cyc = C_unw.loc["Transformer"].abs().sum(axis=1) if "Transformer" in C_unw.index.unique("type") else pd.Series(0.0, index=n.c.transformers.static.index)

    if cfg.pst.names:
        missing = [name for name in cfg.pst.names if name not in n.c.transformers.static.index]
        if missing:
            raise KeyError(f"Configured PST transformers not found: {missing}")
        if (t_cyc.reindex(cfg.pst.names).fillna(0.0) <= 0.0).any():
            raise ValueError("Configured PST transformers must participate in meshed cycles")
        return tuple(cfg.pst.names)

    tdf = n.c.transformers.static.copy()
    tdf["cyc_deg"] = t_cyc.reindex(tdf.index).fillna(0.0)
    tdf["lat"] = tdf["bus0"].map(bus_coords["y"])
    tdf["pair"] = tdf.apply(lambda r: tuple(sorted((str(r["bus0"]), str(r["bus1"])))), axis=1)
    cands = (
        tdf[tdf["cyc_deg"] > 0.0]
        .sort_values(["cyc_deg", "s_nom"], ascending=[False, False])
        .drop_duplicates("pair")
    )
    return tuple(cands.index[: cfg.pst.count].tolist())


def build_ehv_network(cfg: ProjectConfig) -> AlignedGrid:
    """Load SimBench EHV grid, assign coordinates/regions/costs/PSTs, and return aligned objects."""
    code = _select_simbench_code(cfg.simbench_code)
    net = sb.get_simbench_net(code)

    pp_coords = _parse_bus_geojson(net)
    net.bus["x"] = pp_coords["x"]
    net.bus["y"] = pp_coords["y"]
    net.bus["region"] = np.where(net.bus["y"] >= cfg.stress_week.split_lat, "North", "South")

    n = pypsa.Network()
    n.import_from_pandapower_net(net, extra_line_data=True)
    _apply_dev002_branch_fixes(n, net)

    pp_bus_to_pypsa, pypsa_to_pp = _resolve_bus_switch_map(net, n.c.buses.static.index)

    # Populate coordinates on merged PyPSA buses directly from SimBench bus names
    pp_bus_by_name = net.bus.drop_duplicates("name").set_index("name")
    bus_coords = pp_bus_by_name.loc[n.c.buses.static.index, ["x", "y"]].astype(float)
    n.c.buses.static["x"] = bus_coords["x"]
    n.c.buses.static["y"] = bus_coords["y"]

    n.determine_network_topology()
    sub0 = n.c.sub_networks.static.obj.iloc[0]
    sub0.calculate_PTDF()
    diag_vals = dict(zip(sub0.branches_i(), np.diag(sub0.PTDF * sub0.K)))

    bus_region = pd.Series(
        np.where(bus_coords["y"] >= cfg.stress_week.split_lat, "North", "South"),
        index=n.c.buses.static.index,
    )
    gen_meta = _build_generators_meta(net, n, bus_region, cfg)

    # Build loads metadata aligned by PyPSA load name
    loads_meta = pd.DataFrame(
        {
            "pp_idx": net.load.index.to_numpy(dtype=int),
            "bus": n.c.loads.static.loc[net.load["name"].astype(str), "bus"].to_numpy(),
            "base_p_mw": net.load["p_mw"].to_numpy(dtype=float),
            "base_q_mvar": net.load["q_mvar"].to_numpy(dtype=float),
        },
        index=net.load["name"].astype(str),
    ).reindex(n.c.loads.static.index)
    loads_meta["region"] = loads_meta["bus"].map(bus_region)

    # Select & annotate 2-3 controllable PST transformers
    pst_names = _select_pst_names(n, bus_coords, cfg)
    n.c.transformers.static["is_pst"] = n.c.transformers.static.index.isin(pst_names)
    n.c.transformers.static["phase_shift_min"] = np.where(
        n.c.transformers.static["is_pst"], cfg.pst.min_deg, 0.0
    )
    n.c.transformers.static["phase_shift_max"] = np.where(
        n.c.transformers.static["is_pst"], cfg.pst.max_deg, 0.0
    )

    # Aggregate bus summary table for audit & Plotly plotting
    slack_buses = set(gen_meta.loc[gen_meta["source_table"] == "ext_grid", "bus"])
    pst_buses = set(n.c.transformers.static.loc[list(pst_names), ["bus0", "bus1"]].to_numpy().ravel())
    wind_by_bus = gen_meta[gen_meta["is_wind"]].groupby("bus")["p_nom"].sum()
    solar_by_bus = gen_meta[gen_meta["fuel_group"] == "solar"].groupby("bus")["p_nom"].sum()
    thermal_by_bus = gen_meta[~gen_meta["is_res"] & (gen_meta["source_table"] != "ext_grid")].groupby("bus")["p_nom"].sum()
    total_gen_by_bus = gen_meta[gen_meta["source_table"] != "ext_grid"].groupby("bus")["p_nom"].sum()
    load_by_bus = loads_meta.groupby("bus")["base_p_mw"].sum()

    buses_df = pd.DataFrame(
        {
            "v_nom": n.c.buses.static["v_nom"].astype(float),
            "x": bus_coords["x"].astype(float),
            "y": bus_coords["y"].astype(float),
            "region": bus_region,
            "wind_installed_mw": n.c.buses.static.index.map(wind_by_bus).fillna(0.0).astype(float),
            "solar_installed_mw": n.c.buses.static.index.map(solar_by_bus).fillna(0.0).astype(float),
            "thermal_installed_mw": n.c.buses.static.index.map(thermal_by_bus).fillna(0.0).astype(float),
            "total_gen_mw": n.c.buses.static.index.map(total_gen_by_bus).fillna(0.0).astype(float),
            "base_load_mw": n.c.buses.static.index.map(load_by_bus).fillna(0.0).astype(float),
            "is_slack": n.c.buses.static.index.isin(slack_buses),
            "is_pst_bus": n.c.buses.static.index.isin(pst_buses),
        },
        index=n.c.buses.static.index,
    )
    buses_df["has_wind"] = buses_df["wind_installed_mw"] > 0.0
    buses_df["has_load"] = buses_df["base_load_mw"] > 0.0

    # Lines summary table with finite endpoint coordinates & regional corridor tags
    line_pp_map = {str(name): int(idx) for idx, name in net.line["name"].items()}
    lines_static = n.c.lines.static
    r_from = lines_static["bus0"].map(bus_region)
    r_to = lines_static["bus1"].map(bus_region)
    corridor = np.where(
        r_from == r_to,
        r_from,
        "North-South",
    )
    lines_df = pd.DataFrame(
        {
            "bus0": lines_static["bus0"].astype(str),
            "bus1": lines_static["bus1"].astype(str),
            "x0": lines_static["bus0"].map(bus_coords["x"]).astype(float),
            "y0": lines_static["bus0"].map(bus_coords["y"]).astype(float),
            "x1": lines_static["bus1"].map(bus_coords["x"]).astype(float),
            "y1": lines_static["bus1"].map(bus_coords["y"]).astype(float),
            "s_nom": lines_static["s_nom"].astype(float),
            "r": lines_static["r"].astype(float),
            "x": lines_static["x"].astype(float),
            "b": lines_static["b"].astype(float),
            "length_km": lines_static["length"].astype(float),
            "v_nom": lines_static["bus0"].map(buses_df["v_nom"]).astype(float),
            "region_from": r_from,
            "region_to": r_to,
            "corridor_type": corridor,
            "is_meshed": [
                float(diag_vals.get(("Line", str(lname)), 1.0)) < 0.99
                for lname in lines_static.index
            ],
            "pp_idx": [line_pp_map[str(lname)] for lname in lines_static.index],
        },
        index=lines_static.index,
    )

    # Transformers table
    trafo_pp_map = {str(name): int(idx) for idx, name in net.trafo["name"].items()}
    t_static = n.c.transformers.static
    transformers_df = pd.DataFrame(
        {
            "bus0": t_static["bus0"].astype(str),
            "bus1": t_static["bus1"].astype(str),
            "x0": t_static["bus0"].map(bus_coords["x"]).astype(float),
            "y0": t_static["bus0"].map(bus_coords["y"]).astype(float),
            "x1": t_static["bus1"].map(bus_coords["x"]).astype(float),
            "y1": t_static["bus1"].map(bus_coords["y"]).astype(float),
            "s_nom": t_static["s_nom"].astype(float),
            "r": t_static["r"].astype(float),
            "x": t_static["x"].astype(float),
            "g": t_static["g"].astype(float),
            "b": t_static["b"].astype(float),
            "tap_ratio": t_static["tap_ratio"].astype(float),
            "tap_side": t_static["tap_side"].astype(int),
            "phase_shift": t_static["phase_shift"].astype(float),
            "is_pst": t_static["is_pst"].astype(bool),
            "phase_shift_min": t_static["phase_shift_min"].astype(float),
            "phase_shift_max": t_static["phase_shift_max"].astype(float),
            "pp_idx": [trafo_pp_map[str(tname)] for tname in t_static.index],
        },
        index=t_static.index,
    )

    pst_meta = transformers_df.loc[list(pst_names)].copy()
    pst_meta["region"] = pst_meta["bus0"].map(bus_region)

    mappings: dict[str, Any] = {
        "pp_bus_idx_to_pypsa": pp_bus_to_pypsa,
        "pypsa_bus_to_pp_indices": pypsa_to_pp,
        "line_name_to_pp_idx": line_pp_map,
        "pp_line_idx_to_name": {v: k for k, v in line_pp_map.items()},
        "trafo_name_to_pp_idx": trafo_pp_map,
        "pp_trafo_idx_to_name": {v: k for k, v in trafo_pp_map.items()},
        "load_name_to_pp_idx": loads_meta["pp_idx"].to_dict(),
        "pp_load_idx_to_name": {int(v): k for k, v in loads_meta["pp_idx"].items()},
        "gen_name_to_pp": {
            str(name): (str(row["source_table"]), int(row["pp_idx"]))
            for name, row in gen_meta.iterrows()
        },
    }

    return AlignedGrid(
        simbench_code=code,
        net=net,
        network=n,
        buses=buses_df,
        lines=lines_df,
        transformers=transformers_df,
        generators_meta=gen_meta,
        loads_meta=loads_meta,
        pst_names=pst_names,
        pst_meta=pst_meta,
        mappings=mappings,
    )


def apply_dispatch_to_pandapower(
    grid: AlignedGrid,
    gen_p_mw: pd.Series,
    load_p_mw: pd.Series,
    load_q_mvar: pd.Series | None = None,
    pst_deg: pd.Series | None = None,
) -> Any:
    """Return a single-slack aligned pandapowerNet copy populated with PyPSA dispatch & loads."""
    net_ac = copy.deepcopy(grid.net)

    gen_names = net_ac.gen["name"].astype(str)
    sgen_names = net_ac.sgen["name"].astype(str)
    load_names = net_ac.load["name"].astype(str)

    net_ac.gen["p_mw"] = gen_p_mw.reindex(gen_names).to_numpy(dtype=float)
    net_ac.sgen["p_mw"] = gen_p_mw.reindex(sgen_names).to_numpy(dtype=float)
    net_ac.load["p_mw"] = load_p_mw.reindex(load_names).to_numpy(dtype=float)
    if load_q_mvar is not None:
        net_ac.load["q_mvar"] = load_q_mvar.reindex(load_names).to_numpy(dtype=float)

    if pst_deg is not None:
        trafo_names = net_ac.trafo["name"].astype(str)
        updated_shift = pst_deg.reindex(trafo_names)
        mask = updated_shift.notna().to_numpy()
        net_ac.trafo.loc[mask, "shift_degree"] = updated_shift[mask].to_numpy(dtype=float)

    # Convert Ext_grid 2..7 into PV net.gen units so pandapower matches PyPSA single-slack topology (DEV-001)
    for _, row in net_ac.ext_grid.iloc[1:].iterrows():
        ename = str(row["name"])
        pp.create_gen(
            net_ac,
            bus=int(row["bus"]),
            p_mw=float(gen_p_mw.loc[ename]),
            vm_pu=float(row["vm_pu"]),
            name=ename,
            slack=False,
            controllable=True,
        )
    net_ac.ext_grid = net_ac.ext_grid.iloc[:1].copy()
    return net_ac


def run_aligned_ac_pf(
    grid: AlignedGrid,
    gen_p_mw: pd.Series,
    load_p_mw: pd.Series,
    load_q_mvar: pd.Series | None = None,
    pst_deg: pd.Series | None = None,
) -> dict[str, Any]:
    """Run both pandapower.runpp() and PyPSA n.pf(use_seed=True) on the same dispatch and compare."""
    net_ac = apply_dispatch_to_pandapower(
        grid=grid,
        gen_p_mw=gen_p_mw,
        load_p_mw=load_p_mw,
        load_q_mvar=load_q_mvar,
        pst_deg=pst_deg,
    )
    pp.runpp(net_ac, numba=False)

    n_pf = grid.network.copy()
    snap = "ac_check"
    n_pf.set_snapshots([snap])

    load_idx = n_pf.c.loads.static.index
    n_pf.c.loads.dynamic.p_set = pd.DataFrame(
        [load_p_mw.reindex(load_idx).to_numpy(dtype=float)],
        index=n_pf.snapshots,
        columns=load_idx,
    )
    if load_q_mvar is not None:
        q_vals = load_q_mvar.reindex(load_idx).to_numpy(dtype=float)
        n_pf.c.loads.static["q_set"] = q_vals
        n_pf.c.loads.dynamic.q_set = pd.DataFrame(
            [q_vals], index=n_pf.snapshots, columns=load_idx
        )

    n_pf.c.generators.static["p_set"] = gen_p_mw.reindex(
        n_pf.c.generators.static.index
    ).to_numpy(dtype=float)

    if pst_deg is not None:
        trafo_idx = n_pf.c.transformers.static.index
        upd = pst_deg.reindex(trafo_idx)
        mask = upd.notna()
        n_pf.c.transformers.static.loc[mask, "phase_shift"] = upd[mask].astype(float)

    n_pf.lpf()
    pv_v = n_pf.c.buses.static.loc[n_pf.c.buses.static["v_mag_pu_set"] != 1.0, "v_mag_pu_set"]
    seed_vm = float(pv_v.median()) if not pv_v.empty else 1.0
    n_pf.c.buses.dynamic.v_mag_pu.loc[:, :] = seed_vm
    pf_res = n_pf.pf(use_seed=True)
    pypsa_conv = bool(pf_res["converged"].all().all())

    pp_vm = pd.Series(
        net_ac.res_bus["vm_pu"].to_numpy(dtype=float),
        index=net_ac.bus["name"].astype(str),
    ).reindex(n_pf.c.buses.static.index)
    pypsa_vm = n_pf.c.buses.dynamic.v_mag_pu.loc[snap]
    vm_diff = float((pypsa_vm - pp_vm).abs().max())

    pp_p0 = pd.Series(
        net_ac.res_line["p_from_mw"].to_numpy(dtype=float),
        index=net_ac.line["name"].astype(str),
    ).reindex(n_pf.c.lines.static.index)
    pypsa_p0 = n_pf.c.lines.dynamic.p0.loc[snap]
    p0_diff = float((pypsa_p0 - pp_p0).abs().max())

    pp_line_loading = pd.Series(
        net_ac.res_line["loading_percent"].to_numpy(dtype=float),
        index=net_ac.line["name"].astype(str),
    ).reindex(n_pf.c.lines.static.index)

    return {
        "converged": bool(net_ac.converged) and pypsa_conv,
        "pp_converged": bool(net_ac.converged),
        "pypsa_converged": pypsa_conv,
        "max_vm_diff_pu": vm_diff,
        "max_line_p0_diff_mw": p0_diff,
        "pp_slack_p_mw": float(net_ac.res_ext_grid["p_mw"].iloc[0]),
        "pypsa_vm_pu": pypsa_vm,
        "pypsa_line_p0_mw": pypsa_p0,
        "pp_line_loading_pct": pp_line_loading,
        "net_ac": net_ac,
        "network_pf": n_pf,
    }
