# M02 v5：五类必需单元的分类、来源登记与入库接口

日期 2026-11-22。本文记录 DSH 在 M02 交接任务上的第一项工作成果：把 DFF_RESET / DFF_SET / LATCH_N / TIEHI / TIELO
从「预检直接 `unsupported`」推进到**分类、语义验证、来源登记、预检分派、入库接口全部打通**，
并打通静态 tie 单元的真实表征生产者。**M02 仍未通过**：五类单元都还没有平台可执行的生成生产者，
DFF_RESET/DFF_SET 缺 PEX 与完整 Liberty，7T 无任何五类单元的真实物理来源，双库 Ibex 与科学结论均未执行。
本文件只记录已经真实执行或真实加载的内容；未执行的一律标为未执行。

## 1. 本轮交付边界

| 层面 | 本轮状态 |
| --- | --- |
| 分类与语义验证 | **完成**：8 个函数、4 个类别、逐类 Liberty 语义验证（fail closed） |
| 入库接口 | **完成**：需求表 v3、目录 v3、逐类 Liberty 准入、保留来源登记、保留来源禁止伪造生成 |
| 预检分派 | **完成**：v5 配置真实加载；8 需求 × 4 坐标逐项给出具体缺项码 |
| 静态 tie 表征生产者 | **完成并真实执行**：TIEHI/TIELO 两路静态漏电测量 accepted，结果与历史证据一致 |
| 网页演示 | **完成（隔离实例、真实浏览器）**：真实读取 v5 配置，UI 渲染 32 条具体缺口，0 页面错误 |
| 生成来源 | **部分完成（本轮推进）**：tie 的来源派生生成生产者已实现在平台代码内（`sourceDerivativeGeneration.ts`），
由平台构建的 job plan 在固定研究镜像中真实执行并精确复现合格 tie 版图（LEF/记录摘要一致）。
**平台 5 阶段工作流接线仍未完成**（generationRuntime/candidateWorkflowInputs/组库入口）；FF/latch 组合生产者未移植 |
| 顺序/锁存表征生产者 | **未完成**：`sequentialProducer` / `latchProducer` 明确缺失并 fail closed |
| 原生 EDA / 双库 Ibex / 科研结论 | **未执行** |

## 2. 新增与修改的公共接口（相对仓库根）

### 2.1 分类与语义验证（新）

`server/modules/acgCellgen/cellClassSemantics.ts`（新文件）

```ts
type ResearchFunction='INV'|'NAND2'|'BUF'|'DFF_RESET'|'DFF_SET'|'LATCH_N'|'TIEHI'|'TIELO';
type ResearchCellClass='combinational'|'static-tie'|'sequential'|'transparent-latch';
RESEARCH_FUNCTIONS: readonly ResearchFunction[]
researchCellClass(fn): ResearchCellClass
verifyResearchCell(block, master, fn, {allowSiblingConstantOutputs?}): VerifiedResearchCell
```

逐类规则（全部 fail closed，任何歧义/未知分组直接抛错）：

| 类别 | 必须满足 | 明确拒绝 |
| --- | --- | --- |
| combinational (INV/NAND2/BUF) | 单输出、输入数 1/2/1、function 与真值表一致 | three_state、ff/latch/statetable、特殊单元组 |
| static-tie (TIEHI/TIELO) | 零 input pin、恰好一个常量输出（TIEHI=1、TIELO=0）、PG 角色唯一 | 任何 `timing`/`ff`/`latch`/`statetable` 组、非恒定输出 |
| sequential (DFF_RESET/DFF_SET) | 恰好 1 个 `ff` 组；`clocked_on`→唯一 clock、`next_state`→唯一 data；RESET 必含 `clear` 且无 `preset`，SET 反之；异步控制极性由 `!PIN` 判定 | `latch`/`statetable`、缺/多异步控制、极性不明 |
| transparent-latch (LATCH_N) | 恰好 1 个 `latch` 组；`data_in`→唯一 data；`enable` 必须恰为 `E` 或 `!E`（LATCH_N 要求 `!E`） | `ff`/`statetable`、与非门控表达式 |

官方参照（真实单 cell 块，取自 `dtco-m0-inputs/sky130-bundle/physical/orfs_sky130_fd_sc_hd__tt_025C_1v80.lib`；
同目录下的非 orfs 同名 `.lib` 是 git-lfs 占位指针，禁止使用）：`sky130_fd_sc_hd__conb_1`（HI=1/LO=0 双常量输出，
TIEHI/TIELO 共用）→ `dfrtp_1`（RESET_B active-low）→ `dfstp_2`（SET_B active-low）→ `dlxtn_1`（GATE_N 低电平透明）。
已用真实块逐一验证通过（官方 tie 用 `allowSiblingConstantOutputs`，研究 tie 仍要求唯一常量输出）。

### 2.2 需求表 v3

`server/modules/acgCellgen/libraryRequirements.ts`
- 新增 `acg.research-library-requirements.v3`：`items[].function` 接受 8 个函数，`unsupported` 保留。
- v2 解析逐字节兼容（现有 7 个测试原样通过，`verifyCombinationalCell` 签名与语义保持不变）。
- `matchLibraryRequirements` 按 `req.function` 分派 `verifyResearchCell`；原有全部约束不变：
  catalogEntry 绑定一致、master 唯一且不与官方冲突、`sourceOfficialMaster` 必须存在、`validateBridge`、
  `accepted && PASS`、`scanLibcharLiberty.sha256 === cell.liberty.sha256`、单 cell Liberty、官方与生成单元分别语义验证。

### 2.3 目录 v3

`server/modules/acgCellgen/experimentalCatalog.ts`
- 新增 `acg.experimental-catalog.v3`：`cells[]` 支持 4 个 `charCategory`，新增
  `charSemantics`、`generationSource`（`native-mr` | `retained-derivative` | `retained-input`）、可选
  `charSemantics.producer`（直接绑定真实生产者脚本 path+sha256，并必须与配置内同类键一致）。
- `generationSource:'native-mr'` 仍走原有完整校验（镜像 inspect、native profile 生成三元组等），未放宽。
- 新增保留来源配置 schema `acg.retained-cell-config.v1`（无容器/无生成三元组要求）：
  `cell{master,subckt,height,charCategory,netlist,gds,lef,lefEvidence,pv,pex?,extractionEvidence?,liberty?}`、
  `lefProfile`、`provenance`、`charRuntime{...}`、`limitations`。全部引用按真实文件 + sha256 校验；
  retained 的 static-tie 若绑定 bridgeTemplate，也会交叉校验零输入/常量/真值表/端口。
- `config:null` 仅允许 `retained-input` 且必须带 `sourceAbsenceReason`（用于真实无来源的 7T）。
- API：`CatalogCell.generationSource?`（undefined⇒`native-mr`）、`catalogCellGenerationSource(catalog,id)`、
  `catalogCellIdentity` 对 retained 条目返回内容寻址 identity（`retained:true`，无原生 profile 语义）。

### 2.4 预检

`server/modules/acgCellgen/researchLibraryPreflight.ts`
- 逐项先解析目录条目：`native-mr` 走原路径；保留来源条目报
  `generation-source-missing`（附 provenance 路径或 sourceAbsenceReason），
  缺少同类生产者时追加 `producer-not-integrated`（点名 `sequentialProducer`/`latchProducer`），
  函数不一致报 `semantics-mismatch`；不再对保留条目做 nativeProfiles 检查。
- v2 需求表输出保持不变（回归测试锁定）。

### 2.5 静态 tie 表征生产者（真实、已执行）

- 新脚本 `scripts/acg_cellgen/static_char.py`（schema `acg.static-char.v1`），复用
  `char_bridge.py` 的 kernel（该文件未修改，sha256 不变）：reference = `scan_libchar.power_tables`
  的单静态 replica 计划，direct = `char_bridge.direct_static` 独立 `.meas`，对称 5% 规则，
  输出 `acg.char-bridge-result.v1` + 常量 Liberty（无 timing arc、无 input pin、cell_leakage_power、pg_pin、area）。
- `charInputs.ts` 允许零输入但要求恰好 output/power/ground 三端口与常量真值表；
  `charRuntime.ts` 按模板是否零输入分派；`nativePlan.ts` 静态路径使用相同 argv/timeout 契约；
  `diagnosticConfig.ts` 新增可选 hash 校验的 `charRuntime.staticChar`。
- 测试 `scripts/acg_cellgen/test_static_char.py`：12 用例（1 次真实 ngspice + 11 项 fail-closed 负例/绑定检查）。

### 2.6 库准备

`server/modules/acgCellgen/libraryPreparation.ts`
- 接受 v3 需求表；对 `generationSource !== 'native-mr'` 的条目**不预留工作流**，直接终态 blocked，
  issue 为 `No platform generation producer for retained source (generation-source-missing)`。
  v2 行为不变。

### 2.7 实验引导（修复 v3 回归风险）

`server/modules/acgCellgen/experimentalBootstrap.ts`（Lead 修改）
- 只为 `generationSource === 'native-mr'` 的 cell 建立 diagnostic 实例（retained 的 ref 不是
  `acg.diagnostic-config.v1`，实例化会让整个 worker 引导失败）。
- `experimentalSnapshotMatches` 对 retained identity 一律返回 false（本轮不可分派）。
- 已用真实 v5 目录做静态守卫验证：retained identity 被拒、native identity 通过
  （`evidence/acg-m02-v5-interface-v1/bootstrap-retained-guard.json`）。

### 2.8 验收入口

`scripts/validate-m2-automation.mjs`：`interaction` 组新增 4 个测试文件，adapters 组 python 命令加入
`test_static_char`（含 1 次真实 ngspice 静态测量）。全部组实测 PASS。

### 2.9 来源派生生成生产者（生成来源，真实、已执行）

- 新脚本 `scripts/acg_cellgen/source_derivative.py`：参数化、版本化的生成来源生产者（schema
  `acg.source-derivative.v1`），在固定研究 KLayout 镜像内运行，把合格父标准单元版图派生成声明式研究变体：
  只增加声明的 M1 桥、只改 A/Y 两个文本标签，并逐项审计：原 layer 记录/属性不丢失、每层 XOR 为空、
  桥只连接目标电源与 A、与原输出及对侧电源不相交、GDS 序列化前后记录一致、LEF 不出现父输入 A 引脚与 X 对称。
