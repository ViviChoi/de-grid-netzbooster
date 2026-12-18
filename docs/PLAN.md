# Implementation Plan — `04_DE_grid_netzbooster`

> **Spec Authority**: [PROMPT_CLAUDE_CODE_ZH.md](../PROMPT_CLAUDE_CODE_ZH.md) and [00_MASTER_BLUEPRINT_ZH.md](../../00_MASTER_BLUEPRINT_ZH.md)
> **Target Repo**: `/Users/macmini/Desktop/battery Project/04_DE_grid_netzbooster` (local branch `feat/de-grid-netzbooster`; **NEVER create remote GitHub repo or `git push`**).

## Global Constraints

- **Python & Env**: `/opt/homebrew/bin/python3.11` via `uv venv .venv --python /opt/homebrew/bin/python3.11`. Reproducible via `Makefile` (`make all` / `python -m de_grid.pipeline`) and `config.yaml` with fixed random seeds.
- **License & IP**: Full-repo MIT License (`LICENSE`). NEVER touch or copy any external university course files.
- **Zero-Wheel Standard Stack**:
  - Open German 380/220 kV EHV grid: `simbench` (`1-EHV-mixed--0-sw`, fallback to verified EHV code via `simbench.collect_all_simbench_codes()` if needed).
  - Grid optimization & N-1 SCLOPF: `PyPSA` + `HiGHS` (`highspy`) — native `import_from_pandapower_net()`, `optimize.optimize_security_constrained()`, `phase_shift_min/max`, `StorageUnit`, `n.pf(use_seed=True)`. NEVER hand-code custom PTDF/LODF/SCOPF matrices.
  - AC verification & geometry: `pandapower` (`runpp()`).
- **Dual Dependency Isolation**:
  - Root `requirements.txt`: ONLY lightweight Streamlit Cloud runtime deps (`streamlit`, `pandas`, `pyarrow`, `plotly`, `numpy` — pinned versions; MUST NOT contain `simbench`, `pypsa`, `pandapower`, `highspy`, `scipy`, `pytest`).
  - Root `requirements-pipeline.txt`: full offline modeling/test deps (pinned versions).
- **Data Size & Git Hygiene**: `.gitignore` excludes `.env`, `.venv/`, `data/raw/`, `references/`, `study/`, `.superpowers/`. `data/processed/` MUST stay `< 10 MB` total and be tracked in git for Streamlit Cloud read-only loading.
- **Honesty Banner & Benchmarks**: UI and `README.md` MUST prominently state `"Stylized Open German EHV Benchmark (SimBench 1-EHV-mixed) · PyPSA SCLOPF + AC Power Flow Verified — NOT confidential TSO SCADA topology"`. Benchmark context in `config/benchmarks_de_grid.yaml` uses public qualitative/order-of-magnitude German Redispatch 2.0 / Netzbooster references only (no fabricated unverified decimals).
- **Visual Standard**: `.streamlit/config.toml` (`#0F4C81` primary, `#FFFFFF` background, `#F6F8FA` secondary background, sans-serif), `st.set_page_config(layout="wide")`, Plotly `template="plotly_white"`, colorblind-safe Okabe-Ito / green-amber-red + line-style differentiation, top horizontal legends.
- **Falsifiable Hypotheses**: H1 (Copper-plate overloads & N-1 failures), H2 (PST reduces Redispatch 2.0 cost & wind curtailment), H3 (Netzbooster siting sensitivity & 168h multi-period SOC depletion reality for 1h vs 2h), H4 (DC-SCLOPF vs full AC power flow residual overload & 95% thermal margin tightening).
- **No Remote Side Effects**: NEVER run `gh repo create` or `git push`.

---

### Task 1: Project Scaffolding, Dual Dependencies & Day-1 SimBench/PyPSA Smoke Test

