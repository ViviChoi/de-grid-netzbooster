# Phase 4 Report — End-to-End Pipeline, Mode A/B Packages, H1–H4 Verdicts & Reality Check

## 1. End-to-End Pipeline Execution & Artifact Inventory

Command executed cleanly from `config.yaml`:

```bash
.venv/bin/python -m de_grid.pipeline   # via `make all`
```

- **Total Wall-Clock Runtime**: **`675.62 s` (`11 min 16 s`)**
  - Phase 1 network build & 168h extraction: `3.04 s`
  - Stage 1 & 2 copper-plate + AC/N-1 screening: `21.34 s`
  - Stage 3A & 3B (168h SCLOPF): `47.20 s`
  - Stage 3C (8-variant 168h Netzbooster matrix): `256.09 s`
  - Stage 4 (full 168h AC PF audits + `s_max_pu = 0.95` H4 runs): `334.44 s`
  - Mode A peak-hour N-1 package (`44` AC PFs): `13.42 s`
- **Total `data/processed/` Footprint**: **`3,392,547` bytes (`3.24 MiB`, `3.39 MB`)** across `12` files — strictly under the `10 MB` Streamlit Cloud limit, with **`0` NaNs** in every file.

| Artifact (`data/processed/`) | Rows × Cols | Size (bytes) | Purpose |
| :--- | ---: | ---: | :--- |
| `topology_buses.parquet` | 571 × 14 | 27,710 | EHV bus coordinates, regional tags, installed capacities |
| `topology_lines.parquet` | 849 × 18 | 67,097 | EHV line endpoints, thermal ratings, meshed/corridor flags |
| `stress_week_inputs.parquet` | 168 × 20 | 36,646 | Contiguous 168h load, wind, PV, hydro profiles (`2855..3022`) |
| `mode_a_peak_n1_lines.parquet` | 37,356 × 13 | 1,007,375 | Peak hour `N-0` + Top-10 `N-1` AC line flows × 4 scenarios |
| `mode_a_peak_n1_buses.parquet` | 25,124 × 6 | 172,910 | Peak hour `N-0` + Top-10 `N-1` AC bus voltages × 4 scenarios |
| `mode_a_summary.parquet` | 44 × 13 | 10,638 | Per-outage × scenario KPI summary (`100%` AC converged) |
| `mode_b_hourly_dispatch.parquet` | 840 × 26 | 70,530 | 168h ledger across 5 scenarios (`Copper-Plate` → `NB 2h`) |
| `siting_comparison.parquet` | 8 × 28 | 19,685 | 4 siting × 2 duration 168h Netzbooster economic/SOC matrix |
| `dc_vs_ac_audit.parquet` | 100,206 × 18 | 1,892,024 | DC vs AC loading comparison (`1.00` vs `0.95`)* |
| `dc_vs_ac_buses.parquet` | 2,284 × 12 | 65,370 | 571-bus 168h min/mean/max voltage summary (`1.00` vs `0.95`) |
| `hypotheses_verdicts.parquet` | 4 × 7 | 7,924 | Formal H1–H4 verdicts & evidence strings |
| `kpis_summary.json` | — | 14,638 | Headline KPIs, Top-5 N-1 table, H4 summary, byte inventory |

*\*`dc_vs_ac_audit.parquet` includes 100% of peak wind hour `96` (`849` lines), every `12h` full-grid snapshot, and 100% of line-hours across all `168h` where `max(DC, AC) >= 50%` (capturing 100% of all AC-overloaded line-hours).*

---

## 2. Formal Hypothesis Verdicts (`H1–H4`)

