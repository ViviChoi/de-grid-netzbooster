"""Rigorous physical and economic verification tests for Stage 1-3 dispatch, Netzbooster SOC, and AC audit."""
from __future__ import annotations

import math
import time

import numpy as np
import pytest

from de_grid.config import ProjectConfig, load_config
from de_grid.data.stress_week import StressWeekData, extract_stress_week
from de_grid.network.builder import AlignedGrid, build_ehv_network
from de_grid.simulation import (
    CopperPlateResult,
    PhysicalScreeningResult,
    run_h4_margin_audit,
    screen_copper_plate_physics,
    select_netzbooster_candidates,
    solve_copper_plate,
    solve_redispatch_sclopf,
    verify_dispatch_ac_pf,
)


@pytest.fixture(scope="module")
def base_168h_context() -> tuple[
    ProjectConfig,
    AlignedGrid,
    StressWeekData,
    CopperPlateResult,
    PhysicalScreeningResult,
]:
    """Build grid, extract 168h stress week, and run Stage 1 + Stage 2 once per module."""
    cfg = load_config()
    grid = build_ehv_network(cfg)
    sw = extract_stress_week(grid, cfg)
    cp_168 = solve_copper_plate(grid, sw, cfg)
    scr_168 = screen_copper_plate_physics(grid, sw, cp_168, cfg, verify_n1_ac=True)
    return cfg, grid, sw, cp_168, scr_168


def test_stage1_copper_plate_balance_and_determinism(
    base_168h_context: tuple[
        ProjectConfig,
        AlignedGrid,
        StressWeekData,
        CopperPlateResult,
        PhysicalScreeningResult,
    ],
) -> None:
    """Verify exact power balance and 1h-vs-168h determinism via deterministic tie-breaker."""
    cfg, grid, sw, cp_168, _ = base_168h_context
    pk = sw.peak_hour_idx
    cp_1h = solve_copper_plate(grid, sw, cfg, hour_indices=[pk])

    assert cp_168.p_market.shape == (168, len(grid.generators_meta))
    assert cp_168.power_balance_max_err_mw < 1e-3
    assert cp_1h.power_balance_max_err_mw < 1e-3
    assert np.isfinite(cp_168.mcp_eur_mwh.to_numpy()).all()

    max_diff = float((cp_168.p_market.loc[pk] - cp_1h.p_market.loc[pk]).abs().max())
    assert max_diff < 1e-4, f"1h vs 168h copper-plate dispatch drift: {max_diff:.2e} MW"


def test_stage2_physical_overloads_and_top10_n1_screening(
    base_168h_context: tuple[
        ProjectConfig,
        AlignedGrid,
        StressWeekData,
        CopperPlateResult,
        PhysicalScreeningResult,
    ],
) -> None:
    """Verify Stage 2 exposes copper-plate AC overloads and selects 10 feasible non-radial N-1 lines."""
    cfg, grid, _, _, screen = base_168h_context

    assert bool(screen.ac_converged.all())
    assert int((screen.hourly_summary["overloaded_line_count"] > 0).sum()) > 100
    assert float(screen.hourly_summary["max_loading_pct"].max()) > 150.0
    assert len(screen.top_critical_lines) == cfg.margins.top_n_contingencies

    assert "EHV Line 170" not in screen.top_critical_lines
    assert "EHV Line 170" in set(screen.excluded_outages["line_name"])
    assert (grid.lines.loc[list(screen.top_critical_lines), "is_meshed"]).all()


