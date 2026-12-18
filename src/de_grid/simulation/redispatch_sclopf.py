"""Stage 3: Native PyPSA SCLOPF Redispatch 2.0, PST KVL optimization, and Netzbooster siting."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import logging
import math
from typing import Any

import numpy as np
import pandas as pd
import pypsa
import xarray as xr

from de_grid.config import ProjectConfig
from de_grid.data.stress_week import StressWeekData
from de_grid.network.builder import AlignedGrid
from de_grid.simulation.copper_plate import (
    CopperPlateResult,
    PhysicalScreeningResult,
    prepare_hourly_generator_bounds,
)


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NetzboosterSite:
    """Single BESS unit specification for a Netzbooster siting variant."""

    name: str
    bus: str
    p_nom_mw: float


@dataclass(frozen=True)
class NetzboosterVariant:
    """Siting variant (1 or 2 coordinated StorageUnits) evaluated in Scenario C."""

    site_id: str
    label: str
    sites: tuple[NetzboosterSite, ...]
    duration_h: float


@dataclass
class SclopfScenarioResult:
    """Solved Stage 3 Redispatch 2.0 + SCLOPF dispatch, PST angles, BESS SOC, and costs."""

    scenario_id: str
    snapshots: pd.Index
    s_max_pu: float
    outage_lines: tuple[str, ...]
    use_pst: bool
    netzbooster_variant: NetzboosterVariant | None
    status: str
    condition: str
    objective_eur: float
    total_redispatch_cost_eur: float
    up_redispatch_cost_eur: float
    down_redispatch_cost_eur: float
    curtailment_cost_eur: float
    bess_degradation_cost_eur: float
    bess_loss_cost_eur: float
    up_redispatch_mwh: float
    down_redispatch_mwh: float
    curtailment_mwh: float
    wind_curtailment_mwh: float
    p_actual: pd.DataFrame
    p_up: pd.DataFrame
    p_down: pd.DataFrame
    curt_res: pd.DataFrame
    pst_angles_deg: pd.DataFrame
    bess_p_store_mw: pd.DataFrame
    bess_p_dispatch_mw: pd.DataFrame
    bess_soc_mwh: pd.DataFrame
    bess_soc_pu: pd.DataFrame
    dc_line_p0_mw: pd.DataFrame
    dc_trafo_p0_mw: pd.DataFrame
    dc_max_base_loading_pct: float
    dc_max_n1_loading_pct: float
    bus_marginal_price: pd.DataFrame
    hourly_summary: pd.DataFrame


def _attach_pst_kvl_constraints(
    n: pypsa.Network,
    sns: pd.Index,
    pst_names: Sequence[str],
    min_deg: float,
    max_deg: float,
) -> Any:
    """Add multi-snapshot PST phase-shift variables (radians) to PyPSA's KVL constraint (DEV-003)."""
    m = n.model
    pst_idx = pd.Index(list(pst_names), name="name")
    alpha = m.add_variables(
        lower=float(np.deg2rad(min_deg)),
        upper=float(np.deg2rad(max_deg)),
        coords=[sns, pst_idx],
        name="Transformer-phase_shift",
    )
    C_unw = n.cycle_matrix(apply_weights=False)
    if not C_unw.empty and "Transformer" in C_unw.index.unique("type"):
        C_pst = xr.DataArray(
            C_unw.loc["Transformer"].reindex(pst_idx, fill_value=0.0)
        )
        con_kvl = m.constraints["Kirchhoff-Voltage-Law"]
        new_lhs = con_kvl.lhs + (alpha @ C_pst) * 1e5
        m.remove_constraints("Kirchhoff-Voltage-Law")
        m.add_constraints(new_lhs == 0, name="Kirchhoff-Voltage-Law")
    return alpha


