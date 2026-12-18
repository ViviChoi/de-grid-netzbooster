# Technical References

## Core Simulation & Optimization Stack
1. **SimBench (Fraunhofer IEE / University of Kassel — Open German Benchmark Grids & Time Series)**
   - S. Meinecke, D. Sarajlić, S. R. Drauz, A. Klettke, L.-P. Lauven, C. Rehtanz, A. Moser, and M. Braun, *"SimBench—A Benchmark Dataset of Electric Power Systems to Compare Innovative Solutions Based on Power Flow Analysis,"* Energies, vol. 13, no. 12, p. 3290, 2020. DOI: [10.3390/en13123290](https://doi.org/10.3390/en13123290)
   - Dataset code used: `1-EHV-mixed--0-sw` (380/220 kV stylized German Extra-High-Voltage transmission benchmark: 3,085 raw buses amalgamated via closed bus-bus switches to 571 buses, 849 lines, 209 transformers, 570 generators, 390 loads, 15-min annual time series resampled to hourly means).
2. **PyPSA (Python for Power System Analysis) & Cycle-Based KVL LOPF**
   - T. Brown, J. Hörsch, and D. Schlachtberger, *"PyPSA: Python for Power System Analysis,"* Journal of Open Research Software, vol. 6, no. 1, p. 4, 2018. DOI: [10.5334/jors.188](https://doi.org/10.5334/jors.188)
   - Cycle-based Kirchhoff Voltage Law (KVL) formulation (basis of PyPSA's `cycle_matrix(apply_weights=False)` PST extension in `DEV-003`): J. Hörsch, H. Ronellenfitsch, D. Schlachtberger, and T. Brown, *"Linear optimal power flow using cycle flows,"* Electric Power Systems Research, vol. 158, pp. 126–135, 2018. DOI: [10.1016/j.epsr.2017.12.034](https://doi.org/10.1016/j.epsr.2017.12.034)
   - Native N-1 Security-Constrained LOPF implemented via `pypsa==1.2.4` `sub_network.calculate_BODF()` and `n.optimize.optimize_security_constrained()`.
3. **pandapower (Independent AC Power Flow Cross-Validation)**
   - L. Thurner, A. Scheidler, F. Schäfer, J.-H. Menke, J. Dollichon, F. Meier, S. Meinecke, and M. Braun, *"pandapower—An Open-Source Python Tool for Convenient Modeling, Analysis, and Control of Electric Power Systems,"* IEEE Transactions on Power Systems, vol. 33, no. 6, pp. 6510–6521, 2018. DOI: [10.1109/TPWRS.2018.2829021](https://doi.org/10.1109/TPWRS.2018.2829021)
   - Used in `pandapower==3.5.6` to cross-verify PyPSA AC Newton-Raphson PF solutions (`max |ΔV| <= 8.37e-14 p.u.`, `max |ΔP0| <= 2.23e-9 MW`).
4. **HiGHS Linear & Mixed-Integer Optimization Solver**
   - Q. Huangfu and J. A. J. Hall, *"Parallelizing the dual revised simplex method,"* Mathematical Programming Computation, vol. 10, pp. 119–142, 2018. DOI: [10.1007/s12532-017-0130-5](https://doi.org/10.1007/s12532-017-0130-5)
   - Executed via `highspy==1.16.1` and `linopy==0.10.1`.

## German Grid Congestion, Redispatch 2.0 & Netzbooster Context
5. **Bundesnetzagentur / SMARD.de** — Public German electricity market & grid congestion management (*Netzengpassmanagement*) statistics (order-of-magnitude annual reporting context in `config/benchmarks_de_grid.yaml`: `~€4.2 bn` in 2022, `~34 TWh / ~€3.1 bn` in 2023, `~€2.95 bn` in 2024). URL: [https://www.smard.de/](https://www.smard.de/)
6. **Netztransparenz.de** — Joint German TSO platform for Redispatch 2.0 regulatory transparency & settlement reporting under EnWG §§ 13, 13a and NABEG 2.0 (active since October 2021). URL: [https://www.netztransparenz.de/](https://www.netztransparenz.de/)
7. **Energy-Charts (Fraunhofer ISE)** — Public German generation, wind curtailment, and wholesale electricity price context. URL: [https://energy-charts.info/](https://energy-charts.info/)
8. **German TSO Netzbooster Context (Storage-as-Transmission Asset / *Netzbetriebsmittel*)** — Public Netzentwicklungsplan (NEP) context for regulated grid-side battery buffers barred from commercial arbitrage, anchored on **TransnetBW Netzbooster Kupferzell** (`250 MW / 250 MWh`, concept anchored in NEP 2019, construction groundbreaking June 2024, supplier: Fluence), alongside broader TenneT / Amprion / 50Hertz grid-booster concepts (`config/benchmarks_de_grid.yaml`).

## Visualization & Runtime Stack
9. **Streamlit** (`1.68.0`), **Plotly** (`7.2.0`), **pandas** (`2.3.3`), **PyArrow** (`26.0.1`), **NumPy** (`2.4.6`) — light-weight web-only runtime pinned in root `requirements.txt` (zero solver dependencies required to serve the interactive dashboard).

> **Data Honesty Note:** No confidential TSO SCADA topology, internal dispatch tariffs, or proprietary bidding curves are used or cited anywhere in this repository. All quantitative simulation outputs originate solely from open SimBench `1-EHV-mixed--0-sw` profiles and transparent stylized `config.yaml` cost assumptions.