| Hypothesis | Verdict | Headline Computed Metric | Supporting Evidence & Honest Caveat |
| :--- | :---: | :--- | :--- |
| **H1: Copper-Plate Illusion** | **`PASS`** | **`361.05%`** peak AC loading (`168/168h` overloaded); **`809.99%`** worst N-1 AC | Without artificial scaling (`1.0x`), copper-plate market clearing causes `168/168` overloaded hours (`2,014,259 MVA·h` excess) and up to `809.99%` AC (`825.53%` DC) under `EHV Line 825` outage. *Caveat: `168h` SimBench benchmark, not TSO SCADA.* |
| **H2: PST Flow Control** | **`PASS`** | **`−€3,097,339`** (**`−2.51%`** cost vs Scenario A); **`−31,778.0 MWh`** (**`−43.83%`** wind curtailment) | Optimizing `3` corridor PSTs (`±15°`) cuts 168h Redispatch 2.0 cost from `€123.24M` to `€120.14M` and wind curtailment from `72.50 GWh` to `40.72 GWh`. *Caveat: continuous phase shift without discrete tap losses.* |
| **H3: Netzbooster Siting & SOC Saturation** | **`PASS`** | **`€862/MW·wk`** (`dual_end 2h`) vs **`€0/MW·wk`** (`non_critical`); **`113/168h`** (1h) & **`137/168h`** (2h) saturated | Siting drives huge spread (`€0` non-critical vs `€559` 1h sending vs `€862` 2h dual-end), while sustained multi-day wind saturates 1h/2h SOC and caps savings at `0.18%` of Scenario B. *Caveat: regulated transmission buffer with `57.57 €/MWh` loss settlement (no commercial arbitrage).* |
| **H4: DC-SCLOPF vs AC Audit & `95%` Margin** | **`MIXED`** | **`1,672 → 1,080`** AC line-hour overloads (`−35.4%`); peak AC `130.20% → 123.13%` | DC-SCLOPF holds `<= 100.00%` N-1, yet full AC PF exhibits `1,672` overloaded line-hours and `>1.05 p.u.` voltages. Tightening `s_max_pu` to `0.95` cuts line overloads by `35.4%` (`+€10.23M` cost) and trafo overloads by `87.0%` (`705 → 92`), but reactive `Q` flows & `1.068–1.092 p.u.` PV setpoints prevent full elimination via a uniform DC thermal margin alone. |

---

## 3. Top-5 Critical N-1 Contingencies & Mode A Peak-Hour Response

Evaluated at peak wind hour (`hour_idx = 96`, `2016-05-03 00:00`, `8,067.11 MW` wind, `26,928.34 MW` load):

| Rank | Outage Line | Corridor | `s_nom` (MVA) | Base AC (`%`) | N-1 DC (`%`) | N-1 AC (`%`) | Worst Overloaded Branch (`Copper-Plate`) | Mode A `Redispatch 2.0` Max AC (`%`) | Mode A `+Netzbooster` Max AC (`%`) |
| ---: | :--- | :--- | ---: | ---: | ---: | ---: | :--- | ---: | ---: |
| 1 | `EHV Line 825` | North | 990.7 | 354.56 | 825.53 | **809.99** | `Line:EHV Line 520` (`41` ov.) | 123.83 (`9` ov.) | 126.88 (`12` ov.) |
| 2 | `EHV Line 520` | North | 495.4 | 121.96 | 412.76 | **414.39** | `Line:EHV Line 825` (`19` ov.) | 123.36 (`8` ov.) | 126.40 (`11` ov.) |
| 3 | `EHV Line 824` | North | 990.7 | 51.16 | 372.55 | **375.95** | `Line:EHV Line 825` (`19` ov.) | 123.37 (`8` ov.) | 126.41 (`11` ov.) |
| 4 | `EHV Line 654` | North | 247.7 | 100.87 | 354.84 | **358.31** | `Line:EHV Line 825` (`20` ov.) | 123.30 (`8` ov.) | 126.33 (`11` ov.) |
| 5 | `EHV Line 627` | North | 247.7 | 93.64 | 354.42 | **357.89** | `Line:EHV Line 825` (`20` ov.) | 123.34 (`8` ov.) | 126.37 (`11` ov.) |