- `scripts/acg_cellgen/run_source_derivative.py`：host 侧执行器（固定镜像、只读挂载全部引用文件、超时/KILL、
  产物路径回写、执行回执）。
- `scripts/acg_cellgen/test_source_derivative.py`：3 个真实用例（正例 + 两负例）。
- **真实运行结果**：用真实父 INV 9T 版图派生 tie 单元，只花 4.0 s（镜像
  `sha256:412b8b51…`，exit 0），产出的 tiehi/tielo **LEF 与历史合格件字节一致**
  （`bbd87b87…`, `c0abe880…`），**GDS 规范记录摘要与历史件完全一致**（`e6b9550c…`, `1f89c4d7…`；
  GDS 原始字节因 GDSII 时间戳而不同，故用规范记录摘要比对）。证据：`evidence/acg-m02-source-derivative-v1/`
  （receipt `bed2a746…`）。
- 目录 v3 新可选键 `derivative={producer,request}`（仅 `retained-derivative` 且 config 绑定时允许）：
  校验生产者必须是已安装的 `source_derivative.py` 且哈希一致、请求必须是完整哈希绑定的
  `acg.source-derivative.v1`、且保留单元的 netlist 哈希必须等于请求中同名 cell 的 netlist 哈希。
  helper：`catalogCellDerivative(catalog,id)`。
- v5 已绑定：`ibex_tiehi_9t` / `ibex_tielo_9t` 的 derivative 指向真实生产者
  （`a1f80292…`）与请求 `e986793d…`；预检消息明确写「生产者与请求已绑定，平台 generation 阶段接线待完成」。

### 2.10 平台 generation 计划支持来源派生（本轮新增，真实执行）

- 新模块 `server/modules/acgCellgen/sourceDerivativeGeneration.ts`：
  - `loadDerivativeBinding`：校验 `{producer,request,files}` 绑定；request 为 `acg.source-derivative.v1`，
    其引用路径必须是 `/work/input/<rel>` 且与 `files` 中同名真实文件哈希**逐一相同**（父 GDS/父网表/父 LEF/
    层映射/LEF writer/两个派生网表）；producer 必须是已安装的 `source_derivative.py`。
  - `buildDerivativeGenerationInputs`：把全部绑定文件 + producer + request 冻结成 job 输入（逐字节复核）。
  - `buildDerivativeGenerationPlan`：构建**单步** native 计划——固定镜像内
    `/usr/bin/klayout -b -r /work/input/derivative/source_derivative.py`，workspace 挂载 `/work`，
    `nativeGeneration=false` 标签写进计划 warnings/step description。
  - `parseDerivativeGenerationOutput`：独立校验产物——geometry-result schema/status、`nativeGeneration/nativePvRun/
    nativeSimulationRun` 均为 false、GDS 头、LEF 引脚（输出+电源、无父输入 A、无 X 对称）、
    `generation-evidence` 的 master/gds sha/producer sha/request sha/audits 与冻结 identity 绑定；
    `derivativeGenerationArtifacts` 只声明 `generation`(evidence) + `gds` 两个角色，不伪造 MR 生成清单。
- **真实执行证据**：`scripts/acg_cellgen/verify-source-derivative-generation.mjs` 用平台代码构建计划并真实执行
  （镜像 `44122268…`，即既有研究镜像，含 KLayout 0.30.5 + pya），两个 tie 单元各 ~4.8/5.0 s、exit 0；
  派生 LEF 与合格件**字节一致**（`bbd87b87…`/`c0abe880…`），GDS 规范记录摘要一致
  （`e6b9550c…`/`1f89c4d7…`）；`parseDerivativeGenerationOutput` 全部校验通过。
  证据：`evidence/acg-m02-derivative-generation-v1/`（receipt `a29e374f…`，request `df03b2ec…`，
  binding `e0bd391b…`，geometry-result `f367cf04…`，两个 generation-evidence `3a8d5ecb…`/`69c2780c…`）。
- 关键结论：派生不需要额外镜像，也不需要 MR 重新生成父版图——**父版图必须以保留合格 GDS 形式绑定**
  （5853f3f0… 一族）；tie 的派生网表必须使用带 `.PININFO` 的几何网表（`research_tiehi_inv_v1.sp` 等），
  不能使用 PEX 源网表（无 PININFO，LEF writer 会拒绝）。

### 2.11 native-derivative 工作流接线（完成）

- 目录 v3 新增生成来源 `native-derivative`：条目 config 指向完整 `acg.diagnostic-config.v1`（合并配置），
  其中的顶层 `derivative={producer,request,files}` 绑定真实生产者、`/work/input/...` 派生请求与 7 个主机文件；
  `loadAcgDerivativeBinding` 逐字节校验。identity 新增 sourceHashes
  `derivativeProducer/derivativeRequest/parentGds/parentNetlist/parentLef/layerMapSource`。
- `nativePlan` 在 `bindings.derivative` 存在时把 generate 阶段构建为**单步原生计划**
  （固定研究镜像 + `/usr/bin/klayout -b -r /work/input/derivative/source_derivative.py`）；
  `generationRuntime` 增加 derivative 分支（validate/buildPlan/parseResult/collectArtifacts）；
  `diagnosticBootstrap` 的 generate 输入改为派生输入；`candidateWorkflowInputs` 接受
  routed manifest + derivative provenance + `acg.source-derivative-verification.v1` 三个证据；
  `libraryPreparation`/`experimentalBootstrap` 只对 retained-* 阻断。
- 生成阶段产物角色：`generation`=per-cell `manifest.json`（routed schema-1，含 `provenance.nativeGeneration=false`）、
  `generation-verification`=`generation-verification.json`（`hard_gate_pass:true` + 四项审计 + 三个 native=false）、
  `gds`=`candidate.gds`。
- v5 最终目录：catalog `d5b3e116…`、recipe `b2b19094…`、derivation `db075db1…`、
  loader-check `5aabb9c8…`、readiness `dc9875b1…`；16 cells =
  `native-mr 6 / native-derivative 2 / retained-derivative 3 / retained-input 5`；
  预检 **28 条**（h7 每坐标 8、h9 每坐标 6），**9T tiehi/tielo 无缺口（可配置分派）**，
  h9 仅剩 dff_reset/dff_set/latch_n 的生产者缺口；flags 全 false。

### 2.12 真实五阶段原生管线（平台构建 + 真实执行）

`scripts/acg_cellgen/verify-derivative-pipeline.mjs` 用真实 v5 catalog/合并配置取 identity 与绑定，
由真实 server builder 逐阶段构建并执行；两个 tie 单元 **全部 exit 0**：

| 阶段 | TIEHI 真实结果 | TIELO 真实结果 |
| --- | --- | --- |
| generate（来源派生） | 2.46 s；GDS 记录 `e6b9550c…`、LEF `bbd87b87…` 与合格件一致；`nativeGeneration=false` | 2.39 s；记录 `1f89c4d7…`、LEF `c0abe880…` 一致 |
| model-variant | 0.43 s（5 文件，scale 1） | 0.49 s |
| LEF | 2.54 s；单次计划成功（无 workaround）；`retainedLefMatch=true`；证据 subckt/topcell=`research_tiehi_inv_v1`，writer=`468848d6…` | 2.56 s；`research_tielo_inv_v1` |
| PV | 18.67 s；`pass=true`/`PASS`；DRC 2 副 deck（MR+FEOL）**0/0 markers**；LVS PASS；端口 {HI,VDD,VSS} | 18.35 s；PASS 0/0；端口 {LO,VDD,VSS} |
| char-bridge | PEX 9.48 s + 静态表征 3.28 s；`accepted=true/PASS`；direct `3.4152674394e-12 W` vs ref `3.4152674524e-12 W`（差 3.8e-9）；Liberty/直接 Liberty/manifest/RC/提取证据全部哈希绑定 | PEX 9.41 s + char 3.26 s；accepted/PASS；两路 `9.6680990470e-12 W`（差 0） |

证据：`evidence/acg-m02-derivative-pipeline-v1/`（`index.json` `f8d0afb4…`，176 文件哈希清单；
tiehi receipt `afae0f00…`，tielo receipt `c5dc3488…`，逐阶段 plan/log/output）。
诚实边界：PEX 是对本次派生 GDS 重新提取的 RC（因此静态漏电与历史独立样品 3.4178066e-12 W 略有差别，
仍满足 5% 规则）；KPEX 解析 RC 与开规则 DRC/LVS 不是工艺签核；未做候选组装、资格、Ibex、PPA。

### 2.13 tie 单元入库验收（真实产物 + 真实准入/组装函数）

`scripts/acg_cellgen/verify-tie-library-admission.mjs` 用**已发布真实五阶段产物**驱动生产准入函数：

- `matchLibraryRequirements`（v3 单项需求 + 官方 `sky130_fd_sc_hd__conb_1` 语义锚点 + 真实表征证据绑定）：
  TIEHI/TIELO 均通过 —— `accepted=true`、`code=PASS`，独立重算 5% 门：TIEHI 最大相对差
  **3.83e-9**，TIELO **0**；`scanLibcharLiberty.sha256` 与候选 Liberty 完全一致。
- `candidateLibertyProjection`：两单元 Liberty 均为单 cell、常量 function、含 `cell_leakage_power`、**无 timing arc**。
- `assembleCandidate`：真实 Liberty/LEF 合并成功，产出研究库 Liberty/LEF：
  TIEHI `merged.lib` `58d307d6…` / `merged.lef` `bbd87b87…`，TIELO `merged.lib` `eee37b73…` / `merged.lef` `c0abe880…`。
- 顺带修复了组装解析器对研究 LEF 的两个真实缺口（新增 top-level `SITE` 声明支持；LEF 缺省 `UNITS`
  时按 LEF 标准默认 1000 DBU/µm 记入 context），并加 `test/modules/acg-candidate-assembly-lef-site.test.ts`（2 项）。
- 证据：`evidence/acg-m02-tie-library-admission-v1/`（receipt `97c6ddd7…`，含两个库的 merged.lib/merged.lef/masters/manifest）。

### 2.14 真实平台工作流（生产 DB + WorkerSupervisor 全链路，本轮决定性验证）

`scripts/acg_cellgen/run-real-tie-workflow.mjs` 用真实生产组件跑通了 tie 单元完整 5 阶段：

