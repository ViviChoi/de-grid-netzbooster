# Phase 3 Report — Native PyPSA SCLOPF Redispatch 2.0, PST Control, Netzbooster Siting & AC Audit

## 1. Stage 3: 168h Security-Constrained Redispatch 2.0 (`s_max_pu = 1.00`, Top-10 N-1)

All Stage 3 runs were solved with native `PyPSA + linopy + HiGHS` (`DEV-003` KVL PST constraints + `sub_network.calculate_BODF()` Top-10 N-1 constraints + `DEV-007` Redispatch 2.0 deviations around `P_market(g, t)`). Every scenario achieved `('ok', 'optimal')` with `max_dc_base_loading <= 100.00%` and `max_dc_n1_loading <= 100.00%`.

### Scenario A vs Scenario B (`+PST`)

| Metric (`168h`) | Scenario A (`Redispatch 2.0`) | Scenario B (`+PST`) | Delta (`B − A`) |
| :--- | ---: | ---: | ---: |
| **Total Redispatch Cost (€)** | **123,242,304.37** | **120,144,965.25** | **−3,097,339.12 (−2.51%)** |
| Thermal Upward Redispatch (`MWh`, `120 €/MWh`) | 832,447.11 | 818,756.69 | −13,690.41 (−1.64%) |
| Thermal Downward Redispatch (`MWh`, `25 €/MWh`) | 759,947.85 | 778,035.41 | +18,087.56 (+2.38%) |
| **Wind Curtailment (`MWh`, `60 €/MWh`)** | **72,499.26** | **40,721.28** | **−31,777.97 (−43.83%)** |
| `max_dc_n1_loading_pct` (%) | 100.00 | 100.00 | 0.00 |
| Full `168h` AC Convergence (%) | 100.0% (`168/168`) | 100.0% (`168/168`) | — |

Enabling the `3` corridor PSTs (`EHV Trafo 93`, `EHV Trafo 79`, `EHV Trafo 35`, `±15°`) redirects flows around constrained parallel paths, cutting Northern wind curtailment by **`43.83%`** (`31.8 GWh`) and saving **`€3.10M`** over the 7-day stress week.

---

## 2. Stage 3C: 8-Variant `250 MW` Netzbooster Siting Matrix (`168h` Cyclic SOC, `RTE = 85%`)

Evaluated `4` siting variants (`sending_wind` @ `EHV Bus 259`, `receiving_load` @ `EHV Bus 1797`, `dual_end` @ `EHV Bus 259 + EHV Bus 1797` [125 MW + 125 MW], `non_critical` @ `EHV Bus 1913`) across `1h` (`250 MWh`) and `2h` (`500 MWh`) energy capacities with `c_deg = 2.0 €/MWh` and wholesale grid-loss settlement `c_loss = 57.57 €/MWh` (`mean(MCP_tier)`). All `8` variants solved purely via LP with **`0/168` simultaneous charge/discharge hours**, strict `SOC_pu ∈ [0, 1]`, and cyclic energy balance residuals `< 1e-4 MWh`.

| Site Variant | Duration | Cap (`MWh`) | Cost (`€`) | Savings vs B (`€`) | Savings (`%`) | Savings (`€/MW·wk`) | Wind Curt. Avoided (`MWh`) | EFC | Saturated (`h` / `%`) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **`dual_end` (Winner)** | **2h** | **500** | **119,929,408.94** | **215,556.31** | **0.179%** | **862.23** | **+863.11** | **4.58** | **137h (81.5%)** |
| `sending_wind` | 2h | 500 | 119,951,520.39 | 193,444.86 | 0.161% | 773.78 | +1,751.60 | 3.20 | 78h (46.4%) |
| `receiving_load` | 2h | 500 | 120,001,922.06 | 143,043.20 | 0.119% | 572.17 | −271.22 | 3.75 | 56h (33.3%) |
| **`sending_wind` (Best 1h)** | **1h** | **250** | **120,005,248.95** | **139,716.30** | **0.116%** | **558.87** | **+1,186.08** | **4.55** | **113h (67.3%)** |
| `dual_end` | 1h | 250 | 120,018,460.99 | 126,504.26 | 0.105% | 506.02 | +514.16 | 5.71 | 147h (87.5%) |
| `receiving_load` | 1h | 250 | 120,065,659.04 | 79,306.22 | 0.066% | 317.22 | −281.96 | 4.81 | 84h (50.0%) |
| `non_critical` | 1h | 250 | 120,144,965.25 | 0.00 | 0.000% | 0.00 | 0.00 | 0.00 | 168h (100.0% empty) |
| `non_critical` | 2h | 500 | 120,144,965.25 | 0.00 | 0.000% | 0.00 | 0.00 | 0.00 | 168h (100.0% empty) |