**Files to create:**
- `CLAUDE.md` (exact copy of `PROMPT_CLAUDE_CODE_ZH.md` between `任务书开始` and `任务书结束` or full prompt as project charter)
- `LICENSE` (MIT, copyright 2026 Jiawen)
- `pyproject.toml` (package `de_grid` under `src/de_grid/`, Python `>=3.11,<3.12`)
- `Makefile` (`install`, `smoke`, `test`, `all`, `app`, `check-app-env`)
- `config.yaml` (initial structured config with seed, EHV simbench code, stress scaling, marginal/redispatch costs, PST limits, Netzbooster specs 250 MW / 250 MWh & 500 MWh, thermal safety margins 1.00 & 0.95)
- `requirements.txt` (pinned lightweight web-only deps) & `requirements-pipeline.txt` (pinned full offline deps)
- `src/de_grid/__init__.py` & `src/de_grid/smoke_check.py` (15-40 line Day-1 real verification script)
- `docs/REFERENCES.md` & `docs/DEVIATIONS.md`
- `reports/phase_0.md`

**Requirements:**
1. Create `.venv` using `uv venv .venv --python /opt/homebrew/bin/python3.11` and install `simbench`, `pandapower`, `pypsa`, `highspy`, `scipy`, `pytest`, `pyyaml`, `pyarrow`, `plotly`, `streamlit`, `pandas`, `numpy`, and editable `-e .`. Pin exact installed versions into `requirements.txt` (web-only subset: `streamlit`, `pandas`, `pyarrow`, `plotly`, `numpy`) and `requirements-pipeline.txt` (full offline set).
2. Implement and run `src/de_grid/smoke_check.py`:
   - Load `simbench.get_simbench_net("1-EHV-mixed--0-sw")` (auto-discover an EHV code from `simbench.collect_all_simbench_codes()` if unavailable, record chosen code in `config.yaml` and `docs/DEVIATIONS.md`).
   - Run `pandapower.runpp(net)` and confirm convergence.
   - Import into `PyPSA` via `n.import_from_pandapower_net(net)` (cleanly map/handle any non-imported switches/elements if needed, documenting exact steps in `docs/DEVIATIONS.md`), run `n.lpf()` and `n.pf(use_seed=True)` and verify convergence + compare against `pandapower.runpp()`.
   - Run a minimal PyPSA optimization smoke check on this EHV network (or a 2-snapshot subset) verifying `n.optimize.optimize_security_constrained(branch_outages=..., solver_name="highs")`, `phase_shift_min/max`, `StorageUnit`, and `committable=True` compatibility on the installed PyPSA version. If `committable=True` + SCLOPF or `phase_shift_min/max` + SCLOPF hits a version limitation in `PyPSA`/`linopy`, record the exact error and clean workaround in `docs/DEVIATIONS.md` and `reports/phase_0.md` — NEVER hand-code custom PTDF/LODF matrices!
3. Write a fast unit test `tests/test_smoke_env.py` verifying package imports, `config.yaml` schema loading, and `HiGHS` solver availability. Run `pytest` and verify pristine output.
4. Record exact versions, smoke metrics, and verification results in `reports/phase_0.md`. Commit cleanly.

---

### Task 2: SimBench EHV Topology Audit, Regionalization & 168h Congestion Stress Week

**Files to create:**
- `src/de_grid/config.py` (typed YAML config loader + path resolution)
- `src/de_grid/network/builder.py` (loads verified SimBench EHV grid, extracts 380/220 kV bus coordinates/lines/generators/sgen/loads, assigns transparent North-wind vs South-load regional tags, maps European marginal & Redispatch 2.0 up/down costs, installs 2-3 controllable PST transformers `[-15°, +15°]` on main North-South corridors, and builds clean `PyPSA` + `pandapower` aligned network objects)
- `src/de_grid/data/stress_week.py` (extracts SimBench built-in time-series profiles, selects the highest North-to-South wind-stress contiguous 168-hour week + peak wind hour, applies reproducible scaling from `config.yaml` ONLY if natural grid margin prevents >100% copper-plate overloads, and saves `data/processed/topology_buses.parquet`, `data/processed/topology_lines.parquet`, `data/processed/stress_week_inputs.parquet`)
- `tests/test_network_builder.py`
- `reports/phase_1.md`