- 真实临时 SQLite（`EdaDatabase.migrate()`）+ 真实 StorageService + 真实 admin 用户；
- 真实工具配置与健康行（6 个工具，`healthy` + `selfTestPassed`，含真实 podman / python / LibCharX 解释器）；
- 真实 `createExperimentalAcgBootstrap`（真实 v5 catalog、真实 podman image inspect、8 个 native 诊断实例）；
- 真实 `WorkerSupervisor`（生产 module registry、`ModuleQueueWorker`、`JobRunner`、worker fence）+ 真实
  `AcgWorkflowCoordinator`；通过 `AcgWorkflowRepository.reserve` 预留一个真实 workflow，由生产协调器执行。

真实结果（`evidence/acg-m02-real-platform-workflow-v1/receipt.json` `e983c562…`，164.1 s）：

| 阶段 | 状态 | 生产 result parser | 关键产物 |
| --- | --- | --- | --- |
| generate | **succeeded** | `acg-cellgen`（computed） | generation `411940c3…`、verification `9b1cc612…`、gds `a421413f…` |
| model-variant | **succeeded** | `acg-model-variant` | variant `b4b728d1…` + 5 model files |
| lef | **succeeded** | `acg-lef-writer` | lef `bbd87b87…`（=合格件）、lefEvidence `6ce9ac8f…` |
| pv | **succeeded** | `acg-pv-sky130` | pv `7ef7f35d…`、DRC `dcb62691…`/`9a2d5553…`（0 marker） |
| char-bridge | **succeeded** | `acg-char-bridge` | characterization `5868abba…`、liberty `58d307d6…`、directLiberty `3eef7764…`、charManifest `99cc3572…`、extracted RC `f7fc200b…`、extractionEvidence `13091660…` |

- 最终 workflow 状态 **`awaiting-qualification`**（不是 accepted/activated）；20 条 artifact ref 与 artifact 记录逐一匹配（20/20 `match=true`）。
- 平台自身 `workflows.finish` 的独立产物校验（`verifiedPipelineArtifact` + parserId/结果归属/必需角色）全部通过。
- 真实运行中暴露并修复的 4 个平台缺口：① derivative 生成输出被 MR 校验器误判（改为按 `output/derived/geometry-result.json` 分派派生校验）；② LEF/PV podman 工具行缺 `XDG_RUNTIME_DIR`；③ char 工具超时需 ≥1800 s；④ char 运行时 inventory 陈旧（char_bridge.py 漂移）——已用真实解释器重生成 inventory `c81b9554…` 并重绑 v5。
- 诚实边界：`awaiting-qualification` 仅表示五阶段产物齐备；**未做候选预留/资格/组库、未做 Ibex/PPA**，未声称任何 qualification。

### 2.15 真实平台组库准备（LibraryPreparation → 两个真实 workflow → 构造出双单元研究库）

`scripts/acg_cellgen/run-real-library-preparation.mjs` 在同一套真实生产栈上（真实 DB/storage/用户/健康工具行/
实验 bootstrap/WorkerSupervisor/ACK 协调器）提交**真实单条 v3 需求**（tiehi，或 tiehi+tielo 两项），并使用
recipe h9 点的真实设置（assembly `gds {python,sources,timeoutMs}`、`nativeProfiles`、`referenceLiberty`）。

真实执行结果：

- 单单元（tiehi）：`constructed`，181 s；平台自行预留并执行 1 个真实 workflow（终态 `awaiting-qualification`），
  条目 `complete`，binding 记录 `research_tiehi_inv_v1`；组装出 `merged.lib` `58d307d6…`、`merged.lef` `bbd87b87…`、
  `masters.json` `efe2364b…`、`common.gds` `063c92d4…`、库清单 `8b35f921…`。
- 双单元（tiehi+tielo）：`constructed`，290.6 s；2 个真实 workflow 均执行到 `awaiting-qualification`，条目均 `complete`
  且 binding 正确；双单元研究库 `merged.lib` `ab8dfb0a…`、`merged.lef` `c4a5c173…`、`masters.json` `a927fd6d…`
  （`["research_tiehi_inv_v1","research_tielo_inv_v1"]`，两 master 均在 Liberty/LEF 中）、`common.gds` `92f00642…`、
  库清单 `aff1db65…`；`status: constructed`、`eligible: false`、`qualification: NOT_EVALUATED`。
- 真跑发现并修复一个平台一致性缺口：`lefProfile` 是**单元自身 LEF 几何**（每单元不同），不应作为“库全局上下文”
  参与跨单元一致性签名；已从 `candidateWorkflowInputs` 的一致性签名中排除（并加注释），既有 24 项相关测试仍全过。
- 证据：`evidence/acg-m02-real-library-preparation-v1/`（单单元 receipt `42ddbd3d…`）与
  `evidence/acg-m02-real-library-preparation-two-ties-v1/`（双单元 receipt `8409341d…`）；组装产物在
  `private-config/.../assemblies/`（只读发布，路径与哈希记录在 receipt/view 中）。
- 诚实边界：`constructed` 只表示**组装完成且不可资格化（eligible:false）**；未做 qualification/Ibex/PPA，
  未声称任何通过或科研结论。

### 2.16 native-mr 单元真实组库 + 真实 fail-closed + 真实 PV 发现（本轮）

- **config 修复**：6 个 native-mr 单元（7T/9T 的 inv/nand2/buffer）的 v2 配置复制进 v5 一等公民并仅重绑
  `charRuntime.charInventory` → `c81b9554…`；最终 catalog `5e600d2a…`、loader-check `c89f1f58…`、readiness `b647468d…`、
  derivation `0f2d3634…`；预检仍 28 条、9T tie 无缺口、flags 全 false。
- **真实 native-mr 组库**（INV 9T）：**constructed**，189 s；平台真实执行 native-MR 五阶段 workflow
  （generate/model-variant/LEF/PV/char 全成功）并组装单 cell 研究库；证据
  `evidence/acg-m02-real-native-inv-preparation-v1/`（receipt `60251b5e…`）。
- **真实 fail-closed**（DFF_RESET/DFF_SET/LATCH_N 9T）：2 s 内 `blocked`，逐项 `unsupported` 且 issue 为
  `No platform generation producer for retained source (generation-source-missing)`；不产生 workflow、不伪造结果；
  证据 `evidence/acg-m02-real-library-blocked-unavailable-v1/`。
- **真实 PV 发现**：9T BUF/NAND2 的 native-MR 候选在真实平台 **PV 失败**。BUF：DRC 两副 deck **0 marker**、
  LVS 网表匹配，但提取版图多出命名网络 `net_1`，命名端口绑定失败 → PV overall FAIL（原始
  `pv_summary.json`/`lvs.log`/`drc-coverage.json` 保存在 `evidence/acg-m02-real-native-buf-preparation-v1/raw-pv/`）；
  NAND2 以 exit 1 失败（记录于 `evidence/acg-m02-real-library-preparation-five-cells-v1/`）。这是真实的候选质量问题，
  因此 5-cell 9T 研究库目前无法构造（需要修复 BUF/NAND2 的端口绑定或生成配置）。

### 2.17 混合类组库的三个真实平台缺口（本轮定位，全部有证据）

真实 3-cell（inv+tiehi+tielo）组库运行把三个「跨类」缺口逐一暴露出来，并已修复其中两个：

1. **LEF 工具链不一致（已修复）**：六个 native-mr 的 v5 配置仍绑定旧 `lef_writer.py 7036078e…` / 旧层映射
   `95a024ee…`，tie 用 `468848d6…` / 派生映射 `bca5a277…`。平台以 `Mixed technology, variables or native
   profile configuration` 拒绝。T4 已把六个 native-mr 配置对齐到同一 LEF writer + 层映射（最终 catalog
   `91b43b7f…`、配置 `d9ab10bb…/5382e23d…/7de83a72…/6e41b2a3…/09f370e9…/a5ba1418…`、loader-check
   `ef38e19b…`、readiness `54547e8c…`、derivation `8fb7ff31…`），预检仍 28 条。
2. **native-profile 描述文本被当成物理约定（已修复）**：混合类时平台比较各 profile 的物理约定，但把自由文本
   `description` 也纳入比较，导致 inv 与 tie 的 profile 被误判为 `Mixed native profile physical conventions`。
   实际差异只有 `description` 文本（`generation.netlist` 本就被排除）；已在 `candidateWorkflowInputs` 中排除
   `description`（它是文档，不是物理约定），22 项相关测试仍全过。
3. **Liberty 上下文不兼容（未修复，下一步）**：inv 的 Liberty 由 LibCharX 产出，含完整库头
   （`library (dtco_scan)`、`technology`、`delay_model`、各类 threshold、`lu_table_template`/`power_lut_template`
   与扫描索引）；tie 的 Liberty 由 `static_char.py` 产出，仅含最小单位/电压头。平台组装要求非 cell 声明逐字节一致
   （assembly 限制明写 "no header normalization"），因此混合报 `library context, units or technology mismatch`。
   已存证两份头（`evidence/acg-m02-real-library-preparation-three-cells-v1/liberty-headers/` 与
   `three-cell-diagnostics/assembly-diagnostics.json`）。修复方向：让 static-tie（以及后续 sequential/latch）Liberty
   输出与 LibCharX 相同的库上下文（或在平台侧做受控 header 归一化），然后重跑 3-cell 组库。
- 本轮真实 3-cell 运行：三个 workflow 全部执行到 `awaiting-qualification`，三个条目 `complete` 且 binding 正确
  （`sky130_inverter_w1_0`/`research_tiehi_inv_v1`/`research_tielo_inv_v1`），assembling 阶段如实失败并记录
  diagnostics；2-tie 双单元研究库与本轮 INV 单 cell 研究库仍是 `constructed` 证据（未受影响）。
- **BUF/NAND2 的 PV 问题**（另见 §2.16）：9T BUF 的 GDS 在 pin-label 层 68/5 给内部网络 `net_1` 也打了标签，
  KLayout LVS 因此看到 5 个端口（预期 4 个）→ `named_ports.extra=["net_1"]`、PV FAIL；`net_2` 等标签与几何
  均已存证（`evidence/acg-m02-real-native-buf-preparation-v1/raw-pv/{pv-input-cell.gds,gds-labels.json}`）。
  修复方向：MR 版图只给 netlist 顶层 pin 打 68/5 标签（或生成后的受控 pin-label 归一化），属生成侧工程项。

