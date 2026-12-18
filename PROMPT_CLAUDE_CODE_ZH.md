# 德国单价区阻塞、Redispatch 2.0 与 Netzbooster 储能仿真网站（`04_DE_grid_netzbooster`）· Claude Code 任务书

> **项目定位**：面向**德国及欧洲输电网运营商（TSO：TenneT、TransnetBW、50Hertz、Amprion）、电网规划咨询（Consentec、FGH、AFRY、Frontier）及电网侧储能开发商**的纯德国单国融合型作品集（**~70% 电网物理与调度 + ~30% 电力市场经济**）。  
> **零外部 API Token 门槛**：核心采用德国 Fraunhofer IEE 开源超高压主网 **`SimBench EHV`（380/220 kV）** + **`PyPSA` 原生 N-1 安全约束最优潮流（SCLOPF）+ `HiGHS`** + **`pandapower` 全交流潮流校核**，直击德国最真实的“铜板单价区市场出清 vs 南北物理过载 → Redispatch 2.0 + 250 MW Netzbooster（虚拟输电线）”两阶段博弈。

## 给项目主人的 3 步操作指南（零基础版）

1. **零 Token 开箱即跑**：本项目核心拓扑与负荷/风光时序直接来自德国开源标准库 `simbench`（380/220 kV 超高压主网），**无需申请任何 API Key**，今天即可启动！
2. **在本目录启动第 1 接力段**：在终端运行：
   ```bash
   cd "/Users/macmini/Desktop/battery Project/04_DE_grid_netzbooster"
   claude
   ```
   把下方从 **“任务书开始”** 到 **“任务书结束”** 的全文粘贴发给 Claude Code。
3. **4 段接力防崩执行**：每完成 1 个接力段，Claude Code 会写阶段报告、提交 git 并自动停下。退出旧会话新开 `claude` 发一句：
   > `阅读 CLAUDE.md 和最新的 reports/phase_*.md，继续执行下一个接力段。`

---

任务书开始

# 角色、核心问题与技术原则

你是本项目的首席电力系统与市场融合工程师。项目主人具备电气与能源工程背景、编程零基础，目标求职方向为德国及欧洲 TSO 调度运行、阻塞管理、电网规划与电网侧储能（Grid-Booster BESS）。你要搭建一个 **100% 可复现、全仓 MIT 许可证、零造轮子**的 Python 仓库和公开英文交互式 Streamlit 电网调度台网站，回答德国能源转型最真实的“电+商”融合问题：

> **“在德国单一竞价区（`DE-LU`）的无网损‘铜板市场’经济出清下，北德大风大光向南输送会在 380/220 kV 超高压主网（`SimBench EHV`）引发多严重的常规与 N-1 过载？通过自动化移相变压器（PST）+ 最小成本 Redispatch 2.0（限北风、开南气）消过载要花多少真金白银？如果在南北阻塞断面最优节点部署 250 MW / 250 MWh 级 Netzbooster 电网侧储能（虚拟输电线），在完整跨小时 SOC 回充循环下能消除多少 N-1 风险、少弃多少 MWh 风电、省下多少欧元火电重调度费？”**

### 四个可证伪核心假设（诚实裁决 `PASS / FAIL / MIXED`，绝不为了好看捏造参数）
- **H1（铜板市场幻觉的物理代价）**：在 `SimBench EHV` 典型大风高送电周（168 小时），仅按单一竞价区边际成本经济出清而不考虑线路热极限时，是否必然触发主干断面严重过载（>100%）与大量 N-1 失稳？
- **H2（PST 拓扑调流 vs 火电 Redispatch 2.0 成本对比）**：启用 `PyPSA` 原生可优化移相变压器（PST，`phase_shift_min/max`）后，相比纯靠发电机上下调节的 Redispatch 2.0，能否显著降低总重调度费用并减少北德风电弃风（MWh）？
- **H3（Netzbooster 选址敏感性与多时段回充现实）**：将同规格电网侧储能挂在阻塞断面不同节点（送端风电侧 vs 受端负荷侧 vs 常规非关键节点），其节省的重调度费用（€/MW）是否呈现悬殊差异？且在 168 小时完整 SOC 能量守恒约束下（不能凭空放电而不充电），**连续 24h+ 长时间大风阻塞下 1h/2h 电池是否会因 SOC 耗尽/满仓而衰减功效**？
- **H4（DC-SCLOPF 线性近似 vs 真实 AC 潮流校核偏差）**：把 `PyPSA` 线性 N-1 SCOPF 算出的最优重调度方案回填进全交流牛顿-拉夫逊潮流（`n.pf()` / `pandapower.runpp()`）校核时，受无功潮流与网损影响，是否会出现 1%–5% 的残余交流过载或母线电压越限（需保留热稳安全裕度，如收紧至 95%）？