def _attach_bodf_n1_constraints(
    n: pypsa.Network,
    outage_lines: Sequence[str],
) -> None:
    """Attach PyPSA native sub_network BODF N-1 thermal security constraints to n.model."""
    if not outage_lines:
        return
    m = n.model
    target = pd.MultiIndex.from_product([("Line",), list(outage_lines)])
    for sub in n.c.sub_networks.static.obj:
        branches_i = sub.branches_i()
        outages = branches_i.intersection(target)
        if outages.empty:
            continue
        sub.calculate_BODF()
        BODF = pd.DataFrame(sub.BODF, index=branches_i, columns=branches_i)[outages]
        c_outs = outages.get_loc_level("Line")[1]
        flow_out = m.variables["Line-s"].loc[:, c_outs].rename({"name": "Line-outage"})
        for c_aff in branches_i.unique(0):
            added = flow_out * xr.DataArray(
                BODF.loc[c_aff, "Line"], dims=[c_aff, "Line-outage"]
            )
            for bound in ("lower", "upper"):
                cname = f"{c_aff}-fix-s-{bound}"
                if cname not in m.constraints:
                    continue
                con = m.constraints[cname]
                idx = con.lhs.indexes["name"].intersection(added.indexes[c_aff])
                m.add_constraints(
                    con.lhs.sel(name=idx) + added.sel({c_aff: idx}).rename({c_aff: "name"}),
                    con.sign.sel(name=idx),
                    con.rhs.sel(name=idx),
                    name=f"{cname}-sec-{sub.name}",
                )


def _compute_max_n1_dc_loading(
    n: pypsa.Network,
    sns: pd.Index,
    outage_lines: Sequence[str],
    s_max_pu: float,
) -> float:
    """Verify post-contingency DC thermal loading across all snapshots using PyPSA's BODF."""
    if not outage_lines:
        line_load = (
            n.c.lines.dynamic.p0.loc[sns].abs()
            / (n.c.lines.static["s_nom"] * s_max_pu)
            * 100.0
        )
        trafo_load = (
            n.c.transformers.dynamic.p0.loc[sns].abs()
            / (n.c.transformers.static["s_nom"] * s_max_pu)
            * 100.0
        )
        return float(max(line_load.max().max(), trafo_load.max().max()))

    target = pd.MultiIndex.from_product([("Line",), list(outage_lines)])
    p0_all = pd.concat(
        {
            "Line": n.c.lines.dynamic.p0.loc[sns],
            "Transformer": n.c.transformers.dynamic.p0.loc[sns],
        },
        axis=1,
    )
    limits = pd.concat(
        {
            "Line": n.c.lines.static["s_nom"] * s_max_pu,
            "Transformer": n.c.transformers.static["s_nom"] * s_max_pu,
        }
    )

    max_pct = 0.0
    for sub in n.c.sub_networks.static.obj:
        branches_i = sub.branches_i()
        outages = branches_i.intersection(target)
        if outages.empty:
            continue
        sub.calculate_BODF()
        bodf_sub = pd.DataFrame(sub.BODF, index=branches_i, columns=branches_i)[outages]
        base_b = p0_all.reindex(columns=branches_i).to_numpy(dtype=float)  # (T, B)
        out_flows = p0_all.reindex(columns=outages).to_numpy(dtype=float)  # (T, K)
        lim_b = limits.reindex(branches_i).to_numpy(dtype=float)
        bodf_mat = bodf_sub.to_numpy(dtype=float)  # (B, K)

        # Post-outage flow tensor: (T, B, K) = base_b[:, :, None] + out_flows[:, None, :] * bodf_mat[None, :, :]
        post = base_b[:, :, None] + out_flows[:, None, :] * bodf_mat[None, :, :]
        pct = np.abs(post) / lim_b[None, :, None] * 100.0
        # Zero out the outaged branch itself
        for k_idx, out_key in enumerate(outages):
            b_idx = branches_i.get_loc(out_key)
            pct[:, b_idx, k_idx] = 0.0
        max_pct = max(max_pct, float(pct.max()))
    return max_pct


