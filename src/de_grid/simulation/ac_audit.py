"""Stage 4 / H4: Full AC Newton-Raphson power flow verification and thermal margin tightening audit."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pandapower as pp

from de_grid.config import ProjectConfig
from de_grid.data.stress_week import StressWeekData
from de_grid.network.builder import AlignedGrid, apply_dispatch_to_pandapower
from de_grid.simulation.copper_plate import CopperPlateResult
from de_grid.simulation.redispatch_sclopf import (
    NetzboosterVariant,
    SclopfScenarioResult,
    solve_redispatch_sclopf,
)


@dataclass
class AcAuditResult:
    """Full AC power flow verification of a DC-SCLOPF dispatch solution."""

    scenario_id: str
    s_max_pu_limit: float
    snapshots: pd.Index
    ac_converged: pd.Series
    convergence_rate_pct: float
    bus_vm_pu: pd.DataFrame
    v_min_observed_pu: float
    v_max_observed_pu: float
    voltage_out_of_095_105_count: int
    voltage_below_095_count: int
    voltage_above_105_count: int
    dc_line_loading_pct: pd.DataFrame
    ac_line_loading_pct: pd.DataFrame
    dc_trafo_loading_pct: pd.DataFrame
    ac_trafo_loading_pct: pd.DataFrame
    ac_overloaded_line_instances: int
    ac_overloaded_trafo_instances: int
    max_dc_line_loading_pct: float
    max_ac_line_loading_pct: float
    max_ac_trafo_loading_pct: float
    max_ac_loading_pct: float
    mean_ac_minus_dc_pct: float
    max_ac_minus_dc_pct: float
    pp_checked_hours: tuple[int, ...]
    pp_all_converged: bool
    pp_max_vm_diff_pu: float
    pp_max_line_p0_diff_mw: float
    hourly_summary: pd.DataFrame


@dataclass
class H4MarginAuditComparison:
    """Side-by-side comparison of DC-SCLOPF + AC PF under s_max_pu=1.00 vs s_max_pu=0.95."""

    default_sclopf: SclopfScenarioResult
    tight_sclopf: SclopfScenarioResult
    default_ac: AcAuditResult
    tight_ac: AcAuditResult
    cost_delta_eur: float
    cost_delta_pct: float
    ac_overloads_eliminated: int


def _apply_bess_to_pandapower(
    net_ac: Any,
    grid: AlignedGrid,
    netzbooster: NetzboosterVariant | None,
    bess_net_p: pd.Series | None,
) -> None:
    """Inject StorageUnit net active power (p_dispatch - p_store) into pandapower copy."""
    if netzbooster is None or bess_net_p is None:
        return
    for site in netzbooster.sites:
        pp_bus_list = grid.mappings["pypsa_bus_to_pp_indices"][site.bus]
        pp_bus = int(pp_bus_list[0])
        p_mw = float(bess_net_p.get(site.name, 0.0))
        pp.create_sgen(
            net_ac,
            bus=pp_bus,
            p_mw=p_mw,
            q_mvar=0.0,
            name=site.name,
            controllable=False,
        )


def _solve_single_snapshot_pypsa_pf(
    grid: AlignedGrid,
    gen_p_mw: pd.Series,
    load_p_mw: pd.Series,
    load_q_mvar: pd.Series,
    pst_deg: pd.Series | None,
    netzbooster: NetzboosterVariant | None,
    bess_net_p: pd.Series | None,
    snap_label: Any,
) -> dict[str, Any]:
    """Run LPF-seeded PyPSA AC PF for one snapshot with optional PST angles and BESS injection."""
    n_pf = grid.network.copy()
    n_pf.set_snapshots([snap_label])

    load_idx = n_pf.c.loads.static.index
    n_pf.c.loads.dynamic.p_set = pd.DataFrame(
        [load_p_mw.reindex(load_idx).to_numpy(dtype=float)],
        index=n_pf.snapshots,
        columns=load_idx,
    )
    q_vals = load_q_mvar.reindex(load_idx).to_numpy(dtype=float)
    n_pf.c.loads.static["q_set"] = q_vals
    n_pf.c.loads.dynamic.q_set = pd.DataFrame(
        [q_vals], index=n_pf.snapshots, columns=load_idx
    )
    n_pf.c.generators.static["p_set"] = gen_p_mw.reindex(
        n_pf.c.generators.static.index
    ).to_numpy(dtype=float)

    if pst_deg is not None and not pst_deg.empty:
        trafo_idx = n_pf.c.transformers.static.index
        upd = pst_deg.reindex(trafo_idx)
        mask = upd.notna()
        n_pf.c.transformers.static.loc[mask, "phase_shift"] = upd[mask].astype(float)

    if netzbooster is not None and bess_net_p is not None:
        for site in netzbooster.sites:
            n_pf.add(
                "StorageUnit",
                site.name,
                bus=site.bus,
                p_nom=float(site.p_nom_mw),
                max_hours=float(netzbooster.duration_h),
                p_set=float(bess_net_p.get(site.name, 0.0)),
            )

    n_pf.lpf(snapshots=[snap_label])
    pv_v = n_pf.c.buses.static.loc[
        n_pf.c.buses.static["v_mag_pu_set"] != 1.0, "v_mag_pu_set"
    ]
    seed_vm = float(pv_v.median()) if not pv_v.empty else 1.0
    n_pf.c.buses.dynamic.v_mag_pu.loc[:, :] = seed_vm
    pf_res = n_pf.pf(snapshots=[snap_label], use_seed=True)
    conv = bool(pf_res["converged"].all().all())

    return {
        "converged": conv,
        "vm_pu": n_pf.c.buses.dynamic.v_mag_pu.loc[snap_label].copy(),
        "line_p0": n_pf.c.lines.dynamic.p0.loc[snap_label].copy(),
        "line_q0": n_pf.c.lines.dynamic.q0.loc[snap_label].copy(),
        "line_p1": n_pf.c.lines.dynamic.p1.loc[snap_label].copy(),
        "line_q1": n_pf.c.lines.dynamic.q1.loc[snap_label].copy(),
        "trafo_p0": n_pf.c.transformers.dynamic.p0.loc[snap_label].copy(),
        "trafo_q0": n_pf.c.transformers.dynamic.q0.loc[snap_label].copy(),
        "trafo_p1": n_pf.c.transformers.dynamic.p1.loc[snap_label].copy(),
        "trafo_q1": n_pf.c.transformers.dynamic.q1.loc[snap_label].copy(),
    }


def verify_dispatch_ac_pf(
    grid: AlignedGrid,
    sw: StressWeekData,
    sclopf_res: SclopfScenarioResult,
    cfg: ProjectConfig,
    hour_indices: Sequence[int] | None = None,
    pp_check_hours: Sequence[int] | None = None,
) -> AcAuditResult:
    """Verify DC-SCLOPF optimal dispatch via full AC Newton-Raphson PF and pandapower parity."""
    sns = (
        sclopf_res.snapshots
        if hour_indices is None
        else pd.Index([int(h) for h in hour_indices], name="snapshot")
    )
    hours_list = [int(h) for h in sns]

    line_idx = grid.network.c.lines.static.index
    trafo_idx = grid.network.c.transformers.static.index
    bus_idx = grid.network.c.buses.static.index

    line_snom = grid.network.c.lines.static["s_nom"].reindex(line_idx)
    trafo_snom = grid.network.c.transformers.static["s_nom"].reindex(trafo_idx)

    # Physical thermal loading measured relative to true nominal s_nom (100% = thermal limit)
    dc_line_loading_pct = (
        sclopf_res.dc_line_p0_mw.loc[sns, line_idx].abs().div(line_snom, axis=1) * 100.0
    )
    dc_trafo_loading_pct = (
        sclopf_res.dc_trafo_p0_mw.loc[sns, trafo_idx].abs().div(trafo_snom, axis=1) * 100.0
    )

    # Determine whether PST angles vary by snapshot; if constant 0.0 we can vectorize PyPSA PF
    pst_varies = (
        sclopf_res.use_pst
        and not sclopf_res.pst_angles_deg.empty
        and (sclopf_res.pst_angles_deg.loc[sns].abs().max().max() > 1e-6)
    )

    bess_net_df: pd.DataFrame | None = None
    if sclopf_res.netzbooster_variant is not None and not sclopf_res.bess_p_dispatch_mw.empty:
        bess_net_df = sclopf_res.bess_p_dispatch_mw.loc[sns] - sclopf_res.bess_p_store_mw.loc[sns]

    load_p_win = sw.load_p_mw.iloc[hours_list].reindex(columns=grid.loads_meta.index).copy()
    load_q_win = sw.load_q_mvar.iloc[hours_list].reindex(columns=grid.loads_meta.index).copy()
    load_p_win.index = sns
    load_q_win.index = sns

    if not pst_varies:
        # Vectorized batch LPF + AC PF across all snapshots
        n_pf = grid.network.copy()
        n_pf.set_snapshots(sns)
        n_pf.c.loads.dynamic.p_set = load_p_win
        n_pf.c.loads.dynamic.q_set = load_q_win
        n_pf.c.generators.static["p_set"] = np.nan
        n_pf.c.generators.dynamic.p_set = sclopf_res.p_actual.loc[
            sns, n_pf.c.generators.static.index
        ]

        if sclopf_res.netzbooster_variant is not None and bess_net_df is not None:
            for site in sclopf_res.netzbooster_variant.sites:
                n_pf.add(
                    "StorageUnit",
                    site.name,
                    bus=site.bus,
                    p_nom=float(site.p_nom_mw),
                    max_hours=float(sclopf_res.netzbooster_variant.duration_h),
                )
            n_pf.c.storage_units.static["p_set"] = np.nan
            n_pf.c.storage_units.dynamic.p_set = bess_net_df[
                [s.name for s in sclopf_res.netzbooster_variant.sites]
            ]

        n_pf.lpf(snapshots=sns)
        pv_v = n_pf.c.buses.static.loc[
            n_pf.c.buses.static["v_mag_pu_set"] != 1.0, "v_mag_pu_set"
        ]
        seed_vm = float(pv_v.median()) if not pv_v.empty else 1.0
        n_pf.c.buses.dynamic.v_mag_pu.loc[:, :] = seed_vm
        pf_res = n_pf.pf(snapshots=sns, use_seed=True)

        ac_conv = pf_res["converged"].all(axis=1).reindex(sns).astype(bool)
        bus_vm_pu = n_pf.c.buses.dynamic.v_mag_pu.loc[sns, bus_idx].copy()
        l_p0 = n_pf.c.lines.dynamic.p0.loc[sns, line_idx]
        l_q0 = n_pf.c.lines.dynamic.q0.loc[sns, line_idx]
        l_p1 = n_pf.c.lines.dynamic.p1.loc[sns, line_idx]
        l_q1 = n_pf.c.lines.dynamic.q1.loc[sns, line_idx]
        t_p0 = n_pf.c.transformers.dynamic.p0.loc[sns, trafo_idx]
        t_q0 = n_pf.c.transformers.dynamic.q0.loc[sns, trafo_idx]
        t_p1 = n_pf.c.transformers.dynamic.p1.loc[sns, trafo_idx]
        t_q1 = n_pf.c.transformers.dynamic.q1.loc[sns, trafo_idx]
    else:
        # Per-snapshot AC PF because PyPSA Transformer.phase_shift is a static scalar
        conv_vals: dict[Any, bool] = {}
        vm_rows: dict[Any, pd.Series] = {}
        lp0, lq0, lp1, lq1 = {}, {}, {}, {}
        tp0, tq0, tp1, tq1 = {}, {}, {}, {}
        for h in sns:
            pst_h = sclopf_res.pst_angles_deg.loc[h]
            bess_h = bess_net_df.loc[h] if bess_net_df is not None else None
            out_h = _solve_single_snapshot_pypsa_pf(
                grid=grid,
                gen_p_mw=sclopf_res.p_actual.loc[h],
                load_p_mw=load_p_win.loc[h],
                load_q_mvar=load_q_win.loc[h],
                pst_deg=pst_h,
                netzbooster=sclopf_res.netzbooster_variant,
                bess_net_p=bess_h,
                snap_label=h,
            )
            conv_vals[h] = bool(out_h["converged"])
            vm_rows[h] = out_h["vm_pu"].reindex(bus_idx)
            lp0[h] = out_h["line_p0"].reindex(line_idx)
            lq0[h] = out_h["line_q0"].reindex(line_idx)
            lp1[h] = out_h["line_p1"].reindex(line_idx)
            lq1[h] = out_h["line_q1"].reindex(line_idx)
            tp0[h] = out_h["trafo_p0"].reindex(trafo_idx)
            tq0[h] = out_h["trafo_q0"].reindex(trafo_idx)
            tp1[h] = out_h["trafo_p1"].reindex(trafo_idx)
            tq1[h] = out_h["trafo_q1"].reindex(trafo_idx)

        ac_conv = pd.Series(conv_vals, index=sns, dtype=bool)
        bus_vm_pu = pd.DataFrame.from_dict(vm_rows, orient="index")
        l_p0 = pd.DataFrame.from_dict(lp0, orient="index")
        l_q0 = pd.DataFrame.from_dict(lq0, orient="index")
        l_p1 = pd.DataFrame.from_dict(lp1, orient="index")
        l_q1 = pd.DataFrame.from_dict(lq1, orient="index")
        t_p0 = pd.DataFrame.from_dict(tp0, orient="index")
        t_q0 = pd.DataFrame.from_dict(tq0, orient="index")
        t_p1 = pd.DataFrame.from_dict(tp1, orient="index")
        t_q1 = pd.DataFrame.from_dict(tq1, orient="index")

    l_sflow = np.maximum(np.hypot(l_p0, l_q0), np.hypot(l_p1, l_q1))
    t_sflow = np.maximum(np.hypot(t_p0, t_q0), np.hypot(t_p1, t_q1))
    ac_line_loading_pct = l_sflow.div(line_snom, axis=1) * 100.0
    ac_trafo_loading_pct = t_sflow.div(trafo_snom, axis=1) * 100.0

    # Voltage compliance tracking
    v_min_thr = float(cfg.margins.v_min_pu)
    v_max_thr = float(cfg.margins.v_max_pu)
    below_095 = int((bus_vm_pu < v_min_thr).sum().sum())
    above_105 = int((bus_vm_pu > v_max_thr).sum().sum())
    out_bounds = int(((bus_vm_pu < v_min_thr) | (bus_vm_pu > v_max_thr)).sum().sum())

    # Pandapower AC PF cross-validation on peak hour (or requested hours)
    if pp_check_hours is None:
        pk = sw.peak_hour_idx if sw.peak_hour_idx in sns else int(sns[0])
        chk_hours = [pk]
    else:
        chk_hours = [int(h) for h in pp_check_hours if int(h) in sns]

    pp_all_conv = True
    pp_max_vm_diff = 0.0
    pp_max_p0_diff = 0.0
    for h in chk_hours:
        pst_h = sclopf_res.pst_angles_deg.loc[h] if sclopf_res.use_pst else None
        net_ac = apply_dispatch_to_pandapower(
            grid=grid,
            gen_p_mw=sclopf_res.p_actual.loc[h],
            load_p_mw=load_p_win.loc[h],
            load_q_mvar=load_q_win.loc[h],
            pst_deg=pst_h,
        )
        bess_h = bess_net_df.loc[h] if bess_net_df is not None else None
        _apply_bess_to_pandapower(net_ac, grid, sclopf_res.netzbooster_variant, bess_h)
        pp.runpp(net_ac, numba=False)
        pp_all_conv = pp_all_conv and bool(net_ac.converged)

        pp_vm = pd.Series(
            net_ac.res_bus["vm_pu"].to_numpy(dtype=float),
            index=net_ac.bus["name"].astype(str),
        ).reindex(bus_idx)
        pp_p0 = pd.Series(
            net_ac.res_line["p_from_mw"].to_numpy(dtype=float),
            index=net_ac.line["name"].astype(str),
        ).reindex(line_idx)
        pp_max_vm_diff = max(pp_max_vm_diff, float((bus_vm_pu.loc[h] - pp_vm).abs().max()))
        pp_max_p0_diff = max(pp_max_p0_diff, float((l_p0.loc[h] - pp_p0).abs().max()))

    loading_diff = ac_line_loading_pct - dc_line_loading_pct

    hourly_summary = pd.DataFrame(
        {
            "hour_idx": np.asarray(hours_list, dtype=int),
            "ac_converged": ac_conv.to_numpy(dtype=bool),
            "dc_max_line_loading_pct": dc_line_loading_pct.max(axis=1).to_numpy(dtype=float),
            "ac_max_line_loading_pct": ac_line_loading_pct.max(axis=1).to_numpy(dtype=float),
            "ac_max_trafo_loading_pct": ac_trafo_loading_pct.max(axis=1).to_numpy(dtype=float),
            "ac_overloaded_lines": (ac_line_loading_pct > 100.0).sum(axis=1).to_numpy(dtype=int),
            "ac_overloaded_trafos": (ac_trafo_loading_pct > 100.0).sum(axis=1).to_numpy(dtype=int),
            "v_min_pu": bus_vm_pu.min(axis=1).to_numpy(dtype=float),
            "v_max_pu": bus_vm_pu.max(axis=1).to_numpy(dtype=float),
        },
        index=sns,
    )

    ac_ov_lines = int((ac_line_loading_pct > 100.0).sum().sum())
    ac_ov_trafos = int((ac_trafo_loading_pct > 100.0).sum().sum())

    return AcAuditResult(
        scenario_id=sclopf_res.scenario_id,
        s_max_pu_limit=float(sclopf_res.s_max_pu),
        snapshots=sns,
        ac_converged=ac_conv,
        convergence_rate_pct=float(ac_conv.mean() * 100.0),
        bus_vm_pu=bus_vm_pu,
        v_min_observed_pu=float(bus_vm_pu.min().min()),
        v_max_observed_pu=float(bus_vm_pu.max().max()),
        voltage_out_of_095_105_count=out_bounds,
        voltage_below_095_count=below_095,
        voltage_above_105_count=above_105,
        dc_line_loading_pct=dc_line_loading_pct,
        ac_line_loading_pct=ac_line_loading_pct,
        dc_trafo_loading_pct=dc_trafo_loading_pct,
        ac_trafo_loading_pct=ac_trafo_loading_pct,
        ac_overloaded_line_instances=ac_ov_lines,
        ac_overloaded_trafo_instances=ac_ov_trafos,
        max_dc_line_loading_pct=float(dc_line_loading_pct.max().max()),
        max_ac_line_loading_pct=float(ac_line_loading_pct.max().max()),
        max_ac_trafo_loading_pct=float(ac_trafo_loading_pct.max().max()),
        max_ac_loading_pct=float(
            max(ac_line_loading_pct.max().max(), ac_trafo_loading_pct.max().max())
        ),
        mean_ac_minus_dc_pct=float(loading_diff.mean().mean()),
        max_ac_minus_dc_pct=float(loading_diff.max().max()),
        pp_checked_hours=tuple(chk_hours),
        pp_all_converged=bool(pp_all_conv),
        pp_max_vm_diff_pu=float(pp_max_vm_diff),
        pp_max_line_p0_diff_mw=float(pp_max_p0_diff),
        hourly_summary=hourly_summary,
    )


def run_h4_margin_audit(
    grid: AlignedGrid,
    sw: StressWeekData,
    stage1: CopperPlateResult,
    cfg: ProjectConfig,
    outage_lines: Sequence[str],
    use_pst: bool = True,
    netzbooster: NetzboosterVariant | None = None,
    default_sclopf: SclopfScenarioResult | None = None,
    bess_loss_cost_eur_mwh: float | None = None,
) -> H4MarginAuditComparison:
    """Test H4: compare DC-SCLOPF + full AC PF at s_max_pu=1.00 vs tightened s_max_pu=0.95."""
    res_100 = (
        default_sclopf
        if default_sclopf is not None
        else solve_redispatch_sclopf(
            grid=grid,
            sw=sw,
            stage1=stage1,
            cfg=cfg,
            outage_lines=outage_lines,
            scenario_id="H4_Margin_100",
            use_pst=use_pst,
            netzbooster=netzbooster,
            s_max_pu=cfg.margins.default_s_max_pu,
            bess_loss_cost_eur_mwh=bess_loss_cost_eur_mwh,
        )
    )
    res_095 = solve_redispatch_sclopf(
        grid=grid,
        sw=sw,
        stage1=stage1,
        cfg=cfg,
        outage_lines=outage_lines,
        scenario_id="H4_Margin_095",
        use_pst=use_pst,
        netzbooster=netzbooster,
        s_max_pu=cfg.margins.tight_s_max_pu,
        bess_loss_cost_eur_mwh=bess_loss_cost_eur_mwh,
    )
    ac_100 = verify_dispatch_ac_pf(grid=grid, sw=sw, sclopf_res=res_100, cfg=cfg)
    ac_095 = verify_dispatch_ac_pf(grid=grid, sw=sw, sclopf_res=res_095, cfg=cfg)

    cost_delta = float(res_095.total_redispatch_cost_eur - res_100.total_redispatch_cost_eur)
    cost_delta_pct = (
        cost_delta / res_100.total_redispatch_cost_eur * 100.0
        if res_100.total_redispatch_cost_eur > 0.0
        else 0.0
    )
    ov_before = ac_100.ac_overloaded_line_instances + ac_100.ac_overloaded_trafo_instances
    ov_after = ac_095.ac_overloaded_line_instances + ac_095.ac_overloaded_trafo_instances

    return H4MarginAuditComparison(
        default_sclopf=res_100,
        tight_sclopf=res_095,
        default_ac=ac_100,
        tight_ac=ac_095,
        cost_delta_eur=cost_delta,
        cost_delta_pct=cost_delta_pct,
        ac_overloads_eliminated=int(ov_before - ov_after),
    )
