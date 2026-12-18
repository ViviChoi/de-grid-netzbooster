"""Stage 1 copper-plate economic clearing and Stage 2 physical AC & N-1 contingency screening."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import logging
import math
from typing import Any

import numpy as np
import pandas as pd

from de_grid.config import ProjectConfig
from de_grid.data.stress_week import StressWeekData
from de_grid.network.builder import AlignedGrid


logger = logging.getLogger(__name__)


@dataclass
class CopperPlateResult:
    """Result of Stage 1 unconstrained single-zone copper-plate market clearing."""

    snapshots: pd.Index
    p_market: pd.DataFrame
    p_max_mw: pd.DataFrame
    mcp_eur_mwh: pd.Series
    mcp_tier_eur_mwh: pd.Series
    total_cost_eur: pd.Series
    objective_eur: float
    power_balance_max_err_mw: float
    tie_breaker_step_eur_mwh: float
    hourly_summary: pd.DataFrame


@dataclass
class PhysicalScreeningResult:
    """Result of Stage 2 AC power flow and N-1 contingency screening under P_market."""

    snapshots: pd.Index
    s_max_pu: float
    ac_converged: pd.Series
    ac_line_loading_pct: pd.DataFrame
    ac_trafo_loading_pct: pd.DataFrame
    dc_line_loading_pct: pd.DataFrame
    bus_vm_pu: pd.DataFrame
    hourly_summary: pd.DataFrame
    peak_hour_idx: int
    n1_screening: pd.DataFrame
    top_critical_lines: tuple[str, ...]
    excluded_outages: pd.DataFrame


def compute_deterministic_marginal_costs(
    grid: AlignedGrid,
    tie_step_eur_mwh: float = 1e-5,
) -> pd.Series:
    """Return base marginal costs plus a tiny deterministic tie-breaker by generator name rank.

    Identical-cost thermal fleets (e.g., 38 EUR/MWh lignite, 62 EUR/MWh hard coal) create
    degenerate LP vertices in unconstrained copper-plate dispatch. Adding a tiny unique
    offset ordered deterministically by generator name ensures identical P_market(g, t)
    between 1-hour and 168-hour runs without altering merit order or true economic costs.
    """
    gen_idx = grid.network.c.generators.static.index
    base_costs = grid.generators_meta["marginal_cost"].reindex(gen_idx).astype(float)
    # Deterministic alphabetical rank invariant across snapshot subsets
    sorted_ranks = pd.Series(
        np.arange(len(gen_idx), dtype=float),
        index=pd.Index(sorted(gen_idx.astype(str))),
    ).reindex(gen_idx.astype(str))
    return base_costs + (sorted_ranks.to_numpy() + 1.0) * float(tie_step_eur_mwh)


def prepare_hourly_generator_bounds(
    grid: AlignedGrid,
    sw: StressWeekData,
    hour_indices: Sequence[int],
) -> tuple[pd.Series, pd.DataFrame]:
    """Return (static_p_nom, dynamic_p_max_pu) aligned to network generator index."""
    n_gens = grid.network.c.generators.static
    gen_idx = n_gens.index
    hours = pd.Index(hour_indices, name="snapshot")

    p_nom_static = grid.generators_meta["p_nom"].reindex(gen_idx).astype(float).copy()
    p_max_pu = pd.DataFrame(1.0, index=hours, columns=gen_idx, dtype=float)

    sgen_names = grid.generators_meta.index[grid.generators_meta["source_table"] == "sgen"]
    sgen_avail = sw.sgen_p_mw.iloc[list(hour_indices)][sgen_names].clip(lower=0.0).copy()
    sgen_avail.index = hours

    sgen_cap = np.maximum(
        p_nom_static.loc[sgen_names].to_numpy(dtype=float),
        sw.sgen_p_mw[sgen_names].clip(lower=0.0).max(axis=0).to_numpy(dtype=float),
    )
    sgen_cap = np.maximum(sgen_cap, 1.0)
    p_nom_static.loc[sgen_names] = sgen_cap
    p_max_pu.loc[:, sgen_names] = sgen_avail.div(sgen_cap, axis=1)

    return p_nom_static, p_max_pu


def _resolve_hour_indices(sw: StressWeekData, hour_indices: Sequence[int] | None) -> list[int]:
    if hour_indices is None:
        return list(range(len(sw.summary)))
    return [int(h) for h in hour_indices]


def solve_copper_plate(
    grid: AlignedGrid,
    sw: StressWeekData,
    cfg: ProjectConfig,
    hour_indices: Sequence[int] | None = None,
    tie_step_eur_mwh: float = 1e-5,
) -> CopperPlateResult:
    """Solve Stage 1 single-zone unconstrained copper-plate DC-OPF over selected hours."""
    hours_list = _resolve_hour_indices(sw, hour_indices)
    sns = pd.Index(hours_list, name="snapshot")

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

    eff_costs = compute_deterministic_marginal_costs(grid, tie_step_eur_mwh=tie_step_eur_mwh)
    n.c.generators.static["marginal_cost"] = eff_costs

    # Relax internal branch thermal limits to model single-zone copper-plate market
    n.c.lines.static["s_nom"] = 1e6
    n.c.transformers.static["s_nom"] = 1e6

    status, cond = n.optimize(
        snapshots=sns,
        solver_name="highs",
        include_objective_constant=False,
    )
    if (status, cond) != ("ok", "optimal"):
        raise RuntimeError(f"Stage 1 copper-plate optimization failed: {(status, cond)}")

    gen_idx = n.c.generators.static.index
    p_market = n.c.generators.dynamic.p.loc[sns, gen_idx].clip(lower=0.0).copy()
    p_max_mw = p_max_pu.mul(p_nom_static, axis=1).loc[sns, gen_idx]

    # Uniform nodal price in copper-plate clearing; extract mean & base tier of marginal unit
    bus_prices = n.c.buses.dynamic.marginal_price.loc[sns]
    mcp_eur_mwh = bus_prices.mean(axis=1).rename("mcp_eur_mwh")

    base_costs = grid.generators_meta["marginal_cost"].reindex(gen_idx).astype(float)
    mcp_tier = pd.Series(index=sns, dtype=float, name="mcp_tier_eur_mwh")
    for h in sns:
        p_h = p_market.loc[h]
        active = p_h[p_h > 1e-3].index
        mcp_tier.loc[h] = float(base_costs.loc[active].max()) if len(active) else 0.0

    total_cost_eur = p_market.mul(base_costs, axis=1).sum(axis=1)
    total_gen = p_market.sum(axis=1)
    total_load = load_p.sum(axis=1)
    balance_err = float((total_gen - total_load).abs().max())

    # Build hourly fuel breakdown
    fuel_groups = grid.generators_meta["fuel_group"].reindex(gen_idx)
    summary_data: dict[str, Any] = {
        "hour_idx": np.asarray(hours_list, dtype=int),
        "total_load_mw": total_load.to_numpy(dtype=float),
        "total_gen_mw": total_gen.to_numpy(dtype=float),
        "power_balance_err_mw": (total_gen - total_load).to_numpy(dtype=float),
        "mcp_eur_mwh": mcp_eur_mwh.to_numpy(dtype=float),
        "mcp_tier_eur_mwh": mcp_tier.to_numpy(dtype=float),
        "market_cost_eur": total_cost_eur.to_numpy(dtype=float),
    }
    for fg in ("wind", "solar", "hydro", "lignite", "hard_coal", "gas", "oil", "other", "slack"):
        fg_cols = fuel_groups.index[fuel_groups == fg]
        summary_data[f"{fg}_mw"] = (
            p_market[fg_cols].sum(axis=1).to_numpy(dtype=float)
            if len(fg_cols)
            else np.zeros(len(sns), dtype=float)
        )

    hourly_summary = pd.DataFrame(summary_data, index=sns)

    return CopperPlateResult(
        snapshots=sns,
        p_market=p_market,
        p_max_mw=p_max_mw,
        mcp_eur_mwh=mcp_eur_mwh,
        mcp_tier_eur_mwh=mcp_tier,
        total_cost_eur=total_cost_eur,
        objective_eur=float(n.objective),
        power_balance_max_err_mw=balance_err,
        tie_breaker_step_eur_mwh=float(tie_step_eur_mwh),
        hourly_summary=hourly_summary,
    )


def _compute_apparent_loading_pct(
    p0: pd.DataFrame,
    q0: pd.DataFrame,
    p1: pd.DataFrame,
    q1: pd.DataFrame,
    s_nom: pd.Series,
    s_max_pu: float,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Compute apparent MVA flow and percentage thermal loading max(|S0|, |S1|) / (s_nom * s_max_pu) * 100."""
    s0 = np.hypot(p0, q0)
    s1 = np.hypot(p1, q1)
    s_flow = np.maximum(s0, s1)
    limit = (s_nom * float(s_max_pu)).reindex(s_flow.columns)
    loading_pct = s_flow.div(limit, axis=1) * 100.0
    return s_flow, loading_pct