def solve_redispatch_sclopf(
    grid: AlignedGrid,
    sw: StressWeekData,
    stage1: CopperPlateResult,
    cfg: ProjectConfig,
    outage_lines: Sequence[str],
    scenario_id: str = "Scenario_A",
    use_pst: bool = False,
    netzbooster: NetzboosterVariant | None = None,
    s_max_pu: float | None = None,
    cyclic_soc: bool = True,
    initial_soc_pu: float = 0.5,
    end_soc_pu: float | None = None,
    bess_prevent_simultaneous: bool | str = "auto",
    bess_loss_cost_eur_mwh: float | None = None,
    tie_step_eur_mwh: float = 1e-6,
) -> SclopfScenarioResult:
    """Solve Stage 3 native PyPSA SCLOPF for Redispatch 2.0 around Stage 1 P_market(g, t).

    When ``netzbooster`` is provided:
    - ``bess_loss_cost_eur_mwh`` defaults to Stage 1 mean MCP (wholesale grid-loss
      procurement cost on exact per-hour physical conversion losses
      ``(1 - eta) * p_store + (1 / eta - 1) * p_dispatch``, ``eta = sqrt(RTE)``).
    - When ``cyclic_soc=False``, ``initial_soc_pu`` sets the starting SOC and optional
      ``end_soc_pu`` pins the terminal SOC at the final snapshot.
    - ``bess_prevent_simultaneous="auto"`` solves the fast pure LP first and
      automatically re-solves with binary complementarity only if any simultaneous
      charge/discharge hour (> 1e-3 MW) occurs.
    """
    if cyclic_soc and end_soc_pu is not None:
        raise ValueError("end_soc_pu can only be specified when cyclic_soc=False")
    if not (0.0 <= float(initial_soc_pu) <= 1.0):
        raise ValueError(f"initial_soc_pu must be in [0, 1], got {initial_soc_pu}")
    if end_soc_pu is not None and not (0.0 <= float(end_soc_pu) <= 1.0):
        raise ValueError(f"end_soc_pu must be in [0, 1], got {end_soc_pu}")

    if bess_loss_cost_eur_mwh is None and netzbooster is not None:
        bess_loss_cost_eur_mwh = float(stage1.mcp_tier_eur_mwh.mean())

    if bess_prevent_simultaneous == "auto":
        lp_res = _solve_redispatch_sclopf_once(
            grid=grid,
            sw=sw,
            stage1=stage1,
            cfg=cfg,
            outage_lines=outage_lines,
            scenario_id=scenario_id,
            use_pst=use_pst,
            netzbooster=netzbooster,
            s_max_pu=s_max_pu,
            cyclic_soc=cyclic_soc,
            initial_soc_pu=initial_soc_pu,
            end_soc_pu=end_soc_pu,
            bess_prevent_simultaneous=False,
            bess_loss_cost_eur_mwh=bess_loss_cost_eur_mwh,
            tie_step_eur_mwh=tie_step_eur_mwh,
        )
        if netzbooster is not None and not lp_res.bess_p_store_mw.empty:
            sim_mask = (lp_res.bess_p_store_mw > 1e-3) & (lp_res.bess_p_dispatch_mw > 1e-3)
            if bool(sim_mask.any().any()):
                logger.info(
                    "%s: detected simultaneous charge/discharge in LP; enforcing MILP complementarity.",
                    scenario_id,
                )
                return _solve_redispatch_sclopf_once(
                    grid=grid,
                    sw=sw,
                    stage1=stage1,
                    cfg=cfg,
                    outage_lines=outage_lines,
                    scenario_id=scenario_id,
                    use_pst=use_pst,
                    netzbooster=netzbooster,
                    s_max_pu=s_max_pu,
                    cyclic_soc=cyclic_soc,
                    initial_soc_pu=initial_soc_pu,
                    end_soc_pu=end_soc_pu,
                    bess_prevent_simultaneous=True,
                    bess_loss_cost_eur_mwh=bess_loss_cost_eur_mwh,
                    tie_step_eur_mwh=tie_step_eur_mwh,
                )
        return lp_res

    return _solve_redispatch_sclopf_once(
        grid=grid,
        sw=sw,
        stage1=stage1,
        cfg=cfg,
        outage_lines=outage_lines,
        scenario_id=scenario_id,
        use_pst=use_pst,
        netzbooster=netzbooster,
        s_max_pu=s_max_pu,
        cyclic_soc=cyclic_soc,
        initial_soc_pu=initial_soc_pu,
        end_soc_pu=end_soc_pu,
        bess_prevent_simultaneous=bool(bess_prevent_simultaneous),
        bess_loss_cost_eur_mwh=bess_loss_cost_eur_mwh,
        tie_step_eur_mwh=tie_step_eur_mwh,
    )