**Requirements:**
1. Follow TDD: write `tests/test_network_builder.py` first verifying bus/line/generator counts > 0, valid finite coordinates for Plotly topology plotting, North/South region tags assigned, 2-3 PST transformers configured with `[-15°, +15°]`, 168 contiguous hourly timestamps with zero NaNs, and both `pandapower.runpp()` and `PyPSA n.pf(use_seed=True)` converging on the peak hour.
2. Ensure clean, deterministic mapping between `pandapower` element indices and `PyPSA` element names so Task 3 can pass `PyPSA` dispatch directly back into `pandapower.runpp()` and `PyPSA n.pf()` without guesswork.
3. Update `config.yaml` & `docs/DEVIATIONS.md` with the exact selected SimBench EHV code, 168h week window, peak hour index, and any `wind_scale` / thermal stress multiplier used (and why).
4. Write `reports/phase_1.md` with full network audit table (buses, lines, transformers, total generation by fuel/RES, peak load, peak wind, scaling parameters, peak-hour base convergence). Commit cleanly.

---

### Task 3: Two-Stage Market-Grid Coupling, Native PyPSA SCLOPF & Netzbooster Siting Engine

**Files to create:**
- `src/de_grid/simulation/copper_plate.py` (Stage 1: single-zone unconstrained economic clearing with relaxed `s_nom = 1e6` over 168h -> market clearing price `MCP(t)` & scheduled dispatch `P_market(g, t)`; Stage 2: physical overload & N-1 contingency screening when feeding `P_market` into the constrained EHV grid via full AC power flow + N-1 outage sweep -> overload count, max loading %, overloaded MWh, Top-10 critical N-1 lines)
- `src/de_grid/simulation/redispatch_sclopf.py` (Stage 3: native `PyPSA + HiGHS` `optimize_security_constrained(branch_outages=top_critical_lines, solver_name="highs")` modeling Redispatch 2.0 deviations around `P_market(g, t)` with transparent up/down redispatch & wind curtailment costs for:
  - Scenario A: Pure thermal/curtailment Redispatch 2.0 (no PST, no BESS)
  - Scenario B: + Controllable PSTs (`phase_shift_min/max`, honoring Task 1 smoke compatibility)
  - Scenario C: + 250 MW / 250 MWh (1h) and 250 MW / 500 MWh (2h) Netzbooster `StorageUnit` (`RTE = 85%`, 168h SOC continuity, cyclic or fixed end-SOC) across 4 siting variants: Sending-end wind bus, Receiving-end load bus, Dual-end virtual transmission line [125 MW sending + 125 MW receiving], and Non-critical control bus)
- `src/de_grid/simulation/ac_audit.py` (Full AC verification loop: feeds DC-SCLOPF optimal dispatch back into `PyPSA n.pf(use_seed=True)` and/or `pandapower.runpp()`, compares DC vs AC branch loadings, logs bus voltages `[0.95, 1.05] p.u.`, and runs the H4 thermal margin tightening test `s_max_pu = 0.95`)
- `tests/test_grid_dispatch.py`

**Requirements:**
1. Strictly zero hand-coded PTDF/LODF/SCOPF matrices — use `PyPSA` native optimization (`optimize_security_constrained`, `StorageUnit`, `phase_shift_min/max`, `n.pf`). Pay special attention to modeling Redispatch 2.0 deviations cleanly in `PyPSA` (e.g., splitting each dispatchable generator into scheduled base + positive upward redispatch generator with upward cost + downward/curtailment adjustment, or explicit `linopy` extra constraints on `n.optimize.create_model()` — document exact formulation in `docs/DEVIATIONS.md`).
2. Write rigorous `pytest` tests in `tests/test_grid_dispatch.py` covering all spec acceptance gates:
   - Stage 1 copper-plate power balance exact (`|sum(gen) - sum(load)| < 1e-3`).
   - Physical N-1 feasibility for Scenarios A/B/C under critical contingencies.
   - Economic monotonicity: `Cost(B) <= Cost(A) + tol` and `Cost(C_best) <= Cost(B) + tol`.
   - Netzbooster 168h SOC bounds strictly in `[0, 1]` and energy conservation verified (`E_t = E_{t-1} + eta_ch * p_ch - p_dis / eta_dis`).
   - Full AC verification convergence 100% on tested snapshots with all bus voltages finite and recorded.