### Key Physical & Economic Findings from the 8-Variant Matrix
1. **Strict Monotonicity**: `Cost(C_winner) = €119.93M <= Cost(B) = €120.14M <= Cost(A) = €123.24M`.
2. **Stark Siting Sensitivity**: Placing `250 MW` at an uncongested control bus (`EHV Bus 1913`) saves **`€0.00`**, whereas bottleneck-aligned siting yields **`€317–€862/MW·week`**.
3. **Sending vs Receiving vs Dual-End Trade-off**: `sending_wind` maximizes wind curtailment avoided (`+1,751.6 MWh` at 2h) by absorbing surplus Northern wind; `receiving_load` cuts expensive Southern thermal upward redispatch (`120 €/MWh`), yielding net savings despite slightly shifting loop flows (`-271 MWh` wind curtailment delta); `dual_end` (`2h`) coordinates both ends as a virtual transmission line to achieve the lowest overall system redispatch cost (`€215,556` saved).
4. **1h vs 2h SOC Saturation Reality**: Under continuous multi-day wind stress, 1h `sending_wind` hits SOC saturation (`SOC <= 0.02` or `>= 0.98`) in **`113/168h` (`67.3%`)** (`99h` empty, `14h` full). Doubling duration to 2h raises `dual_end` savings by `+70.4%` (`€215.6k` vs `€126.5k`), yet in `dual_end` at least one end still sits at saturation in **`137/168h` (`81.5%`)** (`86h` empty, `84h` full), capping total cost reduction at **`0.18%`** of Scenario B.

---

## 3. Stage 4: Full `168h` AC Verification & H4 Thermal Margin Audit (`s_max_pu = 1.00` vs `0.95`)

Executed full `168h` PyPSA AC Newton-Raphson PF + peak-hour `pandapower.runpp()` cross-checks on `+PST` and `+Netzbooster (dual_end 2h)` under both `s_max_pu = 1.00` and tightened `s_max_pu = 0.95`:

| Audit Case (`168h`) | `s_max_pu` | Redispatch Cost (`€`) | AC Conv. | `pandapower` `max |ΔV|` (`p.u.`) | Max DC Line (`%`) | Max AC Line (`%`) | AC Line Overloads (`line-h`) | AC Trafo Overloads (`trafo-h`) | Mean `AC − DC` (`%`) | Bus `V` Range (`p.u.`) | `V > 1.05` (`bus-h`) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Scenario A** (`No PST`) | 1.00 | 123,242,304 | 100.0% | `6.42e-14` | 100.00 | 129.62 | 1,690 | — | — | `[0.9830, 1.1341]` | — |
| **Scenario B (`+PST`)** | 1.00 | 120,144,965 | 100.0% | `8.37e-14` | 100.00 | 130.20 | 1,664 | 699 | +2.62 | `[0.9830, 1.1341]` | 95,261 |
| **Scenario B (`+PST`)** | **0.95** | 130,304,438 | 100.0% | `7.97e-14` | 95.00 | 123.13 | **1,067** (−35.9%) | **96** (−86.3%) | +2.53 | `[0.9831, 1.1340]` | 95,284 |
| **Scenario C (`dual_end 2h`)** | 1.00 | 119,929,409 | 100.0% | `8.28e-14` | 100.00 | 130.20 | 1,672 | 705 | +2.62 | `[0.9830, 1.1341]` | 95,261 |
| **Scenario C (`dual_end 2h`)** | **0.95** | 130,160,988 | 100.0% | `7.24e-14` | 95.00 | 123.13 | **1,080** (−35.4%) | **92** (−87.0%) | +2.53 | `[0.9831, 1.1340]` | 95,283 |

*(All `pandapower.runpp()` cross-checks converged `100%` with `max |ΔP0| <= 2.23e-9 MW`. Zero bus-hours fall below `0.95 p.u.` across any scenario; elevated voltages `> 1.05 p.u.` stem from SimBench's native `1.068–1.092 p.u.` PV voltage setpoints.)*
