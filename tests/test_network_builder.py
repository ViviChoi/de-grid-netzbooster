"""TDD tests for Task 2: config loader, EHV network builder, regionalization, PSTs, mappings, and 168h stress week."""
from __future__ import annotations

from pathlib import Path
import numpy as np
import pandas as pd
import pandapower as pp
import pypsa

from dataclasses import replace

from de_grid.config import ProjectConfig, load_config
from de_grid.data.stress_week import (
    export_phase1_artifacts,
    extract_stress_week,
)
from de_grid.network.builder import (
    apply_dispatch_to_pandapower,
    build_ehv_network,
    run_aligned_ac_pf,
)


ROOT = Path(__file__).resolve().parents[1]


def test_load_config_typed_and_paths() -> None:
    """Verify typed YAML loader resolves paths and preserves required parameters."""
    cfg = load_config(ROOT / "config.yaml")
    assert isinstance(cfg, ProjectConfig)
    assert cfg.simbench_code == "1-EHV-mixed--0-sw"
    assert cfg.stress_week.hours == 168
    assert 0 <= cfg.stress_week.peak_hour_idx < 168
    assert cfg.scaling.wind_scale >= 1.0
    assert cfg.scaling.load_scale >= 1.0
    assert 2 <= cfg.pst.count <= 3
    assert cfg.pst.min_deg == -15.0
    assert cfg.pst.max_deg == 15.0
    assert len(cfg.pst.names) == cfg.pst.count
    assert cfg.margins.default_s_max_pu == 1.00
    assert cfg.margins.tight_s_max_pu == 0.95


def test_build_ehv_network_counts_coords_regions() -> None:
    """Verify SimBench EHV import, finite coordinates, North/South tags, and cost mapping."""
    cfg = load_config()
    grid = build_ehv_network(cfg)
    n = grid.network

    assert len(grid.buses) == len(n.c.buses.static) == 571
    assert len(grid.lines) == len(n.c.lines.static) == 849
    assert len(grid.transformers) == len(n.c.transformers.static) == 209
    assert len(grid.generators_meta) == len(n.c.generators.static) > 0
    assert len(grid.loads_meta) == len(n.c.loads.static) > 0

    # Zero isolated buses after topology determination
    n.determine_network_topology()
    assert len(n.c.sub_networks.static) == 1

    # Coordinates must be finite real German lon/lat for Plotly rendering
    for col in ("x", "y"):
        assert np.isfinite(grid.buses[col].to_numpy()).all()
        assert np.isfinite(n.c.buses.static[col].to_numpy()).all()
    assert grid.buses["x"].between(5.0, 16.0).all()
    assert grid.buses["y"].between(47.0, 56.0).all()

    for col in ("x0", "y0", "x1", "y1"):
        assert np.isfinite(grid.lines[col].to_numpy()).all()

    # North-wind vs South-load regional tags
    assert set(grid.buses["region"].unique()) == {"North", "South"}
    wind_gen = grid.generators_meta[grid.generators_meta["is_wind"]]
    assert not wind_gen.empty
    north_wind_share = (
        wind_gen.loc[wind_gen["region"] == "North", "p_nom"].sum()
        / wind_gen["p_nom"].sum()
    )
    assert north_wind_share > 0.85
    assert (grid.lines["corridor_type"] == "North-South").sum() > 0

    # DEV-002: p_set cleared for optimization, marginal costs populated and finite
    assert n.c.generators.static["p_set"].isna().all()
    assert np.isfinite(n.c.generators.static["marginal_cost"].to_numpy()).all()
    assert (wind_gen["marginal_cost"] == 0.0).all()


def test_pst_transformers_configured() -> None:
    """Verify 2-3 real EHV transformers are tagged as PSTs with [-15, +15] deg bounds."""
    cfg = load_config()
    grid = build_ehv_network(cfg)
    n = grid.network

    assert 2 <= len(grid.pst_names) <= 3
    assert set(grid.pst_names).issubset(n.c.transformers.static.index)

    t_sub = grid.transformers.loc[list(grid.pst_names)]
    assert t_sub["is_pst"].all()
    assert (t_sub["phase_shift_min"] == -15.0).all()
    assert (t_sub["phase_shift_max"] == 15.0).all()

    # Distinct substations and active cycle participation so KVL shift affects flows
    pairs = {tuple(sorted((r["bus0"], r["bus1"]))) for _, r in t_sub.iterrows()}
    assert len(pairs) == len(grid.pst_names)
    C_unw = n.cycle_matrix(apply_weights=False)
    assert (C_unw.loc["Transformer"].loc[list(grid.pst_names)].abs().sum(axis=1) > 0).all()


def test_deterministic_pandapower_pypsa_mappings() -> None:
    """Verify complete, deterministic pandapower <-> PyPSA element mappings."""
    cfg = load_config()
    grid = build_ehv_network(cfg)

    assert len(grid.mappings["pp_bus_idx_to_pypsa"]) == len(grid.net.bus)
    assert set(grid.mappings["pp_bus_idx_to_pypsa"].values()) == set(grid.buses.index)

    assert len(grid.mappings["line_name_to_pp_idx"]) == len(grid.net.line) == len(grid.lines)
    assert len(grid.mappings["trafo_name_to_pp_idx"]) == len(grid.net.trafo) == len(grid.transformers)
    assert len(grid.mappings["load_name_to_pp_idx"]) == len(grid.net.load) == len(grid.loads_meta)
    total_pp_gens = len(grid.net.gen) + len(grid.net.sgen) + len(grid.net.ext_grid)
    assert len(grid.mappings["gen_name_to_pp"]) == total_pp_gens == len(grid.generators_meta)