def test_stage3_168h_n1_monotonicity_and_soc_conservation(
    base_168h_context: tuple[
        ProjectConfig,
        AlignedGrid,
        StressWeekData,
        CopperPlateResult,
        PhysicalScreeningResult,
    ],
) -> None:
    """Verify 168h N-1 feasibility, A >= B >= C cost monotonicity, siting sensitivity, and exact SOC."""
    cfg, grid, sw, cp_168, scr_168 = base_168h_context
    outages = scr_168.top_critical_lines

    t0 = time.perf_counter()
    res_a = solve_redispatch_sclopf(
        grid, sw, cp_168, cfg, outage_lines=outages, scenario_id="Scenario_A", use_pst=False
    )
    res_b = solve_redispatch_sclopf(
        grid, sw, cp_168, cfg, outage_lines=outages, scenario_id="Scenario_B", use_pst=True
    )

    assert (res_a.status, res_a.condition) == ("ok", "optimal")
    assert (res_b.status, res_b.condition) == ("ok", "optimal")
    assert res_a.dc_max_base_loading_pct <= 100.0 + 1e-3
    assert res_a.dc_max_n1_loading_pct <= 100.0 + 1e-3
    assert res_b.dc_max_base_loading_pct <= 100.0 + 1e-3
    assert res_b.dc_max_n1_loading_pct <= 100.0 + 1e-3

    # H2: PSTs actively shift phase and strictly reduce cost and wind curtailment
    assert float(res_b.pst_angles_deg.abs().max().max()) > 1.0
    assert res_b.total_redispatch_cost_eur <= res_a.total_redispatch_cost_eur + 1e-2
    assert res_b.wind_curtailment_mwh < res_a.wind_curtailment_mwh

    # Programmatic 4-site selection & 168h evaluation for 1h sending, 2h dual-end, and 1h non-critical
    cands_1h = select_netzbooster_candidates(grid, scr_168, res_b, cfg, duration_h=1.0)
    cands_2h = select_netzbooster_candidates(grid, scr_168, res_b, cfg, duration_h=2.0)

    res_c_send_1h = solve_redispatch_sclopf(
        grid, sw, cp_168, cfg, outage_lines=outages,
        scenario_id="Scenario_C_Sending_1h", use_pst=True, netzbooster=cands_1h["sending_wind"],
    )
    res_c_dual_2h = solve_redispatch_sclopf(
        grid, sw, cp_168, cfg, outage_lines=outages,
        scenario_id="Scenario_C_Dual_2h", use_pst=True, netzbooster=cands_2h["dual_end"],
    )
    res_c_ctrl_1h = solve_redispatch_sclopf(
        grid, sw, cp_168, cfg, outage_lines=outages,
        scenario_id="Scenario_C_Control_1h", use_pst=True, netzbooster=cands_1h["non_critical"],
    )

    for res_c in (res_c_send_1h, res_c_dual_2h, res_c_ctrl_1h):
        assert (res_c.status, res_c.condition) == ("ok", "optimal")
        assert res_c.dc_max_base_loading_pct <= 100.0 + 1e-3
        assert res_c.dc_max_n1_loading_pct <= 100.0 + 1e-3
        assert res_c.total_redispatch_cost_eur <= res_b.total_redispatch_cost_eur + 1e-2

        # Strict SOC bounds in [0, 1], non-negative hourly loss cost, and no simultaneous charge/discharge
        assert (res_c.bess_soc_pu.to_numpy() >= -1e-6).all()
        assert (res_c.bess_soc_pu.to_numpy() <= 1.0 + 1e-6).all()
        assert res_c.bess_loss_cost_eur >= -1e-6
        assert (res_c.hourly_summary["bess_loss_cost_eur"] >= -1e-6).all()
        sim = (res_c.bess_p_store_mw > 1e-3) & (res_c.bess_p_dispatch_mw > 1e-3)
        assert not bool(sim.any().any()), f"{res_c.scenario_id} had simultaneous charge/discharge"

        # Exact cyclic 168h energy conservation: E_t = E_{t-1} + eta_ch * p_ch - p_dis / eta_dis
        eta = math.sqrt(cfg.netzbooster.rte)
        for col in res_c.bess_soc_mwh.columns:
            soc = res_c.bess_soc_mwh[col].to_numpy(dtype=float)
            pch = res_c.bess_p_store_mw[col].to_numpy(dtype=float)
            pdis = res_c.bess_p_dispatch_mw[col].to_numpy(dtype=float)
            prev_soc = np.roll(soc, 1)
            resid = soc - (prev_soc + eta * pch - pdis / eta)
            assert float(np.max(np.abs(resid))) < 1e-4, (
                f"SOC energy conservation violated in {res_c.scenario_id}/{col}: max resid={np.max(np.abs(resid))}"
            )

    # H3: Critical-corridor Netzbooster strictly outperforms non-critical bus; 2h beats 1h
    assert res_c_send_1h.total_redispatch_cost_eur < res_c_ctrl_1h.total_redispatch_cost_eur - 1e4
    assert res_c_dual_2h.total_redispatch_cost_eur < res_c_send_1h.total_redispatch_cost_eur
    assert res_c_ctrl_1h.bess_p_dispatch_mw.sum().sum() < 1e-3

    print(
        f"\nStage 3 168h elapsed={time.perf_counter()-t0:.1f}s | "
        f"A={res_a.total_redispatch_cost_eur:,.0f} | B={res_b.total_redispatch_cost_eur:,.0f} | "
        f"C_send1h={res_c_send_1h.total_redispatch_cost_eur:,.0f} | "
        f"C_dual2h={res_c_dual_2h.total_redispatch_cost_eur:,.0f} | "
        f"C_ctrl1h={res_c_ctrl_1h.total_redispatch_cost_eur:,.0f}"
    )