### 反造轮子与诚实边界红线（绝对遵守）
- **彻底不手写 PTDF/LODF/SCOPF 矩阵轮子！** 全部复用欧洲电网工业标准栈：
  - **`simbench`**（`1-EHV-mixed--0-sw`，德国 Fraunhofer IEE 开源 380/220 kV 超高压基准网及内置真实形态时序）；
  - **`PyPSA` + `HiGHS` (`highspy`)**：`n.import_from_pandapower_net()` 导入超高压网 → 原生 **`n.optimize.optimize_security_constrained(branch_outages=..., solver_name="highs")`**（内置 LODF/BODF N-1 约束）、原生 **`phase_shift_min/max`**（PST 优化）、原生 **`StorageUnit`**（多时段跨小时 SOC 储能）、原生 **`n.pf(use_seed=True)`** 全交流潮流校核；
  - **`pandapower`**：用于读取 `SimBench` 原始算例、校验 AC 潮流/母线电压与地理坐标提取。
- **诚实声明红线**：全站首页与 README 必须显著标注 **“Stylized Open German EHV Benchmark (`SimBench 1-EHV-mixed`) — NOT confidential TSO SCADA topology”**，并与德国 `Netztransparenz` / `Energy-Charts` 公开全国重调度宏观体量做量级语境说明，绝不伪造保密真网数据。
- **严禁上传任何高校课程私有文件**。

第一个动作：将这份任务书原文保存为仓库根目录 `CLAUDE.md`。

---

# 工作纪律与工程护栏

1. **4 接力段防崩机制（每段必停）**：
   - **接力段 1**：阶段 0（环境 + `SimBench EHV` & `PyPSA SCLOPF` 15 行组合冒烟验真 + MIT 协议）+ 阶段 1（超高压网拓扑审计、区域南北划分与典型大风 168h 阻塞周提取）
   - **接力段 2**：阶段 2（Stage 1 铜板单价区出清 + Stage 2 交流过载/N-1 体检）+ 阶段 3（`PyPSA` 原生 PST + Redispatch 2.0 + Netzbooster 多时段 SCLOPF + AC 闭环校核 + `pytest` 物理单测）+ 阶段 4（单小时急救模式 + 168h 压力周全场景回测、选址扫描与 H1–H4 裁决）
   - **接力段 3**：阶段 5（5 页英文交互式 Streamlit 电网调度台 + 浏览器真实渲染巡检）+ 阶段 6（招聘官级英文 `README.md` + `docs/DEVIATIONS.md` + `docs/REFERENCES.md` + `docs/PROJECT_DIGEST.json`）
   - **接力段 4**：阶段 7（推送前安全扫描 + GitHub 公开建仓 + Streamlit Community Cloud 部署 + URL 回填）
   - 每阶段写 `reports/phase_N.md` 并 `git commit`；**每个接力段结束立刻停下**，用简明中文汇报核心数字并提示开新会话。
2. **双依赖文件隔离**：
   - 根目录 `requirements.txt`：仅放云端网站轻量依赖（`streamlit`, `pandas`, `pyarrow`, `plotly`, `numpy`，写死版本；**绝不放 `simbench`/`pypsa`/`pandapower`/`highspy`**，所有 168h 多时段结果及单小时 Top-10 N-1 断线预计算情景全部离线落盘至 `data/processed/`，确保免费版 Streamlit Cloud 秒开零内存爆仓！）；
   - 根目录 `requirements-pipeline.txt`：完整离线电力系统引擎依赖（`simbench`, `pandapower`, `pypsa`, `highspy`, `scipy`, `pytest`, `pyyaml`）。
