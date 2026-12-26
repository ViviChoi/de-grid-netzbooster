# German EHV Congestion, Redispatch 2.0 & Netzbooster Workbench

Two-stage market-grid coupling simulation workbench quantifying how Germany's North–South extra-high-voltage bottlenecks turn unconstrained single-zone clearing into Redispatch 2.0 costs, how phase-shifting transformers (PSTs) and regulated 250 MW Netzbooster batteries relieve Top-10 N-1 contingencies, and where DC-SCLOPF diverges from full AC Newton-Raphson power flow.

> **Honesty & Data Notice:** Stylized Open German EHV Benchmark (**SimBench `1-EHV-mixed--0-sw`**, 571 buses / 849 lines / 209 transformers) · **PyPSA DC-SCLOPF + Full AC Power Flow Verified** (`pandapower` cross-check `max |ΔV| <= 8.37e-14 p.u.`) — **NOT confidential TSO SCADA topology, statutory dispatch tariffs, or national annual totals.** Do not extrapolate 168-hour simulation results linearly to Germany-wide annual Redispatch 2.0 figures.

[![Live App: Streamlit Cloud](https://img.shields.io/badge/Live%20App-Streamlit%20Cloud-FF4B4B?logo=streamlit&logoColor=white)](https://de-grid-netzbooster.streamlit.app) **Live Interactive Cockpit:** [https://de-grid-netzbooster.streamlit.app](https://de-grid-netzbooster.streamlit.app) · **GitHub Repo:** [ViviChoi/de-grid-netzbooster](https://github.com/ViviChoi/de-grid-netzbooster)

---

## Interactive Cockpit Preview

![Executive Overview — KPI Summary, H1–H4 Scorecard, and 168h Redispatch Cost Breakdown](docs/screenshots/home.png)

| N-1 Topology & Contingency Simulator (Mode A) | 168h Stress Week & 1h/2h SOC Saturation (Mode B) |
| :---: | :---: |
| ![Interactive German EHV N-1 Topology Simulator](docs/screenshots/n1_simulator.png) | ![168h Wind Stress Week and Netzbooster SOC Saturation](docs/screenshots/stress_week_soc.png) |

*(Additional rendered capture: [siting_and_ac_audit.png](docs/screenshots/siting_and_ac_audit.png) — 4-site × 2-duration Netzbooster comparison, DC-vs-AC scatter, and 571-bus voltage envelope.)*

---

## Core Results: 4-Scenario Comparison (168h Stress Week)

Evaluated over **SimBench hours `2855..3022`** (`2016-04-29 00:00` to `2016-05-05 23:00`, **168 contiguous hours**, `wind_scale = 1.0`, `load_scale = 1.0` — zero artificial scaling). Northern Germany (`lat >= 51.0°N`, `307` buses) holds **`97.6%`** (`9,139.4 / 9,360.4 MW`) of installed wind capacity, while Southern Germany (`264` buses) carries **`55.4%`** (`17,227.1 / 31,101.7 MW` mean) of load across `26` North–South corridor lines. Total available wind energy across the week is **`1,022.2 GWh`** (peak wind `8,067.1 MW` at `hour_idx = 96`, `2016-05-03 00:00`).

| Scenario (`168h`, Top-10 N-1, `s_max_pu = 1.00`) | Market Cost (€) | Redispatch Cost (€) | Savings vs Baseline | Wind Curtailment (MWh) | Peak DC Loading (%) | Peak AC Loading (%) | AC Conv. (%) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **1. Copper-Plate** *(unconstrained)* | €179,337,865 | €0 *(ignored)* | — | 0.0 *(0.0%)* | **356.86%** | **361.05%** *(809.99% N-1)* | 100.0% |
| **2. Redispatch 2.0** *(Scenario A)* | €179,337,865 | **€123,242,304** | Baseline | 72,499.3 *(7.1%)* | 100.00% | 129.62% *(1,690 line-h > 100%)* | 100.0% |
| **3. +PST (`3 × ±15°`)** *(Scenario B)* | €179,337,865 | **€120,144,965** | **−€3,097,339 (−2.51% vs A)** | 40,721.3 *(4.0%, −43.8% vs A)* | 100.00% | 130.20% *(1,664 line-h > 100%)* | 100.0% |
| **4. +Netzbooster (`dual_end 2h`)** *(Scenario C)* | €179,337,865 | **€119,929,409** | **−€215,556 (−0.18% vs B)** | 39,858.2 *(3.9%, −863.1 MWh vs B)* | 100.00% | 130.20% *(1,672 line-h > 100%)* | 100.0% |

*Notes:*
- *Best 1h Netzbooster (`sending_wind`, `EHV Bus 259`, `250 MW / 250 MWh`): Redispatch cost **€120,005,249** (**−€139,716 / −0.12% vs B**), `39,535.2 MWh` wind curtailed (`−1,186.1 MWh` vs B), `113/168h` (`67.3%`) SOC saturated.*
- *Tightened thermal margin sensitivity (`H4`, `s_max_pu = 0.95` on `dual_end 2h`): Redispatch cost rises to **€130,160,988** (**+€10,231,579 / +8.53%** vs `1.00`), cutting AC overloaded line-hours from **`1,672 → 1,080` (−35.4%)**, transformer overloads from **`705 → 92` (−87.0%)**, and peak AC loading from **`130.20% → 123.13%`**.*
- *Strict cost monotonicity holds across every stage: `€119.93M (C) <= €120.14M (B) <= €123.24M (A)`.*

---

## Hypothesis Verdicts (`H1–H4`)

| ID | Hypothesis | Verdict | Headline Quantitative Evidence | Caveat |
| :---: | :--- | :---: | :--- | :--- |
| **H1** | Copper-plate market illusion triggers severe physical & N-1 overloads | **PASS** | **`361.05%`** peak AC loading (`168/168h` overloaded, `2,014,259 MVA·h` excess); **`809.99%`** worst N-1 AC (`EHV Line 825`) | `168h` SimBench EHV benchmark, not confidential TSO SCADA topology |
| **H2** | PST topological flow control cuts Redispatch 2.0 cost & wind curtailment | **PASS** | **`−€3,097,339` (`−2.51%`)** cost & **`−31,778.0 MWh` (`−43.83%`)** wind curtailment vs Scenario A | Continuous `±15°` PST phase shift without discrete tap step losses |
| **H3** | Netzbooster siting spread & multi-day `1h`/`2h` SOC saturation attenuation | **PASS** | **`€862/MW·wk`** (`dual_end 2h`) vs **`€0/MW·wk`** (`non_critical`); **`113/168h`** (`1h`) & **`137/168h`** (`2h`) saturated | Regulated transmission buffer with `€57.57/MWh` wholesale loss settlement (no commercial arbitrage) |
| **H4** | DC-SCLOPF vs full AC PF residual excursions & `95%` margin tightening | **MIXED** | **`1,672 → 1,080`** AC overloaded line-hours (`−35.4%`); peak AC `130.20% → 123.13%` (`V ∈ [0.9831, 1.1340] p.u.` @ `s_max_pu = 0.95`; `1.00` is `[0.9830, 1.1341] p.u.`) | Native SimBench PV setpoints (`1.068–1.092 p.u.`) & single-slack active loss pickup drive residual `Q`/`V` excursions |

---

## Top-5 N-1 Contingencies & Netzbooster Siting Matrix

**Top-5 Critical Meshed Outages** at peak wind hour (`hour_idx = 96`, `2016-05-03 00:00`, `8,067.1 MW` wind, `26,928.3 MW` load; `90` radial bridges excluded from N-1 screening to avoid bus islanding):

| Rank | Outage Line | `s_nom` (MVA) | Base AC (%) | Copper-Plate N-1 DC / AC (%) | Worst Branch (`Copper-Plate`) | Redispatch 2.0 AC (%) | `+Netzbooster` AC (%) |
| ---: | :--- | ---: | ---: | ---: | :--- | ---: | ---: |
| 1 | `EHV Line 825` | 990.7 | 354.56% | 825.53% / **809.99%** | `EHV Line 520` (`41` AC / `30` DC ov.) | 123.83% | 126.88% |
| 2 | `EHV Line 520` | 495.4 | 121.96% | 412.76% / **414.39%** | `EHV Line 825` (`19` AC / `17` DC ov.) | 123.36% | 126.40% |
| 3 | `EHV Line 824` | 990.7 | 51.16% | 372.55% / **375.95%** | `EHV Line 825` (`19` AC / `18` DC ov.) | 123.37% | 126.41% |
| 4 | `EHV Line 654` | 247.7 | 100.87% | 354.84% / **358.31%** | `EHV Line 825` (`20` AC / `18` DC ov.) | 123.30% | 126.33% |
| 5 | `EHV Line 627` | 247.7 | 93.64% | 354.42% / **357.89%** | `EHV Line 825` (`20` AC / `18` DC ov.) | 123.34% | 126.37% |

**8-Variant `250 MW` Netzbooster Siting Matrix** (`RTE = 85%`, `c_deg = €2.0/MWh`, `c_loss = €57.57/MWh`, `0/168` simultaneous charge/discharge hours in pure LP):

| Site Variant | Bus(es) | Duration / Cap | Savings vs B (€) | `€/MW·wk` | Wind Δ (MWh) | EFC | Saturated (`h` / `%`) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **`dual_end` *(Winner)*** | `EHV Bus 259` + `1797` *(125+125 MW)* | `2h` / `500 MWh` | **€215,556** | **€862** | +863.1 | 4.58 | 137 / 81.5% |
| `sending_wind` | `EHV Bus 259` | `2h` / `500 MWh` | €193,445 | €774 | **+1,751.6** | 3.20 | 78 / 46.4% |
| `receiving_load` | `EHV Bus 1797` | `2h` / `500 MWh` | €143,043 | €572 | −271.2 | 3.75 | 56 / 33.3% |
| **`sending_wind` *(Best 1h)*** | `EHV Bus 259` | `1h` / `250 MWh` | **€139,716** | **€559** | +1,186.1 | 4.55 | 113 / 67.3% |
| `dual_end` | `EHV Bus 259` + `1797` | `1h` / `250 MWh` | €126,504 | €506 | +514.2 | 5.71 | 147 / 87.5% |
| `receiving_load` | `EHV Bus 1797` | `1h` / `250 MWh` | €79,306 | €317 | −282.0 | 4.81 | 84 / 50.0% |
| `non_critical` *(1h & 2h)* | `EHV Bus 1913` | `1h / 2h` | **€0** | **€0** | 0.0 | 0.00 | Idle (168h empty) |

---

## Methodology & Mathematical Formulation

The pipeline runs natively on `PyPSA 1.2.4` + `linopy 0.10.1` + `HiGHS 1.16.1` with zero hand-rolled PTDF/LODF matrices, cross-validated against `pandapower 3.5.6`. Exact code anchors are cataloged in [docs/PROJECT_DIGEST.json](docs/PROJECT_DIGEST.json).

### Stage 1 · Unconstrained Single-Zone Copper-Plate Clearing

For each hour $t \in \{0,\dots,167\}$, internal thermal ratings are relaxed ($S_{\ell}^{\text{nom}} = 10^6\text{ MVA}$) and generators clear strictly by merit order (`config.yaml`: RES `0`, nuclear `12`, lignite `38`, hard coal `62`, gas `88`, oil `145`, other `95`, slack `300 €/MWh`, plus a deterministic alphabetical tie-breaker of $10^{-5}\text{ €/MWh}$ per rank):

$$\min_{p^{\text{mkt}}} \sum_{t=0}^{167} \sum_{g \in \mathcal{G}} c_g^{\text{marg}}\, p^{\text{mkt}}_{g,t} \quad \text{s.t.} \quad \sum_{g \in \mathcal{G}} p^{\text{mkt}}_{g,t} = \sum_{d \in \mathcal{D}} L_{d,t}, \quad 0 \le p^{\text{mkt}}_{g,t} \le P^{\max}_{g,t}$$

### Stage 2 · Physical AC Power Flow & BODF N-1 Screening

Fixed market schedules $p^{\text{mkt}}_{g,t}$ are injected into the constrained `571`-bus network for `168h` DC LPF and LPF-seeded AC Newton-Raphson power flow (`seed Vm = 1.092 p.u.`, see [DEV-002](docs/DEVIATIONS.md)), followed by `n.lpf_contingency()` over all `759` meshed lines (`90` radial bridges excluded). The Top-10 outages are verified jointly feasible at `s_max_pu = 0.95`.

### Stage 3 · Two-Stage Redispatch 2.0, PST KVL Control, N-1 BODF & Netzbooster SOC

Around fixed $p^{\text{mkt}}_{g,t}$, thermal/border units adjust via $(p^{\uparrow}_{g,t}, p^{\downarrow}_{g,t}) \ge 0$ (`c_up = 120`, `c_down = 25 €/MWh`) while RES units can only curtail $p^{\text{curt}}_{r,t} \ge 0$ (`c_curt = 60 €/MWh`):

$$\min \sum_{t=0}^{167} \left[ \sum_{g \in \mathcal{G}_{\text{disp}}} \left(c^{\uparrow}_g p^{\uparrow}_{g,t} + c^{\downarrow} p^{\downarrow}_{g,t}\right) + \sum_{r \in \mathcal{G}_{\text{RES}}} c^{\text{curt}} p^{\text{curt}}_{r,t} + \sum_{b \in \mathcal{B}} \left(c_{\text{deg}} p^{\text{dis}}_{b,t} + c_{\text{loss}}\, \ell_{b,t}\right) \right]$$

Subject to Redispatch 2.0 schedule coupling:

$$p_{g,t} - p^{\uparrow}_{g,t} + p^{\downarrow}_{g,t} = p^{\text{mkt}}_{g,t}\quad (g \in \mathcal{G}_{\text{disp}}), \qquad p_{r,t} + p^{\text{curt}}_{r,t} = p^{\text{mkt}}_{r,t}\quad (r \in \mathcal{G}_{\text{RES}})$$

**PST Cycle-Basis KVL Optimization (`DEV-003`):** Because `PyPSA 1.2.4` exposes `Transformer.phase_shift` as a static scalar, phase angles $\alpha_{t,k} \in [-\tfrac{\pi}{12}, +\tfrac{\pi}{12}]\text{ rad}$ (`±15°`) for `EHV Trafo 93, 79, 35` are injected directly into PyPSA's cycle Kirchhoff Voltage Law constraint via `n.cycle_matrix(apply_weights=False)`:

$$\text{KVL}_{\text{base}} + \left(\alpha\, C_{\text{PST}}^{\text{unw}}\right) \cdot 10^5 = 0$$

**Native BODF N-1 Security Constraints:** For every critical outage $k \in \mathcal{K}_{10}$ and branch $m$ with thermal margin $\gamma \in \{1.00, 0.95\}$:

$$\left| f_{m,t} + \text{BODF}_{m,k}\, f_{k,t} \right| \le \gamma\, S_m^{\text{nom}}$$

**Netzbooster SOC & Physical Conversion-Loss Settlement (`DEV-007`):** With $\eta = \sqrt{\text{RTE}} = \sqrt{0.85}$, per-hour physical conversion losses $\ell_{b,t} \ge 0$ are billed at Stage 1 mean wholesale MCP ($c_{\text{loss}} = \overline{\text{MCP}} = €57.57/\text{MWh}$) to prevent unphysical resistive-heating cycling artifacts:

$$E_{b,t} = E_{b,t-1} + \eta\, p^{\text{ch}}_{b,t} - \frac{1}{\eta}\, p^{\text{dis}}_{b,t}, \qquad 0 \le E_{b,t} \le P^{\text{nom}}_b \cdot d, \qquad E_{b,167} = E_{b,-1}$$

$$\ell_{b,t} = (1 - \eta)\, p^{\text{ch}}_{b,t} + \left(\frac{1}{\eta} - 1\right) p^{\text{dis}}_{b,t}$$

### Stage 4 · Full AC Verification & Thermal Margin Audit (`H4`)

Every optimal DC-SCLOPF schedule (`Scenario A, B, B_095, C_dual_end_2h, C_Winner_095`) is verified with per-snapshot LPF-seeded `n.pf(use_seed=True)` over all `168h` (updating `Transformer.phase_shift = rad2deg(alpha)`), measuring apparent power loading $S_m = \max(|P_{0,m} + jQ_{0,m}|, |P_{1,m} + jQ_{1,m}|) / S^{\text{nom}}_m$ and cross-checking peak hour against `pandapower.runpp()` (single-slack alignment via `apply_dispatch_to_pandapower()`).

---

## Honest Modeling Boundaries & Limits

- **Open benchmark vs TSO SCADA:** SimBench `1-EHV-mixed--0-sw` (`571` merged buses) approximates Germany's 380/220 kV topology; it lacks confidential 4-TSO grid switching states, HVDC converter corridors, and real-time DSO bottlenecks.
- **DC-SCLOPF + AC audit vs full AC-MINLP:** Preventive optimization is linearized in DC with Top-10 N-1 BODF constraints and verified post-hoc in AC Newton-Raphson; reactive power (`Q`), tap-changer discreteness, and voltage constraints are audited rather than co-optimized inside AC-OPF.
- **Regulated SATA buffer vs commercial arbitrage:** Netzbooster units represent EnWG/NEP *Storage-as-Transmission Assets* (like TransnetBW's `250 MW / 250 MWh` Kupferzell pilot) with wholesale grid-loss settlement — commercial day-ahead/intraday arbitrage is excluded by design.
- **Stylized horizon & tariffs:** Results cover one contiguous spring high-wind week (`168h`) with transparent `config.yaml` tariffs and single-zone DE-LU clearing (no cross-border flow-based market coupling); annual national German totals (`~34 TWh / ~€3.1 bn` in 2023 per Bundesnetzagentur/SMARD) are macro context only.
- **SimBench native voltage setpoints & single-slack losses:** Generator PV buses ship at `1.068–1.092 p.u.`, causing `95,261–95,284` bus-hours above `1.05 p.u.` (`V ∈ [0.9830, 1.1341] p.u.`, `0` below `0.95 p.u.`), and single-slack active loss pickup concentrates residual AC loading on slack-adjacent `EHV Line 410`.

---

## Quick Reproduction (`<= 5` Commands)

**Web Dashboard Only** *(lightweight: 5 packages, precomputed `3.24 MiB` `data/processed/`; `~0.4–0.8s` server boot, `~2.4s` cold `Home.py` import, `~0.2s` warm render, zero solver deps)*:

```bash
python3.11 -m venv .venv_app && .venv_app/bin/pip install -r requirements.txt
.venv_app/bin/streamlit run app/Home.py
```

**Full End-to-End Pipeline & Test Suite** *(requires `uv` + Python 3.11; ~11 min for full 168h pipeline)*:

```bash
make install          # installs requirements-pipeline.txt + editable de_grid into .venv
make test             # runs full pytest suite (unit + solver + pipeline + AppTest + AST isolation)
make all              # regenerates all 12 data/processed/ artifacts from SimBench (~676 s)
make app              # launches the 5-page English Streamlit cockpit locally
```

---

## Repository Structure

```text
04_DE_grid_netzbooster/
├── app/                                # Web-only runtime (strictly 5 deps in requirements.txt)
│   ├── Home.py                         # Executive KPIs, H1–H4 scorecard & cost stack
│   ├── utils.py                        # Cached loaders, Okabe-Ito themes, honesty banner
│   └── pages/
│       ├── 1_N1_Topology_Simulator.py  # Mode A: German EHV map + Top-10 N-1 switcher
│       ├── 2_168h_Stress_Week.py       # Mode B: 168h dispatch & 1h/2h SOC saturation
│       ├── 3_Siting_and_AC_Audit.py    # H3 siting matrix & H4 DC-vs-AC audit (1.00 vs 0.95)
│       └── 4_Operator_Notes.py         # Top-5 N-1 post-mortem & German macro context
├── config/benchmarks_de_grid.yaml      # Public Bundesnetzagentur / Kupferzell context
├── config.yaml                         # Transparent costs, PSTs, Netzbooster & stress week
├── data/processed/                     # 12 precomputed Parquet/JSON artifacts (3.24 MiB)
├── docs/
│   ├── DEVIATIONS.md                   # Engineering ADRs (DEV-001..DEV-009) & stack matrix
│   ├── PLAN.md                         # Original build roadmap
│   ├── PROJECT_DIGEST.json             # Machine-readable KPIs, verdicts & file:line anchors
│   ├── REFERENCES.md                   # Peer-reviewed & German regulatory citations
│   └── screenshots/                    # Verified 1440×1100 Chrome captures
├── reports/phase_0.md .. phase_6.md    # Phase-by-phase engineering & verification logs
├── src/de_grid/                        # Offline pipeline package (requirements-pipeline.txt)
│   ├── config.py                       # Typed YAML config loader
│   ├── data/stress_week.py             # 15-min resampling & feasible 168h week selection
│   ├── network/builder.py              # SimBench EHV build, GeoJSON, PSTs & pandapower parity
│   ├── simulation/
│   │   ├── copper_plate.py             # Stage 1 clearing & Stage 2 AC / N-1 screening
│   │   ├── redispatch_sclopf.py        # Stage 3 Redispatch 2.0, KVL PST, BODF & BESS SOC
│   │   └── ac_audit.py                 # Stage 4 full 168h AC PF & H4 margin comparison
│   ├── pipeline.py                     # End-to-end Mode A/B & KPI artifact generator
│   └── smoke_check.py                  # Day-1 SimBench/PyPSA/pandapower/HiGHS smoke check
├── tests/                              # Unit, solver, pipeline, AST-isolation & AppTest suite
├── Makefile                            # install / smoke / test / all / app / check-app-env
├── requirements.txt                    # Web-only deploy deps (Streamlit Cloud ready)
├── requirements-pipeline.txt           # Offline simulation & test deps
├── pyproject.toml                      # Package metadata (de-grid, Python 3.11, MIT)
└── LICENSE                             # MIT License (Copyright 2026 Jiawen and ViviChoi)
```

---

## Authors, License & References

- **Authors:** [Jiawen (@JW2000Cc)](https://github.com/JW2000Cc) & [ViviChoi (@ViviChoi)](https://github.com/ViviChoi)
- **Companion Germany Market Project (Track 1):** [de-bess-arbitrage](https://github.com/ViviChoi/de-bess-arbitrage) ([Live App](https://de-bess-arbitrage.streamlit.app)) — Germany (`DE-LU`) Day-Ahead BESS Arbitrage & Stochastic CVaR80 MILP Workbench
- **License:** [MIT License](LICENSE) — `Copyright (c) 2026 Jiawen and ViviChoi`.
- **Technical & Regulatory Citations:** See [docs/REFERENCES.md](docs/REFERENCES.md) for full citations (SimBench, PyPSA, Hörsch & Ronellenfitsch cycle-flow LOPF, pandapower, HiGHS, Bundesnetzagentur/SMARD, Netztransparenz.de, Energy-Charts, and TransnetBW Netzbooster Kupferzell).
- **Engineering ADRs:** See [docs/DEVIATIONS.md](docs/DEVIATIONS.md) (`DEV-001` through `DEV-009`).
- **Machine-Readable Summary:** See [docs/PROJECT_DIGEST.json](docs/PROJECT_DIGEST.json).
