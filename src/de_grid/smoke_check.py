"""Day-1 verification: SimBench EHV, pandapower PF, PyPSA PF, and SCLOPF checks."""
import math
import numpy as np
import pandas as pd
import pandapower as pp
import pypsa
import simbench as sb
import xarray as xr


def solve_sclopf_with_pst(
    n: pypsa.Network,
    pst_names: pd.Index,
    outage_lines: list[str],
    max_deg: float = 15.0,
) -> tuple[tuple[str, str], pd.Series]:
    """Solve PyPSA DC-SCLOPF with endogenous PST angles (radians in KVL -> degrees)."""
    m = n.optimize.create_model(include_objective_constant=False)
    C_unw = n.cycle_matrix(apply_weights=False)
    max_rad = np.deg2rad(max_deg)
    alpha = m.add_variables(
        lower=-max_rad,
        upper=max_rad,
        coords=[n.snapshots, pst_names],
        name="Transformer-phase_shift",
    )
    if not C_unw.empty and "Transformer" in C_unw.index.unique("type"):
        C_pst = xr.DataArray(C_unw.loc["Transformer"].reindex(pst_names, fill_value=0.0))
        con_kvl = m.constraints["Kirchhoff-Voltage-Law"]
        new_lhs = con_kvl.lhs + (alpha @ C_pst) * 1e5
        m.remove_constraints("Kirchhoff-Voltage-Law")
        m.add_constraints(new_lhs == 0, name="Kirchhoff-Voltage-Law")

    if outage_lines:
        for sub in n.c.sub_networks.static.obj:
            branches_i = sub.branches_i()
            outages = branches_i.intersection(pd.MultiIndex.from_product([("Line",), outage_lines]))
            if outages.empty:
                continue
            sub.calculate_BODF()
            BODF = pd.DataFrame(sub.BODF, index=branches_i, columns=branches_i)[outages]
            c_outs = outages.get_loc_level("Line")[1]
            flow_out = m.variables["Line-s"].loc[:, c_outs].rename({"name": "Line-outage"})
            for c_aff in branches_i.unique(0):
                added = flow_out * xr.DataArray(BODF.loc[c_aff, "Line"], dims=[c_aff, "Line-outage"])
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
    res = n.optimize.solve_model(solver_name="highs")
    pst_deg = pd.Series(
        np.rad2deg(alpha.solution.isel(snapshot=0).values),
        index=pst_names,
    )
    return res, pst_deg