3. Run `pytest` and ensure all tests pass with clean output. Commit cleanly.

---

### Task 4: End-to-End Pipeline, Mode A/B Pre-Computed Packages & H1–H4 Verdicts

**Files to create:**
- `config/benchmarks_de_grid.yaml` (transparent public German Redispatch 2.0 & TransnetBW/TenneT Netzbooster order-of-magnitude context with citations — zero fabricated decimals)
- `src/de_grid/pipeline.py` (single CLI entrypoint `python -m de_grid.pipeline` / `make all` running Stages 1–4 reproducibly from `config.yaml`)
- `data/processed/` lightweight parquet outputs (strictly `< 10 MB` total!):
  - `mode_a_peak_n1_lines.parquet` & `mode_a_peak_n1_buses.parquet` (peak wind hour under Normal + each of Top-10 critical line outages × 4 scenarios: `Copper-Plate`, `Redispatch 2.0`, `+PST`, `+Netzbooster`)
  - `mode_a_summary.parquet` (per-outage × per-scenario max loading, overload count, cost, curtailed MW)
  - `mode_b_hourly_dispatch.parquet` (168h costs, wind curtailment MWh, max loading, Netzbooster charge/discharge/SOC for 1h & 2h)
  - `siting_comparison.parquet` (Sending vs Receiving vs Dual-End Virtual Line vs Non-Critical bus comparison)
  - `dc_vs_ac_audit.parquet` (DC vs AC line loading scatter & bus voltages under `s_max_pu = 1.00` vs `0.95`)
  - `hypotheses_verdicts.parquet` & `kpis_summary.json` (H1–H4 formal verdicts `PASS / FAIL / MIXED` + key metrics)
- `tests/test_pipeline_outputs.py` (validates parquet schemas, zero NaNs, total `data/processed/` size `< 10 MB`, H1–H4 verdicts present)
- `reports/phase_2.md`, `reports/phase_3.md`, `reports/phase_4.md`

**Requirements:**
1. Run `python -m de_grid.pipeline` end-to-end and verify clean execution and reproducible outputs.
2. Verify total size of `data/processed/` is well under `10 MB`.
3. Write detailed, honest `reports/phase_4.md` containing: H1–H4 verdict table (`PASS / FAIL / MIXED` with exact computed numbers), Top-5 critical N-1 contingencies table, Netzbooster siting ranking (highlighting 1h vs 2h SOC saturation behavior), and DC vs AC audit summary.
4. Run full `pytest` suite and verify all tests pass cleanly. Commit cleanly.

---

### Task 5: 5-Page English Interactive Streamlit + Plotly Grid Cockpit & Real Browser Verification