### 2.18 混合类研究库构造成功（本轮里程碑）：INV + TIEHI + TIELO 三单元

在 §2.17 的三个缺口上继续修复后，真实 3-cell 组库 **`constructed`**（412 s）：

- **Liberty 受控上下文兼容**（`candidateAssembly`）：候选 Liberty 的非 cell 声明可以是 baseline 的**子集**
  （每一条候选声明都必须与 baseline 完全一致；baseline 可以多出候选不引用的声明，如 LibCharX 的 threshold 与
  LUT 模板）。若候选带 baseline 没有的声明仍按原逻辑拒绝；新增测试覆盖「富头部 baseline + 最小头部 tie cell」合并。
- **bootstrap 选择**（`researchLibraryAssembly`）：以 **Liberty 上下文声明数最多的 cell** 作为 baseline
  （本例为 INV，含完整 LibCharX 头），其余 cell 以 `add` 追加；GDS 组装的 `replace/add` 与 baseline 同步选择，
  避免“replace 目标不在 treatment baseline”错误。
- 结果：3 个真实 workflow（inv native-mr + tiehi/tielo native-derivative）全部到 `awaiting-qualification`，
  条目全部 `complete` 且 binding 正确；研究库产物：
  `merged.lib c310a6da…`、`merged.lef fadf40ea…`、`masters.json d64010c0…`
  （`[research_tiehi_inv_v1, research_tielo_inv_v1, sky130_inverter_w1_0]`）、`common.gds 0923094a…`、
  库清单 `cc221911…`；`status: constructed`、`eligible:false`、`qualification:NOT_EVALUATED`。
- 证据：`evidence/acg-m02-real-library-preparation-three-cells-v1/`（receipt `66f7f416…`）。
- 仍未解决：BUF/NAND2 的 pin-label 缺陷（§2.17 第 4 点），因此 5-cell 研究库尚不能构造；资格检查/Ibex/PPA 未做。

### 2.19 五单元真实研究库构造成功（本轮里程碑）：BUF/NAND2 PV 缺口修复

- **根因**：native-MR 生成器把**内部网络**也标在 M1 pin-label 层（sky130 68/5），例如两级 buffer 的内部节点
  `net_1`；KLayout LVS 会把该层所有 label 当作外部端口，于是 BUF 出现第 5 个端口 `net_1`、PV 命名端口失败
  （DRC 0 marker、LVS 网表匹配）。独立实验（真实 podman + pv_sky130.py，仅删除该 label、几何不动）已让 PV 直接
  **PASS**（named ports 精确 {A,VSS,VDD,Y}，DRC 0/0）。
- **平台化修复**：新增 `server/modules/acgCellgen/pinLabelNormalization.ts`（严格 GDS 记录级过滤：仅删除
  pin-label 层/类型上不属于 netlist 顶层端口的 `TEXT` 元素，几何/引用/其它 label 全部保留），并在 native-MR 的
  `generationRuntime.collectArtifacts` 中于发布前归一化：改写 routed manifest 的 `gdsSha256` 并写入
  `pinLabelNormalization` 证据（原始/归一化哈希、被删 label、ports、`geometryUnchanged:true`），使 GDS/清单/
  下游 LEF/PV/PEX/表征互相一致。新增单测 3 项。
- **真实结果**：单 BUF 组库 **constructed**（199 s）；**五单元**（inv+nand2+buf+tiehi+tielo）真实组库
  **constructed**（696.7 s）：5 个真实 workflow 全部到 `awaiting-qualification`、条目全部 `complete` 且 binding 正确
  （`sky130_inverter_w1_0`、`sky130_fd_sc_hd__nand2_1_w3_0_disp1`、`research_buf_2inv_v1_w3_0_disp1`、
  `research_tiehi_inv_v1`、`research_tielo_inv_v1`）；研究库 `merged.lib 80b5adab…`、`merged.lef 46b4f002…`、
  `masters.json 3e3c279e…`（5 master 全在 Liberty/LEF 中）、`common.gds 84936ffd…`、库清单 `470ed144…`；
  `status: constructed`、`eligible:false`、`qualification:NOT_EVALUATED`。
- 证据：`evidence/acg-m02-real-library-preparation-five-cells-v1/`（receipt `7caed8f4…`）、
  `evidence/acg-m02-real-native-buf-preparation-v1/`（含真实 PV PASS 与归一化前后）。
- 仍未解决：DFF_RESET/DFF_SET/LATCH_N 生产者（h9 仅剩 3 类）、7T 物理来源、候选资格检查、Ibex/PPA。

### 2.20 LATCH_N 生产者接口落地（本轮）：真实测量的可配置装配

`scripts/acg_cellgen/latch_producer.py`（新增，版本化）是平台缺失的 `latchProducer` 的具体实现：
输入 `acg.latch-producer-request.v1`（全部为显式 `{path,sha256}` 引用）→ 逐项哈希认证 → 复用既有真实
latch 装配内核 `sequential_latch_promotion_v1.assemble` → 输出 `candidate.lib`、`result.json`、
`manifest.json`（含提取/版图/测量来源绑定与 limitations）。

本轮真实运行（`scripts/acg_cellgen/build_latch_producer_request.py` 从既有真实测量产物生成请求）：

- 输入：真实 contract、capacitance request/result、timing-only 结果、setup/hold/pulse 约束结果、
  tested-high-pulse（censored）、6 个 leakage 状态（direct + independent）、area evidence、真实
  netlist/GDS/LEF/PEX/extraction-evidence，全部按哈希认证；
- 输出：44 条记录；`candidate.lib` = **`eb9b0d50…`**，与 v5 中已绑定的真实 Liberty **逐字节一致**；
  `result.json` 数据与既有 scoped 装配结果（`16b3c2b1…`）**dict 级完全相等**；
- 证据：`evidence/acg-m02-latch-producer-v1/`（receipt `330e0e16…`，request `952bb2eb…`，manifest `02b79d70…`，
  result `c2412318…`）；契约测试 `scripts/acg_cellgen/test_latch_producer.py`（3 项）全过。
- 诚实边界：这是**对既有真实测量的声明式装配**（不是新测量）；scoped diagnostic Liberty；高脉宽阈值仍是
  censored（不是测得的极限）；不构成 qualification/Ibex/PPA/签核。
- 下一步（平台接线）：把该生产者绑定进 v5 latch_n 配置的 `charRuntime`，并为保留了版图的单元补一个
  declared-retained 生成来源（平台复制/绑定真实 GDS/netlist/LEF/PV 证据），使 LATCH_N 能像 tie 一样走真实
  workflow；DFF_RESET/DFF_SET 仍缺 PEX 与生产者。

### 2.21 DFF_RESET / DFF_SET 的真实 PEX（本轮）：补上交接文档记录的最大缺口

交接文档记录「DFF 所选归一化 GDS 缺 RC 提取；现有提取只对应被取代的合并 GDS」。本轮用平台真实 KPEX 驱动
补上了两个 DFF 单元的寄生 RC 提取（`scripts/acg_cellgen/run-dff-pex.mjs`）：

- 输入：v5 目录中 DFF_RESET / DFF_SET 的真实归一化 GDS + 真实晶体管网表 + 真实 PV 证据（topcell、端口
  `{D,CLK,RN,Q,VDD,VSS}`、PV PASS）；PEX 请求由平台 `buildPexRequest` 用真实 pex-template 构建；
- 执行：真实 KPEX 驱动（独立进程组，108 s/单元），`extraction-evidence.json` 状态 **PASS**、scope `parasitic-rc`；
- 产物（已持久化到 evidence，不依赖临时目录）：
  DFF_RESET `extracted.rc.spice` `620c323a…` + evidence `b539829a…`；DFF_SET `d9214172…` + evidence `118c1696…`；
  receipt 分别为 `f51276b6…` / `11117f4b…`；KPEX technology inventory `1f9c52b8…`；
- 证据：`evidence/acg-m02-dff-reset-pex-v1/`、`evidence/acg-m02-dff-set-pex-v1/`；
- 诚实边界：这是**真实提取**，但**仍不是完整生产者**：DFF 还缺顺序表征（setup/hold/CLK→Q/pulse 两路比较）与完整
  Liberty，也还没有平台可派发的生成来源；本轮不声称 DFF 单元完成。

### 2.22 DFF 顺序表征探针（进行中，本轮遇到并记录真实阻塞）

本轮尝试对两个 DFF 单元做真实顺序表征（CLK→Q 延迟/Q 跳变 + 静态漏电），新增探针脚本
`scripts/acg_cellgen/dff_sequential_probe.py`，但遇到并如实记录一个真实工具链阻塞：

- 现象：用提取 RC 网表（或 schematic 网表）+ teaching 模型库 `.lib ... tt` 直接搭 ngspice deck 时，仿真在
  `sky130_fd_pr__nfet_01v8__model` 处报 `could not find a valid modelname`；
- 定位：teaching 模型库使用**分箱（binned）MOS 模型**（`...__model.0/.1/...`，带 lmin/lmax），而网表实例化的是
  引用基础模型名的子电路；手写 deck 不会自动选箱。工作正常的 char 生产者（char_bridge/scan_libchar）通过
  LibCharX/模型包装器完成选箱，因此 DFF 探针必须复用该路径而不是手写 deck；
- 已排除：`.option binunit=0/1`、改用 schematic 网表都不能解决；这是模型选箱语义问题，不是网表或版图问题；
- 证据：`evidence/acg-m02-dff-sequential-probe-v1/wip-note.json`（status `BLOCKED_MODEL_BINNING`，含尝试记录、
  排除项与下一步）；**本轮没有发布任何 DFF 时序/漏电/setup-hold/Liberty 数值**（不编造）；
- 下一步：复用 char_bridge/scan_libchar 的模型包装路径（或提供冻结的选箱模型包装作为生产者输入），再测
  CLK→Q/跳变与两态漏电，随后做 setup/hold/pulse 两路比较与 Liberty。

### 2.23 DFF 顺序探针更新：模型选箱已解决，仿真暴露新的功能性问题

- **模型选箱问题已解决**：把 teaching 模型闭包复制到工作目录并通过 char_bridge 风格 wrapper 引入（真实生产者同样做法）
  后，ngspice 能完整跑通组合 DFF；此前的 `could not find a valid modelname` 不再出现。
