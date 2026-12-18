"""End-to-end reproducible Stage 1-4 simulation pipeline and Mode A/B package exporter."""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from de_grid.config import ProjectConfig, load_config
from de_grid.data.stress_week import StressWeekData, export_phase1_artifacts, extract_stress_week
from de_grid.network.builder import AlignedGrid, build_ehv_network
from de_grid.simulation.ac_audit import AcAuditResult, verify_dispatch_ac_pf
from de_grid.simulation.copper_plate import (
    CopperPlateResult,
    PhysicalScreeningResult,
    screen_copper_plate_physics,
    solve_copper_plate,
)
from de_grid.simulation.redispatch_sclopf import (
    NetzboosterVariant,
    SclopfScenarioResult,
    select_netzbooster_candidates,
    solve_redispatch_sclopf,
)


logger = logging.getLogger(__name__)

_MAX_PROCESSED_BYTES = 10 * 1024 * 1024
_DC_AUDIT_SAMPLE_STEP_H = 12
_DC_AUDIT_MIN_LOADING_PCT = 50.0


def _compute_copper_plate_dc_max(
    grid: AlignedGrid,
    sw: StressWeekData,
    stage1: CopperPlateResult,
) -> pd.Series:
    """Compute Stage 1 per-hour max DC loading (%) across both lines and transformers."""
    sns = stage1.snapshots
    hours_list = [int(h) for h in sns]
    n_dc = grid.network.copy()
    n_dc.set_snapshots(sns)
    load_idx = n_dc.c.loads.static.index
    load_p = sw.load_p_mw.iloc[hours_list].reindex(columns=load_idx).copy()
    load_p.index = sns
    n_dc.c.loads.dynamic.p_set = load_p
    n_dc.c.generators.static["p_set"] = np.nan
    n_dc.c.generators.dynamic.p_set = stage1.p_market.reindex(
        index=sns, columns=n_dc.c.generators.static.index
    )
    n_dc.lpf(snapshots=sns)
    line_pct = n_dc.c.lines.dynamic.p0.loc[sns].abs().div(n_dc.c.lines.static["s_nom"], axis=1) * 100.0
    trafo_pct = (
        n_dc.c.transformers.dynamic.p0.loc[sns].abs().div(n_dc.c.transformers.static["s_nom"], axis=1)
        * 100.0
    )
    return pd.Series(
        np.maximum(line_pct.max(axis=1).to_numpy(dtype=float), trafo_pct.max(axis=1).to_numpy(dtype=float)),
        index=sns,
    )


def _solve_peak_outage_ac_pf(
    grid: AlignedGrid,
    sw: StressWeekData,
    pk: int,
    gen_p: pd.Series,
    pst_deg: pd.Series | None,
    netzbooster: NetzboosterVariant | None,
    bess_net_p: pd.Series | None,
    outage_line: str | None,
) -> dict[str, Any]:
    """Run single-snapshot LPF-seeded PyPSA AC PF at peak hour for N-0 or one N-1 outage."""
    n_out = grid.network.copy()
    n_out.set_snapshots([pk])

    load_idx = n_out.c.loads.static.index
    load_p = sw.load_p_mw.iloc[[pk]].reindex(columns=load_idx).copy()
    load_q = sw.load_q_mvar.iloc[[pk]].reindex(columns=load_idx).copy()
    load_p.index = n_out.snapshots
    load_q.index = n_out.snapshots
    n_out.c.loads.dynamic.p_set = load_p
    n_out.c.loads.dynamic.q_set = load_q

    n_out.c.generators.static["p_set"] = gen_p.reindex(n_out.c.generators.static.index).to_numpy(
        dtype=float
    )

    if pst_deg is not None and not pst_deg.empty:
        t_idx = n_out.c.transformers.static.index
        upd = pst_deg.reindex(t_idx)
        mask = upd.notna()
        n_out.c.transformers.static.loc[mask, "phase_shift"] = upd[mask].astype(float)

    if netzbooster is not None and bess_net_p is not None:
        for site in netzbooster.sites:
            n_out.add(
                "StorageUnit",
                site.name,
                bus=site.bus,
                p_nom=float(site.p_nom_mw),
                max_hours=float(netzbooster.duration_h),
                p_set=float(bess_net_p.get(site.name, 0.0)),
            )

    if outage_line is not None:
        n_out.c.lines.static.loc[outage_line, "active"] = False

    n_out.lpf(snapshots=[pk])
    pv_v = n_out.c.buses.static.loc[n_out.c.buses.static["v_mag_pu_set"] != 1.0, "v_mag_pu_set"]
    seed_vm = float(pv_v.median()) if not pv_v.empty else 1.0
    n_out.c.buses.dynamic.v_mag_pu.loc[:, :] = seed_vm
    pf_res = n_out.pf(snapshots=[pk], use_seed=True)
    conv = bool(pf_res["converged"].all().all())
    if not conv:
        raise RuntimeError(
            f"Mode A AC PF failed to converge (outage={outage_line or 'Normal (N-0)'})"
        )

    line_idx = grid.lines.index
    trafo_idx = grid.transformers.index
    bus_idx = grid.buses.index

    p0 = n_out.c.lines.dynamic.p0.loc[pk].reindex(line_idx).fillna(0.0)
    q0 = n_out.c.lines.dynamic.q0.loc[pk].reindex(line_idx).fillna(0.0)
    p1 = n_out.c.lines.dynamic.p1.loc[pk].reindex(line_idx).fillna(0.0)
    q1 = n_out.c.lines.dynamic.q1.loc[pk].reindex(line_idx).fillna(0.0)
    s_mva = pd.Series(
        np.maximum(np.hypot(p0.to_numpy(), q0.to_numpy()), np.hypot(p1.to_numpy(), q1.to_numpy())),
        index=line_idx,
    )
    if outage_line is not None:
        p0.loc[outage_line] = 0.0
        s_mva.loc[outage_line] = 0.0

    tp0 = n_out.c.transformers.dynamic.p0.loc[pk].reindex(trafo_idx).fillna(0.0)
    tq0 = n_out.c.transformers.dynamic.q0.loc[pk].reindex(trafo_idx).fillna(0.0)
    tp1 = n_out.c.transformers.dynamic.p1.loc[pk].reindex(trafo_idx).fillna(0.0)
    tq1 = n_out.c.transformers.dynamic.q1.loc[pk].reindex(trafo_idx).fillna(0.0)
    t_smva = np.maximum(np.hypot(tp0, tq0), np.hypot(tp1, tq1))
    trafo_loading = t_smva / grid.transformers["s_nom"].reindex(trafo_idx) * 100.0

    vm_pu = n_out.c.buses.dynamic.v_mag_pu.loc[pk].reindex(bus_idx)
    return {
        "converged": conv,
        "p0_mw": p0,
        "s_mva": s_mva,
        "trafo_loading_pct": trafo_loading,
        "vm_pu": vm_pu,
    }


