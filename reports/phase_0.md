# Phase 0 Report — Environment, Dual Dependencies & Day-1 SimBench/PyPSA Smoke Verification

## 1. Environment & Dependency Isolation

- **Python**: `Python 3.11.17` (`/opt/homebrew/bin/python3.11`, via `uv 0.13.8` into `.venv`)
- **Package**: `de-grid==0.1.0` installed editable (`-e .`) from `src/de_grid/` under `MIT License` (`LICENSE`, Copyright 2026 Jiawen).
- **Web-only Runtime (`requirements.txt`)**: strictly isolated to Streamlit Cloud runtime packages:
  - `numpy==2.4.6`
  - `pandas==2.3.3`
  - `plotly==7.2.0`
  - `pyarrow==26.0.1`
  - `streamlit==1.68.0`
- **Full Pipeline Environment (`requirements-pipeline.txt`)**: adds offline modeling/optimization/test dependencies:
  - `simbench==1.6.3`
  - `pandapower==3.5.6`
  - `pypsa==1.2.4`
  - `linopy==0.10.1`
  - `highspy==1.16.1`
  - `scipy==1.17.1`
  - `pytest==9.2.0`
  - `pyyaml==6.0.5`

## 2. Day-1 SimBench EHV & PyPSA AC Power Flow Verification (`make smoke`)

Executed `.venv/bin/python -m de_grid.smoke_check`:

- **SimBench Grid Loaded**: `1-EHV-mixed--0-sw` (available natively in `simbench==1.6.3`)
  - Raw pandapower elements: `3,085` buses, `4,500` switches (`4,498` bus-bus, `2` closed line switches), `849` lines, `209` transformers, `338` `gen`, `225` `sgen`, `390` `load`, `7` `ext_grid`.
  - After `pypsa.Network.import_from_pandapower_net()` closed bus-switch amalgamation: **`571` buses, `849` lines, `209` transformers, `570` generators, `390` loads** (`0` isolated buses).
- **AC Power Flow Cross-Check (`pandapower.runpp()` vs `PyPSA n.lpf() -> n.pf(use_seed=True)`)**:
  - `pandapower.runpp(net, numba=False)`: `converged = True`.
  - `PyPSA` AC alignment fixes documented in `docs/DEVIATIONS.md` (`DEV-001`, `DEV-002`):
    - Passed `extra_line_data=True` and corrected `Line.s_nom = sqrt(3) * vn_kv * max_i_ka * parallel`.
    - Cleared unknown custom SimBench `std_type` (`Typ_x_380/220`) and populated per-`s_nom` transformer `r, x, g, b, s_nom, tap_ratio, tap_side` directly from `net.trafo` (without double `parallel` scaling on `r, x, g, b`).
    - Matched `Ext_grid 2..7` `p_set` to `pandapower` slack injections and seeded `v_mag_pu` to the median PV setpoint (`1.092 p.u.`) after `n.lpf()` (avoiding initial mismatch across `0.06 km`, `x_pu ~ 1e-7` substation jumpers).
  - `PyPSA n.pf(use_seed=True)`: `converged = True` (`5` iterations, residual error `1.92e-08`).
  - **Agreement against `pandapower.runpp()`**:
    - `max |ΔV_m| = 1.97e-11 p.u.`
    - `max |ΔP_from| = 7.84e-09 MW`

## 3. PyPSA 1.2.4 Native SCLOPF Feature Compatibility Matrix

Tested on 2-snapshot subsets (`["t0", "t1"]`) of the `571`-bus EHV network with `3` meshed N-1 line outages and `HiGHS 1.16.1`:

| Feature Combination | PyPSA 1.2.4 Status | Observed Result & Notes |
| :--- | :--- | :--- |
| `optimize_security_constrained(branch_outages=..., solver_name="highs")` + `StorageUnit` | Native PASS | `('ok', 'optimal')`; `0.07s` HiGHS solve (`P-D gap 8.99e-16`). Note: pass `include_objective_constant=False` inside `model_kwargs={...}` rather than top-level `**kwargs`. |
| `optimize_security_constrained(...)` + `committable=True` | Native PASS (MILP) | `('ok', 'optimal')`; emits `LinopySemanticsWarning` on `status.shift(snapshot=1)` in `pypsa/optimization/constraints.py:258`. Continuous marginal/ramping preferred for 168h LP tractability unless discrete UC is needed. |
| `Transformer` `phase_shift_min` / `phase_shift_max` | **Not native** (`False`) | `Transformer.phase_shift` is a static float in `PyPSA 1.2.4` and is omitted from `define_kirchhoff_voltage_constraints()`. |
| Native `linopy` KVL PST (`Transformer-phase_shift`) + `BODF` SCLOPF | Verified PASS | Added bounded `linopy` angle variable (`±15°` in rad) to PyPSA's native `Kirchhoff-Voltage-Law` using `n.cycle_matrix(apply_weights=False) * 1e5` plus `sub_network.calculate_BODF()` N-1 constraints (`('ok', 'optimal')`, `P-D gap 9.89e-16`, EHV `lpf()` parity `6.92e-10 MW`, and 3-bus non-zero `-0.7639°` PST test matching `lpf()`, `lpf_contingency()`, and `pf()`; zero custom PTDF/LODF matrices). |

## 4. Test & Isolation Verification

- `make smoke`: `SMOKE OK | code=1-EHV-mixed--0-sw buses=571 lines=849 trafos=209 | max_vm_diff=1.97e-11 max_p0_diff=7.84e-09 MW | ehv_pst_lpf_diff=6.92e-10 MW | sclopf_storage=ok sclopf_commit=ok pst_native=False pst_linopy_kvl_sclopf=ok`
- `make test` (`.venv/bin/python -m pytest -v tests/test_smoke_env.py`): `5 passed in 2.43s` (`test_core_imports`, `test_config_schema`, `test_requirements_isolation`, `test_highs_solver_with_pypsa`, `test_pst_linopy_kvl_sclopf_and_pf_parity`).
- `make check-app-env`: `requirements.txt clean: ['numpy', 'pandas', 'plotly', 'pyarrow', 'streamlit']`.
