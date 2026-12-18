# Phase 2 Report — Copper-Plate Market Clearing & Physical Overload / N-1 Diagnostics

## 1. Stage 1: Single-Zone Copper-Plate Economic Clearing (`168h`)

Executed `solve_copper_plate(grid, sw, cfg)` across the `168`-hour high-wind stress week (`hours 2855..3022`, `2016-04-29 00:00` to `2016-05-05 23:00`, `wind_scale = 1.0`, `load_scale = 1.0`) with all internal branch thermal limits relaxed (`s_nom = 1e6`) and deterministic merit-order tie-breaking (`1e-5 €/MWh`, `DEV-006`):

- **Solver Status**: `168/168` hours optimal (`HiGHS 1.16.1`, `0` failed snapshots).
- **Power Balance Accuracy**: `max |∑P_gen(t) − ∑P_load(t)| = 4.73e-10 MW` (`< 1e-3 MW` gate).
- **1h vs 168h Determinism**: Peak-hour dispatch `P_market(g, pk)` agrees within `< 1e-4 MW`.
- **Total 168h Wholesale Market Cost**: **`€179,337,864.91`** (`€709,997.94` at peak wind hour `hour_idx = 96`).
- **Market Clearing Price (`MCP`) Distribution**:
  - `38.00 €/MWh` (Lignite marginal): `31` hours (`18.5%`)
  - `62.00 €/MWh` (Hard Coal marginal): `137` hours (`81.5%`)
  - Mean marginal tier across 168h: **`57.57 €/MWh`** (effective `57.5739 €/MWh` with tie-breaker).

| Fuel Group | 168h Energy Supplied (GWh) | Share (%) | Peak Wind Hour `96` (MW) | Marginal Cost (€/MWh) |
| :--- | ---: | ---: | ---: | ---: |
| `lignite` | 3,239.36 | 62.00 | 18,684.16 | 38.0 |
| `wind` | 1,022.23 | 19.56 | 8,067.11 | 0.0 |
| `hard_coal` | 907.13 | 17.36 | 0.00 | 62.0 |
| `hydro` (run-of-river) | 47.19 | 0.90 | 177.08 | 0.0 |
| `solar` | 9.17 | 0.18 | 0.00 | 0.0 |
| `gas` / `oil` / `other` / `slack` | 0.00 | 0.00 | 0.00 | 88.0–300.0 |
| **Total Cleared Supply** | **5,225.09** | **100.00** | **26,928.34** | — |

*(Zero wind or RES curtailment occurs in the unconstrained copper-plate market.)*

---

## 2. Stage 2: Physical Overload & N-1 Contingency Diagnostics (`P_market`)

Feeding the exact copper-plate dispatch `P_market(g, t)` back into the constrained `571`-bus EHV grid via full AC Newton-Raphson power flow (`n.lpf()` -> seeded `n.pf(use_seed=True)`) and peak-hour N-1 contingency screening (`n.lpf_contingency()` + AC N-1 verification):

- **AC Power Flow Convergence**: **`168/168` hours (`100.0%`)** converged cleanly.
- **Thermal Overload Incidence (`N-0`)**:
  - **Overloaded Hours**: **`168 / 168` (`100.0%`)** — natural `1.0x` SimBench profiles exhibit persistent structural congestion every single hour of the week.
  - **Peak Simultaneous Overloaded Lines**: up to **`47`** lines in a single hour (`21` lines + `2` transformers overloaded at peak wind hour `96`).
  - **Peak N-0 Line Loading**: **`361.05%` AC** (`356.86%` DC) at `hour_idx = 14`; **`354.56%` AC** (`350.21%` DC) on `EHV Line 825` at peak wind hour `96`.
  - **Peak N-0 Transformer Loading**: **`158.71%` AC** at `hour_idx = 85` (`139.11%` AC at hour `96`).
  - **Cumulative 168h Overload Excess**: **`2,014,258.78 MVA·h`** (`9,280.34 MVA·h` at peak wind hour `96`).
  - **Bus Voltage Range (`N-0`)**: `[0.9802, 1.1335] p.u.` across 168h (`[1.0260, 1.1291] p.u.` at hour `96`).

### N-1 Screening & Top-10 Critical Feasible Contingencies (Peak Wind Hour `96`)

- **Radial Bridge Exclusion (`DEV-006`)**: `90` non-meshed lines (including `EHV Line 170`) island buses upon outage (`BODF` singular) and are excluded from `branch_outages` (`excluded_outages` reason: `radial_bridge_islands_bus`).
- **Meshed Screening**: All `759` meshed EHV lines screened via `n.lpf_contingency()` at `hour_idx = 96`; Top-10 candidates verified `100%` jointly feasible under `tight_s_max_pu = 0.95` SCLOPF and `100%` AC-converged under `P_market`:

| Rank | Outage Line | Corridor | `s_nom` (MVA) | Base DC (%) | Base AC (%) | Post-N-1 DC (%) | Post-N-1 AC (%) | Worst Branch (`N-1`) | AC Conv. |
| ---: | :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- | :--- |
| 1 | `EHV Line 825` | North | 990.7 | 350.21 | 354.56 | **825.53** | **809.99** | `Line:EHV Line 520` | Yes |
| 2 | `EHV Line 520` | North | 495.4 | 125.10 | 121.96 | **412.76** | **414.39** | `Line:EHV Line 825` | Yes |
| 3 | `EHV Line 824` | North | 990.7 | 52.39 | 51.16 | **372.55** | **375.95** | `Line:EHV Line 825` | Yes |
| 4 | `EHV Line 654` | North | 247.7 | 118.96 | 100.87 | **354.84** | **358.31** | `Line:EHV Line 825` | Yes |
| 5 | `EHV Line 627` | North | 247.7 | 108.27 | 93.64 | **354.42** | **357.89** | `Line:EHV Line 825` | Yes |
| 6 | `EHV Line 820` | North | 990.7 | 21.43 | 20.69 | **354.38** | **358.40** | `Line:EHV Line 825` | Yes |
| 7 | `EHV Line 350` | North | 495.4 | 13.94 | 15.45 | **352.74** | **357.07** | `Line:EHV Line 825` | Yes |
| 8 | `EHV Line 284` | North | 1,711.3 | 30.10 | 26.30 | **352.40** | **356.44** | `Line:EHV Line 825` | Yes |
| 9 | `EHV Line 495` | North | 495.4 | 36.92 | 36.20 | **352.23** | **356.42** | `Line:EHV Line 825` | Yes |
| 10 | `EHV Line 626` | North | 495.4 | 20.58 | 20.59 | **352.21** | **356.28** | `Line:EHV Line 825` | Yes |
