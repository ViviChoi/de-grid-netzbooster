# Phase 1 Report — SimBench EHV Topology Audit, Regionalization & 168h Stress Week

## 1. EHV Grid Scale & Topology Audit (`1-EHV-mixed--0-sw`)

- **SimBench Dataset**: `1-EHV-mixed--0-sw` (`simbench==1.6.3`, `pandapower==3.5.6`, `pypsa==1.2.4`)
- **Raw pandapower Elements**: `3,085` buses, `4,500` switches (`2,514` closed bus-bus switches merging substation busbars), `849` lines, `209` transformers, `338` `gen`, `225` `sgen`, `7` `ext_grid`, `390` loads.
- **Merged PyPSA Synchronous Grid (`0` isolated buses)**:
  - **Buses**: `571` (`279` at `380 kV`, `292` at `220 kV`)
  - **Lines**: `849` (`371` at `380 kV`, `478` at `220 kV`; `759` meshed / `90` radial bridges)
  - **Transformers**: `209` (`380/220 kV`, `600 MVA` each)
  - **Generators**: `570` (`338` thermal/border `gen`, `225` RES/CHP `sgen`, `7` border `ext_grid` with `EHV Ext_grid 1` as Slack)
  - **Loads**: `390`
- **Coordinates Extracted from GeoJSON (`net.bus["geo"]`)**: `lon ∈ [5.9185°, 15.1150°]`, `lat ∈ [47.1426°, 55.0370°]` (`0` NaNs across all `571` buses and `849` line endpoints).

## 2. North–South Regionalization & Installed Generation Mix (`split_lat = 51.0°N`)

- **North (`lat >= 51.0°N`)**: `307` buses, `464` internal lines, `9,139.35 MW` installed wind (`97.6%` of total EHV wind; `5,726.77 MVA` offshore + `3,412.58 MVA` onshore), `17,666.80 MW` lignite.
- **South (`lat < 51.0°N`)**: `264` buses, `359` internal lines, `221.08 MW` wind (`2.4%`), `1,423.98 MW` run-of-river hydro (`100%`), `17,227.11 MW` mean stress-week load (`55.4%` of total load).
- **North–South Cross-Border Lines**: `26` direct boundary lines crossing `51.0°N`.

| Fuel Group | North (MW) | South (MW) | Total (MW) | Unit Count | Marginal Cost (€/MWh) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `wind` | 9,139.35 | 221.08 | 9,360.43 | 140 | 0.0 |
| `solar` | 399.25 | 81.72 | 480.97 | 21 | 0.0 |
| `hydro` | 0.00 | 1,423.98 | 1,423.98 | 43 | 0.0 |
| `lignite` | 17,666.80 | 2,061.60 | 19,728.40 | 45 | 38.0 |
| `hard_coal` | 12,849.80 | 8,101.60 | 20,951.40 | 65 | 62.0 |
| `gas` | 10,112.10 | 9,553.10 | 19,665.20 | 138 | 88.0 |
| `oil` | 1,497.00 | 2,131.60 | 3,628.60 | 39 | 145.0 |
| `other` (`biomass`/`waste`/`mixed`/`imp`) | 9,990.96 | 10,860.36 | 20,851.31 | 72 | 95.0 |
| **Total Non-Slack Capacity** | **61,655.26** | **34,435.04** | **96,090.29** | **563** | — |
| `slack` (`7` border `ext_grid`) | — | — | 35,000.00 | 7 | 300.0 |

*(Redispatch 2.0 parameters in `config.yaml`: upward `120.0 €/MWh`, downward `25.0 €/MWh`, RES/wind curtailment `60.0 €/MWh`.)*

## 3. PST Portfolio (`[-15.0°, +15.0°]`)

Three cycle-participating `600 MVA` `380/220 kV` corridor transformers at distinct substations were configured as controllable PSTs:

| PST Name | Bus 0 (`380 kV`) | Bus 1 (`220 kV`) | Coordinates (`lat, lon`) | Region | `s_nom` (MVA) | Bounds (deg) |
| :--- | :--- | :--- | :--- | :--- | ---: | :--- |
| `EHV Trafo 93` | `EHV Bus 207` | `EHV Bus 1605` | `53.3323°N, 8.0541°E` | North | 600.0 | `[-15.0, +15.0]` |
| `EHV Trafo 79` | `EHV Bus 177` | `EHV Bus 1559` | `51.0089°N, 6.7022°E` | North | 600.0 | `[-15.0, +15.0]` |
| `EHV Trafo 35` | `EHV Bus 71` | `EHV Bus 1495` | `49.0090°N, 8.3133°E` | South | 600.0 | `[-15.0, +15.0]` |

## 4. 168-Hour Congestion Stress Week & Scaling Check (`wind_scale = 1.0`, `load_scale = 1.0`)

- **Selected Contiguous Window**: SimBench hourly indices **`2855..3022`** (`15`-min `start_step = 11420`; **`2016-04-29 00:00` → `2016-05-05 23:00`**, `168` contiguous hours, `0` NaNs).
  - Ranked `#1` by `wind_to_load_ratio` (`mean = 0.2004`) among all `502` feasible 168h windows respecting the `EHV Line 170` radial pocket capacity limit under `s_max_pu = 0.95` (see `docs/DEVIATIONS.md`, `DEV-005`).
- **Stress Week Hourly Statistics**:
  - **Total Load**: min `21,656.43 MW`, mean `31,101.70 MW`, max `38,948.99 MW` (`North` mean `13,874.59 MW` vs `South` mean `17,227.11 MW`).
  - **Total Wind (`sgen`)**: min `3,060.46 MW`, mean `6,084.69 MW` (`1,285.97 MW` onshore + `4,798.72 MW` offshore), max **`8,067.11 MW`**.
  - **Total `sgen` (RES + CHP)**: min `3,858.66 MW`, mean `7,210.92 MW`, max `9,862.60 MW`.
- **Peak Wind Hour (`hour_idx = 96`, `simbench_hour = 2951`, `2016-05-03 00:00`)**:
  - Total Load: `26,928.34 MW` (`North` `11,864.32 MW`, `South` `15,064.02 MW`).
  - Total Wind: `8,067.11 MW` (`North` `7,905.36 MW`, `South` `161.75 MW`; `2,824.25 MW` onshore + `5,242.86 MW` offshore; wind/load = `29.96%`).
  - **Scaling Factor Decision**: With `wind_scale = 1.0` and `load_scale = 1.0`, unconstrained copper-plate DC-OPF (`709,997.94 €/h`) triggers **`17` overloaded lines (up to `350.06%`)** and **`2` overloaded transformers (up to `122.95%`)** in DC LPF on the peak hour alone (and `168/168` overloaded hours across the week). Therefore, no artificial wind/load scaling (`1.0x`) was applied.
- **Peak Hour AC Power Flow Convergence & Parity**:
  - `pandapower.runpp()` (single-slack aligned): `converged = True`, max AC line loading `331.13%` (`16` lines `> 100%`).
  - `PyPSA n.pf(use_seed=True)`: `converged = True`, voltage range `[1.0246, 1.1292] p.u.`, agreement vs `pandapower.runpp()`: `max |ΔV_m| = 6.55e-14 p.u.`, `max |ΔP0| = 1.87e-09 MW`.

## 5. Exported Artifacts (`data/processed/`, `128.4 KB` total)

- `data/processed/topology_buses.parquet` (`27,710` bytes, `(571, 14)`, `0` nulls)
- `data/processed/topology_lines.parquet` (`67,097` bytes, `(849, 18)`, `0` nulls)
- `data/processed/stress_week_inputs.parquet` (`36,646` bytes, `(168, 20)`, `0` nulls)