def _is_n1_feasible_for_outage(
    grid: AlignedGrid,
    sw: StressWeekData,
    check_hours: Sequence[int],
    outage_lines: Sequence[str],
    s_max_pu: float,
) -> bool:
    """Quick SCLOPF feasibility check with generators free in [0, P_max(t)] and no PST/BESS."""
    if not outage_lines:
        return True
    sns = pd.Index(list(check_hours), name="snapshot")
    n = grid.network.copy()
    n.set_snapshots(sns)
    load_idx = n.c.loads.static.index
    load_p = sw.load_p_mw.iloc[list(check_hours)].reindex(columns=load_idx).copy()
    load_p.index = sns
    n.c.loads.dynamic.p_set = load_p

    p_nom_static, p_max_pu = prepare_hourly_generator_bounds(grid, sw, check_hours)
    n.c.generators.static["p_nom"] = p_nom_static
    n.c.generators.static["p_min_pu"] = 0.0
    n.c.generators.static["p_set"] = np.nan
    n.c.generators.dynamic.p_max_pu = p_max_pu
    n.c.lines.static["s_max_pu"] = float(s_max_pu)
    n.c.transformers.static["s_max_pu"] = float(s_max_pu)

    status, cond = n.optimize.optimize_security_constrained(
        snapshots=sns,
        branch_outages=list(outage_lines),
        solver_name="highs",
        model_kwargs={"include_objective_constant": False},
        log_to_console=False,
    )
    return (status, cond) == ("ok", "optimal")


