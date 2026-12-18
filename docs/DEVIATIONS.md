# Engineering Deviations & Architecture Decision Log (`docs/DEVIATIONS.md`)

> Honest record of verified software/model findings, SimBench/PyPSA compatibility issues, and non-wheel engineering workarounds discovered during implementation.

---

## DEV-001: SimBench EHV Code Verification & Multi-Slack Topology Alignment (Phase 0)

- **Observation**: `simbench==1.6.3` provides `1-EHV-mixed--0-sw` directly (`3,085` raw buses, `4,500` switches: `4,498` bus-bus switches and `2` closed line switches). Calling `pypsa.Network.import_from_pandapower_net(net)` merges closed bus-bus switches into **`571` buses, `849` lines, `209` transformers, `570` generators (`338` `gen` + `225` `sgen` + `7` `ext_grid`), and `390` loads**, with `0` isolated buses and `0` dangling component references.
- **Slack discrepancy**: `pandapower` treats all `7` `ext_grid` border interconnections as fixed-angle Slack buses (`va_degree = 0°`), whereas `PyPSA` allows one Slack bus per connected synchronous sub-network (`EHV Ext_grid 1` at `EHV Bus 35`) and converts `Ext_grid 2..7` into `PV` generators (`p_set = 0` unless explicitly populated).
- **Decision / Alignment**: For Day-1 AC PF cross-validation (`smoke_check.py`), `Ext_grid 2..7` `p_set` values were matched to `pandapower`'s `res_ext_grid.p_mw`. For simulation stages (Tasks 2–3), `Ext_grid 2..7` will be represented cleanly as PV border units with explicit dispatch/bounds so `pandapower.runpp()` and `PyPSA n.pf()` share identical single-slack topology.

## DEV-002: PyPSA 1.2.4 `import_from_pandapower_net` Impedance, `s_nom`, `p_set`, and AC PF Seeding Fixes (Phase 0)

During Day-1 verification on `pypsa==1.2.4` and `pandapower==3.5.6`, three concrete issues were observed in `pypsa.Network.import_from_pandapower_net(net)`:

1. **Custom SimBench `std_type` names (`LineType_1..11`, `Typ_x_380/220`)**:
   - With default `extra_line_data=False`, `n.lpf()` fails with `ValueError: The type(s) LineType_1, ... do(es) not exist in n.c.line_types.static`.
   - With `extra_line_data=True`, `pypsa/network/io.py:2369` computes `s_nom = vn_kv * max_i_ka` **omitting `sqrt(3)` and `parallel`**, and `io.py:2386` skips transformer `r, x, g, b, s_nom` whenever `net.trafo.std_type.any()` is `True`.
   - **Fix**: Pass `extra_line_data=True`, set `lines.s_nom = sqrt(3) * vn_kv * max_i_ka * parallel`, clear `transformers.type = ""`, and populate `transformers` per-`s_nom` parameters (`r = vkr/100`, `x = sqrt((vk/100)^2 - r^2)`, `g = pfe_kw / (1000 * sn_mva)`, `b = -sqrt((i0/100)^2 - g^2)`, `s_nom = sn_mva * parallel`, `tap_ratio = 1.0`, `tap_side = 0`). Note that `io.py:2400` in PyPSA divides by `sn_mva` when `std_type` is absent, whereas `calculate_dependent_values()` (`power_flow.py:800`) divides by `s_nom` again — our formula follows `apply_transformer_types()` (`power_flow.py:533`) so `x_pu` is exact (`0.0003083 p.u.` on 1 MVA base).
2. **AC Newton-Raphson voltage seeding**:
   - SimBench EHV PV setpoints are `1.068–1.092 p.u.` (median `1.092 p.u.`) and the grid includes `0.06–0.11 km` substation jumper lines (`x_pu ~ 1e-7`). Because `n.lpf()` resets all `v_mag_pu` to `1.0`, a `0.092 p.u.` jump across `1e-7 p.u.` causes a ~600 GW initial reactive mismatch that diverges undamped `n.pf(use_seed=True)`.
   - **Fix**: Re-apply `Bus.v_mag_pu_set` after bus-switch amalgamation and initialize `v_mag_pu` to the median PV setpoint (`1.092 p.u.`) after `n.lpf()` before calling `n.pf(use_seed=True)`. Verified result: converges in `5` iterations (`error = 1.92e-08`), matching `pandapower.runpp()` to `max |ΔVm| = 1.97e-11 p.u.` and `max |ΔP_from| = 7.84e-09 MW`.
3. **Unintended `Generator-p_set` equality constraints in `n.optimize()`**:
   - `import_from_pandapower_net()` sets `Generator.p_set` to numeric floats (`0.0`–`742.0`), causing PyPSA's `n.optimize()` to enforce `p == p_set` on every generator.
   - **Fix**: Set `generators.static["p_set"] = np.nan` prior to optimization and assign solved `generators.dynamic.p` back to `p_set` only for subsequent `lpf()`/`pf()` checks.

## DEV-003: PyPSA 1.2.4 Native SCLOPF Compatibility (`StorageUnit`, `committable`, and PST `phase_shift`) (Phase 0)

- **`optimize_security_constrained(branch_outages=..., solver_name="highs")` + `StorageUnit`**: **Verified compatible natively** on a 2-snapshot EHV subset (`('ok', 'optimal')` in ~0.07s with `HiGHS 1.16.1`). Note `include_objective_constant=False` must be passed inside `model_kwargs={...}` rather than top-level `**kwargs` (which are forwarded directly to HiGHS options).
- **`optimize_security_constrained(...)` + `committable=True`**: **Verified compatible natively** (`('ok', 'optimal')` HiGHS MILP, emits `LinopySemanticsWarning` on `status.shift(snapshot=1)` in `pypsa/optimization/constraints.py:258`). For 168-hour multi-period fleet runs in Task 3, continuous Redispatch 2.0 marginal/ramping formulations remain preferable for LP tractability unless discrete commitment is explicitly required.
- **`phase_shift_min` / `phase_shift_max` on `Transformer`**: **Not natively implemented in `PyPSA 1.2.4`** (`"phase_shift_min" in n.components["Transformer"]["attrs"].index` is `False`; `Transformer.phase_shift` is a static float used in `lpf()`/`pf()`/`calculate_B_H()`, not a `linopy` optimization variable in `define_kirchhoff_voltage_constraints()`).
  - **Clean native workaround (zero custom PTDF/LODF matrices)**: Use PyPSA's `n.optimize.create_model()`, add a bounded `linopy` variable `Transformer-phase_shift` ($\alpha \in [-\frac{\pi}{12}, +\frac{\pi}{12}]\text{ rad}$) directly to PyPSA's native `Kirchhoff-Voltage-Law` cycle equation (`con_kvl.lhs + (alpha @ C_unweighted_pst) * 1e5 == 0`, using `n.cycle_matrix(apply_weights=False)`), and attach PyPSA's native `sub_network.calculate_BODF()` N-1 constraints before `n.optimize.solve_model(solver_name="highs")`. Verified on both a 3-bus analytical circuit (matching `n.lpf()` and `n.lpf_contingency()` to `<1e-12 MW` and `n.pf()` sign convention) and the full `571`-bus EHV network (`('ok', 'optimal')`).