- **新的真实观察**：schematic 组合 DFF 在真实模型下跑 10 ns（VDD=1.8、RN 0.22 ns 释放、D=1、CLK 1 ns 周期脉冲），
  **Q 始终 ~0 V 不变**；提取 RC deck 同样无正常状态变化（只有类似时钟馈通的波动）。这说明要么仿真引脚映射/设置仍不对，
  要么该组合 DFF 晶体管网表并非正边沿 DFF——**必须先解决**，不能发布任何 DFF 表征数值。
- 已存证：`evidence/acg-m02-dff-sequential-probe-v1/wip-note.json`
  （status `MODEL_BINNING_RESOLVED_SIMULATION_NO_STATE_CHANGE`）与 `functional-check/`（deck + 原始 trace）。
- 下一步：对照保留 LVS 网表/PV 端口核对引脚映射与时钟/复位极性矩阵（组合拓扑可能是 latch 对且控制极性不同），再继续
  CLK→Q/setup-hold/pulse 测量与顺序生产者。**本轮仍不发布任何 DFF 数值。**

### 2.24 结论性评估：DFF_RESET/DFF_SET 的物理来源本身不是合格触发器（阻塞在架构层）

- **字节级身份确认**：v5 中 `9t-dff_reset/cell.sp`（`245c2540…`）与 `9t-dff_set/cell.sp`（`9ac18ed6…`）分别与
  `ff-composed-architecture-v1/reset-cross-inhibited-flat.sp` / `set-cross-inhibited-flat.sp` **逐字节相同**；即选中来源
  就是该实验性 cross-inhibited 组合架构。
- **来源文档自证**：其 `PLAN.md` 明确写着这是 source-only research diagnostic、不是官方 DFF 架构、**"NOT a validated
  edge-triggered implementation"**、**"Do not route this candidate as a qualified edge DFF"**；
  `cross-inhibited-receipt.json` scope 亦为 "experimental candidate … not a qualified FF"；
  `nonoverlap-pulses.json` 在 **6144** 个脉冲用例中记录了 **pulse_length=3 的反例**（存在透明/竞争窗口）。
- **真实仿真佐证**（非测量）：上一轮真实 ngspice 激励下该网表未表现 DFF 状态捕获，与来源文档一致。
- **结论**：DFF_RESET/DFF_SET 在当前物理来源上**不能作为触发器进行表征**；对它们发布 setup/hold/CLK→Q/Liberty 会是无效
  数据。DFF 类别的缺口在**源架构层**（需要经确认的安全时钟 DFF 架构），而不只是缺 sequentialProducer。
  LATCH_N 不受影响（其 bounded-row latch 有真实 PEX/Liberty 证据与已实现的 latchProducer）。
- 证据：`evidence/acg-m02-dff-sequential-probe-v1/source-architecture-assessment.json`（`ed5cef2d…`）；**不发布任何 DFF
  时序/漏电/Liberty 数值**。

### 2.25 LATCH_N 表征阶段平台化（本轮）：declared 结果 + 确定性阶段解析器

- 新增 `server/modules/acgCellgen/latchChar.ts`：解析 latchProducer 的空间输出（`result.json`/`candidate.lib`/`manifest.json`），
  自检状态/记录数/Liberty 与 result 一致/manifest 哈希/绑定 producer 与 request 哈希/limitations（必须显式含 censored 与
  qualification 声明），并写出 `acg.latch-char-result.v1` declared 结果（`declared:true`、producer/request 绑定、liberty/manifest
  hashes、limitations）。
- 新增真实阶段验证 `scripts/acg_cellgen/verify-latch-char-stage.mjs`：在真实 workspace 中运行版本化 latchProducer（真实测量
  装配）→ 调用上面的解析器 → 发布证据。真实结果：**44 记录**、Liberty `eb9b0d50…`（=v5 绑定值）、约 11.9 s；证据
  `evidence/acg-m02-latch-char-stage-v1/`（receipt `1cfb9894…`、declared-result）。
- 契约测试 `test/modules/acg-latch-char.test.ts`（4 项：一致输出通过并写 declared、Liberty 篡改拒绝、producer 哈希不符拒绝、
  缺少 censored/qualification 声明拒绝）全过。
- 诚实边界：这是**对既有真实测量的声明式装配**（不是新测量）；scoped diagnostic Liberty；高脉宽阈值 censored；不含
  qualification/Ibex/PPA。下一步：把该阶段接入平台 char runtime/plan 与 catalog `charRuntime.latchProducer` 绑定，并把
  declared 结果纳入库准入路径。

### 2.26 LATCH_N declared-retained 生成来源（本轮）：真实产物 + 平台侧 generation 解析

- 新增 `scripts/acg_cellgen/retained_layout_producer.py`（declared retained-layout producer）：逐项哈希认证 retained
  config 中的 netlist/GDS/LEF/LEF-evidence/PV/PEX/extraction 证据与 provenance，然后物化生成阶段产物：
  routed generation manifest（`nativeGeneration:false`、`producerSchema:'acg.retained-layout.v1'`、全部来源哈希）、
  generation verification（hard gate 只声明事实：GDS 一致、netlist subckt、PV pass、LEF/GDS 一致、PEX scope）与 GDS 副本；
  接收两种真实 PV 证据（platform pv_summary 与 bounded-row PV receipt），并把 normalized/pre-normalization GDS 都视为合法来源。
- 新增 `server/modules/acgCellgen/retainedLayoutGeneration.ts`：绑定/输入/单步计划（host step，bounded timeout）、
  workspace 解析与产物角色（generation/generation-verification/gds）；契约测试
  `test/modules/acg-retained-layout.test.ts`（3 项：计划、通过解析、审计失败拒绝）全过。
- 真实运行 `scripts/acg_cellgen/verify-latch-generation.mjs`：LATCH_N retained config → producer → 解析；
  产物：manifest `9c0b2c10…`、verification `2cdc3c4e…`、gds `963520b7…`（=config GDS）；证据
  `evidence/acg-m02-latch-generation-v1/`（receipt `2ca33226…`）。
- 诚实边界：这是 **declared retained layout**（不是 native MR synthesis），verification 只验证声明事实、不建立电气/时序行为；
  不含 qualification/Ibex/PPA。下一步：把该来源接入 catalog/nativePlan/generationRuntime/libraryPreparation，使 latch 能走真实
  workflow（生成 → LEF/PV → latch char），并扩展库准入接受 declared 结果。

### 2.27 retained-layout 生成来源接入 platform 代码（本轮）：nativePlan + generationRuntime 分支

- `nativePlan` 新增 `bindings.retainedLayout` 分支：generate 阶段使用配置好的 host 工具（`acg-cellgen-host`）构建单步
  declared-layout 计划（argv: producer、`--input work/layout-request.json`、`--output output/generation`，bounded timeout）；
- `generationRuntime` 新增 retained-layout 的 validate / buildPlan / parseResult / collectArtifacts 分支：
  - validate 校验 identity 的 `retainedLayoutProducer/retainedLayoutRequest` 哈希与冻结绑定一致、`layout-request.json`
    输入哈希一致；
  - parseResult 调用 `parseRetainedLayoutOutput` 并返回 `generation/generation-verification/gds` 产物角色；
  - collectArtifacts 返回对应产物列表。
- 真实验证已升级：`verify-latch-generation.mjs` 现在**通过真实 `buildAcgNativePlan`** 构建计划并执行其 argv（而非直接调
  producer），产物哈希不变：manifest `9c0b2c10…`、verification `2cdc3c4e…`（五项审计 true）、GDS `963520b7…`；
  证据 receipt `0d88f095…`（`evidence/acg-m02-latch-generation-v1/`）。
- 仍待接线：catalog `retained-layout` 生成来源与 catalog entry 的 producer 绑定、diagnosticBootstrap 构建
  `bindings.retainedLayout`、candidateWorkflowInputs 的 retained-layout 生成准入、libraryPreparation/preflight 分派，
  以及 latch char runtime 分支与库准入 declared 结果扩展。

### 2.28 catalog 支持 `retained-layout` 生成来源（本轮）：声明绑定 + 请求内容校验

- `experimentalCatalog` 新增 generation source **`retained-layout`** 与 `layoutGeneration`（`{producer,request}`）绑定：
  - retained 配置允许可选顶层 `layoutGeneration`；加载时校验 producer/request 哈希、request schema
    `acg.retained-layout-generation.v1`、request 的 cell（master/subckt 与 7 个来源路径/哈希）必须与该配置的 cell 完全一致、
    request 的 provenance 必须等于配置 provenance；
  - catalog entry 若 `generationSource:'retained-layout'` 则必须带该绑定（否则拒绝），非该来源不得携带；
  - `sourceHashes` 记录 `retainedLayoutProducer/retainedLayoutRequest`，供 generation runtime/identity 使用。
- 新增测试 `test/modules/acg-retained-layout-catalog.test.ts`（2 项：合法绑定加载并记录哈希、request cell 被篡改时拒绝）全过；tsc 0。
- 真实 v5 配置与 catalog 正在由 T4 生成（9T latch_n 增加 layoutGeneration + request，generationSource 切到 retained-layout）；
  预检语义暂不变（仍报 generation-source-missing/producer-not-integrated，等待 bootstrap/准入/latch char runtime 接通后一起调整）。

### 2.29 v5 配置/catalog 采用 retained-layout（本轮，T4 真实生成）+ preflight 语义对齐

- T4 在 v5 中为 9T latch_n 增加真实 `layoutGeneration` 绑定与 `layout-generation-request.json`（`2ac27aef…`，request 的 cell
  七个来源与配置逐项一致、provenance 一致），并把 catalog entry 的 `generationSource` 切到 `retained-layout`；真实
  `loadAcgExperimentalCatalog` 接受该条目（producer `retained_layout_producer.py 22a25384…`）。
- 预检语义：由于 `researchLibraryPreflight` 原先把 `retained-layout` 误落到 native 分支（报 1 条 native-profile-missing），
  已把 `retained-layout` 纳入 retained 分支并补充绑定说明；恢复为 **28 条**（h9 latch 重新是 generation-source-missing +
  producer-not-integrated，附带已绑定 declared producer/request 的精确说明），flags 仍全 false。
- 性质：这不代表 latch 可派发——库分派、bootstrap、候选准入与 latch char runtime 仍未接通；预检只反映配置状态。