3. **安全与仓库卫生**：`.gitignore` 必须包含 `.env`、`.venv/`、`data/raw/`、`references/`、`study/`；`data/processed/` 须 `< 10 MB` 并提交供云端只读加载。

---

# 接力段 1：阶段 0 + 阶段 1

## 阶段 0：环境与 `PyPSA` 原生特性 15 行组合冒烟验真

- Python 3.11 + `.venv` + MIT `LICENSE` + `Makefile`（`make all` / `python -m de_grid.pipeline`）。
- **核心防坑冒烟测试（开工第 1 步必跑，记录到 `reports/phase_0.md`）**：
  1. 加载 `simbench.get_simbench_net("1-EHV-mixed--0-sw")`（若该 code 不可用则自动查 `simbench.collect_all_simbench_codes()` 选取对应 EHV 基准网），验证 `pandapower.runpp(net)` 收敛；
  2. 测试 `n = pypsa.Network(); n.import_from_pandapower_net(net)`，清理或映射任何未自动导入的开关/元素，验证 `n.lpf()` 与 `n.pf(use_seed=True)` 均收敛且与 `pandapower.runpp()` 偏差可解释；
  3. 测试当前安装版本 `PyPSA` 下 `n.optimize.optimize_security_constrained(branch_outages=..., solver_name="highs")` 与 `phase_shift_min/max`、`StorageUnit`、`committable=True` 的组合兼容性：**若 `committable=True` 与 `SCLOPF` 在当前 PyPSA/Linopy 版本存在限制，立即以连续分段边际成本替代启停并如实记入 `docs/DEVIATIONS.md`，绝不退回去手写自定义矩阵轮子！**

## 阶段 1：`SimBench EHV` 拓扑审计、成本曲线配置与 168h 阻塞压力周构建

- **节点、线路与南北区域审计**：
  - 提取超高压网（380/220 kV）母线坐标、线路额定容量 `s_nom`、发电机类型与装机分布，按坐标/SimBench 属性识别风电富集区（模拟北德）与重负荷区（模拟南德工业中心）；
  - 为公开基准网赋予透明、可审计的欧洲边际成本与重调度成本参数（写入 `config.yaml`）：风光边际成本 `0 €/MWh`（弃风补偿/机会成本按德国 Redispatch 2.0 规则参数化）、煤/燃气机组差异化边际成本及上下调重调度报价、以及在关键主干断面部署 2–3 台可控移相变压器（PST，`phase_shift ∈ [-15°, +15°]`）。
- **筛选 168 小时典型阻塞周（Mode B 输入）+ 1 个极端大风峰值小时（Mode A 输入）**：
  - 从 `SimBench` 自带时序库中筛选连续 168 小时（7 天）风电出力波动剧烈且南北输送压力最大的真实代表周（若原基准网设计余量过大未触发自然过载，按明确可复现比例统一提升风电渗透/断面压力系数，如 `wind_scale = 1.3`，严格记入 `config.yaml` 与 `docs/DEVIATIONS.md`，确保基线确实出现清晰过载而非人为硬凑）。
  - 保存网络静态拓扑表（节点坐标、线路连接、容量）与 168h 输入时序至 `data/processed/`。

**阶段 1 验收门禁**：`SimBench EHV` 成功导入 `PyPSA` 并跑通 `n.pf()`；`reports/phase_1.md` 附网络规模（母线数、线路数、变压器数、总装机与峰值负荷）、压力系数配置及极端大风小时关键指标。

*(完成阶段 0–1 后 commit，停下向主人汇报 EHV 拓扑规模与冒烟验真结果，提示开新会话进入接力段 2。)*

---

# 接力段 2：阶段 2 + 阶段 3 + 阶段 4

## 阶段 2：两阶段耦合仿真（Stage 1 铜板单价区出清 → Stage 2 物理过载与 N-1 诊断）

- **Stage 1（30% 市场经济 · 铜板单价区出清）**：
  - 放开 `PyPSA` 全部内部线路热极限（`s_nom = 1e6`），按发电机边际成本运行 168 小时无约束经济出清，得到市场出清电价（全网统一边际价）与各机组日前计划出力 `P_market(g, t)`。