**Files to create:**
- `.streamlit/config.toml` (clean light theme: `primaryColor="#0F4C81"`, `backgroundColor="#FFFFFF"`, `secondaryBackgroundColor="#F6F8FA"`, `textColor="#1F2937"`, `font="sans serif"`)
- `app/utils.py` (strictly lightweight loader using ONLY `streamlit`, `pandas`, `pyarrow`, `plotly`, `numpy`; `@st.cache_data`; unified `plotly_white` styling & colorblind-safe Okabe-Ito / loading colorscale helpers; shared honesty banner & footer renderer)
- `app/Home.py` (Page 1: Germany Congestion & Netzbooster Cockpit — honesty banner, KPI cards, H1–H4 verdict scorecard, 4-scenario cost & curtailment breakdown)
- `app/pages/1_N1_Topology_Simulator.py` (Page 2: Mode A Interactive N-1 Outage & Topology Simulator — Plotly EHV interactive network map colored green/amber/red by loading %, dropdown to trip any Top-10 critical line, one-click scenario switch `Copper-Plate → Redispatch 2.0 → +PST → +Netzbooster`, live delta cost & max-loading metrics)
- `app/pages/2_168h_Stress_Week.py` (Page 3: Mode B 168-Hour Stress Week & Battery SOC Reality — hourly redispatch cost, wind curtailment, and 1h vs 2h Netzbooster SOC trajectories explicitly showing SOC saturation periods)
- `app/pages/3_Siting_and_AC_Audit.py` (Page 4: Netzbooster Siting & DC-vs-AC Physics Audit — 4-site economic comparison + DC-SCLOPF vs full AC line loading scatter & bus voltage distribution under `100%` vs `95%` margin)
- `app/pages/4_Operator_Notes.py` (Page 5: Grid Operator's Notes & Reality Check — Top-5 critical N-1 contingency technical post-mortem table + German Redispatch 2.0 / Netzbooster macro context & honest modeling boundaries)
- `tests/test_app_imports.py` (verifies `app/` never imports `pypsa`, `pandapower`, `simbench`, `highspy`, or `dotenv`, and all parquet files load cleanly)
- `reports/phase_5.md`

**Requirements:**
1. Follow the visual standard strictly: `layout="wide"`, `plotly_white`, colorblind-safe palette (lines also distinguished by width/dash for overloaded/outaged branches), horizontal top legends, cleanly formatted EUR/MW/MWh units.
2. Footer on every page: `"Grid: Open SimBench EHV (Fraunhofer IEE). Engine: PyPSA (SCLOPF), pandapower (AC PF) & HiGHS. MIT License"` (leave GitHub URL placeholder cleanly marked for later joint repo upload).
3. Launch local Streamlit server (`streamlit run app/Home.py --server.headless true --server.port 8501`), inspect ALL 5 pages in a real headless browser / Playwright / Chrome check (or capture rendered screenshots to `docs/screenshots/` for README + verify zero Streamlit exception tracebacks, zero NaN KPI cards, non-empty Plotly charts, cold start `< 5s`), then shut down the test server cleanly.
4. Record verification evidence in `reports/phase_5.md`. Commit cleanly.

---

### Task 6: Recruiter-Grade English README, Project Digest & Clean Lightweight Deployment Check

**Files to create / update:**
- `README.md` (recruiter-grade English report: 1-sentence positioning, prominent honesty banner, rendered screenshot(s) from `docs/screenshots/`, 4-scenario core results table with real numbers, H1–H4 verdicts, methodology & LaTeX equations for two-stage Copper-Plate → SCLOPF + AC verification + Netzbooster SOC, honest boundaries & limits, `<= 5` commands reproduction guide, repository tree, MIT license & references)
- `docs/DEVIATIONS.md` (finalized ADRs & PyPSA version behavior notes)
- `docs/REFERENCES.md` (finalized citations: Fraunhofer SimBench, PyPSA / Ronellenfitsch et al., pandapower, HiGHS, German Netztransparenz / Energy-Charts context)
- `docs/PROJECT_DIGEST.json` (lightweight machine-readable summary for the user's standalone learning toolkit: exact H1–H4 verdicts & computed KPIs, equation-to-`src/de_grid/...:line` anchors, Top-5 N-1 contingencies, siting comparison, ADRs, known limits)
- `reports/phase_6.md`

**Requirements:**
1. Verify clean deployment readiness: test creating a temporary clean virtualenv `.venv_app_check` with ONLY root `requirements.txt` (web-only deps), launch `streamlit run app/Home.py --server.headless true` to confirm zero missing imports and `< 5s` load, then delete `.venv_app_check` cleanly before finishing!
2. Run repository hygiene & secret audit:
   `git ls-files | grep -E "^(\.env|references/|data/raw/|study/|\.superpowers/)" | wc -l` MUST be `0`; total `data/processed/` size `< 10 MB`; full `pytest` suite passes cleanly.
3. **DO NOT run `gh repo create` or `git push`** — keep the finished repo 100% local on branch `feat/de-grid-netzbooster` and document exact local handoff status in `reports/phase_6.md`. Commit cleanly.