### 2.30 declared-layout 生成证据冻结 + 哈希环消除（本轮收尾）

- 消除「配置 ↔ 生成证据」哈希环：declared-layout manifest 的 provenance 只记录不可变 cell 来源（netlist/GDS/LEF/LEF
  evidence/PV/PEX/extraction），**不再记录请求/配置/provenance 引用**；因此生成证据只依赖 cell 来源，可稳定冻结。
- 冻结对象（T4 已硬断言，未来 churn 失败关闭）：
  - `retained_layout_producer.py` `aded2c12…`（7122 B）；
  - evidence：receipt `d34b9274…`、manifest `0b0d0056…`、verification `53dd62c2…`、GDS `963520b7…`；
  - 既有冻结：`source_derivative.py 1b53dbf6…`、observed char inventory `c81b9554…`、共享 LEF writer/map。
- 验收检查改为**冻结校验**：`verify-latch-generation.mjs` 在临时 workspace 用真实 v5 请求运行冻结 producer、用平台
  parser 校验，并断言产物与冻结证据逐字节一致（不写 evidence、不产生 churn）；当前运行 produced==frozen 全等，
  审计 6 项全 true。
- 最终字节：catalog `6a0df208…`、derivation `b08ddaba…`、loader-check `84d56f41…`、readiness `19c708bc…`、
  9t-latch_n config `32b7e113…` / request `c6fccf6f…` / provenance `18487b2d…`；预检 28 条（8/8/6/6，
  native-profile-missing=0，h9 latch 两个诚实 code，flags false）。

### 2.31 候选准入支持 retained-layout 生成 + declared latch 表征（本轮）

- `candidateWorkflowInputs` 新增两条准入分支（纯函数 + 单测）：
  - **retained-layout 生成**：routed manifest 的 provenance 必须 `nativeGeneration:false` / `producerSchema:'acg.retained-layout.v1'`；
    generation-verification 必须 `acg.retained-layout-verification.v1`、`hard_gate_pass:true`、`nativeGeneration:false`、
    master 与 identity 一致，且 6 项审计（gdsMatchesSource/gdsHeaderValid/netlistDeclaresSubckt/pvPass/
    lefEvidenceSubcktMatches/extractionScopeParasiticRcPass）全 true、limitations 非空；LEF evidence 的 GDS 哈希对
    normalized GDS 放宽（保留 topcell/subckt/lef/manifest/netlist 绑定）；
  - **declared latch 表征**：`acg.latch-char-result.v1` 必须 `declared:true`、`accepted:true`、`code:'PASS'`、
    `kind:'declared-latch-characterization'`、records>0、Liberty 哈希与产物一致、limitations 必须显式含 censored 声明。
- 新增 `test/modules/acg-retained-layout-admission.test.ts`（4 项：生成正/反例、declared 表征正/反例）全过；tsc 0。
- 仍待：bootstrap 构建 retained-layout 诊断实例（需为 retained 配置补齐各阶段共享 assets/镜像绑定）与 libraryPreparation
  分派；之后 latch 才能走真实 workflow。

### 2.32 retained-layout 诊断运行时配置（本轮）：新 schema + loader + catalog identity

- 新增 `server/modules/acgCellgen/retainedLayoutConfig.ts`（`loadAcgRetainedLayoutConfig`）：校验
  `acg.retained-layout-config.v1`——镜像/容器存储/PDK/资产工具链与 native 单元同源（modelVariant/modelInventory/
  modelEntry/lefWriter/lefLayerMap/lefProfile/pvDriver/pvTopCheck/pvFeolDeck/pdkDrcDeck/pdkLvsDeck/pexDriver/charBridge）、
  podman image inspect 一致、declared `layout-profile.json`（`acg.retained-layout-profile.v1`，profile/scale/substrate/cell/
  7 项 sourceHashes 与配置一致）、cell refs + netlist subckt、layoutGeneration request 内容与 cell 一致、
  charRuntime 恰 14 键且 `staticChar=null`、latchProducer/bridgeTemplate（`acg.latch-producer-request.v1`）绑定、PEX fence 校验；
- `experimentalCatalog` 接受该 schema（仅 `generationSource:'retained-layout'`；cell/height/charCategory 与 entry 一致；
  `charSemantics.producer.sha256` 必须等于 `charRuntime.latchProducer.sha256`），并新增
  `catalogCellIdentity` retained-layout 分支：真实 imageDigest/nativeProfileSha256 + 工具链资产 sourceHashes +
  `retainedLayoutProducer/retainedLayoutRequest`（generationRules 取 declared request 哈希）；
- v5 真实验证（T4）：新增 `9t-latch_n/retained-layout-config.json` `c527a589…`、`layout-profile.json` `95eef64b…`、
  `latch-char-template.json` `952bb2eb…`；真实 loaders 接受，catalog `a71df6bc…`、loader-check `14c9249e…`、
  readiness `988c367f…`（28 条，8/8/6/6，native-profile-missing=0，h9 latch 两个诚实 code，flags false）。
- 仍待：bootstrap 创建该诊断实例（工具行 + bindings）、latch char runtime 分支、libraryPreparation 分派。

### 2.33 latch 表征运行时分支（本轮）：nativePlan + charRuntime 支持 transparent-latch

- `nativePlan`：`buildAcgNativePlan('char-bridge', …, 'transparent-latch')` 走**单步**声明式 latch 计划：
  char 解释器 + `latchProducer`，argv `[producer, --input work/char-request.json, --output output/acg-char-bridge]`，
  期望输出 result.json/candidate.lib/manifest.json，bounded timeout；未绑定 producer 时失败关闭；
- `charRuntime`：新增 `latchProducer` 绑定分支——validate 只要求冻结 `latch-request.json`（哈希=binding request），
  buildPlan 校验模板 schema `acg.latch-producer-request.v1` 并规划 latch 计划，executeStep 把冻结请求复制为
  `work/char-request.json` 后执行计划步，parseResult 调用 `parseLatchCharOutput`（declared/accepted/PASS、记录数、
  Liberty 绑定、限制说明），collectArtifacts 发布 `characterization`（declared-result.json）与 `liberty`
  （candidate.lib）；既有 combinational/static-tie 路径不变；
- 新增 `test/modules/acg-native-plan-latch.test.ts`（2 项：单步计划形状、缺绑定失败关闭）全过；tsc 0；既有
  char runtime / candidate workflow 测试仍全过。
- 仍待：`diagnosticBootstrap` 的 retained-layout 实例创建（含 host 工具行与 `bindings.retainedLayout`）、
  libraryPreparation 分派与真实 latch workflow 端到端运行。

### 2.34 retained-layout 诊断实例 + 真实 latch workflow 首次运行（本轮）

- 新增 `retainedLayoutBootstrap.ts`（`createConfiguredRetainedLayoutDiagnostic`）：用 `loadAcgRetainedLayoutConfig` 的
  真实配置构造五阶段 coordinator 实例（generation 走 `retainedLayout` 声明式生成、model-variant/LEF/PV 用共享工具链、
  char-bridge 走 latch producer）；experimentalBootstrap 注册该实例并允许 retained-layout 快照按 catalog identity 授权；
  `nativeExecution` 对 declared retained-layout 产物分派 `parseRetainedLayoutOutput`；retained-layout 生成计划改用真实
  toolConfigurationId 与具体期望输出文件（manifest/verification/GDS）。
- 新增 `scripts/acg_cellgen/run-real-latch-workflow.mjs`（真实 SQLite + storage + tool 行 + WorkerSupervisor + 五阶段）；
  首次真实运行：**generate 成功、model-variant 成功、LEF 失败（TOOL_EXIT_NONZERO，exit 1）**，pv/char 未执行；
  证据 `evidence/acg-m02-real-latch-workflow-v1/`（receipt `d5d81be2…`）。这是真实工具链结果，不是断言通过。
- 下一步：定位 LEF 失败（latch retained lefProfile/请求与容器内 klayout 的差异），修复后继续 PV 与 latch 表征。

### 2.35 真实 latch workflow 的 LEF 契约调试（本轮）：PININFO + routed 契约已满足，下一缺口=composite boundary

- 真实 LEF 失败根因逐层定位（证据 `acg-m02-real-latch-workflow-v1`，真实工具 stderr）：
  1) `routed SKY130 evidence with complete projection required` → declared routed manifest 缺 `technology:"sky130"`；
  2) `one explicit netlist PININFO declaration required` → 真实 latch netlist 无 `*.PININFO`（T4 生成真实
     `latch-lef-netlist.sp`：原 netlist 字节 + 恰一行 PININFO，设备行逐字节不变，provenance 记录 annotation-only）；
  3) LEF writer v1 还要求 manifest `terminals`（来自真实 LEF evidence pinDirections）→ 已加入冻结 producer
     （technology/terminals/mode/schema_version），平台 parser 同步要求 technology；
  4) 当前最新真实错误：`one rectangular boundary required`（LEF writer 的非 composite 路径要求 GDS boundary 为单个
     零原点矩形），而 retained latch GDS 需要用 external-composite 路径（`layer-map.v3 + compositeBoundary`，v5 的
     共享 map 即 bca5a277 支持该策略）；composite boundary 文件绑定的是 **pre-normalization** GDS hash
     dfdac9d6，而当前 selected GDS 是 normalized 963520b7（exact flat translation），需要为 normalized GDS 生成
     等价 composite boundary（或改用 candidate GDS）才能通过。
- 冻结状态（T4 最终 rebind）：producer `2d2d824b…`、manifest `2913b0a1…`（technology/terminals 已断言）、
  verification `53dd62c2…`、GDS `963520b7…`；catalog `579030db…`、loader-check `aa8e1cf4…`、readiness `ee335352…`
  （28 条，8/8/6/6，native-profile-missing=0，flags false）。
- 真实五阶段：generate ✓、model-variant ✓、LEF 仍在边界契约处真实失败（PV/char 未执行）；尚无通过声明。

### 2.36 LATCH_N 真实五阶段 workflow 通过（本轮）

- 通过真实平台组件（SQLite/storage/tool 行/WorkerSupervisor/coordinator）端到端运行 9T LATCH_N：
  generate（declared retained layout）✓ → model-variant ✓ → LEF ✓（真实 composite map `3e86ac90…` + normalized
  composite boundary `82a903ab…` + PININFO netlist）→ PV ✓（真实 sky130 PV）→ char-bridge ✓（declared latch 表征）；
  最终 `awaiting-qualification`，耗时 117 s；证据 `evidence/acg-m02-real-latch-workflow-v1/`（receipt `f839cc6e…`）。