def main() -> None:
    codes = sb.collect_all_simbench_codes()
    code = "1-EHV-mixed--0-sw" if "1-EHV-mixed--0-sw" in codes else next(c for c in codes if "EHV" in c and "no_sw" not in c)
    net = sb.get_simbench_net(code)
    pp.runpp(net, numba=False)
    assert net.converged, "pandapower.runpp failed to converge"

    n = pypsa.Network()
    n.import_from_pandapower_net(net, extra_line_data=True)
    n.c.lines.static["s_nom"] = net.bus.vn_kv.loc[net.line.from_bus].values * net.line.max_i_ka.values * math.sqrt(3) * net.line.parallel.values
    z, r = net.trafo.vk_percent.values / 100.0, net.trafo.vkr_percent.values / 100.0
    g = net.trafo.pfe_kw.values / (1000.0 * net.trafo.sn_mva.values)
    tdf = n.c.transformers.static
    tdf["type"], tdf["s_nom"] = "", net.trafo.sn_mva.values * net.trafo.parallel.values
    tdf["r"], tdf["x"] = r, np.sqrt(np.maximum(z**2 - r**2, 0.0))
    tdf["g"], tdf["b"] = g, -np.sqrt(np.maximum((net.trafo.i0_percent.values / 100.0)**2 - g**2, 0.0))
    tdf["phase_shift"] = net.trafo.shift_degree.values
    has_tap = net.trafo["tap_changer_type"].notna().values if "tap_changer_type" in net.trafo else np.zeros(len(net.trafo), dtype=bool)
    tap_delta = np.where(has_tap, (net.trafo.tap_pos.fillna(0.0) - net.trafo.tap_neutral.fillna(0.0)) * (net.trafo.tap_step_percent.fillna(0.0) / 100.0), 0.0)
    nom_ratio = (net.trafo.vn_hv_kv.values / net.bus.vn_kv.loc[net.trafo.hv_bus].values) / (net.trafo.vn_lv_kv.values / net.bus.vn_kv.loc[net.trafo.lv_bus].values)
    tdf["tap_ratio"] = nom_ratio * (1.0 + tap_delta)
    tdf["tap_side"] = np.where(net.trafo.tap_side.fillna("hv").values == "lv", 1, 0)
    for tbl in (net.gen, net.ext_grid):
        for _, row in tbl.iterrows():
            n.c.buses.static.loc[n.c.generators.static.loc[row["name"], "bus"], "v_mag_pu_set"] = row["vm_pu"]
    for idx, row in net.ext_grid.iloc[1:].iterrows():
        n.c.generators.static.loc[row["name"], "p_set"] = net.res_ext_grid.loc[idx, "p_mw"]
    n.lpf()
    n.c.buses.dynamic.v_mag_pu.loc[:, :] = float(n.c.buses.static.loc[n.c.buses.static["v_mag_pu_set"] != 1.0, "v_mag_pu_set"].median())
    pf_res = n.pf(use_seed=True)
    assert bool(pf_res["converged"].all().all()), "PyPSA AC PF failed to converge"
    pp_vm = pd.Series(net.res_bus["vm_pu"].values, index=net.bus["name"]).loc[n.c.buses.static.index]
    vm_diff = float((n.c.buses.dynamic.v_mag_pu.iloc[0] - pp_vm).abs().max())
    p0_diff = float((n.c.lines.dynamic.p0.iloc[0] - pd.Series(net.res_line.p_from_mw.values, index=net.line.name)).abs().max())
    assert vm_diff < 1e-6, f"Bus voltage parity failed: {vm_diff:.2e} p.u."
    assert p0_diff < 1e-3, f"Line flow parity failed: {p0_diff:.2e} MW"

    prof = sb.get_absolute_values(net, profiles_instead_of_study_cases=True)
    n_opt = n.copy()
    n_opt.set_snapshots(["t0", "t1"])
    load_t0 = pd.Series(prof[("load", "p_mw")].loc[0, net.load.index].values, index=net.load["name"]).reindex(n_opt.c.loads.static.index)
    n_opt.c.loads.dynamic.p_set = pd.DataFrame([load_t0.values, load_t0.values * 1.05], index=n_opt.snapshots, columns=n_opt.c.loads.static.index)
    for col, val in [("p_nom", 2000.0), ("p_min_pu", 0.0), ("marginal_cost", 50.0), ("p_set", np.nan)]:
        n_opt.c.generators.static[col] = val
    n_opt.c.generators.static.loc[net.sgen["name"].values, "p_nom"] = prof[("sgen", "p_mw")].loc[0, net.sgen.index].clip(lower=0.0).values
    n_opt.c.generators.static.loc[net.sgen["name"].values, "marginal_cost"] = 0.0
    n_opt.c.generators.static.loc["EHV Ext_grid 1", ["p_nom", "marginal_cost"]] = [5000.0, 200.0]
    n_opt.add("StorageUnit", "NB_Smoke", bus=n_opt.c.buses.static.index[0], p_nom=250.0, max_hours=1.0, efficiency_store=0.922, efficiency_dispatch=0.922, cyclic_state_of_charge=True)
    n_opt.determine_network_topology()
    sub0 = n_opt.c.sub_networks.static.obj.iloc[0]
    sub0.calculate_PTDF()
    meshed = [b[1] for b, d in zip(sub0.branches_i(), np.diag(sub0.PTDF * sub0.K)) if b[0] == "Line" and d < 0.99][:3]
    kw = {"solver_name": "highs", "model_kwargs": {"include_objective_constant": False}}
    assert n_opt.optimize.optimize_security_constrained(branch_outages=meshed, **kw) == ("ok", "optimal")
    n_opt.model.solver_model = None
    n_com = n_opt.copy()
    n_com.c.generators.static.loc[net.gen["name"].iloc[0], ["committable", "p_min_pu", "start_up_cost"]] = [True, 0.3, 5000.0]
    assert n_com.optimize.optimize_security_constrained(branch_outages=meshed[:1], **kw) == ("ok", "optimal")

    n_pst = n_opt.copy()
    C_unw = n_pst.cycle_matrix(apply_weights=False)
    pst_idx = C_unw.loc["Transformer"].index[C_unw.loc["Transformer"].abs().sum(axis=1) > 0][:3]
    res_pst, pst_deg = solve_sclopf_with_pst(n_pst, pst_idx, meshed, max_deg=15.0)
    assert res_pst == ("ok", "optimal")
    n_pst.model.solver_model = None
    n_ver = n_pst.copy()
    n_ver.set_snapshots(["t0"])
    n_ver.c.transformers.static.loc[pst_idx, "phase_shift"] = pst_deg.values
    n_ver.c.generators.static["p_set"] = n_pst.c.generators.dynamic.p.loc["t0"].values
    n_ver.c.storage_units.static["p_set"] = n_pst.c.storage_units.dynamic.p.loc["t0"].values
    n_ver.lpf()
    ehv_lpf_diff = float((n_ver.c.lines.dynamic.p0.loc["t0"] - n_pst.c.lines.dynamic.p0.loc["t0"]).abs().max())
    assert ehv_lpf_diff < 1e-6, f"EHV PST LPF mismatch: {ehv_lpf_diff:.2e} MW"
    pst_native = "phase_shift_min" in n_opt.components["Transformer"]["attrs"].index
    print(f"SMOKE OK | code={code} buses={len(n.c.buses.static)} lines={len(n.c.lines.static)} trafos={len(n.c.transformers.static)} | max_vm_diff={vm_diff:.2e} max_p0_diff={p0_diff:.2e} MW | ehv_pst_lpf_diff={ehv_lpf_diff:.2e} MW | sclopf_storage=ok sclopf_commit=ok pst_native={pst_native} pst_linopy_kvl_sclopf=ok")


if __name__ == "__main__":
    main()