def _solve_redispatch_sclopf_once(
    grid: AlignedGrid,
    sw: StressWeekData,
    stage1: CopperPlateResult,
    cfg: ProjectConfig,
    outage_lines: Sequence[str],
    scenario_id: str,
    use_pst: bool,
    netzbooster: NetzboosterVariant | None,
    s_max_pu: float | None,
    cyclic_soc: bool,
    initial_soc_pu: float,
    end_soc_pu: float | None,
    bess_prevent_simultaneous: bool,
    bess_loss_cost_eur_mwh: float | None,
    tie_step_eur_mwh: float,
) -> SclopfScenarioResult:
    """Internal single pass of Stage 3 SCLOPF solver."""
    eff_s_max_pu = float(cfg.margins.default_s_max_pu if s_max_pu is None else s_max_pu)
    sns = stage1.snapshots
    hours_list = [int(h) for h in sns]

    n = grid.network.copy()
    n.set_snapshots(sns)

    load_idx = n.c.loads.static.index
    load_p = sw.load_p_mw.iloc[hours_list].reindex(columns=load_idx).copy()
    load_p.index = sns
    n.c.loads.dynamic.p_set = load_p

    p_nom_static, p_max_pu = prepare_hourly_generator_bounds(grid, sw, hours_list)
    n.c.generators.static["p_nom"] = p_nom_static
    n.c.generators.static["p_min_pu"] = 0.0
    n.c.generators.static["p_set"] = np.nan
    n.c.generators.dynamic.p_max_pu = p_max_pu

    n.c.lines.static["s_max_pu"] = eff_s_max_pu
    n.c.transformers.static["s_max_pu"] = eff_s_max_pu

    # Add Netzbooster StorageUnit(s) in Scenario C
    bess_names: list[str] = []
    eta = math.sqrt(cfg.netzbooster.rte)
    if netzbooster is not None:
        for site in netzbooster.sites:
            e_nom = float(site.p_nom_mw) * float(netzbooster.duration_h)
            soc_init = 0.0 if cyclic_soc else float(initial_soc_pu) * e_nom
            n.add(
                "StorageUnit",
                site.name,
                bus=site.bus,
                p_nom=float(site.p_nom_mw),
                max_hours=float(netzbooster.duration_h),
                efficiency_store=eta,
                efficiency_dispatch=eta,
                standing_loss=0.0,
                cyclic_state_of_charge=bool(cyclic_soc),
                state_of_charge_initial=soc_init,
                marginal_cost=float(cfg.netzbooster.c_deg_eur_mwh),
            )
            bess_names.append(site.name)

    n.determine_network_topology()

    m = n.optimize.create_model(
        snapshots=sns,
        include_objective_constant=False,
    )

    # 1. Redispatch 2.0 deviation variables around P_market(g, t)
    gen_meta = grid.generators_meta.reindex(n.c.generators.static.index)
    disp_idx = pd.Index(gen_meta.index[gen_meta["is_redispatchable"]], name="name")
    res_idx = pd.Index(gen_meta.index[gen_meta["is_res"]], name="name")

    gen_p = m.variables["Generator-p"]
    p_mkt_df = stage1.p_market.reindex(index=sns, columns=gen_meta.index).fillna(0.0)

    p_mkt_disp = xr.DataArray(
        p_mkt_df[disp_idx].to_numpy(dtype=float),
        coords=[sns, disp_idx],
        dims=["snapshot", "name"],
    )
    p_up = m.add_variables(
        lower=0.0,
        coords=[sns, disp_idx],
        name="Redispatch-p_up",
    )
    p_down = m.add_variables(
        lower=0.0,
        coords=[sns, disp_idx],
        name="Redispatch-p_down",
    )
    m.add_constraints(
        gen_p.sel(name=disp_idx) - p_up + p_down == p_mkt_disp,
        name="Redispatch-balance-dispatchable",
    )

    p_mkt_res = xr.DataArray(
        p_mkt_df[res_idx].to_numpy(dtype=float),
        coords=[sns, res_idx],
        dims=["snapshot", "name"],
    )
    curt_res = m.add_variables(
        lower=0.0,
        coords=[sns, res_idx],
        name="Redispatch-curt_res",
    )
    m.add_constraints(
        gen_p.sel(name=res_idx) + curt_res == p_mkt_res,
        name="Redispatch-balance-res",
    )

    # 2. PST KVL constraints (Scenario B & C)
    alpha_var = None
    if use_pst and grid.pst_names:
        alpha_var = _attach_pst_kvl_constraints(
            n=n,
            sns=sns,
            pst_names=grid.pst_names,
            min_deg=cfg.pst.min_deg,
            max_deg=cfg.pst.max_deg,
        )

    # 3. Native BODF N-1 thermal constraints
    _attach_bodf_n1_constraints(n=n, outage_lines=outage_lines)

    # 4. StorageUnit terminal SOC pin (when non-cyclic & end_soc_pu specified) and
    #    optional MILP simultaneous charge/discharge exclusivity
    if bess_names and not cyclic_soc and end_soc_pu is not None and netzbooster is not None:
        su_idx = pd.Index(bess_names, name="name")
        e_end = xr.DataArray(
            [
                float(end_soc_pu) * float(site.p_nom_mw) * float(netzbooster.duration_h)
                for site in netzbooster.sites
            ],
            coords=[su_idx],
            dims=["name"],
        )
        m.add_constraints(
            m.variables["StorageUnit-state_of_charge"].sel(snapshot=sns[-1], name=su_idx)
            == e_end,
            name="StorageUnit-end_soc_fixed",
        )

    if bess_names and bess_prevent_simultaneous:
        su_idx = pd.Index(bess_names, name="name")
        p_store_var = m.variables["StorageUnit-p_store"].sel(name=su_idx)
        p_disp_var = m.variables["StorageUnit-p_dispatch"].sel(name=su_idx)
        p_nom_su = xr.DataArray(
            n.c.storage_units.static.loc[su_idx, "p_nom"].to_numpy(dtype=float),
            coords=[su_idx],
            dims=["name"],
        )
        u_ch = m.add_variables(
            binary=True,
            coords=[sns, su_idx],
            name="StorageUnit-is_charging",
        )
        m.add_constraints(
            p_store_var <= p_nom_su * u_ch,
            name="StorageUnit-exclusivity-store",
        )
        m.add_constraints(
            p_disp_var <= p_nom_su * (1.0 - u_ch),
            name="StorageUnit-exclusivity-dispatch",
        )

    # 5. Redispatch 2.0 objective function
    sorted_ranks = pd.Series(
        np.arange(len(gen_meta), dtype=float),
        index=pd.Index(sorted(gen_meta.index.astype(str))),
    )
    disp_tie = (sorted_ranks.reindex(disp_idx.astype(str)).to_numpy() + 1.0) * float(tie_step_eur_mwh)
    res_tie = (sorted_ranks.reindex(res_idx.astype(str)).to_numpy() + 1.0) * float(tie_step_eur_mwh)

    c_up_arr = xr.DataArray(
        gen_meta.loc[disp_idx, "redispatch_up_cost"].to_numpy(dtype=float) + disp_tie,
        coords=[disp_idx],
        dims=["name"],
    )
    c_down_arr = xr.DataArray(
        gen_meta.loc[disp_idx, "redispatch_down_cost"].to_numpy(dtype=float) + disp_tie,
        coords=[disp_idx],
        dims=["name"],
    )
    c_curt_arr = xr.DataArray(
        gen_meta.loc[res_idx, "redispatch_down_cost"].to_numpy(dtype=float) + res_tie,
        coords=[res_idx],
        dims=["name"],
    )

    obj_expr = (
        (p_up * c_up_arr).sum()
        + (p_down * c_down_arr).sum()
        + (curt_res * c_curt_arr).sum()
    )

    eff_loss_cost = 0.0 if bess_loss_cost_eur_mwh is None else float(bess_loss_cost_eur_mwh)
    if bess_names:
        p_disp_su = m.variables["StorageUnit-p_dispatch"]
        p_store_su = m.variables["StorageUnit-p_store"]
        conv_loss_expr = (1.0 - eta) * p_store_su + (1.0 / eta - 1.0) * p_disp_su
        obj_expr = obj_expr + float(cfg.netzbooster.c_deg_eur_mwh) * p_disp_su.sum()
        if eff_loss_cost > 0.0:
            obj_expr = obj_expr + eff_loss_cost * conv_loss_expr.sum()

    m.objective = obj_expr

    # When MILP binary variables are active, HiGHS cannot return duals; disable assign_all_duals
    status, cond = n.optimize.solve_model(
        solver_name="highs",
        assign_all_duals=False,
        log_to_console=False,
    )
    if (status, cond) != ("ok", "optimal"):
        raise RuntimeError(
            f"{scenario_id} SCLOPF failed: status={status!r}, condition={cond!r}"
        )

    # Extract pristine unperturbed costs and decision variables
    p_actual = n.c.generators.dynamic.p.loc[sns, gen_meta.index].clip(lower=0.0).copy()
    p_up_df = p_up.solution.to_pandas().reindex(index=sns, columns=disp_idx).clip(lower=0.0)
    p_down_df = p_down.solution.to_pandas().reindex(index=sns, columns=disp_idx).clip(lower=0.0)
    curt_df = curt_res.solution.to_pandas().reindex(index=sns, columns=res_idx).clip(lower=0.0)

    c_up_clean = gen_meta.loc[disp_idx, "redispatch_up_cost"].astype(float)
    c_down_clean = gen_meta.loc[disp_idx, "redispatch_down_cost"].astype(float)
    c_curt_clean = gen_meta.loc[res_idx, "redispatch_down_cost"].astype(float)

    up_cost_h = p_up_df.mul(c_up_clean, axis=1).sum(axis=1)
    down_cost_h = p_down_df.mul(c_down_clean, axis=1).sum(axis=1)
    curt_cost_h = curt_df.mul(c_curt_clean, axis=1).sum(axis=1)

    if alpha_var is not None:
        pst_deg_df = pd.DataFrame(
            np.rad2deg(alpha_var.solution.to_pandas().reindex(index=sns, columns=grid.pst_names).to_numpy()),
            index=sns,
            columns=list(grid.pst_names),
        )
    else:
        pst_deg_df = pd.DataFrame(0.0, index=sns, columns=list(grid.pst_names))

    if bess_names:
        bess_p_store = n.c.storage_units.dynamic.p_store.loc[sns, bess_names].clip(lower=0.0).copy()
        bess_p_disp = n.c.storage_units.dynamic.p_dispatch.loc[sns, bess_names].clip(lower=0.0).copy()
        bess_soc_mwh = n.c.storage_units.dynamic.state_of_charge.loc[sns, bess_names].copy()
        e_max = n.c.storage_units.static.loc[bess_names, "p_nom"] * n.c.storage_units.static.loc[bess_names, "max_hours"]
        bess_soc_pu = bess_soc_mwh.div(e_max, axis=1)
        deg_cost_h = bess_p_disp.sum(axis=1) * float(cfg.netzbooster.c_deg_eur_mwh)
        conv_loss_h = (1.0 - eta) * bess_p_store.sum(axis=1) + (1.0 / eta - 1.0) * bess_p_disp.sum(axis=1)
        loss_cost_h = conv_loss_h * eff_loss_cost
    else:
        bess_p_store = pd.DataFrame(index=sns)
        bess_p_disp = pd.DataFrame(index=sns)
        bess_soc_mwh = pd.DataFrame(index=sns)
        bess_soc_pu = pd.DataFrame(index=sns)
        deg_cost_h = pd.Series(0.0, index=sns)
        loss_cost_h = pd.Series(0.0, index=sns)

    total_cost_h = up_cost_h + down_cost_h + curt_cost_h + deg_cost_h + loss_cost_h

    wind_res_cols = res_idx[gen_meta.loc[res_idx, "is_wind"]]
    wind_curt_h = curt_df[wind_res_cols].sum(axis=1) if len(wind_res_cols) else pd.Series(0.0, index=sns)

    dc_line_p0 = n.c.lines.dynamic.p0.loc[sns].copy()
    dc_trafo_p0 = n.c.transformers.dynamic.p0.loc[sns].copy()
    dc_line_pct = dc_line_p0.abs().div(n.c.lines.static["s_nom"] * eff_s_max_pu, axis=1) * 100.0
    dc_trafo_pct = dc_trafo_p0.abs().div(n.c.transformers.static["s_nom"] * eff_s_max_pu, axis=1) * 100.0
    dc_max_base = float(max(dc_line_pct.max().max(), dc_trafo_pct.max().max()))
    dc_max_n1 = _compute_max_n1_dc_loading(n, sns, outage_lines, eff_s_max_pu)

    if hasattr(n.c.buses.dynamic, "marginal_price") and not n.c.buses.dynamic.marginal_price.empty:
        bus_mp = n.c.buses.dynamic.marginal_price.loc[sns].copy()
    else:
        bus_mp = pd.DataFrame(index=sns, columns=n.c.buses.static.index, dtype=float)

    hourly_summary = pd.DataFrame(
        {
            "hour_idx": np.asarray(hours_list, dtype=int),
            "total_redispatch_cost_eur": total_cost_h.to_numpy(dtype=float),
            "up_redispatch_cost_eur": up_cost_h.to_numpy(dtype=float),
            "down_redispatch_cost_eur": down_cost_h.to_numpy(dtype=float),
            "curtailment_cost_eur": curt_cost_h.to_numpy(dtype=float),
            "bess_degradation_cost_eur": deg_cost_h.to_numpy(dtype=float),
            "bess_loss_cost_eur": loss_cost_h.to_numpy(dtype=float),
            "up_redispatch_mwh": p_up_df.sum(axis=1).to_numpy(dtype=float),
            "down_redispatch_mwh": p_down_df.sum(axis=1).to_numpy(dtype=float),
            "curtailment_mwh": curt_df.sum(axis=1).to_numpy(dtype=float),
            "wind_curtailment_mwh": wind_curt_h.to_numpy(dtype=float),
            "bess_charge_mw": bess_p_store.sum(axis=1).to_numpy(dtype=float) if bess_names else np.zeros(len(sns)),
            "bess_discharge_mw": bess_p_disp.sum(axis=1).to_numpy(dtype=float) if bess_names else np.zeros(len(sns)),
            "bess_soc_mwh": bess_soc_mwh.sum(axis=1).to_numpy(dtype=float) if bess_names else np.zeros(len(sns)),
            "dc_max_base_loading_pct": np.maximum(
                dc_line_pct.max(axis=1).to_numpy(dtype=float),
                dc_trafo_pct.max(axis=1).to_numpy(dtype=float),
            ),
        },
        index=sns,
    )

    return SclopfScenarioResult(
        scenario_id=scenario_id,
        snapshots=sns,
        s_max_pu=eff_s_max_pu,
        outage_lines=tuple(outage_lines),
        use_pst=bool(use_pst),
        netzbooster_variant=netzbooster,
        status=status,
        condition=cond,
        objective_eur=float(n.objective),
        total_redispatch_cost_eur=float(total_cost_h.sum()),
        up_redispatch_cost_eur=float(up_cost_h.sum()),
        down_redispatch_cost_eur=float(down_cost_h.sum()),
        curtailment_cost_eur=float(curt_cost_h.sum()),
        bess_degradation_cost_eur=float(deg_cost_h.sum()),
        bess_loss_cost_eur=float(loss_cost_h.sum()),
        up_redispatch_mwh=float(p_up_df.sum().sum()),
        down_redispatch_mwh=float(p_down_df.sum().sum()),
        curtailment_mwh=float(curt_df.sum().sum()),
        wind_curtailment_mwh=float(wind_curt_h.sum()),
        p_actual=p_actual,
        p_up=p_up_df,
        p_down=p_down_df,
        curt_res=curt_df,
        pst_angles_deg=pst_deg_df,
        bess_p_store_mw=bess_p_store,
        bess_p_dispatch_mw=bess_p_disp,
        bess_soc_mwh=bess_soc_mwh,
        bess_soc_pu=bess_soc_pu,
        dc_line_p0_mw=dc_line_p0,
        dc_trafo_p0_mw=dc_trafo_p0,
        dc_max_base_loading_pct=dc_max_base,
        dc_max_n1_loading_pct=dc_max_n1,
        bus_marginal_price=bus_mp,
        hourly_summary=hourly_summary,
    )