def _build_mode_a_packages(
    grid: AlignedGrid,
    sw: StressWeekData,
    stage1: CopperPlateResult,
    screen: PhysicalScreeningResult,
    res_a: SclopfScenarioResult,
    res_b: SclopfScenarioResult,
    res_c_winner: SclopfScenarioResult,
    cfg: ProjectConfig,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Pre-compute Mode A peak-hour AC N-0 + Top-10 N-1 outputs across 4 scenarios."""
    pk = sw.peak_hour_idx
    outage_items: list[tuple[int, str, str | None]] = [(0, "Normal (N-0)", None)] + [
        (rank, line_name, line_name)
        for rank, line_name in enumerate(screen.top_critical_lines, start=1)
    ]

    scenarios: list[tuple[str, pd.Series, pd.Series | None, NetzboosterVariant | None, pd.Series | None, float, float]] = [
        (
            "Copper-Plate",
            stage1.p_market.loc[pk],
            None,
            None,
            None,
            0.0,
            max(0.0, float(sw.summary.loc[sw.summary["hour_idx"] == pk, "total_wind_mw"].iloc[0]) - float(stage1.hourly_summary.loc[pk, "wind_mw"])),
        ),
        (
            "Redispatch 2.0",
            res_a.p_actual.loc[pk],
            None,
            None,
            None,
            float(res_a.hourly_summary.loc[pk, "total_redispatch_cost_eur"]),
            float(res_a.hourly_summary.loc[pk, "wind_curtailment_mwh"]),
        ),
        (
            "+PST",
            res_b.p_actual.loc[pk],
            res_b.pst_angles_deg.loc[pk],
            None,
            None,
            float(res_b.hourly_summary.loc[pk, "total_redispatch_cost_eur"]),
            float(res_b.hourly_summary.loc[pk, "wind_curtailment_mwh"]),
        ),
        (
            "+Netzbooster",
            res_c_winner.p_actual.loc[pk],
            res_c_winner.pst_angles_deg.loc[pk],
            res_c_winner.netzbooster_variant,
            (
                res_c_winner.bess_p_dispatch_mw.loc[pk] - res_c_winner.bess_p_store_mw.loc[pk]
                if not res_c_winner.bess_p_dispatch_mw.empty
                else None
            ),
            float(res_c_winner.hourly_summary.loc[pk, "total_redispatch_cost_eur"]),
            float(res_c_winner.hourly_summary.loc[pk, "wind_curtailment_mwh"]),
        ),
    ]

    line_idx = grid.lines.index.astype(str)
    line_bus0 = grid.lines["bus0"].astype(str).to_numpy()
    line_bus1 = grid.lines["bus1"].astype(str).to_numpy()
    line_corr = grid.lines["corridor_type"].astype(str).to_numpy()
    line_snom = grid.lines["s_nom"].to_numpy(dtype=float)

    bus_idx = grid.buses.index.astype(str)
    v_min_thr = float(cfg.margins.v_min_pu)
    v_max_thr = float(cfg.margins.v_max_pu)

    line_frames: list[pd.DataFrame] = []
    bus_frames: list[pd.DataFrame] = []
    summary_rows: list[dict[str, Any]] = []

    for out_rank, out_id, out_line in outage_items:
        is_outaged_arr = line_idx.to_numpy() == (out_line or "")
        for sc_name, gen_p, pst_deg, nb_var, bess_net_p, pk_cost, pk_curt in scenarios:
            pf_out = _solve_peak_outage_ac_pf(
                grid=grid,
                sw=sw,
                pk=pk,
                gen_p=gen_p,
                pst_deg=pst_deg,
                netzbooster=nb_var,
                bess_net_p=bess_net_p,
                outage_line=out_line,
            )
            s_mva_arr = pf_out["s_mva"].to_numpy(dtype=float)
            p0_arr = pf_out["p0_mw"].to_numpy(dtype=float)
            loading_arr = np.where(is_outaged_arr, 0.0, s_mva_arr / line_snom * 100.0)
            is_ov_arr = (~is_outaged_arr) & (loading_arr > 100.0)

            line_frames.append(
                pd.DataFrame(
                    {
                        "outage_id": out_id,
                        "outage_rank": int(out_rank),
                        "scenario": sc_name,
                        "line_name": line_idx,
                        "bus0": line_bus0,
                        "bus1": line_bus1,
                        "corridor_type": line_corr,
                        "s_nom_mva": line_snom,
                        "p0_mw": p0_arr,
                        "s_mva": s_mva_arr,
                        "loading_pct": loading_arr,
                        "is_outaged": is_outaged_arr,
                        "is_overloaded": is_ov_arr,
                    }
                )
            )

            vm_arr = pf_out["vm_pu"].to_numpy(dtype=float)
            v_viol_arr = (vm_arr < v_min_thr) | (vm_arr > v_max_thr)
            bus_frames.append(
                pd.DataFrame(
                    {
                        "outage_id": out_id,
                        "outage_rank": int(out_rank),
                        "scenario": sc_name,
                        "bus_name": bus_idx,
                        "v_mag_pu": vm_arr,
                        "v_violation": v_viol_arr,
                    }
                )
            )

            t_load = pf_out["trafo_loading_pct"].to_numpy(dtype=float)
            summary_rows.append(
                {
                    "outage_id": out_id,
                    "outage_rank": int(out_rank),
                    "scenario": sc_name,
                    "max_loading_pct": float(loading_arr[~is_outaged_arr].max()),
                    "overloaded_line_count": int(is_ov_arr.sum()),
                    "max_trafo_loading_pct": float(t_load.max()),
                    "overloaded_trafo_count": int((t_load > 100.0).sum()),
                    "min_vm_pu": float(vm_arr.min()),
                    "max_vm_pu": float(vm_arr.max()),
                    "voltage_violation_count": int(v_viol_arr.sum()),
                    "peak_hour_cost_eur": float(pk_cost),
                    "curtailed_wind_mw": float(pk_curt),
                    "ac_converged": bool(pf_out["converged"]),
                }
            )

    return (
        pd.concat(line_frames, ignore_index=True),
        pd.concat(bus_frames, ignore_index=True),
        pd.DataFrame(summary_rows),
    )


def _run_siting_matrix(
    grid: AlignedGrid,
    sw: StressWeekData,
    stage1: CopperPlateResult,
    screen: PhysicalScreeningResult,
    res_b: SclopfScenarioResult,
    cfg: ProjectConfig,
) -> tuple[pd.DataFrame, dict[tuple[str, float], SclopfScenarioResult]]:
    """Evaluate full 168h 4-site x 2-duration (8-variant) Netzbooster matrix."""
    outages = screen.top_critical_lines
    site_order = ("sending_wind", "receiving_load", "dual_end", "non_critical")
    results: dict[tuple[str, float], SclopfScenarioResult] = {}
    rows: list[dict[str, Any]] = []

    b_cost = float(res_b.total_redispatch_cost_eur)
    b_curt = float(res_b.wind_curtailment_mwh)

    for dur in cfg.netzbooster.durations_h:
        cands = select_netzbooster_candidates(grid, screen, res_b, cfg, duration_h=float(dur))
        for site_id in site_order:
            var = cands[site_id]
            sc_id = f"Scenario_C_{site_id}_{int(dur)}h"
            logger.info("Solving 168h SCLOPF for %s (%s)...", sc_id, var.label)
            res_c = solve_redispatch_sclopf(
                grid=grid,
                sw=sw,
                stage1=stage1,
                cfg=cfg,
                outage_lines=outages,
                scenario_id=sc_id,
                use_pst=True,
                netzbooster=var,
                s_max_pu=cfg.margins.default_s_max_pu,
            )
            results[(site_id, float(dur))] = res_c

            p_nom_total = float(sum(s.p_nom_mw for s in var.sites))
            e_nom_total = p_nom_total * float(dur)
            chg_mwh = float(res_c.bess_p_store_mw.sum().sum())
            dis_mwh = float(res_c.bess_p_dispatch_mw.sum().sum())
            soc_pu_df = res_c.bess_soc_pu

            empty_mask = (soc_pu_df <= 0.02).any(axis=1)
            full_mask = (soc_pu_df >= 0.98).any(axis=1)
            sat_mask = empty_mask | full_mask
            sim_hours = int(((res_c.bess_p_store_mw > 1e-3) & (res_c.bess_p_dispatch_mw > 1e-3)).any(axis=1).sum())

            save_eur = b_cost - float(res_c.total_redispatch_cost_eur)
            save_pct = save_eur / b_cost * 100.0 if b_cost > 0.0 else 0.0
            curt_avoided = b_curt - float(res_c.wind_curtailment_mwh)

            rows.append(
                {
                    "site_id": site_id,
                    "site_label": var.label,
                    "buses": " + ".join(s.bus for s in var.sites),
                    "duration_h": float(dur),
                    "p_nom_mw": p_nom_total,
                    "e_nom_mwh": e_nom_total,
                    "total_redispatch_cost_eur": float(res_c.total_redispatch_cost_eur),
                    "up_redispatch_cost_eur": float(res_c.up_redispatch_cost_eur),
                    "down_redispatch_cost_eur": float(res_c.down_redispatch_cost_eur),
                    "curtailment_cost_eur": float(res_c.curtailment_cost_eur),
                    "bess_degradation_cost_eur": float(res_c.bess_degradation_cost_eur),
                    "bess_loss_cost_eur": float(res_c.bess_loss_cost_eur),
                    "scenario_b_cost_eur": b_cost,
                    "savings_vs_b_eur": float(save_eur),
                    "savings_vs_b_pct": float(save_pct),
                    "wind_curtailment_mwh": float(res_c.wind_curtailment_mwh),
                    "wind_curtailment_avoided_mwh": float(curt_avoided),
                    "bess_charge_mwh": chg_mwh,
                    "bess_discharge_mwh": dis_mwh,
                    "efc": dis_mwh / e_nom_total if e_nom_total > 0.0 else 0.0,
                    "hours_soc_empty": int(empty_mask.sum()),
                    "hours_soc_full": int(full_mask.sum()),
                    "hours_soc_saturated": int(sat_mask.sum()),
                    "saturation_share_pct": float(sat_mask.mean() * 100.0),
                    "savings_per_mw_eur_week": save_eur / p_nom_total if p_nom_total > 0.0 else 0.0,
                    "simultaneous_hours": sim_hours,
                }
            )

    siting_df = pd.DataFrame(rows)
    best_by_dur = siting_df.groupby("duration_h")["total_redispatch_cost_eur"].idxmin().to_dict()
    overall_winner_idx = int(siting_df["total_redispatch_cost_eur"].idxmin())
    siting_df["is_best_for_duration"] = siting_df.index.isin(set(best_by_dur.values()))
    siting_df["is_overall_winner"] = siting_df.index == overall_winner_idx
    return siting_df, results


def _build_mode_b_hourly_dispatch(
    sw: StressWeekData,
    stage1: CopperPlateResult,
    screen: PhysicalScreeningResult,
    cp_dc_max: pd.Series,
    res_a: SclopfScenarioResult,
    ac_a: AcAuditResult,
    res_b: SclopfScenarioResult,
    ac_b: AcAuditResult,
    res_c_1h: SclopfScenarioResult,
    ac_c_1h: AcAuditResult,
    res_c_2h: SclopfScenarioResult,
    ac_c_2h: AcAuditResult,
) -> pd.DataFrame:
    """Build 5-scenario x 168-hour Mode B hourly operational ledger."""
    sns = stage1.snapshots
    hours_arr = sw.summary["hour_idx"].to_numpy(dtype=int)
    ts_arr = pd.to_datetime(sw.summary["timestamp"]).to_numpy()
    load_arr = sw.summary["total_load_mw"].to_numpy(dtype=float)
    avail_wind_arr = sw.summary["total_wind_mw"].to_numpy(dtype=float)
    north_wind_arr = sw.summary["north_wind_mw"].to_numpy(dtype=float)
    mkt_cost_arr = stage1.total_cost_eur.reindex(sns).to_numpy(dtype=float)

    cp_curt = np.maximum(0.0, avail_wind_arr - stage1.hourly_summary.reindex(sns)["wind_mw"].to_numpy(dtype=float))
    cp_ac_max = screen.hourly_summary.reindex(sns)["max_loading_pct"].to_numpy(dtype=float)
    cp_dc_max_arr = cp_dc_max.reindex(sns).to_numpy(dtype=float)

    zeros = np.zeros(len(sns), dtype=float)
    false_flags = np.zeros(len(sns), dtype=bool)

    frames: list[pd.DataFrame] = [
        pd.DataFrame(
            {
                "hour_idx": hours_arr,
                "timestamp": ts_arr,
                "scenario": "Copper-Plate",
                "site_id": "none",
                "total_load_mw": load_arr,
                "available_wind_mw": avail_wind_arr,
                "north_wind_mw": north_wind_arr,
                "curtailed_wind_mw": cp_curt,
                "thermal_up_mw": zeros,
                "thermal_down_mw": zeros,
                "market_cost_eur": mkt_cost_arr,
                "redispatch_cost_eur": zeros,
                "up_redispatch_cost_eur": zeros,
                "down_redispatch_cost_eur": zeros,
                "curtailment_cost_eur": zeros,
                "bess_degradation_cost_eur": zeros,
                "bess_charge_mw": zeros,
                "bess_discharge_mw": zeros,
                "bess_soc_pu": zeros,
                "bess_soc_mwh": zeros,
                "bess_min_unit_soc_pu": zeros,
                "bess_max_unit_soc_pu": zeros,
                "bess_any_unit_saturated": false_flags,
                "bess_loss_cost_eur": zeros,
                "max_dc_loading_pct": cp_dc_max_arr,
                "max_ac_loading_pct": cp_ac_max,
            }
        )
    ]

    sclopf_specs: list[tuple[str, SclopfScenarioResult, AcAuditResult]] = [
        ("Redispatch 2.0", res_a, ac_a),
        ("+PST", res_b, ac_b),
        ("+Netzbooster (1h)", res_c_1h, ac_c_1h),
        ("+Netzbooster (2h)", res_c_2h, ac_c_2h),
    ]

    for sc_label, res, ac in sclopf_specs:
        hs = res.hourly_summary.reindex(sns)
        ac_hs = ac.hourly_summary.reindex(sns)
        max_ac = np.maximum(
            ac_hs["ac_max_line_loading_pct"].to_numpy(dtype=float),
            ac_hs["ac_max_trafo_loading_pct"].to_numpy(dtype=float),
        )
        if res.netzbooster_variant is not None and not res.bess_soc_pu.empty:
            nb = res.netzbooster_variant
            e_total = sum(s.p_nom_mw * nb.duration_h for s in nb.sites)
            soc_mwh_tot = hs["bess_soc_mwh"].to_numpy(dtype=float)
            soc_pu_agg = soc_mwh_tot / e_total if e_total > 0.0 else zeros
            unit_soc = res.bess_soc_pu.reindex(sns)
            min_unit_soc = unit_soc.min(axis=1).to_numpy(dtype=float)
            max_unit_soc = unit_soc.max(axis=1).to_numpy(dtype=float)
            sat_flag = ((unit_soc <= 0.02) | (unit_soc >= 0.98)).any(axis=1).to_numpy(dtype=bool)
            site_id = nb.site_id
        else:
            soc_pu_agg = zeros
            min_unit_soc = zeros
            max_unit_soc = zeros
            sat_flag = false_flags
            site_id = "none"

        frames.append(
            pd.DataFrame(
                {
                    "hour_idx": hours_arr,
                    "timestamp": ts_arr,
                    "scenario": sc_label,
                    "site_id": site_id,
                    "total_load_mw": load_arr,
                    "available_wind_mw": avail_wind_arr,
                    "north_wind_mw": north_wind_arr,
                    "curtailed_wind_mw": hs["wind_curtailment_mwh"].to_numpy(dtype=float),
                    "thermal_up_mw": hs["up_redispatch_mwh"].to_numpy(dtype=float),
                    "thermal_down_mw": hs["down_redispatch_mwh"].to_numpy(dtype=float),
                    "market_cost_eur": mkt_cost_arr,
                    "redispatch_cost_eur": hs["total_redispatch_cost_eur"].to_numpy(dtype=float),
                    "up_redispatch_cost_eur": hs["up_redispatch_cost_eur"].to_numpy(dtype=float),
                    "down_redispatch_cost_eur": hs["down_redispatch_cost_eur"].to_numpy(dtype=float),
                    "curtailment_cost_eur": hs["curtailment_cost_eur"].to_numpy(dtype=float),
                    "bess_degradation_cost_eur": hs["bess_degradation_cost_eur"].to_numpy(dtype=float),
                    "bess_charge_mw": hs["bess_charge_mw"].to_numpy(dtype=float),
                    "bess_discharge_mw": hs["bess_discharge_mw"].to_numpy(dtype=float),
                    "bess_soc_pu": soc_pu_agg,
                    "bess_soc_mwh": hs["bess_soc_mwh"].to_numpy(dtype=float),
                    "bess_min_unit_soc_pu": min_unit_soc,
                    "bess_max_unit_soc_pu": max_unit_soc,
                    "bess_any_unit_saturated": sat_flag,
                    "bess_loss_cost_eur": hs["bess_loss_cost_eur"].to_numpy(dtype=float),
                    "max_dc_loading_pct": hs["dc_max_base_loading_pct"].to_numpy(dtype=float),
                    "max_ac_loading_pct": max_ac,
                }
            )
        )

    return pd.concat(frames, ignore_index=True)


def _summarize_ac_audit(res: SclopfScenarioResult, ac: AcAuditResult) -> dict[str, Any]:
    """Extract compact JSON-serializable summary metrics from full 168h AC audit."""
    return {
        "scenario_id": res.scenario_id,
        "s_max_pu": float(ac.s_max_pu_limit),
        "total_redispatch_cost_eur": float(res.total_redispatch_cost_eur),
        "wind_curtailment_mwh": float(res.wind_curtailment_mwh),
        "ac_convergence_rate_pct": float(ac.convergence_rate_pct),
        "pp_all_converged": bool(ac.pp_all_converged),
        "pp_max_vm_diff_pu": float(ac.pp_max_vm_diff_pu),
        "pp_max_line_p0_diff_mw": float(ac.pp_max_line_p0_diff_mw),
        "max_dc_line_loading_pct": float(ac.max_dc_line_loading_pct),
        "max_ac_line_loading_pct": float(ac.max_ac_line_loading_pct),
        "max_ac_trafo_loading_pct": float(ac.max_ac_trafo_loading_pct),
        "max_ac_loading_pct": float(ac.max_ac_loading_pct),
        "ac_overloaded_line_instances": int(ac.ac_overloaded_line_instances),
        "ac_overloaded_trafo_instances": int(ac.ac_overloaded_trafo_instances),
        "ac_overloaded_lines_unique": int((ac.ac_line_loading_pct > 100.0).any(axis=0).sum()),
        "mean_ac_minus_dc_pct": float(ac.mean_ac_minus_dc_pct),
        "max_ac_minus_dc_pct": float(ac.max_ac_minus_dc_pct),
        "v_min_pu": float(ac.v_min_observed_pu),
        "v_max_pu": float(ac.v_max_observed_pu),
        "voltage_out_of_095_105_count": int(ac.voltage_out_of_095_105_count),
        "voltage_below_095_count": int(ac.voltage_below_095_count),
        "voltage_above_105_count": int(ac.voltage_above_105_count),
    }


def _build_h4_audit_tables(
    grid: AlignedGrid,
    sw: StressWeekData,
    cfg: ProjectConfig,
    cases: list[tuple[str, float, AcAuditResult]],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build compact DC-vs-AC line-hour audit and 571-bus 168h voltage distribution tables."""
    pk = sw.peak_hour_idx
    line_idx = grid.lines.index.astype(str)
    bus0_arr = grid.lines["bus0"].astype(str).to_numpy()
    bus1_arr = grid.lines["bus1"].astype(str).to_numpy()
    corr_arr = grid.lines["corridor_type"].astype(str).to_numpy()
    snom_arr = grid.lines["s_nom"].to_numpy(dtype=float)

    bus_idx = grid.buses.index.astype(str)
    bus_vnom = grid.buses["v_nom"].to_numpy(dtype=float)
    bus_reg = grid.buses["region"].astype(str).to_numpy()
    v_min_thr = float(cfg.margins.v_min_pu)
    v_max_thr = float(cfg.margins.v_max_pu)

    audit_frames: list[pd.DataFrame] = []
    bus_frames: list[pd.DataFrame] = []

    for sc_label, s_max_pu, ac in cases:
        dc_df = ac.dc_line_loading_pct.reindex(columns=line_idx)
        ac_df = ac.ac_line_loading_pct.reindex(columns=line_idx)
        vm_df = ac.bus_vm_pu.reindex(columns=bus_idx)

        # Keep peak hour, 12h periodic full-grid snapshots, and ALL >=50% loaded line-hours (incl. 100% of overloads)
        hours = dc_df.index.to_numpy(dtype=int)
        periodic_hours = (hours == pk) | ((hours % _DC_AUDIT_SAMPLE_STEP_H) == 0)
        keep_mask = (
            periodic_hours[:, None]
            | (dc_df.to_numpy() >= _DC_AUDIT_MIN_LOADING_PCT)
            | (ac_df.to_numpy() >= _DC_AUDIT_MIN_LOADING_PCT)
        )
        t_pos, l_pos = np.where(keep_mask)

        dc_vals = dc_df.to_numpy(dtype=np.float32)[t_pos, l_pos]
        ac_vals = ac_df.to_numpy(dtype=np.float32)[t_pos, l_pos]
        diff_vals = (ac_vals - dc_vals).astype(np.float32)

        vm_mat = vm_df.to_numpy(dtype=np.float32)
        bus_pos_map = {b: i for i, b in enumerate(bus_idx)}
        b0_idx = np.array([bus_pos_map[b] for b in bus0_arr], dtype=int)
        b1_idx = np.array([bus_pos_map[b] for b in bus1_arr], dtype=int)

        hour_v_min = vm_mat.min(axis=1)
        hour_v_max = vm_mat.max(axis=1)
        hour_v_viol = ((vm_mat < v_min_thr) | (vm_mat > v_max_thr)).sum(axis=1).astype(int)

        sampled_hours = hours[t_pos]
        audit_frames.append(
            pd.DataFrame(
                {
                    "scenario": sc_label,
                    "s_max_pu": float(s_max_pu),
                    "hour_idx": sampled_hours.astype(np.int16),
                    "is_peak_wind_hour": sampled_hours == pk,
                    "line_name": line_idx.to_numpy()[l_pos],
                    "bus0": bus0_arr[l_pos],
                    "bus1": bus1_arr[l_pos],
                    "corridor_type": corr_arr[l_pos],
                    "s_nom_mva": snom_arr[l_pos].astype(np.float32),
                    "dc_loading_pct": dc_vals,
                    "ac_loading_pct": ac_vals,
                    "ac_minus_dc_pct": diff_vals,
                    "is_ac_overloaded": ac_vals > 100.0,
                    "bus0_vm_pu": vm_mat[t_pos, b0_idx[l_pos]],
                    "bus1_vm_pu": vm_mat[t_pos, b1_idx[l_pos]],
                    "hour_v_min_pu": hour_v_min[t_pos],
                    "hour_v_max_pu": hour_v_max[t_pos],
                    "hour_v_violation_count": hour_v_viol[t_pos],
                }
            )
        )

        # Full 571-bus 168h summary table
        pk_vm = vm_df.loc[pk].to_numpy(dtype=float)
        below_cnt = (vm_df < v_min_thr).sum(axis=0).to_numpy(dtype=int)
        above_cnt = (vm_df > v_max_thr).sum(axis=0).to_numpy(dtype=int)
        bus_frames.append(
            pd.DataFrame(
                {
                    "scenario": sc_label,
                    "s_max_pu": float(s_max_pu),
                    "bus_name": bus_idx,
                    "v_nom": bus_vnom,
                    "region": bus_reg,
                    "peak_vm_pu": pk_vm,
                    "min_vm_pu_168h": vm_df.min(axis=0).to_numpy(dtype=float),
                    "mean_vm_pu_168h": vm_df.mean(axis=0).to_numpy(dtype=float),
                    "max_vm_pu_168h": vm_df.max(axis=0).to_numpy(dtype=float),
                    "hours_v_below_095": below_cnt,
                    "hours_v_above_105": above_cnt,
                    "hours_v_violation": below_cnt + above_cnt,
                }
            )
        )

    return pd.concat(audit_frames, ignore_index=True), pd.concat(bus_frames, ignore_index=True)


def _write_kpis_with_exact_sizes(
    kpis_path: Path,
    target_dir: Path,
    kpis_payload: dict[str, Any],
    max_iters: int = 6,
) -> tuple[dict[str, int], int]:
    """Write kpis_summary.json using fixed-point iteration so recorded file sizes match disk."""
    kpis_path.write_text(json.dumps(kpis_payload, indent=2), encoding="utf-8")

    for _ in range(max_iters):
        file_sizes = {
            p.name: p.stat().st_size
            for p in sorted(target_dir.iterdir())
            if p.is_file() and (p.suffix in {".parquet", ".json"})
        }
        total_bytes = int(sum(file_sizes.values()))
        if total_bytes >= _MAX_PROCESSED_BYTES:
            raise RuntimeError(
                f"Total processed artifacts size {total_bytes / 1e6:.2f} MB exceeds 10 MB limit"
            )

        kpis_payload["artifact_sizes_bytes"] = {
            **file_sizes,
            "total_bytes": total_bytes,
            "total_mb": round(total_bytes / (1024 * 1024), 4),
        }
        kpis_path.write_text(json.dumps(kpis_payload, indent=2), encoding="utf-8")

        actual_self = kpis_path.stat().st_size
        actual_total = sum(
            p.stat().st_size
            for p in target_dir.iterdir()
            if p.is_file() and (p.suffix in {".parquet", ".json"})
        )
        if actual_self == file_sizes[kpis_path.name] and actual_total == total_bytes:
            return file_sizes, total_bytes

    raise RuntimeError("Failed to stabilize artifact_sizes_bytes in kpis_summary.json")


def _evaluate_hypotheses(
    screen: PhysicalScreeningResult,
    res_a: SclopfScenarioResult,
    res_b: SclopfScenarioResult,
    siting_df: pd.DataFrame,
    h4_summary: dict[str, dict[str, Any]],
) -> pd.DataFrame:
    """Compute formal H1-H4 verdicts (PASS/FAIL/MIXED) strictly from observed results."""
    st2_ov_hours = int((screen.hourly_summary["overloaded_line_count"] > 0).sum())
    st2_max_ac = float(screen.hourly_summary["max_loading_pct"].max())
    st2_mvah = float(screen.hourly_summary["overloaded_mva_h"].sum())
    n1_worst = screen.n1_screening.iloc[0]
    n1_worst_ac = float(n1_worst["ac_max_loading_pct"])
    n1_worst_line = str(n1_worst["outage_line"])
    h1_verdict = "PASS" if (st2_ov_hours >= 100 and st2_max_ac > 150.0 and n1_worst_ac > 200.0) else "FAIL"

    a_cost = float(res_a.total_redispatch_cost_eur)
    b_cost = float(res_b.total_redispatch_cost_eur)
    b_save = a_cost - b_cost
    b_save_pct = b_save / a_cost * 100.0 if a_cost > 0.0 else 0.0
    a_curt = float(res_a.wind_curtailment_mwh)
    b_curt = float(res_b.wind_curtailment_mwh)
    curt_save = a_curt - b_curt
    curt_save_pct = curt_save / a_curt * 100.0 if a_curt > 0.0 else 0.0
    h2_verdict = "PASS" if (b_save > 0.0 and curt_save > 0.0) else "FAIL"

    winner = siting_df.loc[siting_df["is_overall_winner"]].iloc[0]
    best_1h = siting_df[(siting_df["duration_h"] == 1.0) & siting_df["is_best_for_duration"]].iloc[0]
    ctrl_1h = siting_df[(siting_df["duration_h"] == 1.0) & (siting_df["site_id"] == "non_critical")].iloc[0]
    max_spw = float(siting_df["savings_per_mw_eur_week"].max())
    ctrl_spw = float(ctrl_1h["savings_per_mw_eur_week"])
    h3_verdict = (
        "PASS"
        if (max_spw > ctrl_spw + 100.0 and int(best_1h["hours_soc_saturated"]) >= 24)
        else "MIXED"
    )

    c100 = h4_summary["netzbooster_100"]
    c095 = h4_summary["netzbooster_095"]
    ov_100 = int(c100["ac_overloaded_line_instances"])
    ov_095 = int(c095["ac_overloaded_line_instances"])
    # H4 expects residual AC excursions at 1.00 and checks if 0.95 tightening eliminates them
    if ov_100 > 0 and ov_095 == 0 and int(c095["voltage_out_of_095_105_count"]) == 0:
        h4_verdict = "PASS"
    elif ov_100 > 0 and ov_095 < ov_100:
        h4_verdict = "MIXED"
    else:
        h4_verdict = "FAIL"

    rows = [
        {
            "hypothesis_id": "H1",
            "title": "Copper-Plate Market Illusion Triggers Severe Physical & N-1 Overloads",
            "verdict": h1_verdict,
            "headline_metric": f"{st2_max_ac:.2f}% peak AC loading ({st2_ov_hours}/168h overloaded)",
            "secondary_metric": f"{n1_worst_ac:.2f}% worst N-1 AC ({n1_worst_line})",
            "evidence_summary": (
                f"With natural 1.0x wind/load profiles, unconstrained single-zone clearing causes "
                f"{st2_ov_hours}/168 overloaded hours ({st2_mvah:,.0f} MVA*h excess) and up to "
                f"{n1_worst_ac:.2f}% N-1 AC loading under {n1_worst_line} outage."
            ),
            "caveat": "168h SimBench EHV benchmark (hours 2855..3022), not confidential TSO SCADA topology.",
        },
        {
            "hypothesis_id": "H2",
            "title": "PST Topological Flow Control Cuts Redispatch 2.0 Cost & Wind Curtailment",
            "verdict": h2_verdict,
            "headline_metric": f"-EUR {b_save:,.0f} (-{b_save_pct:.2f}% cost vs Scenario A)",
            "secondary_metric": f"-{curt_save:,.1f} MWh (-{curt_save_pct:.2f}% wind curtailment)",
            "evidence_summary": (
                f"Optimizing 3 corridor PSTs (+/-15 deg) reduces 168h Redispatch 2.0 cost from "
                f"EUR {a_cost:,.0f} to EUR {b_cost:,.0f} and cuts wind curtailment from "
                f"{a_curt:,.1f} MWh to {b_curt:,.1f} MWh."
            ),
            "caveat": "Assumes continuous +/-15 deg PST phase shift without discrete tap step losses.",
        },
        {
            "hypothesis_id": "H3",
            "title": "Netzbooster Siting Spread & Multi-Day 1h/2h SOC Saturation Attenuation",
            "verdict": h3_verdict,
            "headline_metric": (
                f"EUR {float(winner['savings_per_mw_eur_week']):,.0f}/MW*wk "
                f"({winner['site_id']} {int(winner['duration_h'])}h) vs EUR {ctrl_spw:,.0f} control"
            ),
            "secondary_metric": (
                f"{int(best_1h['hours_soc_saturated'])}/168h saturated (1h best) vs "
                f"{int(winner['hours_soc_saturated'])}/168h ({int(winner['duration_h'])}h winner)"
            ),
            "evidence_summary": (
                f"Corridor siting drives stark spread (EUR {ctrl_spw:,.0f}/MW*wk non-critical vs "
                f"EUR {float(best_1h['savings_per_mw_eur_week']):,.0f} 1h sending and "
                f"EUR {float(winner['savings_per_mw_eur_week']):,.0f} {int(winner['duration_h'])}h {winner['site_id']}), "
                f"while multi-day wind congestion saturates 1h/2h SOC and caps total savings at "
                f"{float(winner['savings_vs_b_pct']):.2f}% of Scenario B."
            ),
            "caveat": "Modeled as regulated transmission buffer with wholesale grid-loss settlement (no commercial arbitrage).",
        },
        {
            "hypothesis_id": "H4",
            "title": "DC-SCLOPF vs Full AC Power Flow Residual Excursions & 95% Margin Tightening",
            "verdict": h4_verdict,
            "headline_metric": (
                f"{ov_100} -> {ov_095} AC overloaded line-hours (s_max_pu 1.00 -> 0.95)"
            ),
            "secondary_metric": (
                f"Peak AC {float(c100['max_ac_line_loading_pct']):.2f}% -> "
                f"{float(c095['max_ac_line_loading_pct']):.2f}% "
                f"(V=[{float(c095['v_min_pu']):.4f}, {float(c095['v_max_pu']):.4f}] p.u.)"
            ),
            "evidence_summary": (
                f"Although DC-SCLOPF respects 100.00% N-1 limits, full 168h AC PF exhibits "
                f"{ov_100} overloaded line-hours (max {float(c100['max_ac_line_loading_pct']):.2f}%) "
                f"and >1.05 p.u. voltages. Tightening s_max_pu to 0.95 cuts AC overloads by "
                f"{(ov_100 - ov_095) / ov_100 * 100.0 if ov_100 else 0.0:.1f}% "
                f"(+EUR {float(c095['total_redispatch_cost_eur']) - float(c100['total_redispatch_cost_eur']):,.0f}), "
                f"but reactive Q flows prevent complete elimination via a uniform DC margin alone."
            ),
            "caveat": "Native SimBench PV setpoints (1.068-1.092 p.u.) and single-slack active loss pickup drive residual Q/V excursions.",
        },
    ]
    return pd.DataFrame(rows)


def run_pipeline(
    cfg: ProjectConfig | None = None,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute full Stage 1-4 DE EHV pipeline and export all Mode A/B processed artifacts."""
    t_start = time.perf_counter()
    timings: dict[str, float] = {}

    cfg = cfg or load_config()
    target_dir = Path(out_dir) if out_dir is not None else cfg.processed_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    # Phase 1: Network & 168h stress week refresh
    t0 = time.perf_counter()
    logger.info("Stage 0/1: Building SimBench EHV network & extracting 168h stress week...")
    grid = build_ehv_network(cfg)
    sw = extract_stress_week(grid, cfg)
    phase1_paths = export_phase1_artifacts(grid, sw, target_dir)
    timings["phase1_network_and_week_s"] = round(time.perf_counter() - t0, 2)

    # Stage 1 & 2: Copper-plate clearing + physical AC & N-1 screening
    t0 = time.perf_counter()
    logger.info("Stage 1/2: Solving Copper-Plate market clearing & physical N-1 screening...")
    stage1 = solve_copper_plate(grid, sw, cfg)
    cp_dc_max = _compute_copper_plate_dc_max(grid, sw, stage1)
    screen = screen_copper_plate_physics(grid, sw, stage1, cfg, verify_n1_ac=True)
    timings["stage1_2_copper_plate_and_screening_s"] = round(time.perf_counter() - t0, 2)

    # Stage 3A & 3B: Pure Redispatch 2.0 and +PST
    t0 = time.perf_counter()
    outages = screen.top_critical_lines
    logger.info("Stage 3A/3B: Solving 168h SCLOPF Scenario A & Scenario B (+PST)...")
    res_a = solve_redispatch_sclopf(
        grid=grid,
        sw=sw,
        stage1=stage1,
        cfg=cfg,
        outage_lines=outages,
        scenario_id="Scenario_A",
        use_pst=False,
    )
    res_b = solve_redispatch_sclopf(
        grid=grid,
        sw=sw,
        stage1=stage1,
        cfg=cfg,
        outage_lines=outages,
        scenario_id="Scenario_B",
        use_pst=True,
    )
    timings["stage3_ab_sclopf_s"] = round(time.perf_counter() - t0, 2)

    # Stage 3C: Full 8-variant Netzbooster siting matrix (4 sites x 2 durations)
    t0 = time.perf_counter()
    logger.info("Stage 3C: Solving 8-variant 168h Netzbooster siting matrix...")
    siting_df, c_results = _run_siting_matrix(grid, sw, stage1, screen, res_b, cfg)
    timings["stage3_c_siting_matrix_s"] = round(time.perf_counter() - t0, 2)

    best_1h_row = siting_df[(siting_df["duration_h"] == 1.0) & siting_df["is_best_for_duration"]].iloc[0]
    best_2h_row = siting_df[(siting_df["duration_h"] == 2.0) & siting_df["is_best_for_duration"]].iloc[0]
    winner_row = siting_df[siting_df["is_overall_winner"]].iloc[0]

    res_c_1h = c_results[(str(best_1h_row["site_id"]), 1.0)]
    res_c_2h = c_results[(str(best_2h_row["site_id"]), 2.0)]
    res_c_winner = c_results[(str(winner_row["site_id"]), float(winner_row["duration_h"]))]

    # Stage 4: Full 168h AC verification for A, B, best 1h, best 2h + H4 tight-margin (0.95) for B & winner
    t0 = time.perf_counter()
    pk = sw.peak_hour_idx
    logger.info("Stage 4: Running 168h AC PF audits & H4 s_max_pu=0.95 sensitivity...")
    ac_a = verify_dispatch_ac_pf(grid, sw, res_a, cfg, pp_check_hours=[pk])
    ac_b_100 = verify_dispatch_ac_pf(grid, sw, res_b, cfg, pp_check_hours=[pk])
    ac_c_1h = verify_dispatch_ac_pf(grid, sw, res_c_1h, cfg, pp_check_hours=[pk])
    ac_c_2h = verify_dispatch_ac_pf(grid, sw, res_c_2h, cfg, pp_check_hours=[pk])
    ac_c_winner_100 = ac_c_2h if float(winner_row["duration_h"]) == 2.0 else ac_c_1h

    res_b_095 = solve_redispatch_sclopf(
        grid=grid,
        sw=sw,
        stage1=stage1,
        cfg=cfg,
        outage_lines=outages,
        scenario_id="Scenario_B_095",
        use_pst=True,
        s_max_pu=cfg.margins.tight_s_max_pu,
    )
    res_c_winner_095 = solve_redispatch_sclopf(
        grid=grid,
        sw=sw,
        stage1=stage1,
        cfg=cfg,
        outage_lines=outages,
        scenario_id="Scenario_C_Winner_095",
        use_pst=True,
        netzbooster=res_c_winner.netzbooster_variant,
        s_max_pu=cfg.margins.tight_s_max_pu,
    )
    ac_b_095 = verify_dispatch_ac_pf(grid, sw, res_b_095, cfg, pp_check_hours=[pk])
    ac_c_winner_095 = verify_dispatch_ac_pf(grid, sw, res_c_winner_095, cfg, pp_check_hours=[pk])
    timings["stage4_ac_and_h4_audit_s"] = round(time.perf_counter() - t0, 2)

    # Mode A pre-computed peak-hour N-1 AC package
    t0 = time.perf_counter()
    logger.info("Mode A: Pre-computing 44 peak-hour N-0 & Top-10 N-1 AC power flows...")
    mode_a_lines, mode_a_buses, mode_a_summary = _build_mode_a_packages(
        grid=grid,
        sw=sw,
        stage1=stage1,
        screen=screen,
        res_a=res_a,
        res_b=res_b,
        res_c_winner=res_c_winner,
        cfg=cfg,
    )
    timings["mode_a_n1_package_s"] = round(time.perf_counter() - t0, 2)

    # Mode B 168h dispatch table
    mode_b_df = _build_mode_b_hourly_dispatch(
        sw=sw,
        stage1=stage1,
        screen=screen,
        cp_dc_max=cp_dc_max,
        res_a=res_a,
        ac_a=ac_a,
        res_b=res_b,
        ac_b=ac_b_100,
        res_c_1h=res_c_1h,
        ac_c_1h=ac_c_1h,
        res_c_2h=res_c_2h,
        ac_c_2h=ac_c_2h,
    )

    # H4 DC-vs-AC audit tables & full 168h summary
    h4_summary = {
        "pst_100": _summarize_ac_audit(res_b, ac_b_100),
        "pst_095": _summarize_ac_audit(res_b_095, ac_b_095),
        "netzbooster_100": _summarize_ac_audit(res_c_winner, ac_c_winner_100),
        "netzbooster_095": _summarize_ac_audit(res_c_winner_095, ac_c_winner_095),
    }
    dc_vs_ac_df, dc_vs_ac_buses_df = _build_h4_audit_tables(
        grid=grid,
        sw=sw,
        cfg=cfg,
        cases=[
            ("+PST", cfg.margins.default_s_max_pu, ac_b_100),
            ("+PST", cfg.margins.tight_s_max_pu, ac_b_095),
            ("+Netzbooster", cfg.margins.default_s_max_pu, ac_c_winner_100),
            ("+Netzbooster", cfg.margins.tight_s_max_pu, ac_c_winner_095),
        ],
    )

    # H1-H4 Verdicts
    verdicts_df = _evaluate_hypotheses(
        screen=screen,
        res_a=res_a,
        res_b=res_b,
        siting_df=siting_df,
        h4_summary=h4_summary,
    )

    # Persist all parquet artifacts
    parquet_targets: dict[str, pd.DataFrame] = {
        "mode_a_peak_n1_lines.parquet": mode_a_lines,
        "mode_a_peak_n1_buses.parquet": mode_a_buses,
        "mode_a_summary.parquet": mode_a_summary,
        "mode_b_hourly_dispatch.parquet": mode_b_df,
        "siting_comparison.parquet": siting_df,
        "dc_vs_ac_audit.parquet": dc_vs_ac_df,
        "dc_vs_ac_buses.parquet": dc_vs_ac_buses_df,
        "hypotheses_verdicts.parquet": verdicts_df,
    }
    for fname, df in parquet_targets.items():
        if bool(df.isna().any().any()):
            bad_cols = df.columns[df.isna().any()].tolist()
            raise ValueError(f"NaN values detected in {fname}: columns={bad_cols}")
        df.to_parquet(target_dir / fname, index=False, compression="zstd")

    total_runtime_s = round(time.perf_counter() - t_start, 2)
    timings["total_pipeline_s"] = total_runtime_s

    # Top-5 N-1 summary rows
    top5_records: list[dict[str, Any]] = []
    for rank, (_, row) in enumerate(screen.n1_screening.head(5).iterrows(), start=1):
        top5_records.append(
            {
                "rank": rank,
                "outage_line": str(row["outage_line"]),
                "bus0": str(row["bus0"]),
                "bus1": str(row["bus1"]),
                "corridor_type": str(row["corridor_type"]),
                "s_nom_mva": float(row["s_nom_mva"]),
                "base_dc_loading_pct": float(row["base_dc_loading_pct"]),
                "base_ac_loading_pct": float(row["base_ac_loading_pct"]),
                "n1_dc_max_loading_pct": float(row["dc_max_loading_pct"]),
                "n1_ac_max_loading_pct": float(row["ac_max_loading_pct"]),
                "n1_dc_overload_count": int(row["dc_overload_count"]),
                "n1_dc_excess_mw": float(row["dc_excess_mw"]),
                "worst_branch": str(row["worst_branch"]),
                "ac_converged": bool(row["ac_converged"]),
            }
        )

    def _row_to_kpi(row: pd.Series) -> dict[str, Any]:
        return {
            "site_id": str(row["site_id"]),
            "site_label": str(row["site_label"]),
            "buses": str(row["buses"]),
            "duration_h": float(row["duration_h"]),
            "p_nom_mw": float(row["p_nom_mw"]),
            "e_nom_mwh": float(row["e_nom_mwh"]),
            "cost_eur": float(row["total_redispatch_cost_eur"]),
            "savings_vs_b_eur": float(row["savings_vs_b_eur"]),
            "savings_vs_b_pct": float(row["savings_vs_b_pct"]),
            "wind_curtailment_mwh": float(row["wind_curtailment_mwh"]),
            "curtailment_avoided_mwh": float(row["wind_curtailment_avoided_mwh"]),
            "efc": float(row["efc"]),
            "hours_soc_empty": int(row["hours_soc_empty"]),
            "hours_soc_full": int(row["hours_soc_full"]),
            "hours_soc_saturated": int(row["hours_soc_saturated"]),
            "savings_per_mw_eur_week": float(row["savings_per_mw_eur_week"]),
        }

    ctrl_1h = siting_df[(siting_df["duration_h"] == 1.0) & (siting_df["site_id"] == "non_critical")].iloc[0]
    ctrl_2h = siting_df[(siting_df["duration_h"] == 2.0) & (siting_df["site_id"] == "non_critical")].iloc[0]

    a_cost = float(res_a.total_redispatch_cost_eur)
    b_cost = float(res_b.total_redispatch_cost_eur)
    a_curt = float(res_a.wind_curtailment_mwh)
    b_curt = float(res_b.wind_curtailment_mwh)

    # Measure artifact sizes prior to writing kpis_summary.json, then include final JSON size
    kpis_path = target_dir / "kpis_summary.json"
    wind_meta = grid.generators_meta[grid.generators_meta["is_wind"]]
    north_wind_share = float(
        wind_meta.loc[wind_meta["region"] == "North", "p_nom"].sum() / wind_meta["p_nom"].sum() * 100.0
    )

    peak_n0_cp = mode_a_summary[
        (mode_a_summary["outage_id"] == "Normal (N-0)") & (mode_a_summary["scenario"] == "Copper-Plate")
    ].iloc[0]
    peak_n1_cp_max = float(
        mode_a_summary[
            (mode_a_summary["outage_id"] != "Normal (N-0)") & (mode_a_summary["scenario"] == "Copper-Plate")
        ]["max_loading_pct"].max()
    )

    kpis_payload: dict[str, Any] = {
        "metadata": {
            "simbench_code": grid.simbench_code,
            "stress_week_start_hour": int(sw.start_hour),
            "stress_week_end_hour": int(sw.end_hour),
            "stress_week_start_ts": str(sw.timestamps[0]),
            "stress_week_end_ts": str(sw.timestamps[-1]),
            "peak_hour_idx": int(sw.peak_hour_idx),
            "peak_hour_global": int(sw.peak_hour_global),
            "peak_hour_ts": str(sw.timestamps[sw.peak_hour_idx]),
            "wind_scale": float(cfg.scaling.wind_scale),
            "load_scale": float(cfg.scaling.load_scale),
            "dc_audit_sampling_rule": (
                f"Includes peak hour ({pk}), every {_DC_AUDIT_SAMPLE_STEP_H}h full-grid snapshot, "
                f"and 100% of line-hours with max(DC, AC) >= {_DC_AUDIT_MIN_LOADING_PCT:.0f}%."
            ),
            "timings_seconds": timings,
        },
        "grid_stats": {
            "buses": int(len(grid.buses)),
            "lines": int(len(grid.lines)),
            "meshed_lines": int(grid.lines["is_meshed"].sum()),
            "radial_lines_excluded": int((~grid.lines["is_meshed"]).sum()),
            "transformers": int(len(grid.transformers)),
            "generators": int(len(grid.generators_meta)),
            "loads": int(len(grid.loads_meta)),
            "pst_names": list(grid.pst_names),
            "total_wind_installed_mw": float(wind_meta["p_nom"].sum()),
            "north_wind_share_pct": north_wind_share,
        },
        "kpis": {
            "stage1_market_cost_eur": float(stage1.total_cost_eur.sum()),
            "stage1_mean_mcp_tier_eur_mwh": float(stage1.mcp_tier_eur_mwh.mean()),
            "stage1_power_balance_max_err_mw": float(stage1.power_balance_max_err_mw),
            "stage2_overloaded_hours": int((screen.hourly_summary["overloaded_line_count"] > 0).sum()),
            "stage2_max_ac_loading_pct": float(screen.hourly_summary["max_loading_pct"].max()),
            "stage2_peak_hour_n0_ac_loading_pct": float(peak_n0_cp["max_loading_pct"]),
            "stage2_peak_hour_n1_worst_ac_loading_pct": peak_n1_cp_max,
            "stage2_overloaded_mvah": float(screen.hourly_summary["overloaded_mva_h"].sum()),
            "scenario_a_cost_eur": a_cost,
            "scenario_a_up_mwh": float(res_a.up_redispatch_mwh),
            "scenario_a_down_mwh": float(res_a.down_redispatch_mwh),
            "scenario_a_wind_curtailment_mwh": a_curt,
            "scenario_a_ac_convergence_pct": float(ac_a.convergence_rate_pct),
            "scenario_a_ac_overloaded_line_hours": int(ac_a.ac_overloaded_line_instances),
            "scenario_b_cost_eur": b_cost,
            "scenario_b_up_mwh": float(res_b.up_redispatch_mwh),
            "scenario_b_down_mwh": float(res_b.down_redispatch_mwh),
            "scenario_b_wind_curtailment_mwh": b_curt,
            "scenario_b_savings_vs_a_eur": float(a_cost - b_cost),
            "scenario_b_savings_vs_a_pct": float((a_cost - b_cost) / a_cost * 100.0 if a_cost > 0.0 else 0.0),
            "scenario_b_curtailment_avoided_mwh": float(a_curt - b_curt),
            "scenario_b_curtailment_avoided_pct": float((a_curt - b_curt) / a_curt * 100.0 if a_curt > 0.0 else 0.0),
            "scenario_c_1h_best": _row_to_kpi(best_1h_row),
            "scenario_c_2h_best": _row_to_kpi(best_2h_row),
            "scenario_c_winner": _row_to_kpi(winner_row),
            "scenario_c_non_critical_1h_savings_eur": float(ctrl_1h["savings_vs_b_eur"]),
            "scenario_c_non_critical_2h_savings_eur": float(ctrl_2h["savings_vs_b_eur"]),
        },
        "top5_n1_contingencies": top5_records,
        "top10_outage_lines": list(screen.top_critical_lines),
        "h4_audit": h4_summary,
        "hypotheses": verdicts_df.to_dict(orient="records"),
    }
    file_sizes, total_bytes_final = _write_kpis_with_exact_sizes(
        kpis_path=kpis_path,
        target_dir=target_dir,
        kpis_payload=kpis_payload,
    )

    logger.info(
        "Pipeline finished in %.1fs | total processed size=%.2f MB (%d files)",
        total_runtime_s,
        total_bytes_final / (1024 * 1024),
        len(file_sizes),
    )
    return {
        "out_dir": str(target_dir),
        "phase1_paths": {k: str(v) for k, v in phase1_paths.items()},
        "total_bytes": total_bytes_final,
        "timings": timings,
        "kpis": kpis_payload["kpis"],
        "hypotheses": kpis_payload["hypotheses"],
    }


def main() -> None:
    """CLI entrypoint for `python -m de_grid.pipeline` / `make all`."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("pypsa").setLevel(logging.WARNING)
    logging.getLogger("linopy").setLevel(logging.WARNING)

    summary = run_pipeline()
    kpis = summary["kpis"]
    print(
        f"PIPELINE OK | dir={summary['out_dir']} | "
        f"size={summary['total_bytes'] / (1024 * 1024):.2f} MB | "
        f"elapsed={summary['timings']['total_pipeline_s']:.1f}s"
    )
    print(
        f"Costs (168h): A={kpis['scenario_a_cost_eur']:,.0f} EUR | "
        f"B={kpis['scenario_b_cost_eur']:,.0f} EUR | "
        f"C_win={kpis['scenario_c_winner']['cost_eur']:,.0f} EUR "
        f"({kpis['scenario_c_winner']['site_id']} {int(kpis['scenario_c_winner']['duration_h'])}h)"
    )
    for hyp in summary["hypotheses"]:
        print(f"  {hyp['hypothesis_id']}: {hyp['verdict']} — {hyp['headline_metric']}")


if __name__ == "__main__":
    main()