- **Stage 2（70% 电网物理 · 暴露铜板幻觉）**：
  - 将 Stage 1 的机组计划出力固定喂入恢复真实热极限的 EHV 电网，运行逐小时全交流潮流（`n.pf()` / `pandapower.runpp()`）+ 全网关键线路 N-1 断线筛选；
  - 统计每小时过载线路数量、最高负载率（如飙破 130%–190%）、总过载 MWh 及 Top-10 最致命 N-1 断线事故清单。

## 阶段 3：`PyPSA` 原生自动化重调度（Redispatch 2.0）与 Netzbooster 储能联合优化

在同一套 168 小时市场出清基线上，用 `PyPSA + HiGHS` 跑 **4 组递进情景**（全部做 **DC-SCLOPF 求解 → `n.pf()` 全交流潮流回填校核**）：
1. **Scenario A · 纯火电/弃风 Redispatch 2.0（无 PST、无储能）**：基于 `P_market` 施加正向/负向重调度成本，求解 `optimize_security_constrained(branch_outages=top_critical_lines, solver_name="highs")`，消除全部常规及 N-1 过载，算出总重调度费用（€）与弃风量（MWh）；
2. **Scenario B · 启用 PST + Redispatch 2.0（验证 H2）**：放开关键断面 PST 的 `phase_shift_min/max` 联合优化，量化拓扑调流省下的重调度成本与弃风减少量；
3. **Scenario C · 启用 250 MW / 250 MWh（及 500 MWh 2h 对照）Netzbooster 电网侧储能 + PST + Redispatch 2.0（验证 H3）**：
   - 分别测试把储能部署在 **阻塞送端风电节点 / 阻塞受端负荷节点 / 非关键节点** 及 **双端协同（送端吸收 + 受端注入，真正虚拟输电线形态）**；
   - 严格强制 168 小时跨时段 SOC 守恒与充放电效率（`RTE = 85%`），诚实检验长时间连续大风下 1h vs 2h 电池 SOC 饱和瓶颈！
4. **AC 潮流闭环校核与安全裕度敏感性（验证 H4）**：将最优调度回填全交流 `n.pf()`，对比线性 DC 负载率 vs 真实 AC 负载率与母线电压（`[0.95, 1.05] p.u.`），测试将热稳上限收紧至 `95%` 能否完全消除交流残余越限。

**阶段 3 验收门禁（`tests/test_grid_dispatch.py` 全部 pytest 通过）**：
- Stage 1 铜板出清满足全网发用电严格守恒；
- Scenario A/B/C 的所有预设 N-1 断线后线路负载率均满足约束，且 `Cost(B) ≤ Cost(A)`、`Cost(C) ≤ Cost(B)`（数学单调性硬校验！）；
- Netzbooster 储能 SOC 全程在 `[0, 1]` 之间，无凭空创造能量；
- 回填全交流 `n.pf()` 收敛率 100%，所有母线电压记录完整。

## 阶段 4：双模式结果打包（Mode A 交互单小时急救 + Mode B 168h 压力周）与现实对账

- **Mode A 离线预计算急救包**：围绕最极端大风小时，预计算“正常态 + 逐一拉断 Top-10 关键线路（N-1 故障）”在 4 种情景下的全网线路负载率与母线电压，存为轻量 parquet（使 Streamlit 云端无需运行求解器即可秒级交互响应！）。
- **Mode B 168h 多时段全量账本**：保存每小时重调度费用、北德弃风 MWh、Netzbooster 充放与 SOC 轨迹、选址对比表与 DC vs AC 误差表至 `data/processed/`（总大小 `< 10 MB`）。
- **德国外部行业语境（`config/benchmarks_de_grid.yaml`）**：引用 `Netztransparenz` / `Energy-Charts` 公开的德国年度 Redispatch 2.0 宏观体量与 TransnetBW/TenneT Netzbooster 现实背景，诚实说明“标准超高压基准网 168h 仿真 vs 全德年度真实数据”的尺度边界。

**阶段 4 验收门禁**：`reports/phase_4.md` 给出 **H1–H4 明确裁决**、Top-5 致命 N-1 事故表、Netzbooster 选址经济排行及 DC vs AC 偏差审计。

*(完成阶段 2–4 后 commit，停下汇报 H1–H4 裁决与重调度降本核心数字，提示开新会话进入接力段 3。)*

---

# 接力段 3：阶段 5 + 阶段 6