def test_stage4_ac_audit_convergence_and_h4_margin_tightening(
    base_168h_context: tuple[
        ProjectConfig,
        AlignedGrid,
        StressWeekData,
        CopperPlateResult,
        PhysicalScreeningResult,
    ],
) -> None:
    """Verify 100% AC convergence, pandapower parity, finite voltages, and H4 0.95 margin tightening."""
    cfg, grid, sw, cp_168, scr_168 = base_168h_context
    pk = sw.peak_hour_idx
    win24 = list(range(pk - 12, pk + 12))
    cp_24 = solve_copper_plate(grid, sw, cfg, hour_indices=win24)
    outages = scr_168.top_critical_lines

    # Check full 168h Scenario A AC PF convergence and peak-hour pandapower parity
    res_a_168 = solve_redispatch_sclopf(
        grid, sw, cp_168, cfg, outage_lines=outages, scenario_id="Scenario_A_168h", use_pst=False
    )
    ac_a_168 = verify_dispatch_ac_pf(grid, sw, res_a_168, cfg, pp_check_hours=[pk])
    assert ac_a_168.convergence_rate_pct == 100.0
    assert bool(ac_a_168.pp_all_converged)
    assert ac_a_168.pp_max_vm_diff_pu < 1e-5
    assert ac_a_168.pp_max_line_p0_diff_mw < 1e-2
    assert np.isfinite(ac_a_168.bus_vm_pu.to_numpy()).all()

    # Check Scenario B + Netzbooster AC PF convergence with time-varying PST angles + BESS
    res_b_24 = solve_redispatch_sclopf(
        grid, sw, cp_24, cfg, outage_lines=outages, scenario_id="Scenario_B_24h", use_pst=True
    )
    cands = select_netzbooster_candidates(grid, scr_168, res_b_24, cfg, duration_h=2.0)
    h4 = run_h4_margin_audit(
        grid=grid,
        sw=sw,
        stage1=cp_24,
        cfg=cfg,
        outage_lines=outages,
        use_pst=True,
        netzbooster=cands["dual_end"],
    )

    assert h4.default_ac.convergence_rate_pct == 100.0
    assert h4.tight_ac.convergence_rate_pct == 100.0
    assert bool(h4.default_ac.pp_all_converged)
    assert bool(h4.tight_ac.pp_all_converged)
    assert h4.default_ac.pp_max_vm_diff_pu < 1e-5
    assert h4.tight_ac.pp_max_vm_diff_pu < 1e-5
    assert h4.default_ac.pp_max_line_p0_diff_mw < 1e-2
    assert h4.tight_ac.pp_max_line_p0_diff_mw < 1e-2
    assert np.isfinite(h4.default_ac.bus_vm_pu.to_numpy()).all()
    assert np.isfinite(h4.tight_ac.bus_vm_pu.to_numpy()).all()

    # Tightening s_max_pu 1.00 -> 0.95 must reduce max AC loading and residual AC overloads
    assert h4.tight_ac.max_ac_line_loading_pct < h4.default_ac.max_ac_line_loading_pct
    assert h4.tight_ac.ac_overloaded_line_instances <= h4.default_ac.ac_overloaded_line_instances
    assert h4.tight_sclopf.total_redispatch_cost_eur >= h4.default_sclopf.total_redispatch_cost_eur

    print(
        f"\nAC Audit (168h A): conv={ac_a_168.convergence_rate_pct:.1f}%, "
        f"max_ac={ac_a_168.max_ac_loading_pct:.2f}%, ov_lines={ac_a_168.ac_overloaded_line_instances}, "
        f"vm=[{ac_a_168.v_min_observed_pu:.4f}, {ac_a_168.v_max_observed_pu:.4f}] p.u., "
        f"pp_vm_diff={ac_a_168.pp_max_vm_diff_pu:.2e}"
    )
    print(
        f"H4 Audit (24h C_dual2h): "
        f"1.00 -> max_ac_line={h4.default_ac.max_ac_line_loading_pct:.2f}% (ov={h4.default_ac.ac_overloaded_line_instances}, cost={h4.default_sclopf.total_redispatch_cost_eur:,.0f}) | "
        f"0.95 -> max_ac_line={h4.tight_ac.max_ac_line_loading_pct:.2f}% (ov={h4.tight_ac.ac_overloaded_line_instances}, cost={h4.tight_sclopf.total_redispatch_cost_eur:,.0f})"
    )