def select_netzbooster_candidates(
    grid: AlignedGrid,
    screen: PhysicalScreeningResult,
    scenario_b: SclopfScenarioResult,
    cfg: ProjectConfig,
    duration_h: float = 1.0,
) -> dict[str, NetzboosterVariant]:
    """Programmatically select 4 reproducible Netzbooster siting variants from bottleneck physics.

    1. sending_wind: Congested surplus-side bus (lowest nodal redispatch price / highest wind corridor).
    2. receiving_load: Congested deficit-side bus (highest nodal redispatch price / load center).
    3. dual_end: Virtual transmission line pairing 125 MW sending + 125 MW receiving.
    4. non_critical: Uncongested control bus with minimal branch loading and near-zero LMP sensitivity.
    """
    p_nom = float(cfg.netzbooster.p_nom_mw)
    buses_df = grid.buses
    lines_df = grid.lines

    # Nodal shadow prices from LP Scenario B (mean & peak hour)
    mean_lmp = scenario_b.bus_marginal_price.mean(axis=0).reindex(buses_df.index).fillna(0.0)
    pk = screen.peak_hour_idx if screen.peak_hour_idx in scenario_b.snapshots else int(scenario_b.snapshots[0])
    pk_lmp = scenario_b.bus_marginal_price.loc[pk].reindex(buses_df.index).fillna(0.0)

    # Identify buses adjacent to heavily loaded Stage 2 / Scenario B lines
    peak_ac_line = screen.ac_line_loading_pct.loc[pk]
    scb_dc_line = (
        scenario_b.dc_line_p0_mw.abs().div(lines_df["s_nom"] * scenario_b.s_max_pu, axis=1) * 100.0
    ).max(axis=0)
    max_incident_load = pd.Series(0.0, index=buses_df.index)
    for bname in buses_df.index:
        inc = lines_df.index[(lines_df["bus0"] == bname) | (lines_df["bus1"] == bname)]
        if len(inc):
            max_incident_load.loc[bname] = float(
                max(peak_ac_line.reindex(inc).max(), scb_dc_line.reindex(inc).max())
            )

    # 1. Sending-end wind corridor bus: North bus with lowest mean nodal price
    #    (strongest curtailment/down-redispatch relief), breaking ties by wind capacity
    send_score = pd.DataFrame(
        {
            "mean_lmp": mean_lmp,
            "pk_lmp": pk_lmp,
            "wind_mw": buses_df["wind_installed_mw"],
            "is_north": buses_df["region"] == "North",
            "max_inc_load": max_incident_load,
        },
        index=buses_df.index,
    )
    north_cands = send_score[send_score["is_north"] & (send_score["max_inc_load"] >= 80.0)]
    if north_cands.empty:
        north_cands = send_score[send_score["is_north"]]
    sending_bus = str(
        north_cands.sort_values(
            ["mean_lmp", "wind_mw", "pk_lmp", "max_inc_load"],
            ascending=[True, False, True, False],
        ).index[0]
    )

    # 2. Receiving-end load corridor bus: South load bus with highest mean nodal price
    recv_score = pd.DataFrame(
        {
            "mean_lmp": mean_lmp,
            "pk_lmp": pk_lmp,
            "base_load_mw": buses_df["base_load_mw"],
            "is_south": buses_df["region"] == "South",
            "max_inc_load": max_incident_load,
        },
        index=buses_df.index,
    ).drop(index=[sending_bus], errors="ignore")
    recv_cands = recv_score[recv_score["is_south"] & (recv_score["base_load_mw"] > 0.0)]
    if recv_cands.empty:
        recv_cands = recv_score
    receiving_bus = str(
        recv_cands.sort_values(
            ["mean_lmp", "pk_lmp", "base_load_mw"],
            ascending=[False, False, False],
        ).index[0]
    )

    # 4. Non-critical control bus: minimal LMP volatility/spread across all hours
    #    (avoids swinging bottlenecks whose positive & negative LMPs average near 0)
    bus_deg = pd.Series(0, index=buses_df.index, dtype=int)
    for bname in buses_df.index:
        bus_deg.loc[bname] = int(
            ((lines_df["bus0"] == bname) | (lines_df["bus1"] == bname)).sum()
        )
    lmp_df = scenario_b.bus_marginal_price.reindex(columns=buses_df.index).fillna(0.0)
    lmp_spread = lmp_df.max(axis=0) - lmp_df.min(axis=0)
    lmp_abs_max = lmp_df.abs().max(axis=0)
    ctrl_score = pd.DataFrame(
        {
            "lmp_spread": lmp_spread,
            "lmp_abs_max": lmp_abs_max,
            "max_inc_load": max_incident_load,
            "degree": bus_deg,
        },
        index=buses_df.index,
    ).drop(index=[sending_bus, receiving_bus], errors="ignore")
    ctrl_cands = ctrl_score[(ctrl_score["degree"] >= 2) & (ctrl_score["max_inc_load"] < 60.0)]
    if ctrl_cands.empty:
        ctrl_cands = ctrl_score[ctrl_score["degree"] >= 2]
    non_critical_bus = str(
        ctrl_cands.sort_values(
            ["lmp_spread", "lmp_abs_max", "max_inc_load"],
            ascending=[True, True, True],
        ).index[0]
    )

    half_p = p_nom / 2.0
    return {
        "sending_wind": NetzboosterVariant(
            site_id="sending_wind",
            label=f"Sending-End Wind Bus ({sending_bus})",
            sites=(NetzboosterSite(name="NB_Sending", bus=sending_bus, p_nom_mw=p_nom),),
            duration_h=float(duration_h),
        ),
        "receiving_load": NetzboosterVariant(
            site_id="receiving_load",
            label=f"Receiving-End Load Bus ({receiving_bus})",
            sites=(NetzboosterSite(name="NB_Receiving", bus=receiving_bus, p_nom_mw=p_nom),),
            duration_h=float(duration_h),
        ),
        "dual_end": NetzboosterVariant(
            site_id="dual_end",
            label=f"Dual-End Virtual Line ({sending_bus} + {receiving_bus})",
            sites=(
                NetzboosterSite(name="NB_Dual_Send", bus=sending_bus, p_nom_mw=half_p),
                NetzboosterSite(name="NB_Dual_Recv", bus=receiving_bus, p_nom_mw=half_p),
            ),
            duration_h=float(duration_h),
        ),
        "non_critical": NetzboosterVariant(
            site_id="non_critical",
            label=f"Non-Critical Control Bus ({non_critical_bus})",
            sites=(NetzboosterSite(name="NB_Control", bus=non_critical_bus, p_nom_mw=p_nom),),
            duration_h=float(duration_h),
        ),
    }