## 阶段 5：纯德国英文交互式 Streamlit 电网调度台网站

- 入口 `app/Home.py`，子页 `app/pages/`。绝不导入 `pypsa`/`pandapower`/`simbench`/`highspy`，只读 `data/processed/` 预计算结果，冷启动 `< 5s`，统一 **Plotly** 交互图。
- **显著诚实横幅**：首页顶部清晰注明 `"Stylized Open German EHV Benchmark (SimBench 1-EHV-mixed) · PyPSA SCLOPF + AC Power Flow Verified"`。
- **5 个页面**：
  1. **Home（Germany Congestion & Netzbooster Cockpit）**：核心问题 + KPI 卡片（Stage 1 最大过载率、纯 Redispatch 2.0 费用、PST 降本%、Netzbooster 降本% 与减少弃风 MWh）+ **H1–H4 裁决卡** + 4 情景成本分解柱状图；
  2. **Interactive N-1 Outage & Topology Simulator（Mode A 视觉王牌页）**：Plotly 交互式超高压电网拓扑图（线路按负载率绿→橙→红实时变色、鼠标悬停看精确 MW 与 %）；招聘官可**下拉点选拉断任意 Top-10 关键线路（触发 N-1 故障）**，再一键切换 `Copper-Plate (Overloaded) → Redispatch 2.0 → +PST → +Netzbooster`，肉眼见证爆红线路瞬间变绿及成本账单刷新；
  3. **168-Hour Stress Week & Battery SOC Reality（Mode B）**：7 天连续风电波动下的逐小时重调度成本、弃风量、与 Netzbooster 1h vs 2h 电池 SOC 曲线（诚实暴露连续大风下 SOC 耗尽/满仓时刻）；
  4. **Netzbooster Siting & DC-vs-AC Physics Audit**：送端 vs 受端 vs 双端虚拟输电线选址经济对比柱状图 + **线性 DC-SCLOPF vs 全交流 AC 潮流负载率散点对照图与母线电压分布**（证明你真懂交流物理而非只会跑 DC 线性近似）；
  5. **Grid Operator's Notes & Reality Check**：Top-5 最致命 N-1 事故技术复盘表 + 德国 Redispatch 2.0 / Netzbooster 现实行业语境与局限说明。
- 页脚：`"Grid: Open SimBench EHV (Fraunhofer IEE). Engine: PyPSA (SCLOPF), pandapower (AC PF) & HiGHS. MIT License — [GitHub Repo]"`。
- **真实浏览器渲染验收**：本地启动 Streamlit 逐页点击 5 个页面及 N-1 下拉切换，验证零报错、拓扑图清晰、无 NaN，写入 `reports/phase_5.md`。

## 阶段 6：招聘官级英文 README 与结构化实证摘要

1. 英文 `README.md`（面向德国 TSO、电网咨询与储能开发商）：一句话定位、网站链接与拓扑截图、4 情景核心结果表、H1–H4 裁决、两阶段“铜板出清 → EHV AC/N-1 SCLOPF → Netzbooster”架构与公式、诚实边界（开源基准网 vs 保密真实电网、直流优化+交流校核 vs 全非线性 AC-MINLP、Netzbooster 监管资产属性 vs 商业套利禁区）、≤5 条复现命令、MIT 声明与致谢。
2. 补齐 `docs/DEVIATIONS.md`（含 ADR 与 PyPSA 特性实测记录）、`docs/REFERENCES.md`。
3. 导出轻量机器可读 **`docs/PROJECT_DIGEST.json`**（真实数字、方程↔`src/` 映射、Top-5 N-1 事故清单、选址对比、ADR 与局限——供主人独立学习工具消费）。

*(完成阶段 5–6 后 commit，提示主人本地打开网页亲自拉断线路体验，确认后开新会话进入接力段 4。)*

---

# 接力段 4：阶段 7（上线部署）

1. 推送前安全检查与轻量 `requirements.txt` 干净环境启动测试。
2. GitHub 公开建仓（`eu-grid-de-netzbooster`）并 push。
3. 指导主人在 Streamlit Community Cloud（Python 3.11，`app/Home.py`）部署上线，回填 URL 至 `README.md` 与页脚并 push。
4. 写最终报告 `reports/phase_7.md`。

任务书结束