- 本轮修复：PV 前序 netlist 的 `.ends` 允许无名（platform `renamePvTop` 支持 SPICE 合法写法）；latch char step
  不再走 combinational bridge 校验器，而由 declared 结果的 parser 校验；char runtime 绑定使用 config charRuntime 的
  pexDriver/charBridge 路径。
- 性质：declared retained layout + declared latch 表征（nativeGeneration=false）；不是 qualification/Ibex/PPA/签核。
  下一步：libraryPreparation 对 retained-layout 的派发、候选准入与资格检查。

### 2.37 LATCH_N 接入库准备（本轮）：调度/解析成功，GDS 单元制式成为最后真实阻塞

- `libraryPreparation` 现在会对带诊断运行时配置的 retained-layout 单元派发真实 workflow（不再 terminal-blocked）；
  `researchLibraryPreflight` 对应地把这类单元视为可派发：真实预检从 28 → **24 条**，h9 latch_n 无 issue
  （h9 4/4 = dff_reset×2 + dff_set×2），7T latch 仍 retained-input 保留两条诚实 code。
- 真实库准备运行（单 latch 单元）：库调度 → 五阶段真实 workflow 全部成功 → awaiting-qualification → 候选输入解析成功
  （master `research_hierarchical_latch`、Liberty `eb9b0d50…`、LEF `5016a981…`、GDS `963520b7…`），随后在 **GDS 组装**
  处诚实失败：`an authoritative 0.25nm input unit is required`（declared latch GDS 为 1nm DBU，common_gds_assembly
  要求至少一个 0.25nm 权威输入）。因此**尚无 constructed latch library 证据**。
- 下一步真实决策：为 latch 产生 0.25nm DBU 的 declared 布局与对应 boundary（整数缩放链），或明确接受混合单位组装；
  之后才能把 latch 纳入组库。

### 2.38 LATCH_N 真实研究库组装成功（本轮）

- 为满足组库器的权威单位要求，declared-layout producer 现在把保留版图**精确整数 ×4 缩放到 0.25 nm DBU**（GDS UNITS 记录按 IBM-370 8 字节浮点重编码；仅坐标记录缩放；单元/端口名、层、label 保留；物理 bbox 与 1nm 源逐位一致）。冻结产物：GDS `d3b854a0…`、manifest `b2d5ae7a…`（unitConversion 0.001→0.00025 ×4）、verification `d5a4964f…`；T4 依此重导出 composite boundary `903aa007…`（dbuUm 0.00025、origin [0,0]、size [218520,10800]）。
- 平台侧：候选准入接受新的 unit-normalized 审计（gdsConvertedFromDeclaredSource 等）；`libraryRequirements` 增加 **declared transparent-latch 准入**——认定 `acg.latch-char-result.v1` 的 declared/accepted/PASS、records>0、Liberty 绑定与 censored 限制，不做 official-anchor 5% 对比但显式保留 declared/censored 语义。
- 真实结果：单 latch 单元真实库准备 → **status `constructed`**（workflow 五阶段全成功 → 需求匹配 → 库组装成功；`eligible:false`，无 qualification）；证据 `evidence/acg-m02-real-latch-library-v1/`（receipt `52ed2652…`）。
- 预检仍 24 条（h7 8/8、h9 4/4，9T latch_n 无 issue）；catalog `98751ce2…`、readiness `7cda0d1e…`（web-demo 已重拍）。

### 2.39 六单元混合研究库组装成功（本轮，含 declared latch）

- 混合库（INV/NAND2/BUF/TIEHI/TIELO/LATCH_N，9T）在真实库准备链路中 **constructed**；六条子 workflow 全部
  awaiting-qualification，六项 preparation 全部 complete。
- 平台修复：
  1. 候选解析接受 **declared retained-layout 物理 profile**（`acg.retained-layout-profile.v1`，按 cell 的 7 项来源哈希
     自证；不参与 native-profile 物理约定对比），recipe 的 server-owned nativeProfiles 收录该 profile（`5f2d51c1…`）；
  2. Liberty 上下文兼容改为**语义比较**：候选单元的非 cell 声明若与基线同名则必须规范等价（引号/数字规范化），
     基线未定义的同名声明被忽略（组装只保留基线声明 + 候选 cell 块），library 级 `default_operating_conditions`
     由组装设定；LEF 上下文仍要求一致。
- 证据：`evidence/acg-m02-real-mixed-latch-library-v1/`（receipt `a56300da…`，status constructed，6 items complete，
  `eligible:false`）。诚实边界：declared latch 表征保留 censored 限制，不是 qualification/Ibex/PPA。

## 3. 五类单元现在能接收什么、输出什么

| 函数 | 平台现在能接收的输入（v5 登记） | 平台现在能输出的文件 | 当前实际可执行性 |
| --- | --- | --- | --- |
| INV/NAND2/BUF | 既有 7T/9T native-MR 生成配置、rules、netlist、四坐标 vth0 缩放 | 完整流程（生成→LEF→PV→PEX→表征→Liberty）+ 组库 | 可配置分派（12/32 需求×坐标） |
| TIEHI | 9T 保留来源：真实 GDS/LEF/LEF 证据/PV PASS/RC PEX/常量 Liberty + `acg.static-char.v1` 请求模板；`generationSource=retained-derivative`；绑定 `staticChar` 生产者 | 常量 1 Liberty、两路静态漏电报告（真实：3.4178068e-12 W / 3.4178066e-12 W，差 4.6e-8）、PV/PEX 引用 | 表征生产者已真实执行；**生成不可执行**（无派生生产者） |
| TIELO | 同上（9T，常量 0） | 常量 0 Liberty、两路静态漏电报告（真实：9.6688596e-12 W，两路一致）、PV/PEX 引用 | 同上 |
| LATCH_N | 9T 保留来源：真实 GDS/LEF/PV PASS/`latch-pex-cut-aware-v1` PEX/真实 latch 诊断 Liberty（含 latch 组、setup/hold、CLK-Q、6 组漏电、24 个电容） | （接口已就绪）锁存 Liberty 需 `latchProducer` | **不可执行**：`latchProducer` 未集成；高脉宽透明度阈值仍为 UNKNOWN |
| DFF_RESET | 9T 保留来源：GDS/LEF/PV PASS（**无所选 GDS 的 PEX**，无完整 Liberty） | （接口已就绪）FF Liberty 需 `sequentialProducer` | **不可执行**：`sequentialProducer` 未集成 + 缺 PEX/Liberty |
| DFF_SET | 同上 | 同上 | 同上 |

四个坐标（7T/9T × vth0 0.95/1.05）中：3 个组合函数 12/12 配置可分派；五类新单元 **0/20 可执行**，
其中 7T×5 为真实 `NO-SOURCE`，9T 的 3 个状态单元另缺表征生产者，2 个 DFF 另缺 PEX 与完整 Liberty。

## 4. v5 私有配置与真实预检输出

目录 `/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5/`（全新，v1–v4 已复核未被修改）：

| 文件 | sha256 |
| --- | --- |
| `experimental-catalog.json`（v3，16 cells = 6 native-mr + 2 native-derivative（9T tie）+ 3 retained-derivative + 5 retained-input） | `071afdac06a6378f3ee28baa840ff6d47d125fbaf22fe58f7c1b2db9bc75166c` |
| `required-masters-7t.json` / `required-masters-9t.json`（v3，8 items，`unsupported=[]`） | `37ae461b8105c722e44f65e2a99f2d87476a0c583d7947a82c76cb605708599a` / `acfec584faf497e186c62604150c95ea52be504a38cf1de1560f30bf5babfb58` |
| `recipe.json`（1 group × 4 coordinates） | `aa019ba23148bcaf9aa0acaa85d1935ebe78d82e0de5cfe152387d282ebe6518` |
| `derivative/tie-source-derivative-request.json`（真实派生请求） | `df03b2ec7cb7fe2a6ff382f3a53b8b0a4200b2ab9333e83f0173c502a40d739f` |
| `derived/derived-layer-map.json`（确定性派生层映射） | `bca5a2774d425f788903da18678085830748496d319f9cce1fa07b15331b8a88` |
| 9t-tiehi / 9t-tielo 合并诊断配置 | `cea260e99dd234c9ce2ef5620dd8889a4b28a760c6d4474ee85d6113d2cff82e` / `7d4410351926da50acb181f90b9fdc38855e3c5e5826c1b553f81e9b6d81e443` |
| `runtime/observed-char-runtime-v1/inventory.json`（真实解释器观测的 char 运行时清单） | `c81b9554efc8831aec349bd0dabcdd79fe77af1e434b4f0a0b5170e64f97bb9e`（12,494,661 B；receipt `519ceaa9…`） |
| 9t-tiehi / 9t-tielo native profile | `ded77a29df293071c262feba686a108af4f59faa27f35471c0750882e3fca7d6` / `ec4912bf454650efba3fd9d141dbc07a32ec218f2fa63e1e6e60188aae346a90` |
| `derivation.json` | `8ad92c26305250d99c9eaaee49f6f060399fe5cdbbc52ed169971a0abdd8c8fa` |
| `loader-check.json` / `readiness.json` | `a2065fbe21524160768eb68296ad61cb59fc06ecf1c678008f7b7227ca2f86e3` / `bedd357d08286892656b984f338114161321ce309971d594a25c8a95984df800` |

真实加载结果（`loader-check.json`，最终）：`result: LOADER_PASS`、`catalogCells: 16`、
bySource `{native-mr:6, native-derivative:2, retained-derivative:3, retained-input:5}`、
`catalogEntries: [7,9]`、`preflight.ready: false`、`preflight.issueCount: 28`、
`nativeExecuted: false`、`activated/runnable/eligible: false`。

预检 **28 条**（h7 每坐标 8 条、h9 每坐标 6 条），逐条点名具体单元与坐标：

| 单元 | 每坐标 issue | code |
| --- | --- | --- |
| dff_reset / dff_set | h7/h9 均 2 | `generation-source-missing` + `producer-not-integrated('sequentialProducer')` |
| latch_n | h7/h9 均 2 | `generation-source-missing` + `producer-not-integrated('latchProducer')` |
| tiehi / tielo | h9: **0（native-derivative 可分派）**；h7: 1 | h7 为 `generation-source-missing`（7T NO-SOURCE） |
| inv / nand2 / buf | 0 | 配置可分派 |