*Note: Under `Redispatch 2.0`, `+PST`, and `+Netzbooster`, the `354%–810%` Northern corridor N-1 overloads are completely eliminated in DC (`<= 100.00%`); the remaining `123%–127%` AC loading occurs on slack-adjacent `EHV Line 410` / `EHV Line 426` due to single-slack active loss pickup and reactive power flows (the exact H4 effect).*

---

## 4. Netzbooster Siting Ranking & 1h vs 2h SOC Saturation

1. **`dual_end` 2h (`EHV Bus 259 + EHV Bus 1797`, `500 MWh`)**: **`€215,556` saved (`€862/MW·wk`, `4.58 EFC`, `+863 MWh` wind saved)** — overall winner; acts as a bilateral virtual transmission line, though opposing ends saturate (`86h` empty / `84h` full, `137h` with ≥1 unit saturated).
2. **`sending_wind` 2h (`EHV Bus 259`, `500 MWh`)**: **`€193,445` saved (`€774/MW·wk`, `3.20 EFC`, `+1,752 MWh` wind saved)** — strongest wind curtailment relief and fewest saturated hours (`78h` / `46.4%`) among Northern sites.
3. **`receiving_load` 2h (`EHV Bus 1797`, `500 MWh`)**: **`€143,043` saved (`€572/MW·wk`, `3.75 EFC`, `−271 MWh` wind delta)** — cuts expensive Southern upward thermal redispatch (`120 €/MWh`).
4. **`sending_wind` 1h (`EHV Bus 259`, `250 MWh`)**: **`€139,716` saved (`€559/MW·wk`, `4.55 EFC`, `+1,186 MWh` wind saved)** — best 1h siting; hits saturation `113/168h` (`67.3%`, `99h` empty).
5. **`dual_end` 1h**: **`€126,504` saved (`€506/MW·wk`, `5.71 EFC`, `147h` saturated)**.
6. **`receiving_load` 1h**: **`€79,306` saved (`€317/MW·wk`, `4.81 EFC`, `84h` saturated)**.
7. **`non_critical` 1h & 2h (`EHV Bus 1913`)**: **`€0.00` saved (`0.00 EFC`)** — proves siting away from congested corridors yields zero congestion value.

---

## 5. DC vs AC Audit Summary (`1.00` vs `0.95`)

- Across `168h` of `+Netzbooster` (`dual_end 2h`), full-population DC-vs-AC line loading discrepancy averages **`+2.62%`** (`max +67.99%` on reactive-heavy lines), falling to **`+2.53%`** (`max +61.71%`) under `s_max_pu = 0.95`.
- Tightening `s_max_pu` from `1.00` to `0.95` reduces AC line overload instances (`1,672 → 1,080`), unique overloaded lines (`23 → 17`), and transformer overloads (`705 → 92`) at a weekly redispatch premium of **`+€10.23M` (`+8.53%`)**, while `+PST` exhibits virtually identical behavior (`1,664 → 1,067` line-hours, `+€10.16M`).

---

## 6. German Industry Macro Context & Honest Scale Boundaries (`config/benchmarks_de_grid.yaml`)

- **Public National Context**: According to Bundesnetzagentur / SMARD / Deutscher Bundestag reporting, German Redispatch 2.0 & congestion management interventions operate at **multi-TWh** annual scale (~`34 TWh` total volume in 2023: ~`19 TWh` RES curtailment + ~`14.5 TWh` thermal redispatch) and **multi-billion EUR** annual cost (~`€4.2 bn` in 2022, ~`€3.1–3.3 bn` in 2023, ~`€2.95 bn` in 2024).
- **Netzbooster Benchmark**: Modeled parameters (`250 MW`, `1h`/`2h`) reflect Germany's **TransnetBW Netzbooster Kupferzell** pilot (`250 MW / 250 MWh`, Storage-as-Transmission Asset anchored in the NEP, construction started June 2024), strictly barred from commercial arbitrage.
- **Explicit Scale Caveats**: This project models a **168-hour high-wind week** on an **open 571-bus SimBench EHV benchmark** with stylized `config.yaml` cost schedules — results must NOT be extrapolated linearly to annual national German TSO totals.