def test_stress_week_selection_and_hourly_profiles() -> None:
    """Verify 168 contiguous hourly timestamps, peak wind hour, and zero NaNs."""
    cfg = load_config()
    grid = build_ehv_network(cfg)
    sw = extract_stress_week(grid, cfg)

    assert len(sw.summary) == 168
    assert len(sw.timestamps) == 168
    assert (sw.timestamps.to_series().diff().dropna() == pd.Timedelta(hours=1)).all()
    assert not sw.summary.isna().any().any()
    assert not sw.load_p_mw.isna().any().any()
    assert not sw.load_q_mvar.isna().any().any()
    assert not sw.sgen_p_mw.isna().any().any()

    assert sw.load_p_mw.shape == (168, len(grid.loads_meta))
    assert sw.sgen_p_mw.shape == (168, len(grid.net.sgen))
    assert sw.summary["is_peak_wind_hour"].sum() == 1
    peak_row = sw.summary[sw.summary["is_peak_wind_hour"]].iloc[0]
    assert int(peak_row["hour_idx"]) == sw.peak_hour_idx
    assert abs(float(peak_row["total_wind_mw"]) - float(sw.summary["total_wind_mw"].max())) < 1e-6


def test_peak_hour_copper_plate_overload_and_ac_pf_convergence() -> None:
    """Verify peak hour exhibits >100% copper-plate overloads and full AC PF parity."""
    cfg = load_config()
    grid = build_ehv_network(cfg)
    sw = extract_stress_week(grid, cfg)
    pk = sw.peak_hour_idx

    # Quick copper-plate DC-OPF check on peak hour
    n_cp = grid.network.copy()
    n_cp.set_snapshots([pk])
    n_cp.c.loads.dynamic.p_set = pd.DataFrame(
        [sw.load_p_mw.iloc[pk].reindex(n_cp.c.loads.static.index).to_numpy()],
        index=[pk],
        columns=n_cp.c.loads.static.index,
    )
    sgen_names = grid.generators_meta[grid.generators_meta["source_table"] == "sgen"].index
    n_cp.c.generators.static.loc[sgen_names, "p_nom"] = (
        sw.sgen_p_mw.iloc[pk].reindex(sgen_names).clip(lower=0.0).to_numpy()
    )
    n_cp.c.lines.static["s_nom"] = 1e6
    n_cp.c.transformers.static["s_nom"] = 1e6
    status, cond = n_cp.optimize(solver_name="highs", include_objective_constant=False)
    assert (status, cond) == ("ok", "optimal")

    # Check thermal loadings under unconstrained dispatch
    n_chk = grid.network.copy()
    n_chk.set_snapshots([pk])
    n_chk.c.loads.dynamic.p_set = n_cp.c.loads.dynamic.p_set
    n_chk.c.generators.static["p_set"] = n_cp.c.generators.dynamic.p.loc[pk].reindex(
        n_chk.c.generators.static.index
    )
    n_chk.lpf()
    loading_pct = (
        n_chk.c.lines.dynamic.p0.loc[pk].abs() / n_chk.c.lines.static["s_nom"] * 100.0
    )
    assert float(loading_pct.max()) > 100.0
    assert int((loading_pct > 100.0).sum()) > 0

    # Verify AC power flow convergence & exact parity between pandapower.runpp and PyPSA n.pf
    gen_p = n_cp.c.generators.dynamic.p.loc[pk]
    load_p = sw.load_p_mw.iloc[pk]
    load_q = sw.load_q_mvar.iloc[pk]

    net_ac = apply_dispatch_to_pandapower(grid, gen_p_mw=gen_p, load_p_mw=load_p, load_q_mvar=load_q)
    pp.runpp(net_ac, numba=False)
    assert bool(net_ac.converged)

    pf_out = run_aligned_ac_pf(grid, gen_p_mw=gen_p, load_p_mw=load_p, load_q_mvar=load_q)
    assert bool(pf_out["converged"])
    assert pf_out["max_vm_diff_pu"] < 1e-6
    assert pf_out["max_line_p0_diff_mw"] < 1e-3


def test_export_processed_artifacts(tmp_path: Path) -> None:
    """Verify Phase 1 parquet exports write cleanly with zero NaNs and compact size."""
    cfg = load_config()
    grid = build_ehv_network(cfg)
    sw = extract_stress_week(grid, cfg)

    paths = export_phase1_artifacts(grid, sw, out_dir=tmp_path)
    for key in ("topology_buses", "topology_lines", "stress_week_inputs"):
        p = paths[key]
        assert p.exists()
        df = pd.read_parquet(p)
        assert len(df) > 0
        assert not df.isna().any().any()
        assert p.stat().st_size < 2_000_000


def test_algorithmic_stress_week_discovery() -> None:
    """Verify automatic window discovery selects the same 2855..3022 week without hardcoding."""
    cfg = load_config()
    cfg_auto = replace(
        cfg,
        stress_week=replace(cfg.stress_week, start_hour=-1, start_step=-1),
    )
    grid = build_ehv_network(cfg_auto)
    sw_auto = extract_stress_week(grid, cfg_auto)
    assert sw_auto.start_hour == 2855
    assert sw_auto.end_hour == 3022
    assert sw_auto.peak_hour_idx == 96
    assert sw_auto.peak_hour_global == 2951