`readiness.json` 记录 perCoordinate 8/8/6/6、byCode `generation-source-missing 16` + `producer-not-integrated 12`、
9T 新类可配置分派 2 项（tiehi/tielo），flags 全 false。

`readiness.json` 记录：perCoordinate 每坐标 8 条（`generation-source-missing:5` + `producer-not-integrated:3`）、
8 个需求项、3 个组合项配置就绪、新类可分派 0，以及「无生成生产者 / DFF 缺 PEX+完整 Liberty /
LATCH 高脉宽未知 / 7T 物理缺失」的明确说明。

## 5. 真实运行与短测试记录

| 验证 | 命令（远端 river，Node 24 PATH） | 真实结果 |
| --- | --- | --- |
| 语义/需求/预检/库准备 | `node node_modules/vitest/vitest.mjs run <14 个 acg 相关测试文件>` | **15 文件 / 115 测试全过**（26.7 s） |
| 静态 tie 真实测量 | `python3 -m unittest -v scripts/acg_cellgen/test_static_char.py` | **12 测试 OK**（含 1 次真实 ngspice，~21 s）；accepted=true/PASS，两路差 4.6e-8 |
| 来源派生真实生成 | `python3 -m unittest -v scripts/acg_cellgen/test_source_derivative.py` | **3 测试 OK**（真实固定镜像，~12 s）；派生 tie LEF/GDS 记录与历史合格件完全一致；两负例 fail closed |
| 平台 generation 计划真实执行 | `node --import tsx scripts/acg_cellgen/verify-source-derivative-generation.mjs`（另 `test/modules/acg-source-derivative-generation.test.ts` 4 项） | 平台代码构建计划并真实执行：两 tie 单元 exit 0（4.8/5.0 s），LEF/记录摘要与合格件一致；解析器全部校验通过 |
| v5 配置加载 | `node --import tsx` 调用 `loadResearchLibraryRecipe` + `loadAcgExperimentalCatalog` + `researchLibraryPreflight` | **LOADER_PASS**，16 cells，**28 条**具体 issue，9T tiehi/tielo 可分派 |
| 平台短验收 | `node scripts/validate-m2-automation.mjs` | `fixtureTests: PASS`，**33 文件 / 242 TS 测试** + 23+12+3 Python 测试，`native: NOT_RUN` |
| 类型检查 | `tsc -p tsconfig.server.json --noEmit` / `tsc -p tsconfig.json --noEmit` | 均 exit 0（14.1 s / 30.6 s） |
| 验收汇总 | `evidence/acg-m02-v5-interface-v1/receipt.json` | `allChecksPassed: true`，5 项检查，132 s |
| 前端隔离实例演示 | 见 `evidence/acg-m02-v5-web-demo-v1/` | 真实浏览器登录 + 最终 v5 配置，API/UI 均 **28 条**缺口（9T tie 不在失败列表）、0 页面错误；隔离实例已停止，live 服务未动 |
| 真实五阶段原生管线 | `node --import tsx scripts/acg_cellgen/verify-derivative-pipeline.mjs --cell ibex_tiehi_9t`（tielo 同） | 两单元 **generate→model-variant→LEF→PV→char 全 exit 0**；PV PASS（DRC 0/0、LVS PASS）；静态表征 accepted/PASS；见 §2.12 |
| 验收汇总 | `evidence/acg-m02-v5-interface-v1/receipt.json` | **8/8 检查全过（137 s）**，含真实派生管线检查 |

关键证据指纹：

| 证据 | sha256 |
| --- | --- |
| 静态表征结果 `evidence/acg-m02-static-char-v1/output/result.json` | `fbc354ed81306202394b6ff9119586b603df6f49e09f8efdf9b66f181e1c523b` |
| 静态表征 Liberty（与历史 tiehi 参考 lib 字节一致） | `d1c8c584cb135f15ea6df58b98c0be4750ff2e9fb33a04b9a5869bf145eb8813` |
| v5 验收 receipt | `evidence/acg-m02-v5-interface-v1/receipt.json` |
| bootstrap retained 守卫 | `evidence/acg-m02-v5-interface-v1/bootstrap-retained-guard.json`（retained 拒绝 / native 通过） |
| 网页演示就绪截图（32 条，derivative 绑定后的最终目录字节） | `cc49a6140b51351d707ddf35e57c1bde8ca70703824f70bb6d7d4d94b1f4c0f1` |
| 来源派生真实运行 receipt（LEF/GDS 记录复现合格件） | `bed2a7463ed6f94280f6e44bd7181b4fb91b46cb2a81b6bbceced1f193c49946` |
| 最终汇总（含全部证据引用与哈希） | `evidence/acg-m02-v5-interface-v1/final-summary.json` |
| 平台 generation 计划真实执行 receipt（两 tie 复现合格件） | `a29e374f5509ae277941f376bb2896fd4ab54b88a0bdebbca6bf38240d376d3b` |
| 网页演示 candidate-options JSON | `57396e57dabfe7a2b387d6004795188d3f0eabb3acb100012aa8045ec6a93f45` |

## 6. M02 验收表现状（A–I）

| 项 | 现状 | 说明 |
| --- | --- | --- |
| A 工具与规则隔离 | 未变 | 本轮未新建镜像，未重测 Z3/KLayout；沿用既有记录 |
| B LEF writer | 未变 | 未新增金标读回；层映射未改 |
| C SKY130 PV | 未变（引用既有 PASS） | tie/latch/FF 的 PV PASS 是历史真实记录，本轮只登记引用，未重跑 |
| D 电气表征与五类单元 | **部分** | 五单元（inv/nand2/buf/tiehi/tielo）真实研究库构造成功；LATCH_N 生产者已验证（44 记录、Liberty 与绑定一致）；DFF_RESET/DFF_SET 已完成**真实 PEX 提取**（evidence PASS），但顺序表征/Liberty 仍缺、无平台生成来源；7T 无来源 |
| E 完整性与调度 | **部分（tie 端到端）** | 8 类中 5 类配置可分派（3 组合 + 9T tiehi/tielo）；tie 已由真实平台完成 五阶段 workflow + **LibraryPreparation 组库（双单元研究库 constructed）**；尚缺候选资格检查（qualification）与 DFF/LATCH 生产者、7T |
| F 双库重复性 | **未执行** | 无双库 Ibex 运行 |
| G 前端及展示 | **部分** | 真实浏览器已渲染最终就绪列表（28 条，9T tie 已不在失败项）；单元架构面板仍只对 INV/NAND2 开放、本实例无工具健康行 |
| H 演示/交互/科研结论 | **部分** | 就绪演示 + 真实原生管线证据（生成/LEF/PV/静态表征）；DOE/交互/显著性未做 |
| I 白皮书与交付记录 | **部分** | 本文 + v5 配置/证据；人工工时仍「未记录」 |

## 7. 复现

```sh
# 远端 river，仓库根；Node 24 PATH 必须
export PATH=$HOME/.nvm/versions/node/v24.18.0/bin:$PATH
node node_modules/vitest/vitest.mjs run test/modules/acg-cell-class-semantics.test.ts \
  test/modules/acg-library-requirements.test.ts test/modules/acg-library-requirements-v3.test.ts \
  test/modules/acg-library-preparation.test.ts test/modules/acg-library-preparation-v3.test.ts \
  test/modules/acg-experimental-catalog.test.ts test/modules/acg-research-recipe-preflight.test.ts \
  test/modules/acg-research-recipe-preflight-v3.test.ts
python3 -B -m unittest -v scripts/acg_cellgen/test_static_char.py
node scripts/validate-m2-automation.mjs
node_modules/.bin/tsc -p tsconfig.server.json --noEmit && node_modules/.bin/tsc -p tsconfig.json --noEmit
# v5 配置加载/预检：见 v5 目录 prepare-research-catalog-v5.mjs 生成的 loader-check.json 的回执方式
```

隔离网页演示复现：按 `evidence/acg-m02-v5-web-demo-v1/RECEIPT.md` 的 `boot-isolated.sh start` →
真实登录 → `capture-dtco.mjs` → `boot-isolated.sh stop`，环境变量与最终哈希见该回执。

## 8. 明确缺口与下一步（按可执行顺序）

0. ~~把派生 generation 计划接进 5 阶段工作流~~（**本轮已完成**）：`native-derivative` 源、derivative 分支、routed manifest + verification 证据、v5 合并配置/native profile 全部落地；9T tiehi/tielo 预检可分派，真实五阶段原生管线两单元全绿。
1. **候选组装/资格与组库入口**：把 tie 9T 的真实五阶段产物送进 `candidateWorkflowInputs` → 候选组装 → 资格检查 → 组库准备并做一次真实运行；剩余 h9 缺口是 dff_reset/dff_set/latch_n。
2. **顺序/锁存生产者**：封装 `sequentialProducer`（DFF_RESET 可先用 sequential_direct + LibCharX clear；DFF_SET 需 preset 支持）与 `latchProducer`（latch 表征后端 + Liberty latch() 状态语义输出）。
3. **DFF 的 PEX 与完整 Liberty**：所选归一化 GDS 缺 RC 提取；现有提取只对应被取代的合并 GDS，不能复用。
4. **LATCH 高脉宽透明度阈值**：400 ps 处为删失（censored），阈值 UNKNOWN，不得填最小值。
5. **7T 物理来源**：五类单元均无 7T 选样；需要真实生成或明确放弃 7T 坐标。
6. **真实原生验收**：在 1–5 完成后，用同一平台工作流触发真实生成/表征/组库/双库 Ibex，保留运行标识与失败原因。
7. **UI 展示完整性**：就绪组件只渲染失败项；8 项需求全表与通过项需要单独的只读展示（Lead 未改 UI 代码）。

## 9. 不声称的内容

- 不声称五类单元已经可生成、可表征、可入合格库。
- 不声称 M02 通过、不声称双库 Ibex/PPA、不声称科研结论或统计显著性。
- 不声称静态 tie 的常量 Liberty 具备驱动能力/负载范围/可靠性资格；它只有实测常量功能与空载稳态漏电。
- 不声称历史 PV/PEX/表征记录是本轮重新执行的结果；本轮只做哈希绑定引用。