def test_receiving_site_and_noncyclic_initial_soc(
    base_168h_context: tuple[
        ProjectConfig,
        AlignedGrid,
        StressWeekData,
        CopperPlateResult,
        PhysicalScreeningResult,
    ],
) -> None:
    """Verify receiving_load siting and non-cyclic SOC_init=0.5 energy conservation on 24h window."""
    cfg, grid, sw, _, scr_168 = base_168h_context
    pk = sw.peak_hour_idx
    win24 = list(range(pk - 12, pk + 12))
    cp_24 = solve_copper_plate(grid, sw, cfg, hour_indices=win24)
    outages = scr_168.top_critical_lines

    res_b = solve_redispatch_sclopf(
        grid, sw, cp_24, cfg, outage_lines=outages, scenario_id="B_24h", use_pst=True
    )
    cands = select_netzbooster_candidates(grid, scr_168, res_b, cfg, duration_h=2.0)
    res_recv = solve_redispatch_sclopf(
        grid,
        sw,
        cp_24,
        cfg,
        outage_lines=outages,
        scenario_id="C_Recv_2h_NonCyclic",
        use_pst=True,
        netzbooster=cands["receiving_load"],
        cyclic_soc=False,
        initial_soc_pu=0.5,
    )
    assert (res_recv.status, res_recv.condition) == ("ok", "optimal")
    assert res_recv.dc_max_n1_loading_pct <= 100.0 + 1e-3
    assert res_recv.total_redispatch_cost_eur <= res_b.total_redispatch_cost_eur + 1e-2
    assert res_recv.bess_loss_cost_eur >= -1e-6
    assert (res_recv.hourly_summary["bess_loss_cost_eur"] >= -1e-6).all()
    assert (res_recv.bess_soc_pu.to_numpy() >= -1e-6).all()
    assert (res_recv.bess_soc_pu.to_numpy() <= 1.0 + 1e-6).all()

    eta = math.sqrt(cfg.netzbooster.rte)
    for col in res_recv.bess_soc_mwh.columns:
        e_init = 0.5 * cfg.netzbooster.p_nom_mw * 2.0
        soc = res_recv.bess_soc_mwh[col].to_numpy(dtype=float)
        pch = res_recv.bess_p_store_mw[col].to_numpy(dtype=float)
        pdis = res_recv.bess_p_dispatch_mw[col].to_numpy(dtype=float)
        prev = np.concatenate(([e_init], soc[:-1]))
        resid = soc - (prev + eta * pch - pdis / eta)
        assert float(np.max(np.abs(resid))) < 1e-4

    # Fixed end_soc_pu=0.5 prevents free initial-SOC discharge on non-critical and receiving buses
    res_recv_fixed = solve_redispatch_sclopf(
        grid,
        sw,
        cp_24,
        cfg,
        outage_lines=outages,
        scenario_id="C_Recv_2h_FixedEnd",
        use_pst=True,
        netzbooster=cands["receiving_load"],
        cyclic_soc=False,
        initial_soc_pu=0.5,
        end_soc_pu=0.5,
    )
    assert (res_recv_fixed.status, res_recv_fixed.condition) == ("ok", "optimal")
    assert res_recv_fixed.bess_loss_cost_eur >= -1e-6
    assert (res_recv_fixed.hourly_summary["bess_loss_cost_eur"] >= -1e-6).all()
    assert abs(float(res_recv_fixed.bess_soc_pu.iloc[-1].iloc[0]) - 0.5) < 1e-6

    res_ctrl_fixed = solve_redispatch_sclopf(
        grid,
        sw,
        cp_24,
        cfg,
        outage_lines=outages,
        scenario_id="C_Ctrl_2h_FixedEnd",
        use_pst=True,
        netzbooster=cands["non_critical"],
        cyclic_soc=False,
        initial_soc_pu=0.5,
        end_soc_pu=0.5,
    )
    assert res_ctrl_fixed.bess_loss_cost_eur >= -1e-6
    assert (res_ctrl_fixed.hourly_summary["bess_loss_cost_eur"] >= -1e-6).all()
    assert res_ctrl_fixed.bess_p_dispatch_mw.sum().sum() < 1e-3
    assert abs(res_ctrl_fixed.total_redispatch_cost_eur - res_b.total_redispatch_cost_eur) < 1e-2
