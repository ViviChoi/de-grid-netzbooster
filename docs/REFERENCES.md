# Technical References

## Core Simulation & Optimization Stack
1. **SimBench (German Open Benchmark Grids & Time Series)**
   - S. Meinecke, D. Sarajlić, S. R. Drauz, A. Klettke, L.-P. Lauven, C. Rehtanz, A. Moser, and M. Braun, *"SimBench—A Benchmark Dataset of Electric Power Systems to Compare Innovative Solutions Based on Power Flow Analysis,"* Energies, vol. 13, no. 12, p. 3290, 2020. DOI: [10.3390/en13123290](https://doi.org/10.3390/en13123290)
   - Dataset code used: `1-EHV-mixed--0-sw` (380/220 kV stylized German Extra-High-Voltage transmission benchmark, Fraunhofer IEE / University of Kassel).
2. **PyPSA (Python for Power System Analysis)**
   - T. Brown, J. Hörsch, and D. Schlachtberger, *"PyPSA: Python for Power System Analysis,"* Journal of Open Research Software, vol. 6, no. 1, p. 4, 2018. DOI: [10.5334/jors.188](https://doi.org/10.5334/jors.188)
   - Cycle-based KVL LOPF formulation: J. Hörsch, H. Ronellenfitsch, D. Schlachtberger, and T. Brown, *"Linear optimal power flow using cycle flows,"* Electric Power Systems Research, vol. 158, pp. 126–135, 2018. DOI: [10.1016/j.epsr.2017.12.034](https://doi.org/10.1016/j.epsr.2017.12.034)
   - Native N-1 Security-Constrained LOPF (`optimize_security_constrained` via `sub_network.calculate_BODF()`).
3. **pandapower**
   - L. Thurner, A. Scheidler, F. Schäfer, J.-H. Menke, J. Dollichon, F. Meier, S. Meinecke, and M. Braun, *"pandapower—An Open-Source Python Tool for Convenient Modeling, Analysis, and Control of Electric Power Systems,"* IEEE Transactions on Power Systems, vol. 33, no. 6, pp. 6510–6521, 2018. DOI: [10.1109/TPWRS.2018.2829021](https://doi.org/10.1109/TPWRS.2018.2829021)
4. **HiGHS Linear & Mixed-Integer Solver**
   - Q. Huangfu and J. A. J. Hall, *"Parallelizing the dual revised simplex method,"* Mathematical Programming Computation, vol. 10, pp. 119–142, 2018. DOI: [10.1007/s12532-017-0130-5](https://doi.org/10.1007/s12532-017-0130-5)

## German Congestion, Redispatch 2.0 & Netzbooster Context *(to be expanded in Phase 4 & 6)*
5. **Bundesnetzagentur / SMARD / Netztransparenz.de** — Public German grid congestion management & Redispatch 2.0 regulatory framework (EnWG § 13, § 13a; NABEG 2.0).
6. **TransnetBW / TenneT / Amprion / 50Hertz** — German TSO Netzbooster ("virtual transmission line" grid-side BESS) pilot concepts (Kupferzell 250 MW, Audorf/Südlink context).