def screen_copper_plate_physics(
    grid: AlignedGrid,
    sw: StressWeekData,
    stage1: CopperPlateResult,
    cfg: ProjectConfig,
    s_max_pu: float | None = None,
    peak_hour_idx: int | None = None,
    top_n: int | None = None,
    verify_n1_ac: bool = True,
) -> PhysicalScreeningResult:
    """Feed Stage 1 P_market into the constrained EHV grid for AC PF & N-1 contingency screening."""
    eff_s_max_pu = float(cfg.margins.default_s_max_pu if s_max_pu is None else s_max_pu)
    eff_top_n = int(cfg.margins.top_n_contingencies if top_n is None else top_n)
    sns = stage1.snapshots

    if peak_hour_idx is None:
        pk = sw.peak_hour_idx if sw.peak_hour_idx in sns else int(sns[0])
    else:
        pk = int(peak_hour_idx)

    # 1. Run DC LPF and AC PF across all snapshots in stage1 with real branch limits
    n_phys = grid.network.copy()
    n_phys.set_snapshots(sns)
    load_idx = n_phys.c.loads.static.index
    load_p = sw.load_p_mw.iloc[list(sns)].reindex(columns=load_idx).copy()
    load_q = sw.load_q_mvar.iloc[list(sns)].reindex(columns=load_idx).copy()
    load_p.index = sns
    load_q.index = sns

    n_phys.c.loads.dynamic.p_set = load_p
    n_phys.c.loads.dynamic.q_set = load_q
    n_phys.c.generators.static["p_set"] = np.nan
    n_phys.c.generators.dynamic.p_set = stage1.p_market.reindex(
        index=sns, columns=n_phys.c.generators.static.index
    )

    n_phys.lpf(snapshots=sns)
    dc_line_p0 = n_phys.c.lines.dynamic.p0.loc[sns].copy()
    dc_line_loading_pct = (
        dc_line_p0.abs().div(n_phys.c.lines.static["s_nom"] * eff_s_max_pu, axis=1) * 100.0
    )

    # Seed AC NR voltage magnitude to median PV setpoint per DEV-002
    pv_v = n_phys.c.buses.static.loc[
        n_phys.c.buses.static["v_mag_pu_set"] != 1.0, "v_mag_pu_set"
    ]
    seed_vm = float(pv_v.median()) if not pv_v.empty else 1.0
    n_phys.c.buses.dynamic.v_mag_pu.loc[:, :] = seed_vm
    pf_res = n_phys.pf(snapshots=sns, use_seed=True)
    ac_converged = pf_res["converged"].all(axis=1).reindex(sns).astype(bool)

    line_s_flow, ac_line_loading_pct = _compute_apparent_loading_pct(
        n_phys.c.lines.dynamic.p0.loc[sns],
        n_phys.c.lines.dynamic.q0.loc[sns],
        n_phys.c.lines.dynamic.p1.loc[sns],
        n_phys.c.lines.dynamic.q1.loc[sns],
        n_phys.c.lines.static["s_nom"],
        eff_s_max_pu,
    )
    trafo_s_flow, ac_trafo_loading_pct = _compute_apparent_loading_pct(
        n_phys.c.transformers.dynamic.p0.loc[sns],
        n_phys.c.transformers.dynamic.q0.loc[sns],
        n_phys.c.transformers.dynamic.p1.loc[sns],
        n_phys.c.transformers.dynamic.q1.loc[sns],
        n_phys.c.transformers.static["s_nom"],
        eff_s_max_pu,
    )
    bus_vm_pu = n_phys.c.buses.dynamic.v_mag_pu.loc[sns].copy()

    line_limit = (n_phys.c.lines.static["s_nom"] * eff_s_max_pu).reindex(line_s_flow.columns)
    trafo_limit = (n_phys.c.transformers.static["s_nom"] * eff_s_max_pu).reindex(
        trafo_s_flow.columns
    )
    excess_line_mva = (line_s_flow.sub(line_limit, axis=1)).clip(lower=0.0).sum(axis=1)
    excess_trafo_mva = (trafo_s_flow.sub(trafo_limit, axis=1)).clip(lower=0.0).sum(axis=1)

    hourly_summary = pd.DataFrame(
        {
            "hour_idx": np.asarray(sns, dtype=int),
            "ac_converged": ac_converged.to_numpy(dtype=bool),
            "overloaded_line_count": (ac_line_loading_pct > 100.0).sum(axis=1).to_numpy(dtype=int),
            "overloaded_trafo_count": (ac_trafo_loading_pct > 100.0).sum(axis=1).to_numpy(dtype=int),
            "max_line_loading_pct": ac_line_loading_pct.max(axis=1).to_numpy(dtype=float),
            "max_trafo_loading_pct": ac_trafo_loading_pct.max(axis=1).to_numpy(dtype=float),
            "max_loading_pct": np.maximum(
                ac_line_loading_pct.max(axis=1).to_numpy(dtype=float),
                ac_trafo_loading_pct.max(axis=1).to_numpy(dtype=float),
            ),
            "overloaded_mva_h": (excess_line_mva + excess_trafo_mva).to_numpy(dtype=float),
            "dc_max_loading_pct": dc_line_loading_pct.max(axis=1).to_numpy(dtype=float),
            "v_min_pu": bus_vm_pu.min(axis=1).to_numpy(dtype=float),
            "v_max_pu": bus_vm_pu.max(axis=1).to_numpy(dtype=float),
        },
        index=sns,
    )

    # 2. Peak-hour N-1 contingency sweep over all non-radial (meshed) lines
    excluded_records: list[dict[str, str]] = []
    radial_lines = grid.lines.index[~grid.lines["is_meshed"]].astype(str).tolist()
    for lname in radial_lines:
        excluded_records.append(
            {"line_name": lname, "reason": "radial_bridge_islands_bus"}
        )

    meshed_lines = grid.lines.index[grid.lines["is_meshed"]].astype(str).tolist()
    n_pk = grid.network.copy()
    n_pk.set_snapshots([pk])
    n_pk.c.loads.dynamic.p_set = load_p.loc[[pk]]
    n_pk.c.generators.static["p_set"] = stage1.p_market.loc[pk].reindex(
        n_pk.c.generators.static.index
    )

    cont_p0 = n_pk.lpf_contingency(snapshots=pk, branch_outages=meshed_lines)
    line_snom = n_pk.c.lines.static["s_nom"] * eff_s_max_pu
    trafo_snom = n_pk.c.transformers.static["s_nom"] * eff_s_max_pu
    branch_snom = pd.concat(
        {
            "Line": line_snom,
            "Transformer": trafo_snom,
        },
        names=["component", "name"],
    ).reindex(cont_p0.index)

    screening_rows: list[dict[str, Any]] = []
    for lname in meshed_lines:
        col_key = ("Line", lname)
        post_flows = cont_p0[col_key].abs()
        post_loading = (post_flows / branch_snom) * 100.0
        # Zero out the outaged line itself (BODF diagonal = -1 gives 0, guard explicitly)
        post_loading.loc[col_key] = 0.0
        post_excess = (post_flows - branch_snom).clip(lower=0.0)
        post_excess.loc[col_key] = 0.0

        worst_branch = post_loading.idxmax()
        lmeta = grid.lines.loc[lname]
        screening_rows.append(
            {
                "outage_line": lname,
                "bus0": str(lmeta["bus0"]),
                "bus1": str(lmeta["bus1"]),
                "corridor_type": str(lmeta["corridor_type"]),
                "s_nom_mva": float(lmeta["s_nom"]),
                "base_dc_loading_pct": float(dc_line_loading_pct.loc[pk, lname]),
                "base_ac_loading_pct": float(ac_line_loading_pct.loc[pk, lname]),
                "dc_max_loading_pct": float(post_loading.max()),
                "dc_overload_count": int((post_loading > 100.0).sum()),
                "dc_excess_mw": float(post_excess.sum()),
                "worst_branch": f"{worst_branch[0]}:{worst_branch[1]}",
            }
        )

    n1_df = (
        pd.DataFrame(screening_rows)
        .sort_values(["dc_max_loading_pct", "dc_excess_mw"], ascending=[False, False])
        .reset_index(drop=True)
    )

    # 3. Screen top candidates for SCLOPF feasibility under tight_s_max_pu (0.95)
    # Test both peak wind hour and peak total load hour across the selected slice.
    # Fast path: test top-N batch jointly in 1 LP call; fall back to per-candidate screening only if infeasible.
    peak_load_hour = int(load_p.sum(axis=1).idxmax())
    feas_hours = sorted({pk, peak_load_hour})

    top_candidates = n1_df["outage_line"].astype(str).head(eff_top_n).tolist()
    selected: list[str] = []
    feas_col: dict[str, bool] = {}

    if top_candidates and _is_n1_feasible_for_outage(
        grid=grid,
        sw=sw,
        check_hours=feas_hours,
        outage_lines=top_candidates,
        s_max_pu=cfg.margins.tight_s_max_pu,
    ):
        selected = list(top_candidates)
        feas_col = {cand: True for cand in top_candidates}
    else:
        for _, row in n1_df.iterrows():
            if len(selected) >= eff_top_n:
                break
            cand = str(row["outage_line"])
            joint_ok = _is_n1_feasible_for_outage(
                grid=grid,
                sw=sw,
                check_hours=feas_hours,
                outage_lines=[*selected, cand],
                s_max_pu=cfg.margins.tight_s_max_pu,
            )
            if joint_ok:
                selected.append(cand)
                feas_col[cand] = True
            else:
                feas_col[cand] = False
                excluded_records.append(
                    {
                        "line_name": cand,
                        "reason": "infeasible_pocket_n1_under_tight_margin",
                    }
                )
                logger.warning(
                    "Excluded N-1 candidate '%s' from Top-%d critical outages (infeasible pocket at s_max_pu=%.2f)",
                    cand,
                    eff_top_n,
                    cfg.margins.tight_s_max_pu,
                )

    n1_df["sclopf_feasible_tight"] = n1_df["outage_line"].map(feas_col)
    n1_df["selected_top_n"] = n1_df["outage_line"].isin(selected)

    # 4. Run full AC PF for the Top-N selected outages at peak hour under Copper-Plate P_market
    ac_n1_conv: dict[str, bool] = {}
    ac_n1_max_load: dict[str, float] = {}
    if verify_n1_ac and selected:
        for lname in selected:
            n_out = grid.network.copy()
            n_out.set_snapshots([pk])
            n_out.c.loads.dynamic.p_set = load_p.loc[[pk]]
            n_out.c.loads.dynamic.q_set = load_q.loc[[pk]]
            n_out.c.generators.static["p_set"] = stage1.p_market.loc[pk].reindex(
                n_out.c.generators.static.index
            )
            n_out.c.lines.static.loc[lname, "active"] = False
            try:
                n_out.lpf(snapshots=[pk])
                n_out.c.buses.dynamic.v_mag_pu.loc[:, :] = seed_vm
                out_res = n_out.pf(snapshots=[pk], use_seed=True)
                conv = bool(out_res["converged"].all().all())
            except Exception:
                conv = False
            ac_n1_conv[lname] = conv
            if conv:
                active_lines = n_out.c.lines.static.index[n_out.c.lines.static["active"]]
                _, l_pct = _compute_apparent_loading_pct(
                    n_out.c.lines.dynamic.p0.loc[[pk], active_lines],
                    n_out.c.lines.dynamic.q0.loc[[pk], active_lines],
                    n_out.c.lines.dynamic.p1.loc[[pk], active_lines],
                    n_out.c.lines.dynamic.q1.loc[[pk], active_lines],
                    n_out.c.lines.static.loc[active_lines, "s_nom"],
                    eff_s_max_pu,
                )
                _, t_pct = _compute_apparent_loading_pct(
                    n_out.c.transformers.dynamic.p0.loc[[pk]],
                    n_out.c.transformers.dynamic.q0.loc[[pk]],
                    n_out.c.transformers.dynamic.p1.loc[[pk]],
                    n_out.c.transformers.dynamic.q1.loc[[pk]],
                    n_out.c.transformers.static["s_nom"],
                    eff_s_max_pu,
                )
                ac_n1_max_load[lname] = float(max(l_pct.max().max(), t_pct.max().max()))
            else:
                ac_n1_max_load[lname] = math.nan

    n1_df["ac_converged"] = n1_df["outage_line"].map(ac_n1_conv)
    n1_df["ac_max_loading_pct"] = n1_df["outage_line"].map(ac_n1_max_load)

    excluded_df = pd.DataFrame(excluded_records, columns=["line_name", "reason"])

    return PhysicalScreeningResult(
        snapshots=sns,
        s_max_pu=eff_s_max_pu,
        ac_converged=ac_converged,
        ac_line_loading_pct=ac_line_loading_pct,
        ac_trafo_loading_pct=ac_trafo_loading_pct,
        dc_line_loading_pct=dc_line_loading_pct,
        bus_vm_pu=bus_vm_pu,
        hourly_summary=hourly_summary,
        peak_hour_idx=pk,
        n1_screening=n1_df,
        top_critical_lines=tuple(selected),
        excluded_outages=excluded_df,
    )
