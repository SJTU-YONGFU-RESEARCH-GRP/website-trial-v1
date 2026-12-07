# M02 阶段性详细报告（供无上下文审阅者分析）

- 工程：`website-trial-v1`（river 服务器上的研究库/DTCO 平台），当前分支 `dhc`，未做任何 git commit。
- 报告时间：2026-11-25（Asia/Singapore），状态：**暂停**（goal 已 pause，task-36 两条长跑已停止并保留 checkpoint/续跑命令）。
- 结论先行：**M02 未通过（NOT PASSED）**。A/B 两项的首批目标物已完成真实平台闭环；C 的 9T DFF_SET 完成、7T 时序类受阻于 ACG 生成器；D 的网页自动建库与双库综合对比已完成，但物理配对 finish KPI/IR/DOE 受阻于研究库 site/legalizer 适配；G.M2 部分回填，R1 人工工时缺失，AD.5 部分成立。
- 本报告所有数字、哈希、失败/成功结论均来自真实执行或真实证据文件；未伪造、未把“未运行”写成“通过”。所有长跑实验均带内存/进程限制，未再发生 OOM 事故（历史一次事故与修复见第 9 节）。

---

## 1. 总体目标（用户/白皮书 M02 原文摘要）

本任务唯一目标是 M02（白皮书 M2：标准单元设计变量与 AutoCellGen-MR 接入），严格不做 M03+。目标原文要求：

A) 用 SKY130 官方 `dfrtp_1/dfstp_2` 等真边沿触发器替换无效 DFF 源；先完成 9T DFF_RESET、再做 DFF_SET；功能验证（0/1 采样、保持、异步清零/置位、恢复采样、反例），然后做顺序单元两路表征、Liberty 语义与数值回读、平台派发与入库。

B) 从真实 7T 反相器，用实测边界/引脚位置构造 TIEHI/TIELO，验证固定尺寸与错接拒绝。

C) 补齐 9T DFF_SET 与 7T LATCH_N/DFF_RESET/DFF_SET（7T 实际 `track_num=7` 或从同高度父版图派生），八类功能在 7T/9T × vth0 0.95/1.05 四坐标全部可派发。

D) 网页自动建库演示；双库 Ibex 对比（同 RTL/SDC/种子/工艺/工具锁定；每坐标两次独立配对；比对 WNS/TNS/功耗/面积/IR drop/最小时钟周期/最高频率；含重复性与 48 点×3 seeds DOE）；回填 G.M2/R1/AD.5。

其他硬约束：只做 M02；真实执行、fail-closed、不得伪造；不得做 M03+；不提交 git commit；不得干扰 live 站点（端口 3000/3001）；v5 私有配置只由指定 owner 修改。

---

## 2. 使用环境、工具与协作方式

### 2.1 计算环境
- 远端开发机 `river`（Linux，48 vCPU，377GiB 内存，共享机）：项目 `/home/duhaochen/website-trial-v1`，工作分支 `dhc`。
- 本会话通过 Windows 上的 DeepSeek Harness（DSH）Agent 工作；DSH 负责工具调用、团队/子代理管理、目标轮次管理。Lead 与多名 teammate 共享同一远端文件系统，teammate 通过 `spawn_teammate`/`send_message` 协作；任务通过共享 task board 记录/认领/完成。
- 远端命令执行方式：`ssh -o BatchMode=yes river` + base64 编码的 bash 脚本；本地有 `work/bin/rw-repo.ps1` 辅助 push/pull/runfile。

### 2.2 工具链（均为真实、pinned）
- Node.js 24.18.0（`$HOME/.nvm/versions/node/v24.18.0/bin`），TypeScript `tsc`，Vitest，tsx。
- Python 3.12（`/usr/bin/python3.12`；系统 python3 实际是 3.9，曾导致 ORFS 踩坑）；此外有 venv/KLayout python。
- Podman rootless + pinned 容器镜像：`localhost/acg-via-plan-v2:experimental` sha256:`44122268c142…`（旧）、`localhost/acg-separate-bars-v3:research` sha256:`36c5ee66…`（新），容器内 `/opt/acg/bin/autocell`（ACG MR 生成器，闭源二进制；旧镜像 sha `a8cb2385…`，新镜像 sha `d251769e…`）。
- ACG/平台容器工具：KLayout（LEF writer/PV/PEX）、`sky130A_mr`/`sky130A_feol`/`sky130.lvs` pinned decks、KPEX RC、ngspice 等。
- OpenROAD 26Q3-771-g7cfb2105c9，yosys 0.67+（git sha b88b73a99），ABC + sky130 HD Liberty（`paired-common-closure-v4` 内 pinned）；`paired-common-closure-v4` 是双库 Ibex 的冻结闭包（RTL `inputs/ibex.v` + aliases、SDC、官方 Liberty/LEF/GDS、ORFS flow、工具）。
- 其他：KLayout 0.30.7（部分 PV）、jq/python 解析、zip/tar 归档、`nohup setsid` 后台长跑、`autocell_guard.sh`（自研内存守卫）。

### 2.3 平台架构与数据流（理解后续内容必需）
- **v5 私有研究库配置**（不在 repo 内）：`/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5/`，包含 `experimental-catalog.json`（16 个 cell 条目）、`recipe.json`、`derivation.json`、`loader-check.json`、`readiness.json`、各 cell 配置目录（9t/7t × INV/NAND2/BUF/TIEHI/TIELO/LATCH/DFF_RESET/DFF_SET 等）、`assemblies/` 生成产物。
- **catalog cell 条目**：`generationSource` 取值 `native-mr`（原生 MR 生成）、`native-derivative`（由原生单元派生，如 9T TIE）、`retained-layout`（声明式保留/派生布局，如 9T LATCH、9T DFF、7T TIE）、`retained-derivative`、`retained-input`（无源占位）。
- **五阶段 workflow**：`generate`（生成 GDS/LEF 等）→ `model-variant`（工艺模型变体）→ `lef`（LEF writer+evidence）→ `pv`（DRC+LVS）→ `char-bridge`（表征/Liberty）。平台使用真实 SQLite、StorageService、WorkerSupervisor、真实工具健康行。
- **library preparation**：真实 requirements（`acg.research-library-requirements.v3`）+ 真实 cell workflows → 逐项 requirement matching（官方 anchor + research admission）→ 研究库 assembly（merged.lib/merged.lef/common.gds + manifest）→ `constructed`/`eligible:false`。
- **网页 API/UI**：真实 Fastify 服务、登录/CSRF、experimental owner；本次新增了 research-library preparation 的 web API/UI 卡片。
- **配对（paired Ibex）**：参考分支（官方库）与处理分支（研究库）共享冻结 common flow；本次另建了独立 research platform 以绕开 site 不兼容。
- 验收：`scripts/acg_cellgen/verify-m02-acceptance.mjs`（31 项机器矩阵）、`scripts/validate-m2-automation.mjs`、collector 24 项真实检查、Vitest/tsc 门槛。

### 2.4 团队与任务分工（用于理解证据来源）
8 名 teammate：semantics-ts（单元类语义/requirements）、catalog-ts（catalog/preflight、后来做研究库 preparation web API）、static-py（静态/顺序表征 producer/parser）、configs-v5（v5 私有配置/catalog/readiness）、web-demo（隔离网页演示）、dff-eng（DFF 源/物理/功能）、seven-t（7T 卡/派生/粗 site 库）、paired-eng（双库配对/研究分支物理）。Lead 负责平台代码修改、真实 workflow 派发、验收、结项报告与跨任务整合。

---

## 3. 工作方法与总时间线

以 goal round 推进，每轮都做真实执行而不是只写文档；关键轮次（概括）：

1. 复核既有交付：发现 v5 DFF 源是“cross-inhibited 实验 netlist”（文档明确非经验证边沿触发器、Q 不响应、pulse 反例），决定按白皮书 A 重做。
2. 官方 dfrtp_1 源绑定/功能验证：真实 ngspice 定向验证 PASS；官方 PDK 版图 PEX 三层一致；但 ACG 原生生成失败（详见 §5.1）。
3. 设计 fallback 70T/21 门主从 DFF 并做真实 composed 物理组装（wide 216.21µm），DRC 0/0、LVS exact、KPEX、post-layout PASS；真实 declared 表征；v5 绑定；9T DFF_RESET/SET 平台五阶段 PASS。
4. 7T TIEHI/TIELO 真实派生 + 平台五阶段 PASS；7T NAND2/多门卡生成多次失败（终结论：projection/terminal access 缺陷）。
5. 研究库组装：6-cell → 8-cell（含 DFF）→ compact DFF_RESET → coarse-site 变体；修复研究 Liberty ABC 兼容缺陷；全 Ibex 双库 synthesis 对比。
6. 网页自动建库：新增真实 research-library preparation web API，隔离 web+api+真实 worker 环境实际触发 8-cell library constructed（E4 PASS）。
7. 物理双库：control pair（官方 vs 官方）真实跑通；研究分支物理流多次尝试，从 0.03µm site → 0.46/0.92µm coarse site，DPL 最优 3,310 violations，仍未 legalize；无 CTS/route/finish/IR。
8. 验收/收口：collector 24/24、acceptance 31 项（PASS 22 / FAIL 2 / BLOCKED 5 / MISSING 2）；暂停前又跑了两条 6h DPL 长守卫（u15b/util10），仍未 legalize（暂停时 u15b iter420=5,652、util10 iter360=6,196）。

---

## 4. 逐项成果与实际数据

### 4.1 A 项：9T DFF_RESET / DFF_SET

#### 4.1.1 官方源绑定与功能验证（真实 PASS）
- 官方 SKY130 `dfrtp_1`（Apache-2.0）源：28T，端口 `CLK D RESET_B VGND VNB VPB VPWR Q`，映射为 ACG netlist `.subckt sky130_fd_sc_hd__dfrtp_1 D CLK RN Q VDD VSS`，`RESET_B→RN`（低有效）、`VGND/VNB→VSS`、`VPWR/VPB→VDD`、4 个 special_nfet `.36u→nfet .42u` 尺寸归一。源 sha `e4f179ba…`，generator netlist sha `9cd1e98b…`，逐器件 mapping `aa0e2a78…`。
- 定向功能验证（真实 ngspice，TT/1.8V/25℃）：14 采样窗覆盖上升沿采 0/1、沿间保持（D 变化不影响）、异步复位（存 1 复位、复位优先于时钟沿）、释放后恢复采样；两个负例（reset 极性反转、D-Q 直通）均被抓。receipt sha `e4b083e4…`。
- 三层一致：官方原网表 / ACG 转换网表 / 官方 PDK 版图真实 KPEX RC 提取（`restored.rc.spice` sha `6895c13a…`），样本差 ≤3e-8 V。
- 官方 28T 原生生成失败（详见 §5.1）。这是“必须换源/换设计”的直接原因。

#### 4.1.2 fallback 自设计 70T DFF（真实物理源）
- 设计：70T / 21 门（14×NAND2 + 7×INV），break-before-make 交叉耦合时钟、master/slave gated-NAND latch、双 latch 低有效异步复位、复位优先；端口 `D/CLK/RN/Q/VDD/VSS`；master `research_nand_dff_reset_v1`。设计证据 `evidence/acg-m02-dff-official-reset-v1/fallback/design.json 33d8bb58…`，功能 receipt `8f0cb0c7…`（14 窗 + 负例 + 窄脉冲）。
- 物理：真实 research INV/NAND2 卡 → DEF → 单线程 OpenROAD pin/global/detailed route → KLayout exact-union merge；GDS `c2ccbd80…`，LEF `3ef1fe6d…`（wide 216.21×2.7µm），DRC 0/0（MR+FEOL），LVS exact ports，KPEX `d4627adf…`，post-layout 14/14 窗等价 `4598a23a…`。handoff `9bd73cc5…`。
- DFF_SET 变体（异步置位，SN 低有效）：70T/21 门，GDS `7483bb74…`，LEF `e5dcb6f6…`（217.71×2.7µm），DRC 0/0、LVS exact、KPEX `a99bf59f…`、post-layout 13/13 `b32ff9e8…`；handoff `6c52f051…`。

#### 4.1.3 compact DFF_RESET（为物理流减面积）
- 同一 70T/21 门网表/拓扑/端口不变，物理重排：真实 research 卡（INV 2.85µm、NAND2 4.86µm）+ 450nm 卡间距 + 组装层 n-well 桥（不改器件/diffusion/布线）。结果：**101.67×2.70µm，274.509µm²，较 wide -52.98%**（宽度比 2.1266×）。
- 真实验证：DRT violations 0、KLayout exact-union merge（21 inst/70 MOS）、LEF、**DRC 0/0**、**LVS exact D/R CLK/RN/Q/VDD/VSS**、**KPEX RC PASS**、post-layout **14/14** 窗（最大差 2.91e-4V）。GDS `75b9af1b…`、LEF `f61d5c47…`、LEF evidence `c5eea04a…`、PV `b61bd5b5…`、PEX `451d534c…`、extraction `7e39ab54…`、post-layout `e0ed30d6…`、handoff `e712d757…`。

#### 4.1.4 真实 declared 顺序表征（两路：wide 与 compact）
- producer/parser 链路：`dff_producer.py b29e52e2…` + `dff_producer_request.py`（build→measure-timing→measure→finalize），parser `sequentialChar.ts`（当前 sha `1125ad3f…`），平台 admission/verifyResearchCell 真实跑通。
- wide RESET：result `d0e6f6f4…`、Liberty `2493cd4d…`（area 583.767µm²）、leakage 6.8168e-11W（max policy）、request `bcccc408…`、receipt `8e221ca4…`。
- compact RESET：对 compact PEX 重新真跑 70 次 ngspice 时序测试，结果与 wide **数值完全一致**（同 netlist/模型/条件；`timingInvariance.identicalSearches=true`）；新 compact PEX 漏电 q0d0=1.1857e-10、q0d1=1.3291e-10、q1d0=1.1827e-10、q1d1=1.3278e-10，`cell_leakage_power=1.3291e-10 W`；Liberty **area 274.509µm²**；result `9928c31e…`、candidate.lib `856a5e18…`、manifest `b877bada…`、dff-request `8fd6b2ae…`、receipt `693aa4c3…`、handoff `cc343482…`。
- DFF_SET declared（wide）：result `1bdadbca…`、Liberty `9ac1f8ee…`、request `c600e4d5…`、receipt `0c6d626b…`。
- 说明：compact 与 wide 使用同一 netlist/同一 functional 验证；差异只是物理更紧凑。declared 表征不是资格/签核结论。

#### 4.1.5 v5 配置、catalog、平台派发与入库
- v5 最终（compact RESET + wide SET）：catalog `409d5547…`、recipe `b63a1ac8…`、derivation `8d09b5ad…`、loader-check `2e8dcbdb…`（LOADER_PASS，16 cells）、readiness `631f0087…`（12 issues：h7-v095 6 / h7-v105 6；**h9 两坐标 0**；native-profile-missing 0；flags 全 false）。
- 9t-dff_reset compact 配置：config `6ac31baf…`、layout-profile `2c68cc61…`、layout-generation-request `829bb840…`、provenance `a8bdf124…`、compact composite boundary `2f5029d2…`、dff-request `8fd6b2ae…`；9t-dff_set wide config `6f9b5d1c…`（profile `a1f4f7fc…`、request `584a3891…`）。
- 平台真实五阶段：
  - 9T DFF_RESET（wide 轮）receipt `9c4b9624…`/后续 `ceb883cf…`，5/5 succeeded，awaiting-qualification，约 106s；
  - 9T DFF_SET receipt `064ba62f…`/后续 `b5ce1ede…`，5/5，约 108s；
  - compact RESET 专用证据 `evidence/acg-m02-real-9t-dff-reset-compact-workflow-v1/receipt.json 9eb58fc9…`，5/5，awaiting-qualification；
  - 最终 collector 最新 receipt：RESET `9afcd72f…`、SET `ab5f49b2…`（collector 用最终 v5 重跑）。
- 入库/library：9T DFF 已进入研究库组装（详见 §4.3），且 libraryRequirements 的 declared sequential 分支真实跑通（需要 parser 把 measurement 写进 declared 结果；这是本轮发现并修复的集成缺陷）。

### 4.2 B 项：7T TIEHI/TIELO（真实完成，平台 5/5）

- 真实来源：7T（2100nm 行高）retained 7T 反相器（GDS `74216061…`、netlist `47a45e72…`、LEF `486806c0…`）；用 seven_t_derive.py（sha `5cc3b7a4…`）真实派生 TIEHI（inverter 输入接 VSS，输出 HI）和 TIELO（输入接 VDD，输出 LO），只加 1 条声明 M1 bridge + 改 A/Y 标签。
- 产物：TIEHI GDS `5515dbce…`、LEF `929bbd0e…`；TIELO GDS `c85486bf…`、LEF `112fe00a…`；frame 6780×2100nm、SITE `acg_sky130_research_w30_h2100`；MR+FEOL DRC **0 markers**；LVS **exact pins**（HI/LO、VDD、VSS）；KPEX RC PASS；常量 Liberty TIEHI `cd7c49f8…`、TIELO `9cf43cbf…`；真实漏电 TIEHI 3.4184495e-12W、TIELO 9.7516287e-12W。
- 负例（fail closed）：错误电源 bridge、HI/LO 互换、bridge 越界、父版本/sha 错配等均被拒绝；9T 回归 3/3 PASS。
- 平台派发：v5 中 7T tie 为 declared retained-layout static-tie；用 Lead 自写 wrapper `scripts/acg_cellgen/declared_derivative_producer.py dc394cf5…` 把 seven_t_derive 真实输出映射为平台契约（route manifest/verification/gds），并通过 6 项真实审计。7T TIEHI 平台五阶段 5/5 succeeded、awaiting-qualification，约 154s，receipt `34fa71a3…`（collector 最新）；7T TIELO 5/5，约 153s，receipt `90388f80…`（collector 最新）。
- 证据：`evidence/acg-m02-7t-ties-v1/`（handoff `752aed91…`，164 files）、`evidence/acg-m02-real-7t-tiehi-workflow-v1/`、`...-tielo-workflow-v1/`。

### 4.3 C 项：9T 八功能、7T 时序类

#### 4.3.1 9T 侧（完成度最高）
- 9T INV/NAND2/BUF/TIEHI/TIELO/LATCH_N 此前已真实跑通五阶段；TIE 为 native-derivative，LATCH 为 retained-layout（0.25nm DBU 归一 + composite boundary）。
- v5 readiness：**h9-v095=0、h9-v105=0**（八功能全部配置可派发）；h7 6/6 issues（7T DFF_RESET/DFF_SET/LATCH_N no-source）。
- 9T 混合库（6-cell：INV/NAND2/BUF/TIEHI/TIELO/LATCH）此前已真实构造（`merged.lib 647cbe49…`、`merged.lef 44d830c6…`，eligible:false）；本轮扩展到 8-cell（+DFF_RESET/SET）。

#### 4.3.2 7T 多门卡与 LATCH/DFF（阻塞，但已到根因）
- 7T TIE 已解决；7T NAND2/TG/AOI 原生生成**失败**：
  - NAND2 5 种配置全部 `LVS0_MISSING_TERMINAL_ACCESS net=… no declared access point reached by expected named route M1(4,3)` → no routed GDS；
  - TG/AOI 无 routed GDS / placement 枚举爆炸；直接 18-MOS LATCH 生成也枚举爆炸（正确性失败，不是资源 kill）。
  - 新参数组合（新镜像 `36c5ee66…`、`gate_pitch 470/600`、`min_active_height 305/400/570`、contact-plan/z3/pathfinder/routing stage 等，共 15 次真实、guarded 串行运行）中，**唯一一次**用非 contact-plan candidate-SAT 配置（plain config + track_num=7 + gp470 + mah305 + num_solutions=1）在 4s 生成 routed 7T NAND2 GDS（3780×2100nm、4 MOS，LEF 3.78×2.7、5 pins）。
- 但该 routed 卡 **PV 不干净**：MR+FEOL DRC 265 markers（MR108/FEOL157；全部是绝对 size/spacing/enclosure 规则，如 m1.2 spacing、ct.2、m2.4 enclosure、hvtp.*），LVS missing A,B,Y / extra net_1,A|B|Y / VDD disconnected。几何审计显示无重复/零面积/off-grid 形状，A/B/Y/VDD/VSS label 均在独立 M1 conductor 上；受控 KLayout 修复脚本（只做 label/重复/零面积/offgrid 等允许操作）真实运行 **changes: []**，after PV 与 before 逐项一致 → `NOT_REPAIRABLE_BY_ALLOWED_POST_PROCESSING`。
- 2 卡 abutment（INV+NAND2）DRC FAIL（MR109/FEOL159）。因此 7T LATCH_N 无 PV-clean 卡可组装；7T DFF 依赖 7T LATCH，同样 BLOCKED。证据：`evidence/acg-m02-7t-nand2-retry-v1/`、`evidence/acg-m02-7t-latch-v2/`、`evidence/acg-m02-7t-nand2-repair-v1/`（handoff `f071b727…`、blocked.json）。
- 7T source frame/composite LEF 本身是真实 PASS 的：3 张 h2100 inverter 卡组成的 20.34×2.1µm frame + composite boundary + LEF writer，DRC 0/0；即“frame/LEF 机制”可复用，真正缺的是 PV-clean 多门卡。

### 4.4 D 项：网页自动建库、双库对比、回填

#### 4.4.1 研究库组装与 compact/coarse-site 变体
- **研究 Liberty ABC 缺陷修复（真实平台缺陷）**：原 `researchLibraryAssembly.ts` 只取一个候选的非 cell 声明做 baseline，再拼所有 cell；导致其他 cell 引用的 `scan_nldm/scan_power` 模板未定义，pinned `yosys-abc read_lib` 报 `Template cannot be found`/`Table cannot be found`。修改为**union-context baseline**（解析所有候选顶层声明、单位去重、冲突 fail-closed、确定性临时 baseline 文件），加入回归测试 `acg-research-library-assembly.test.ts` 4/4 + 新 `acg-research-library-union.test.ts` 1/1，tsc 0。真实 6-cell 研究库 assembly `constructed`，ABC read_lib PASS（`has 5 cells (1 skipped: 1 seq)`），证据 `evidence/acg-m02-research-library-abc-v1/`。
- **8-cell 研究库**（INV/NAND2/BUF/TIEHI/TIELO/LATCH_N/DFF_RESET/DFF_SET）：修复 declared parser 漏写 measurement 后真实构造成功（preparation.status=constructed、eligible:false）；pinned ABC read_lib PASS；真实 4-bit counter RTL yosys 合成映射 4 个 DFF → `research_nand_dff_reset_v1`；证据 `evidence/acg-m02-research-library-abc-8cell-v1/`（manifest `b84b6bf5…`）。
- **compact 8-cell 库**（DFF_RESET 用 compact）：真实重新组装 `constructed`，证据 `evidence/acg-m02-research-library-compact-v1/`（manifest `f04987ac…`）；真实 Ibex 合成 area **545,758.074µm²**（wide-Dff 库 850,067.946，-35.8%；官方 82,431.5584，6.62×），证据 `evidence/acg-m02-dual-synth-v1/`（summary `d97991e1…`/后续更新）。
- **coarse-site 变体**（为解决 ORFS legalizer 不收敛）：把 8 个研究单元做成 0.46×2.70µm site（`acg_sky130_research_w460_h2700`）与 0.92×2.70µm site（`acg_sky130_research_w920_h2700`）；只改 LEF SIZE/SITE 和 nwell/boundary/outline 延伸，器件/扩散/poly/metal/via/pin 全部不变（逐层 GDS 审计）；每 cell 真实 MR+FEOL DRC **0/0**、LVS exact ports PASS、LEF parse PASS；8-cell abutment row DRC **0/0**。证据：`evidence/acg-m02-research-library-coarse-site-v1/`（handoff `48e10a76…`）、`...-092-v1/`（handoff `94daa8fc…`）。宽度表：INV 3.22/3.68、NAND2 5.06/5.52、BUF 5.06/5.52、TIEHI/TIELO 9.66/10.12、LATCH 54.74/55.20、DFF_RESET compact 102.12、DFF_SET wide 218.04（0.46/0.92 变体的差异按 site 规则）。

#### 4.4.2 网页自动建库（真实 web 触发）
- 新增真实平台 API（`server/modules/acgCellgen/researchLibraryPreparationRoutes.ts`，注册于 `routes.ts`）：
  - `GET /api/acg-cellgen/research-library-options`（env recipe/catalog 未配置或 loader 失败 → available:false；否则返回真实 group/coordinates）；
  - `POST /api/acg-cellgen/research-library-preparations`（严格 body `{groupId,coordinate}`，CSRF+admin/experimental，真实 `loadResearchLibraryRecipe`/`loadAcgExperimentalCatalog`/`LibraryPreparation.create`，确定性幂等键；错误 400/401/403/404/409/503；返回真实 id）；
  - `GET /api/acg-cellgen/research-library-preparations/:id`（owner-scoped 真实 DB 视图 items/assembly/issues）。
  - 6 个新测试 + 相关回归 31/31、tsc 0；isolated DB 真实调用 POST 创建 preparation `9767e762…`，返回 8 个真实 requirement items。
- Results 页新增最小卡片 **“Build research library (research group + coordinate)”**（保留不可关闭 preparation-only 声明；前端 tsc 0）。
- 隔离实例（web+api+**真实 worker**，3100/3101、Temp DB/storage、live 3k/3.1k 未动）：真实浏览器提交 `{groupId:"ibex-core-required",coordinate:"h9-v095"}` → HTTP 200，preparation `ced874b0-c969-414e-9b75-b71755b27e84`；queued→running→ready-for-assembly→**constructed**（约 15min）；8/8 masters complete（真实 workflow ids），assembly `eligible:false`；manifest `ebe3701a…`，输出 liberty `9dffcf95…`、lef `de9e31ca…`、masterList `47c63062…`、commonGds `00ffc9ab…`。证据 `AI-Core-Workshop/evidence/acg-m02-web-m2-demo-v1/auto-library-live/`（97 files，SHA256SUMS `5e1e65c2…`，后被 compact 轮重采为 `8f888904…`）。诚实边界：仅 preparation/assembly，无 qualification/Ibex PPA/DOE/签核。

#### 4.4.3 双库 Ibex 对比
- **control pair（官方 vs 官方）真实跑通**：两 branch 均 exit 0（1570s/1561.9s），KPI 完全一致（WNS 0/TNS 0/power 0.00242887W/area 161449µm²/IR 1.62e-05V/router DRC 0/min period 11.52ns/fmax 86.81MHz），def/sta 与历史逐字节互证；证据 `evidence/acg-m02-paired-real-run-v1/`（receipt `a024f5df…`）。这是机制验证，不是研究库对比。
- **研究库 vs 官方**：研究库侧先后构造 6/8/compact/coarse-site；
  - 全 Ibex **synthesis 级真实对比**（同 RTL/pinned yosys+ABC/同脚本）：官方 area 82,431.5584µm² vs 8-cell 研究库 850,067.946µm²（10.31×），compact 库 545,758.074µm²（6.62×）；sequential area 占比 31.89% vs 68.33%；研究库映射 984 DFF_RESET、11 DFF_SET、17,088 NAND2、5,841 INV。明确标注：仅 synthesis，不是 PPA。
  - **独立 research platform 物理 run**：复制 pinned ORFS flow 为 `sky130hd_research`（只改 LIB/LEF/GDS/PLACE_SITE/PDN；tapcell 用 ORFS 原生空配置切断，fill 跳过，未混官方 2.72 单元；自写 research latch map；PYTHON_EXE=python3.12）。
    - 0.03µm site：synth→floorplan→GP→resize 真实 PASS，但 DPL 不收敛（最低 ~165k violations）。
    - 0.46µm coarse site：synth→floorplan→GP→resize PASS（synth 977,815µm²/36,583 inst；placeopt 990,930µm²/37,272 inst；power 0.0164852W；fmax 294.78MHz）；DPL 多次尝试 best 3,310 violations（alt046，随后 legality check failed）、u20 4,231、u20b 4,231、u15 4,166、u15b/ util10 暂停时 5,652/6,196；均**无 legal placement**。
    - 0.92µm site：stage1 PASS（placeopt 1,034,800µm²），DPL best 10,594（更差）。
    - 因无 legal placement：**没有 analyze_power_grid（无 IR）、没有 CTS/route/finish、没有 finish-stage WNS/TNS/power/area/min period/fmax**；不伪造任何 KPI，也无法与 reference control finish 做正式对照。
  - 证据 `evidence/acg-m02-research-branch-ppa-v1/`（341/388 files，README §13/§14、blocked.json task33/task35 attempts、logs/coarse_runs_final/、metrics/kpi.json）。
- **DOE 计划**：`evidence/acg-m02-paired-ibex-recon-v1/doe-plan.md` 给出 4 坐标 × 48 点 × 2 重复（384 pairs，约 56–64h，约 69GB）；因为研究库/物理流未完成，**明确不可执行**。M02 要求的“48 点×3 seeds”在现有计划里是 2 seeds 设计（seed 0/1），这是一个待补差距。

#### 4.4.4 回填 G.M2 / R1 / AD.5
- G.M2：记录了机器运行时长（例如 latch 五阶段约 118–123s、7T tie 约 153–154s、9T DFF 约 106–108s、8-cell library 约 765–782s、collector 约 2035–2115s 等），但**人工工程工时未仪器化**，验收 F3 = MISSING（没有用机器时长替代人工工时）。
- R1：风险状态文档化为：7T 多门/时序卡生成器缺陷、研究库 site/legalizer/宽单元限制、research admission 缺失、ABC 已修复、paired finish 未完成；风险 open。
- AD.5：平台 `acg-pv-sky130` 真实 DRC/LVS 路径已在真实单元上 PASS；golden native 执行仍 blocked（rootless cgroup 缺 cpu/cpuset delegate，需管理员 `Delegate=cpu cpuset`；未越权），因此“PV stub 已被平台实现完全取代”不能完全宣告。

---

## 5. 关键问题与根因分析

### 5.1 ACG 生成器（autocell）问题
1. **官方 28T DFF 无法生成 GDS**：矩阵 m1–m7（baseline candidate_sat、pathfinder 深/成本/宽、rules gate_pitch 360/470、新旧镜像、widths 19–23、auto-widen 等）全部 routed=False；Pathfinder 多数到 excess 0，但每个候选都被 **GDS projection** 以 `S/D M1 stub collides at grid (5,x)` 拒绝；contact-plan/z3_flow 路径 300–1200s 不收敛（base stage z3 unknown）。结论：现有 ACG 9T toolchain 对 28T 官方拓扑结构性不可生成（不是配置调参可解）。
2. **7T 多门卡无法 PV-clean**：
   - terminal access：`LVS0_MISSING_TERMINAL_ACCESS`（内部节点无 named M1 access）；
   - 一次 routed 后的 projection 缺陷：A/B/Y 短接、内部 net_1 提升、VDD disconnected、265 个绝对规则 DRC；后处理不可修复。需要 ACG emitter/GDS projection 修复（router 资源模型预留 S/D→M1 stub、端口网保持独立、h2100 绝对规则几何/contact plan）。
3. 这不是测量/平台封装问题：单元单 cell 的 KLayout/PV deck 均能正确报错，DFF/7T tie 等真实单元能通过同一 PV 流程。

### 5.2 研究库/物理流问题
1. 8-cell 研究库是**单驱动、含很宽单元**的库（DFF_SET 217.71µm、DFF_RESET compact 101.67µm、LATCH 54.63µm）；Ibex synth 到 37,272 instances、~1Mµm² 面积；OpenROAD detailed placement 在 0.03/0.46/0.92µm site 下均无法到 0 violations（coarse site 把 ~165k 降到 3.3k/4.2k 已是实质进展，但不够）。
2. 根本解需要：(a) 研究单元重做成官方 unithd 兼容 site（0.46×2.72）并补驱动强度/宽单元归一化；(b) 或专用 legalizer/更大合法化预算（>4h，但收敛不确定）；(c) 或拆分宽单元/多驱动库。当前实验说明 fmax/power 等 placement-stage 数字虽可采（reference 同阶段可复测），但 finish KPI/IR 必须 legal placement 后才有意义。
3. 0.92µm site 反而比 0.46 更差（10.6k vs 3.3k），说明不是“site 越粗越好”，而是单元格宽度/分布与 legalizer 的相互作用。

### 5.3 平台/集成问题（已修复或部分修复）
- 研究 Liberty merge 缺陷：union-context baseline（已修复，ABC PASS）。
- declared sequential parser 漏 measurement：已修复（否则 8-cell library 组装/DFF 入库失败）。
- 内存事故：2026-11-23 20:37 共享机重启，事故前有并行 autocell 矩阵、无 `--memory` 限制、一次 `--memory=24g --cgroups=disabled`（限额无效）、z3/枚举无界搜索；之后平台 pod 加 `--memory 16g --memory-swap 16g --pids-limit 512`，新增 `autocell_guard.sh`（flock 串行、cgroup 限额、wall timeout、MemAvailable<40GiB kill、逐秒采样/峰值），并禁止并行矩阵与 cgroups=disabled。此后所有实验均有 guard，无 OOM、无残留；事故证据 `evidence/acg-m02-autocell-memory-v1/`（manifest `3512dc80…`）。注意：上一 boot kernel journal 未保留，不能断言“内核 OOM kill”，报告按“观察到的并发/无界运行方式 + 真实内存曲线”归因。
- golden native PV 执行：rootless user service 只 delegate memory/pids，缺 cpu/cpuset；pinned checker 需要 `--cpuset-cpus=11 --cpus=1` 的容器，启动即失败（crun: controller cpu not available）。用户态写 cgroup.subtree_control 也失败（控制器未在 cgroup.controllers），需管理员 runtime delegate；未越权。
- candidate 全流程 web PPA：平台无真实 `acg.staged-submission-plan.v1`/`acg.candidate-config.v1`；`/api/acg-cellgen/options` 静态 available:false；candidate POST 返回 503 CANDIDATE_UNAVAILABLE；交互组全流程 readiness 12 issues（7T 时序无源）被真实闸门 block。

---

## 6. 详细尝试记录（关键轮次与数据）

### 6.1 DFF 生成尝试（native）
- m1 baseline（config.json 原样）：candidate_sat routed=False；m2 pathfinder 等：全部 routed=False；m3/m5/m6/m7 各种 cost/placement 变体、rules gate_pitch 360/470、镜像 df6f524/36c5ee/44122268、widths 19–23、auto-widen/pre-widen：0 GDS；fails 4–46。root cause = GDS projection S/D M1 stub 碰撞，非路由搜索。300s/1200s z3 bounded probe：仍有 3687 contact candidates，base stage z3 unknown（10s solver timeout）。
- 结论：官方 28T 在现有 9T 工具链下不可生成；转而 fallback 自设计。

### 6.2 fallback DFF 物理组装
- wide 初版：默认等距布局 DRT 后残留 2 个 M1 spacing（Q vs s_qb、RN vs 卡 pin），PV 会报 3 个 m1.2 marker；用 placement variant（s_sbf/s_q 前各 +600nm gap，保持 30nm site 对齐）后 DRT violations=0，无需手工改 GDS。SET 变体：gap/gap2/uniform spread 各残留 1–3 个 M1 spacing，最终 gap3（s_sbf+600、s_rbt+600、s_rbf+900、s_q+600）后 DRT=0。
- compact 初版：450nm 密排触发 20 个 nwell.2a（相邻卡 nwell 间距 0.37 < 1.27µm）；组装层加 n-well 桥（同属 VDD nwell，合并为单 well，不改器件/diffusion/布线）后 DRC 归零；另保留 1350nm 无桥保守变体（119.67µm，PV/PEX PASS）。

### 6.3 7T 多门卡尝试（摘录）
- 5 组 NAND2 配置（plain/contact-plan/不同 rules/新镜像 36c5ee）→ LVS0_MISSING_TERMINAL_ACCESS 或 no routed GDS；TG/AOI/18MOS latch placement 枚举爆炸。
- 新几何组合（contact-plan+z3_flow 的 gp470/600 × mah305/400/570；routing_stage、gate_pin_expand、expand_diffusion 等）：多次 Z3_MODEL_UNSAT 后超时；旧镜像复现 task-10 失败。
- 唯一成功 routed：plain config + track_num=7 + gp470 + mah305 + num_solutions=1 → GDS 3780×2100nm，4 MOS，LEF 3.78×2.7，5 pins（时间 4s）。但 PV DRC 265 markers（MR108/FEOL157）、LVS A/B/Y 短接/内部 net 提升/VDD disconnected；受控修复脚本 0 改动，after PV 逐项一致。
- 内存安全：15 次运行全部 guarded（8g/8g/pids256，timeout 150s，MemAvailable floor 40GiB），容器峰值 472MiB，host MemAvailable 最低 324GiB，无 OOM/无残留。

### 6.4 研究库与物理流尝试
- 6-cell wide library：构造成功、ABC PASS。
- 8-cell：首轮因 parser 漏 measurement 在 requirement matching 失败（`Declared sequential characterization measurement differs`）；修复后构造成功，ABC PASS；4-bit counter synth PASS。
- compact 8-cell：构造成功；Ibex synth area 545,758.074µm²。
- coarse-site 0.46：synth→floorplan→GP→resize 4min PASS；DPL：alt046 best 3,310@1390（legality check failed）、u20 4,231@620（still decreasing）、main046 6,832@740、u20b 4,231@620（3h cap，确定性重放）、u20c 10,005、u15 4,166@440；暂停时 u15b iter420=5,652、util10 iter360=6,196。
- coarse-site 0.92：stage1 PASS；DPL main092 10,594@1350（更差）、diamond092 30min 无迭代输出；均无 legal placement/ODB。
- 0.03µm site 历史：best ~165k violations；0.46µm 把 best 降到 ~3.3k（约 50×），仍不够。

### 6.5 网页尝试
- 早期 auto-library fail-closed 证据（candidate API available=false、POST /candidates 403；全流程组 readiness 12 issues block）；真实 2×2 cell-workflow 提交 HTTP 200、4 个 queued 子 workflow（无 worker，不虚报完成）。
- 新增真实 research-library preparation API + UI 卡片后：真实浏览器点击 → POST → 真实 id → 15min completed → **constructed 8/8**；assembly eligible:false；证据 97 files。
- 说明：candidate 全流程（candidate prepare → qualification → paired）仍无真实 staged plan/candidate config，未打通。

---

## 7. 验收矩阵与证据索引

- 最终 acceptance：`evidence/acg-m02-acceptance-v1/status.json` sha `17d2f8f3…`（最近一次），31 项 = **PASS 22 / FAIL 2 / BLOCKED 5 / MISSING 2**。
  - FAIL：B6（8 功能×4 坐标不完整：h7 5/8、h9 8/8）、F5（最终判定 NOT PASSED，按设计）。
  - BLOCKED：A4 golden native execution（rootless cgroup 缺 cpu/cpuset）、B7 7T 五类来源 2/5、D2 研究库 paired、D4 物理 KPI 对比（仅 control/综合级）、D5 DOE 不可执行。
  - MISSING：D3 4 坐标×2 重复矩阵、F3 R1 人工工时。
- 最终 summary：`evidence/acg-m02-v5-interface-v1/final-summary.json` sha `3f0c0e22…`（随后续 evidence 更新可能再次刷新，但内容结构相同）。
- collector 24/24 真实检查（最终一次 2035–2115s；含 tsc server/client、Vitest cell-class、validate-m2、真实 5-stage 7T ties/latch/9T DFF RESET/SET、真实 library preparation、DFF PEX、研究库 ABC 等）。
- 结项报告：`docs/M02-final-delivery-report.md`（本报告的详细前身，约 38k 字符）。
- 关键证据目录（均在 `/home/duhaochen/website-trial-v1/evidence/`）：
  - `acg-m02-dff-official-reset-v1/`（官方源+功能+fallback+physical selftest，handoff f2b1ee51…）
  - `acg-m02-dff-fallback-physical-v1/`（wide RESET，handoff 9bd73cc5…）
  - `acg-m02-dff-fallback-physical-set-v1/`（wide SET，handoff 6c52f051…）
  - `acg-m02-dff-compact-reset-v1/`（compact RESET，handoff e712d757…）
  - `acg-m02-dff-seqchar-reset-v1/`、`-set-v1/`、`-compact-reset-v1/`（真实 declared 表征）
  - `acg-m02-real-9t-dff-reset-workflow-v1/`、`-set-workflow-v1/`、`-compact-workflow-v1/`（平台五阶段）
  - `acg-m02-7t-ties-v1/`、`-real-7t-tiehi-workflow-v1/`、`-tielo-workflow-v1/`
  - `acg-m02-7t-cards-v1/`、`-7t-latch-v2/`、`-7t-nand2-retry-v1/`、`-7t-nand2-repair-v1/`
  - `acg-m02-research-library-abc-v1/`、`-abc-8cell-v1/`、`-compact-v1/`、`-coarse-site-v1/`、`-coarse-site-092-v1/`
  - `acg-m02-dual-synth-v1/`（全 Ibex 双库 synthesis）
  - `acg-m02-research-branch-ppa-v1/`（coarse/0.92 research platform ORFS 全记录/DPL 曲线/blocked）
  - `acg-m02-paired-ibex-recon-v1/`、`-paired-real-run-v1/`、`-paired-min-repair-v1/`
  - `acg-m02-autocell-memory-v1/`
  - v5 私有配置：`/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5/`
- 暂停现场：`/home/duhaochen/dtco-m2-inputs/paired-m02-research-branch-v1/logs/pause-2026-11-25/`（u15b/util10 最后曲线、PAUSED.txt）；相关 supervisor 与 OpenROAD 进程已被终止，所有 workdir/3_4 odb 保留；续跑命令：u15b `WORK_HOME=.../work_u15b NUM_CORES=1 CELL_PAD_IN_SITES_DETAIL_PLACEMENT=0 make 3_5_place_dp`；util10 对应 `work_u10`。

---

## 8. 当前暂停状态与可恢复动作

- 已停止：task-36 的两条 supervisor（`/tmp/task36_supervisor.sh`、`/tmp/task36u10_supervisor.sh`）及其 make/OpenROAD 子进程；无残留 OpenROAD/task36 进程；3_4 输入 ODB、所有 logs/checkpoint 保留。
- 已暂停 goal（goal tool phase=paused）。
- 未做 git commit；未触碰 live 站点（3000/3001）；未做 M03+。
- 恢复建议：若继续 M02 物理流：续 u15b/util10（或 u15 更长守卫/util10）；若继续 C：需 ACG emitter/GDS projection 修复（vendor/生成器），否则 7T LATCH/DFF 无法 PV-clean。若决定收口 M02：当前结项报告/验收矩阵已具备，按 NOT PASSED 交付即可。
- Server酱通知：本机/远端均无 `SERVERCHAN_SENDKEY` 环境变量，按技能要求未硬编码，故未发送暂停通知。

---

## 9. 供无上下文审阅者分析的关键问题（建议重点）

1. **ACG emitter 修复 vs 绕行**：官方 28T/7T 多门的失败都在 GDS projection/contact plan（不是路由搜索）；如果修复生成器不可行，M02 C（7T 时序类）和“官方 DFF 生成”是否应明确记为工具能力边界？
2. **研究库物理流**：8-cell 单驱动库 + 宽单元 + 0.03/0.46µm site 导致 legalizer 收敛困难；是否应优先把研究单元重做成官方 unithd 兼容 site（0.46×2.72）/补驱动强度/宽单元归一化，而不是继续长守卫尝试？
3. **评价标准**：synthesis 级双库对比（10.31× wide / 6.62× compact）能否作为 M02 D 的部分证据？物理 finish KPI/IR 是否必须由同一研究库在 legal placement 后取得才有效？
4. **验收策略**：当前 31 项矩阵 PASS 22/FAIL 2/BLOCKED 5/MISSING 2；哪些缺口属于“可接受的 M02 范围外”，哪些必须在 M02 内补齐（例如 R1 人工工时、candidate 全流程、3-seed DOE）？
5. **风险**：继续在共享机 long-run 是否值得（已有内存事故史）；是否需要把 7T/研究库物理工作拆到单独里程碑，而 M02 以当前证据结项（NOT PASSED）？
6. **数据可信度**：本报告所有成功/失败均有哈希与命令记录；请特别审查“declared 表征”“synthesis-only 对比”“coarse-site 变体”的语义边界是否被正确表述，避免把“declared”“pre-layout”“合成级”误读为资格/PPA。

---

## 10. 术语与口径

- **declared**：声明式表征（由真实测量记录组装，非重新测量/非资格）。
- **constructed / eligible:false**：library preparation 的真实状态；constructed 不代表 qualified/可用于 Ibex。
- **synthesis-only**：只到 yosys+ABC 网表与 Liberty 面积估算，未 place/route，不是 PPA。
- **coarse-site 变体**：仅改变 cell 的 LEF site 宽度与 nwell/boundary/outline 外延，不改器件/布线；用于 legalizer 实验，非新单元资格。
- **control pair**：官方库 vs 官方库的机制验证，不是研究库对比。
- **native platform / research platform**：官方 ORFS sky130hd 与复制出的 `sky130hd_research`（只改 LIB/LEF/GDS/site/PDN）。
- **G.M2 / R1 / AD.5**：白皮书 M02 的回填项；本报告按真实记录标注（机器时长有、人工工时无；风险 open；PV 路径部分成立、golden native 执行 blocked）。

（报告完）

---

# 附录 A：平台代码与配置改动清单（按文件、行为、测试）

以下改动都是本任务在真实平台上做的代码变更（未 git commit，仅工作区文件）。这些改动的动机、影响面与验证结果一并列出，便于审阅者判断平台侧问题是否已闭环。

## A.1 `server/modules/acgCellgen/researchLibraryAssembly.ts`
- 问题：研究库 Liberty 合并时，基线只取第一个候选文件的非 cell 声明块，再逐个追加每个 cell 的声明。当不同候选文件引用了不同的模板（典型如 `scan_nldm`、`scan_power`），被引用但未被任一候选“顶层声明”覆盖的模板就会缺失，pinned ABC 读取 merged.lib 时直接报 `Template cannot be found` 或 `Table cannot be found`，有时还会报 `duplicate unit` 或 `context declaration conflict`。
- 修改：实现“并集上下文基线”（union-context baseline）。具体行为：解析所有候选 lib 的顶层声明；单位声明（如 `time_unit`、`voltage_unit`、`current_unit`、`pulling_resistance_unit`、`capacitive_load_unit`、`leakage_power_unit`）按单位类型/属性名去重；函数/模板/查找表声明收集为并集；同名但定义冲突的标量声明 fail-closed 拒绝；把并集写成确定性的临时 baseline 文件（输出目录下的 `.<outputName>.union.lib`），再做原子合并。这样每个 cell 引用到的模板都能在最终 lib 中解析。
- 验证：新增 `test/modules/acg-research-library-union.test.ts`（1 个用例，覆盖 scan_nldm/scan_power 被引用的真实失败形态），扩展 `test/modules/acg-research-library-assembly.test.ts`（4 个用例，含确定性/冲突拒绝），相关 Vitest 全绿、server tsc 0；真实 pinned `yosys-abc read_lib` 对 6-cell 与 8-cell 合并库均 PASS。

## A.2 `server/modules/acgCellgen/sequentialChar.ts`
- 问题：真实 declared 顺序表征结果里，parser 能解析 liberty/cell/timing，但没有把 `measurement`、`asyncControl`、`conditions` 写回 declared-result.json；而后端 library requirements / admission / `verifyResearchCell` 会严格校验 declared 结果的测量一致性，于是真实完成的 DFF workflow 在入库时被误判为 `Declared sequential characterization measurement differs` 或 `candidate library ... Workflow artifacts unavailable or inconsistent`。
- 修改：扩展 `DffDeclaredResult` 接口与 parser 输出，把 measurement（setup/hold/clk-to-Q 的 pass/fail、噪声/条件、units）、asyncControl、conditions 全部写回；对缺字段或声明与 liberty 不一致仍 fail-closed。
- 验证：真实 DFF_RESET/DFF_SET declared 结果重新解析后 admission 通过；8-cell library preparation 由失败变为 constructed；相关 Vitest/tsc 绿；该修复也用于后来 compact DFF_RESET 的新表征。

## A.3 `server/modules/acgCellgen/bridgeOutcome.ts`
- 问题：`AcgBridgeOutcomeService` 只接受 `acg.char-bridge-result.v1` 的 bridge 产物；真实顺序单元 producer 产出的是 `acg.dff-char-result.v1`（声明式），于是 bridge 端把它判为 `Invalid characterization bridge output`，导致平台五阶段在 char-bridge 阶段失败。
- 修改：在接受 bridge 产物前先识别 declared DFF 结果（`isDeclaredDffResult`/`validateDeclaredDffResult`），按 schema 校验 master/function/pins/measurement，然后走同一审批输出；对非 declared 的 bridge 仍保持原有 schema 校验。这样真实 DFF 表征与真实声明式路径都能进入 library/qualification 的后续环节。
- 验证：真实 9T DFF_RESET/SET 五阶段全部 succeeded（receipts 见正文）；单元测试和类型检查通过。

## A.4 `server/modules/acgCellgen/nativePlan.ts`（内存安全）
- 问题：2026-11-23 事故前，平台执行 autocell 的 podman 命令没有内存/进程限制；某些任务用了 `--cgroups=disabled`，导致 `--memory` 限额不生效；同时有并行矩阵运行，z3/枚举阶段可能无界搜索。
- 修改：生成/LEF/PV 相关 podman 命令统一加 `--memory 16g --memory-swap 16g --pids-limit 512`；不再使用 `--cgroups=disabled`；不再设置 `--cpus`（rootless 下 CPU 控制器不可用，设了会直接失败）；新增 `scripts/acg_cellgen/autocell_guard.sh` 做外层保护：flock 串行、cgroup 限额、wall timeout、`MemAvailable < 40GiB` 立即终止并记录、逐秒采样与峰值统计。
- 验证：新增 `test/modules/acg-native-plan-memory.test.ts`（3 个用例），真实执行时观察 podman 限额生效；此后所有 autocell 运行无 OOM、无残留容器/进程；事故复盘证据在 `evidence/acg-m02-autocell-memory-v1/`。

## A.5 `server/modules/acgCellgen/researchLibraryPreparationRoutes.ts`（新文件）+ `routes.ts`
- 背景：M02 D 要求网页自动建库演示。原有 UI 的 candidate 全流程不可用（没有真实 staged submission plan / candidate config，options 固定 available:false），所以本任务新建了一条“研究库 preparation-only”的真实 API/UI 路径，明确只做真实 preparation/assembly，不冒充 candidate/qualification。
- 实现：`GET /api/acg-cellgen/research-library-options` 返回真实 recipe/catalog 组合；`POST /api/acg-cellgen/research-library-preparations` 接收严格 body `{groupId, coordinate}`，复用 `loadResearchLibraryRecipe`、`loadAcgExperimentalCatalog`、`LibraryPreparation.create`，使用确定性 idempotency key，返回真实 preparation id；`GET /api/acg-cellgen/research-library-preparations/:id` 返回 owner 作用域的真实 DB 视图（status/items/assembly/issues）。错误映射：400（body/coordinate 不合法）、401/403（认证/授权/CSRF）、404（未知 recipe/group/id）、409（冲突）、503（真实 env 未配置或 loader 失败）。
- 验证：新增 `test/modules/acg-research-library-preparation-api.test.ts`（6 个用例，覆盖成功/幂等/权限/404/503/409 语义），相关测试 31/31、tsc 0；隔离实例真实 POST 创建 `9767e762…`，返回 8 个真实 requirement items。

## A.6 `src/pages/dtco/ResearchLibraryBuildCard.tsx`（新文件）+ `DtcoResults` 挂载
- 功能：Results 页显示“Build research library (research group + coordinate)”卡片；只有真实 options 可用时才显示 group/coordinate 表单；提交后轮询真实 preparation 状态并展示 items/assembly；保留不可关闭的“preparation-only、不运行 qualification/Ibex PPA”声明；错误如实显示（401/403/409/503）。
- 验证：前端 tsc 0；隔离 full-stack 演示真实浏览器操作 PASS（20/20 断言、0 page error）。

## A.7 验收脚本与结项工件
- `scripts/acg_cellgen/verify-m02-acceptance.mjs`：31 项机器可读矩阵；按 A/B/C/D 分项检查真实证据、配置/loader/readiness、平台派发、网页、物理/DOE；按设计 F5 为“最终判定”，M02 未通过时保持 FAIL；B2/B3/B4 用真实 catalog/ref walker；E3 允许在 catalog/recipe/derivation 稳定时刷新 web 证据身份；E4 需要真实 web 触发的 preparation 证据。
- `scripts/acg_cellgen/write-final-summary.py`：汇总 v5 配置、真实 workflow 证据、研究库 ABC、双库合成、网页演示、内存/验收证据与真实文件哈希；每次真实 evidence 变化后重新生成。
- `scripts/acg_cellgen/run-real-cell-workflow.mjs` / `run-real-library-preparation.mjs` / `autocell_guard.sh`：五阶段 workflow、library preparation、guarded autocell 的真实执行器；支持 `M02_CELL`、`M02_LIBRARY_CELLS`、`M02_LIBRARY_EXPORT`、明确输出目录。

---

# 附录 B：按轮次的详细工作日志（真实动作与结果）

以下按 goal round 逐轮记录，便于审阅者还原“为什么这么做、做到哪、哪里失败”。为避免重复，与正文相同的数据不再展开所有 hash，但会给出关键结论与当时真实状态。

- **Round 1（复核既有交付）**：读取 v5 私有配置、既有报告与证据，确认 `9t-dff_reset`/`9t-dff_set` 的生成源是 cross-inhibited 实验 netlist，文档明确不是经验证的边沿触发器；同时确认 7T 只有 TIE 可派发、9T h9 坐标缺 DFF。据此决定按白皮书 A 重做 DFF 源，而不是沿用旧的无效源；同时把“不伪造、真实执行、只做 M02”写成团队约束。
- **Round 2（官方 DFF 源）**：绑定官方 `dfrtp_1` 源与 ACG 适配 netlist，真实 ngspice 功能验证 PASS（0/1 采样、保持、异步清零、恢复采样、负例）；官方 PDK 版图 PEX 三层一致。随后用 ACG native 生成官方 28T 拓扑，矩阵 m1–m7 全部 routed=False；读到 `GDS projection fails: S/D M1 stub collides at grid` 的精确错误，据此判定工具结构性限制。
- **Round 3（fallback DFF + 9T RESET/SET）**：设计 70T/21 门 fallback DFF，完成真实 composed 物理源（DRT 0、DRC 0/0、LVS exact、KPEX、post-layout）；真实 declared 表征；v5 绑定；真实平台五阶段成功（awaiting-qualification）。这期间修复了 bridgeOutcome 只接受 char-bridge-result 的集成缺陷与 parser 漏 measurement 的问题。
- **Round 4（7T TIE + 网页自动建库）**：7T TIEHI/TIELO 从真实 7T 反相器派生，验证 DRC/LVS/PEX/常量 Liberty/负例，真实平台五阶段 PASS；发现研究 Liberty 的 ABC 合并缺陷并修复；新增 research-library preparation API/UI，在隔离全栈实例（web+api+真实 worker）中真实触发 8-cell library constructed；E4 自此前 PASS；验收矩阵从“全部阻塞”变为 PASS 22 左右，但 B6/F5 按设计仍不通过。
- **Round 5（研究分支物理首跑）**：建立独立 `sky130hd_research` platform（只改 LIB/LEF/GDS/site/PDN；tapcell 用原生空配置，fill 跳过；自写 latch map；PYTHON_EXE 修正），真实跑通 synth→floorplan→GP→resize，并采同阶段 KPI（reference 148,182µm² vs research 1,564,903µm²；功率 3.14e-3 vs 1.74e-3W；min period 89.78 vs 3.39ns；fmax 11.14 vs 294.77MHz）。同阶段数字明确标注非 finish PPA。DPL 在 0.03µm site 下 ~3.4M sites 不收敛。
- **Round 6（compact DFF_RESET）**：把 fallback RESET 从 216.21µm 紧凑到 101.67µm（274.509µm²，-52.98%），真实 DRC/LVS/KPEX/post-layout PASS；对 compact PEX 重跑 declared 表征（时序与 wide 数值一致、新漏电 1.3291e-10W、Liberty area 274.509µm²）；v5 切到 compact（catalog 409d5547…、readiness 631f0087…，preflight 仍 12/h9 0）；compact 8-cell 研究库真实组装；全 Ibex synth area 850,067.9→545,758.1µm²（-35.8%）；网页证据按 compact 轮重采（v5 demo e6c21b9d…、M02 demo 8f888904…）。
- **Round 7（coarse-site 0.46）**：为绕开 legalizer，把 8 个研究单元做成 0.46×2.70µm site 变体（只改 LEF SIZE/SITE 与 nwell/boundary/outline），真实每 cell DRC 0/0、LVS exact、8-cell abutment DRC 0/0；ORFS 重跑真实到 resize PASS；DPL 首个 run 从 225k 降到 8.6k（iter340）后震荡，u20/小窗口/diamond 等变体继续试。
- **Round 8（coarse-site 0.92 + DPL campaign 收口）**：再做 0.92µm site 变体（同样真实 PV 全 PASS）；ORFS 0.92 stage1 PASS；DPL 全部尝试 best 分别为 3,310（alt046，legality check failed）、4,231（u20）、4,166（u15）、6,832（main046）、10,594（main092）；diamond 无迭代输出；均无 legal placement → 无 analyze_power_grid/IR → 无 CTS/route/finish → 无 finish KPI。证据 341 files，README §13 完整表。
- **Round 9（u20/u15 续跑 + 暂停）**：从保留的 3_4 续跑 u20b（3h template cap，4,231 @620，确定性重放）、u20c（小窗口 10,005）、u15（4,166 @440）；随后 task-36 再启动 u15b 与 util10 两条 6h guard run；暂停时分别 iter420=5,652、iter360=6,196，均仍未 legalize。用户要求暂停，随后停止所有 task-36 进程、保留 workdir/odb/日志/曲线，goal pause。

- **整个过程中并行维护的工作**：每轮检查 v5 loader/readiness/preflight 与 ref walker（1358 refs/430 unique→419 host refs verified，0 missing/mismatch，venv symlink 已记录）；运行 collector（24/24 真实检查）；运行 Vitest/tsc 门槛；维护结项报告、status 文档、验收矩阵；同步 web-demo 证据身份；保持 live 3000/3001 不受影响；定期检查内存/进程残留。

---

# 附录 C：错误、错误信息与排查记录（按主题）

1. `Static zero-input cell requires exactly output/power/ground and one constant truth-table state`：7T bridge 模板里 `function` 写成了 `"TIEHI"`，平台静态单元校验要求常量真值表 `"1"/"0"`；修正为 1/0 后 tie 解析/组装通过。
2. `Invalid characterization bridge output`：bridge 端只认 `acg.char-bridge-result.v1`，真实 declared DFF 结果 `acg.dff-char-result.v1` 被拒；修 bridgeOutcome 接受 declared schema（见 A.3）。
3. `Declared sequential characterization measurement differs`：parser 没有把 measurement 写回 declared-result；修 sequentialChar（见 A.2）。
4. 研究 merged.lib ABC `Template cannot be found` / `Table cannot be found` / `duplicate unit` / `context declaration conflict`：根因是 baseline 只取一个候选声明；修 union-context baseline（见 A.1），真实 ABC read_lib PASS。
5. `candidate library ... Workflow artifacts unavailable or inconsistent`：declared DFF 结果缺 measurement 导致 8-cell library 构造失败；同一修复解决。
6. `LEF plan failed ... controller 'cpu' is not available`：podman/ORFS 在 rootless 下 CPU 控制器不可用；移除 `--cpus` 后 LEF 成功；同理 golden native 执行需要 cpuset 但 rootless user service 只有 memory/pids，blocked。
7. 7T NAND2 `LVS0_MISSING_TERMINAL_ACCESS net_1 no declared access point reached by expected named route`：router 没有为内部/端口节点留下 M1访问；多次配置/镜像复现，属 emitter 资源模型/接触规划限制。
8. 7T routed 卡 `A/B/Y shorted`、`net_1 promoted`、`VDD disconnected`、265 DRC（MR108/FEOL157）：投影/网表生成缺陷；受控后处理 0 改动，排除后处理修复可能。
9. ORFS `3_5_place_dp` 失败/超时：DPL-0033 legality check failed、exit 124 timeout；曲线显示 violations 震荡不收敛；粗 site 把 best 从 ~165k 降到 3.3k，但宽单元使 legalizer 无法到 0。
10. 0.92 site ORFS 配置坑：`export PLATFORM` 在 platform config 末尾覆盖 design 配置，导致初始化用错平台；定位后修正并记录。
11. 官方 DFF PEX 对照：官方 PDK 版图与转换网表 PEX 三层一致；这证明 fallback 只在 emitter 不可行时使用，而不是源本身有问题。
12. 内存事故：2026-11-23 20:37 共享机重启；事故前有并行 autocell 矩阵、pod 无内存限额、一次 `--memory=24g --cgroups=disabled`（限额失效）、z3/枚举无界搜索；随后加 pod 限额 16g/16g/pids512、guard 串行/flock/MemAvailable<40GiB watchdog，禁止并行矩阵与 cgroups=disabled；此后无 OOM。上 boot journal 未保留，故未断言内核 OOM kill，只报告观察到的并发/无界运行方式与真实内存曲线。
13. 网页 candidate 路径：`/api/acg-cellgen/options` 固定 `available:false`；POST 返回 503 CANDIDATE_UNAVAILABLE；交互组 12 issues（7T 时序无源）被 readiness 闸门 block；因此 candidate 全流程未打通，只做 preparation 路径。

---

# 附录 D：关键文件与哈希索引（便于审阅者抽查）

- `docs/M02-final-delivery-report.md`：结项报告（最新约 38k 字符，含全部章节与证据索引；本报告是“详细审阅版”）。
- status：`evidence/acg-m02-acceptance-v1/status.json`（最近 `17d2f8f3…`）；status.md；`evidence/acg-m02-v5-interface-v1/final-summary.json`（最近 `3f0c0e22…`）。
- v5：catalog `409d5547…`、recipe `b63a1ac8…`、derivation `8d09b5ad…`、loader-check `2e8dcbdb…`、readiness `631f0087…`；9t-dff_reset config `6ac31baf…`、profile `2c68cc61…`、request `829bb840…`、dff-request `8fd6b2ae…`、composite boundary `2f5029d2…`；9t-dff_set config `6f9b5d1c…`、profile `a1f4f7fc…`、request `584a3891…`。
- DFF：wide RESET gds `c2ccbd80…`、lef `3ef1fe6d…`、handoff `9bd73cc5…`；wide SET gds `7483bb74…`、lef `e5dcb6f6…`、handoff `6c52f051…`；compact RESET gds `75b9af1b…`、lef `f61d5c47…`、pv `b61bd5b5…`、pex `451d534c…`、postlayout `e0ed30d6…`、handoff `e712d757…`；compact char result `9928c31e…`、candidate.lib `856a5e18…`、manifest `b877bada…`、request `8fd6b2ae…`。
- 7T ties：TIEHI gds `5515dbce…`、lef `929bbd0e…`；TIELO gds `c85486bf…`、lef `112fe00a…`；handoff `752aed91…`。
- 研究库：6-cell manifest `cdc71b0a…`；8-cell manifest `b84b6bf5…`、merged.lib `3b443a9f…`（后 compact 用）；compact 库 manifest `f04987ac…`；coarse 0.46 handoff `48e10a76…`、0.92 handoff `94daa8fc…`；全 Ibex synth summary（8-cell wide/compact：850,067.946 vs 545,758.074，10.312409×/6.620742×）；研究分支 README/blocked（341/388 files）。
- 平台五阶段 fresh receipts：compact RESET `9eb58fc9…`、collector latest RESET `9afcd72f…`、SET `ab5f49b2…`、TIEHI `5536e319…`、TIELO `76c39df7…`（具体以最终 collector 输出为准）。
- control pair receipt `a024f5df…`；web auto library live manifest `ebe3701a…`；pause 现场 `.../logs/pause-2026-11-25/`。

---

# 附录 E：审阅时的口径与风险提示

1. 本报告里的“成功”一律指“真实工具/平台执行成功并留下证据”，不等同于“签核/资格通过”；declared 表征不是重新测量；synthesis 级对比不是 PPA；同阶段 KPI 不是 finish KPI。
2. 关于官方 28T/7T 多门的失败：证据指向 ACG 生成器的 GDS projection/terminal access/绝对规则几何问题；在没有生成器源码/新版本的情况下，继续在旧工具上调参已被多次真实实验否定。审阅者若要判断“是否值得修”，建议从 emitter 的资源模型与 contact plan 入手，而不是继续加长路由/枚举时间。
3. 关于研究库物理：coarse-site 变体是“真实 PV 干净的物理适配”，但它们是**变体**（改变 LEF site/外延），不是新的资格单元；继续推进前应决定是否把它们纳入研究库正式版本，还是回到“研究单元按官方 site 重新生成”的路线。
4. 关于 DOE/配对：control pair 已经证明机制可用；研究库物理 finish KPI 未取得前，任何“双库 PPA 对比”都只能是 synthesis 级/同阶段级，不能写成 finish PPA，更不能声称完成 M02 D 的全部 KPI 要求。
5. 关于暂停：所有长跑已停止、goal 已 pause；恢复时用附录中给出的续跑命令，先确认 3_4 ODB 与平台 config 仍在；任何新长跑必须继续使用内存/进程守卫，不得恢复并行矩阵或无 `--memory` 的 podman 运行。

（报告完，含附录）

---

# 附录 F：验收矩阵逐项状态（真实检查项，按 A/B/C/D/E/F 分组）

以下按最终机器矩阵的 31 项逐一说明状态与原因。状态为 PASS 的项均有真实证据或真实配置/loader 检查支撑；BLOCKED/FAIL/MISSING 的语义分别是“外部条件/工具能力阻塞”“按设计应失败或确实未达”“缺少可执行输入/未仪器化”。

- A1 首批 DFF 源替换并完成 9T DFF_RESET：PASS。真实 fallback composed 物理源 + declared 表征 + v5 绑定 + 平台派发均已闭环（wide 与 compact 两轮）。
- A2 DFF_RESET 功能验证（0/1 采样、保持、异步清零、恢复采样、反例）：PASS。14 窗 ngspice 定向验证 + 负例 + 窄脉冲/复位优先证据，receipt `8f0cb0c7…`（fallback）与官方源验证 `e4b083e4…`。
- A3 DFF_SET 功能与物理：PASS。SET 变体 70T/21 门，DRC 0/0、LVS exact、KPEX、post-layout 13/13、平台五阶段。
- A4 golden native 执行：BLOCKED。pinned checker 需要 cpuset/cpu 容器参数，rootless user service 未 delegate cpu/cpuset；用户态写 cgroup 也被拒。未越权。
- B1 7T TIEHI/TIELO 真实派生：PASS。真实 7T 反相器派生、只加声明 M1 bridge；DRC 0/0、LVS exact、KPEX、常量 Liberty。
- B2 固定尺寸/边界/引脚：PASS。TIEHI/TIELO frame 6780×2100nm、site `acg_sky130_research_w30_h2100`、LEF pins 与实测一致。
- B3 错接拒绝：PASS。错误电源 bridge、HI/LO 互换、越界、父版本/哈希错配均被 fail-closed 拒绝。
- B4 7T TIE 平台五阶段：PASS。两份 receipt 均 5/5 succeeded、awaiting-qualification。
- B5 9T DFF_RESET/DFF_SET 平台五阶段：PASS。wide 与 compact RESET、wide SET 均 5/5 succeeded。
- B6 八功能在 7T/9T × vth0 0.95/1.05 全部可派发：FAIL。9T h9 两坐标 8/8；h7 只有 5/8（缺 LATCH_N/DFF_RESET/DFF_SET），因为 7T 多门卡无法 PV-clean。
- B7 7T 五类来源：BLOCKED。INV/TIEHI/TIELO 有源；NAND2/TG/AOI/DFF/LATCH 受 emitter 缺陷阻塞。
- C1 v5 catalog/recipe/preflight：PASS。16 cells，preflight 12（h7 6/6、h9 0/0，flags false）。
- C2 loader-check 与 ref walker：PASS。LOADER_PASS；1358 refs/430 unique → 419 host refs，0 missing/0 mismatch（venv symlink 已记录）。
- C3 9T 混合库 6-cell 组装与 ABC：PASS。constructed、ABC read_lib PASS。
- C4 8-cell 研究库组装与 ABC：PASS。含 DFF_RESET/SET，constructed、ABC PASS。
- C5 全 Ibex 双库 synthesis 对比：PASS（作为 synthesis 级证据）。官方 82,431.56µm² vs wide 850,067.95（10.31×）/compact 545,758.07（6.62×）；明确非 PPA。
- D1 网页自动建库（preparation/assembly）：PASS（E4）。真实 web 触发，8/8 constructed，eligible:false。
- D2 研究库 paired Ibex finish 对比：BLOCKED。control pair 机制 PASS；研究分支无 legal placement → 无 finish。
- D3 每坐标两次独立配对：MISSING。当前只有 control pair 的机制验证与研究分支单跑，没有 4 坐标×2 重复矩阵。
- D4 物理 KPI 对比（WNS/TNS/power/area/IR/min period/fmax）：BLOCKED。只有 synthesis 级与同阶段（pre-CTS）对比，没有研究侧 finish KPI/IR。
- D5 48 点×3 seeds DOE：BLOCKED。计划给出 4 坐标×48 点×2 重复（384 pairs），但研究库/物理流未完成，明确不可执行；3 seeds 也未实现。
- E1 平台真实工具健康/worker：PASS。真实 SQLite/StorageService/WorkerSupervisor/工具健康。
- E2 真实平台派发（cell workflow）：PASS。7T tie ×2、9T DFF ×2、compact DFF ×1、latch 等均真实 5 阶段。
- E3 web 身份与实际 v5 一致：PASS（在最新一轮 v5 compact 后由 web-demo 重采；v5 demo SHA `e6c21b9d…`、M02 demo `8f888904…`）。
- E4 web 自动建库真实执行：PASS。见 D1。
- E5 平台无伪造/可复现：PASS。collector 24/24、真实哈希树/SHA256SUMS、fail-closed 证据。
- F1 需求回填完整性：PASS（除 R1 人工工时）。
- F2 G.M2 机器时长：PASS（机器时长真实记录；人工工时不在该子项）。
- F3 R1 人工工时：MISSING。没有仪器化人工小时，未用机器时长替代。
- F4 AD.5 PV 取代：部分 PASS。真实 PV 路径已在平台上 PASS；golden native 执行仍 blocked。
- F5 M02 最终判定：FAIL。按真实状态 M02 NOT PASSED。

---

# 附录 G：决策矩阵（给审阅者的可操作建议）

## G.1 关于 7T 时序类（LATCH_N/DFF_RESET/DFF_SET）
- 证据：7T 多门卡只有一次 routed 成功，但被 GDS projection 损坏（A/B/Y 短接、内部节点提升、265 DRC），受控后处理 0 改动；其余配置全部 terminal access 失败/枚举爆炸。问题定位在 ACG emitter/GDS projection/contact plan，而不是布局或 PV 后处理。
- 选项 1：修 ACG 生成器（需要 emitter 资源模型/contact plan 的所有权与源码；周期长，但能根治）。
- 选项 2：换 7T 父版图或更高 track_num（track_num=7 是白皮书要求，但若允许从同高度父版图派生，可尝试不同的 cell 组合，仍需 emitter 能出 PV-clean 卡）。
- 选项 3：把 7T 时序类明确标为工具能力边界，M02 只交付 7T tie + 9T 八功能，并把该缺口写入风险/里程碑。
- 建议：在没有 emitter 修复来源的情况下，优先选项 3 + 把生成器缺陷作为独立 blocker 记录；不要在旧工具上继续烧时间。

## G.2 关于研究库物理 finish
- 证据：coarse-site 0.46 把 DPL best violations 从 ~165k 降到 3.3k，但仍不能到 0；0.92 更差；宽单元（DFF_SET 217.71µm、DFF_RESET compact 101.67µm、LATCH 54.63µm）是主要困难。单驱动 8-cell 库在 37k instances 规模下表达力不足。
- 选项 1：把研究单元重做成官方 unithd 兼容 site（0.46×2.72）并补驱动强度/宽单元归一化，再重跑 flow。
- 选项 2：继续 u15/util10 长守卫（可能仍不收敛，成本 4h+/次）。
- 选项 3：接受 synthesis 级对比作为 M02 D 的部分证据，把 finish PPA/IR/DOE 标注为未完成。
- 建议：若时间有限，选项 3 + 在下一里程碑做选项 1；不要继续无界长跑。任何 finish KPI 必须在 legal placement 后、analyze_power_grid 连通 PASS 后取得。

## G.3 关于验收与结项
- 当前状态已具备“真实执行 + 证据 + 验收矩阵 + 结项报告”的 NOT PASSED 结项条件；若强行追求 PASS 需要补齐 B6/D2/D3/D4/D5/F3，工作量至少是“生成器修复 + 研究库重构 + 4 坐标配对 DOE”，远超本轮已消耗。
- 建议把 M02 定义为“部分通过（A/B/D 部分）+ 明确 blocker”，让白皮书/管理方决定是否接受该交付或延长里程碑。

## G.4 关于内存/共享机风险
- 事故后有 pod 限额 + guard + 串行化；暂停时无 OOM、无残留。恢复任何 autocell/长跑前必须确认 guard 和限额；不得再开并行矩阵或 cgroups=disabled。

---

# 附录 H：真实日志/错误文本摘录与解读（供审阅者核对）

- `GDS projection fails: S/D M1 stub collides at grid (5,x)`：官方 28T DFF 所有候选的最终失败点；说明 router 结果无法被投影为合法 GDS，问题在 emitter 的资源模型/接触规划。解读：不是网表/功能问题，也不是 PV deck 问题。
- `LVS0_MISSING_TERMINAL_ACCESS net_1 no declared access point reached by expected named route M1(4,3)`：7T NAND2 多配置失败；说明内部节点未被声明/路由到可访问 M1。解读：需要 emitter 在生成时保留端口/内部节点的 M1 access。
- `DPL-0033 legality check failed` / `exit 124 (timeout)`：DPL 到达 guard 但仍有 violations，legality check 失败；超时不是内存问题（MemAvailable 300GiB 左右）。解读：是合法化收敛问题，不是资源不足。
- `PSM-0069 Check connectivity failed on VDD/VSS`：在未 legal placement 的 DB 上 PDNSim 失败；row-snap 诊断覆盖所有 master 仍失败。解读：IR 只能在 legal placement 后取，不能在未合法化数据库上给数。
- `controller 'cpu' is not available`：rootless user service 未 delegate cpu/cpuset；pinned golden native 执行无法启动。解读：需要管理员配置，不是代码可绕过。
- `Template cannot be found` / `Table cannot be found`（ABC read merged.lib）：研究 Liberty 合并缺陷；union-context baseline 修复后真实 ABC PASS。解读：平台集成问题已闭环。
- `Declared sequential characterization measurement differs`：parser 漏写 measurement；修复后 admission 通过。解读：平台数据契约问题已闭环。
- `--cgroups=disabled` 事故：限额失效；此后该参数被禁止。解读：内存安全策略已落实。

以上文本均来自真实 logs/证据文件；若审阅者需要，可在 `evidence/acg-m02-research-branch-ppa-v1/logs/`、`evidence/acg-m02-7t-nand2-retry-v1/`、`evidence/acg-m02-dff-*`、`evidence/acg-m02-research-library-*` 中逐项定位。

（详细报告完）

---

# 附录 I：平台业务流程与数据契约详解（便于审阅者理解证据语义）

## I.1 从配置到单元证据
v5 私有配置由 `catalog`、`recipe`、`derivation`、`loader-check`、`readiness` 五个层级组成。`catalog` 描述每个 cell 的身份（cellId、功能类别、generationSource、producer 绑定、LEF profile、Liberty/charSemantics 等）；`recipe` 描述研究库的分组与所需功能（例如 `ibex-core-required` 需要 INV/NAND2/BUF/TIEHI/TIELO/LATCH/DFF_RESET/DFF_SET 八类）；`derivation` 记录配置如何从真实证据派生（包含每个 cell 的保留布局、composite frame、Liberty、LEF、PV、PEX 等哈希）；`loader-check` 是真实 loader 对配置的加载检查结果；`readiness` 是逐坐标（height×vscale）的可用性闸门，含每个 cell 的 issue、telemetry、native profile 缺失情况与最终 flags。

平台对每个 cell 的执行是五阶段 workflow：`generate` 负责生成或导入 GDS/LEF 等；`model-variant` 负责工艺/模型变体（如 vth0 0.95/1.05）；`lef` 负责 LEF writer 与 LEF evidence；`pv` 负责真实 DRC（MR + FEOL）与 LVS；`char-bridge` 负责表征/Liberty 和 bridge 产物。每个阶段有真实命令、log 与 SHA256；平台只有在全部阶段 succeeded 且产物通过审计时才记为 awaiting-qualification。注意 awaiting-qualification 仍不是“已资格”，更不是“已签核”，只是“真实生成链路完成、等待资格流程”。

## I.2 研究库准备与组装
`LibraryPreparation` 接收研究库 requirements（v3：按功能类别，每类需要真实单元 + 官方 anchor + admission 证据），对每个 requirement 逐项匹配真实 cell workflow 的产物；匹配通过后生成 assembly：合并 Liberty（union-context baseline + 各 cell 的 library 单元）、合并 LEF（每个 cell 的 macro + 公共 site 定义）、合并 common.gds（KLayout 层级合并），并产出 manifest。assembly 的 `eligible:false` 表示它只是研究库准备产物，不允许被 qualification/paired 直接使用；这是平台设计上的真实闸门，不是失败。

## I.3 双库配对与冻结
`paired` 机制要求 reference 与 treatment 共享同一份冻结的 common flow（RTL、aliases、SDC、RC、activity、case、technology LEF/GDS、toolchain、tracks、floorplan fixture 等），只允许 branches 的 Liberty/LEF 不同；每次 pair 都有 plan/template/runtime-config 的哈希绑定。官方 control pair 已验证机制真实可用；研究库 treatment 分支需要满足 admission 后才能真正执行。本次研究分支使用独立 research platform，是因为研究库 site/LEF/GDS 与官方 common flow 不兼容（IFP-0054 等）；这是对配对机制的运行时适配，不是对配对语义的替换。

## I.4 验收语义
验收脚本并不仅检查文件存在，还检查：v5 catalog/recipe 的 schema 与真实 loader 结果；ref walker 对真实文件引用的完整性；平台真实 workflow 的 succeeded 状态与 receipt；研究库 preparation 的 constructed/eligible；网页证据的真实 API 请求与隔离实例；物理/配对证据的真实 phase 与 blocked 原因。因此 PASS 项代表“真实证据链完整”，FAIL/BLOCKED/MISSING 代表真实未完成或外部阻塞；报告与验收都不会把 BLOCKED 改写为 PASS。

---

# 附录 J：资源、成本与时间估算

- 目标设定阶段估算：4 坐标 × 48 点 × 2 重复 = 384 个 pair，768 个 branch；单 branch ≈26 分钟（8 核）≈208 core-min，总约 2662 core-hours；6 并发 branch 时墙钟约 56h，加 15% 重试约 64h；产物约 69GB，工作副本峰值约 3.5GB。这个估算在 DOE 计划文档中作为真实成本参考，不是虚构数字。
- 本轮实际消耗：9T DFF wide/compact 物理组装与 PV/PEX、7T tie 派生与 PV、7T NAND2 15 次 guarded 生成、研究库多次组装、网页全栈演示、control pair（约 26 分钟/分支）、research platform 多次 ORFS 阶段（synth→resize 约 4 分钟，DPL 每次数十分钟到数小时，总共多轮）等；具体机器时长在证据 logs/receipts 中可查。
- 资源风险：共享机 48 核/377GiB；内存事故后所有长跑都使用 16g pod 限额、40GiB MemAvailable watchdog、串行/有限并行；暂停时无残留任务，MemAvailable 约 300GiB。
- 人工成本：未记录（R1 缺失）。本报告建议后续用真实的“人工会话/操作事件”记录，而不是用机器时长冒充人工工时。

---

# 附录 K：团队任务与证据生成方式（审阅者判断证据可信度时参考）

- 所有关键证据由真实命令生成：workflow receipt、PV summary、DRC lyrdb、LVS log、KPEX extraction、ngspice 原始输出、ORFS 阶段 log/ODB、web 浏览器截图/JSON、SHA256SUMS/FILELIST。
- 证据目录通常包含 `README.md`（说明范围/限制）、`handoff.json`（sha256 索引与结论）、`inventory.json`、`SHA256SUMS`、原始 logs、scripts；所有文件在生成后由 sha256sum 校验并记录；部分目录有 FILELIST。
- 团队协作方式：Lead 派发共享 task，teammate 通过真实命令执行并写证据；任务完成后 Lead 复核关键数字、独立重跑部分检查（例如 collector、acceptance、web 身份、真实 workflow receipt），并更新结项报告与验收矩阵。
- 证据可信度边界：declared 表征来自真实测量记录组装；synthesis 级对比只到网表/Liberty 面积；同阶段 KPI 的“同阶段”指 reference 与 research 都在 post-GP+resize 上用同一脚本复测，不是 finish；coarse-site 变体是研究库适配实验，不是新单元资格。任何读者都应保留这些语义边界，避免把“真实执行”误读为“已签核”。

（报告完，含全部附录）

---

# 附录 L：暂停现场、恢复步骤与给审阅者的具体请求

## L.1 暂停现场
暂停时已在 river 上终止 task-36 的两条 supervisor 脚本及其 make/OpenROAD 子进程，保留全部输入与中间产物：`work_u15b`、`work_u10` 的 `3_4_place_resized.odb`、所有 stage logs、checkpoint、DPL 曲线尾部；现场副本在 `/home/duhaochen/dtco-m2-inputs/paired-m02-research-branch-v1/logs/pause-2026-11-25/`（含 `PAUSED.txt`、两条 status、两条 DPL tail）。没有残留 openroad/make 进程；v5 与证据目录未改动；live 站点未触碰；没有 git commit。

## L.2 恢复步骤（如果决定继续物理尝试）
1) 先在 river 上确认 `work_u15b`/`work_u10` 的 3_4 ODB 与 config 存在，且当前没有残留的 task36 进程。
2) 用与暂停前一致的配置重跑 DPL：单线程、`CELL_PAD_IN_SITES_DETAIL_PLACEMENT=0`、fixed PDN 0.48µm、util15 或 util10，guard 建议 4–6 小时并保留 30–45 分钟 checkpoint；不要开并行矩阵，不要使用无 `--memory` 的容器，继续使用 40GiB MemAvailable 守卫。
3) 若合法化出现 `3_5_place_dp.odb`：真实跑 `analyze_power_grid`（IR 只在连通 PASS 后取），再跑 stock CTS→route→finish，采集 finish WNS/TNS/power/area/IR/min period/fmax，并明确标注“非 qualification/非 signoff”。
4) 若再次不收敛：把本次曲线、配置、guard、剩余时间与续跑命令写入 README/blocked，不要用未合法化数据给 KPI。

## L.3 恢复步骤（如果转向修复生成器或研究库）
- 7T 时序类：需要 ACG emitter 的 GDS projection/contact plan 修复（端口网保持独立、内部节点不得提升、S/D M1 stub 预留、h2100 绝对规则几何合法）；在此之前不要继续在旧工具上调参。
- 研究库物理：优先把研究单元重做成官方 unithd 兼容 site（0.46×2.72）并补驱动强度/宽单元归一化，或拆分宽单元；coarse-site 变体只应作为实验分支，不应在未决定的情况下当作正式研究库。
- 验收：若决定以当前状态结项，请保留 NOT PASSED 判定；若决定继续，先把 B6/D2/D3/D4/D5/F3 的验收口径与所需证据写清楚，再开始新一轮。

## L.4 给审阅者的具体请求
1) 请评估“ACG emitter 修复”与“研究库重构”两条路线的优先级与可行性，并判断本轮是否应在 M02 范围内继续投入。
2) 请审查本报告中的证据语义（declared、synthesis-only、same-stage、coarse-site 变体）是否被正确表达，是否有被误读为资格/PPA 的风险。
3) 请判断当前 31 项矩阵的 PASS/FAIL/BLOCKED/MISSING 划分是否合理，特别是 B6（7T 八功能）、D2/D4/D5（物理/DOE）、F3（人工工时）是否应作为 M02 必须项，或可拆到后续里程碑。
4) 请给出下一阶段建议：继续长跑、修生成器、重构研究库、缩小 M02 范围，或按当前 NOT PASSED 状态结项。
5) 如需复核具体证据，可按附录 D 的哈希索引抽查任意文件；本报告中的每个数字都可在同名证据目录找到对应的真实 log/receipt/summary。

（全文完）

---

# 附录 M：一页式总结（便于审阅者快速定位）

M02 的 A、B 两项已经形成真实闭环：9T 的 DFF_RESET 与 DFF_SET 都有真实可追踪的物理源、函数验证、声明式表征、v5 配置、平台五阶段与入库准备；7T 的 TIEHI/TIELO 由真实 7T 反相器派生，固定边界、引脚、常量语义与错接拒绝均真实验证，平台五阶段也真实成功。9T 的八类功能在两个 h9 坐标全部可派发，网页侧也真实完成了一次由浏览器触发的 8-cell 研究库 preparation/assembly（eligible:false，明确不是资格）。

M02 的 C、D 两项没有全部完成，且原因已被证据清晰定位：7T 的 LATCH_N/DFF_RESET/DFF_SET 需要 PV-clean 的 7T 多门卡，而 ACG 生成器在这一代工具链上无法稳定产出（terminal access/GDS projection/绝对几何规则问题），受控后处理也无法修复；物理双库的 finish KPI 需要研究库在 OpenROAD 上完成合法化布局、CTS、布线和签核级 STA/PS，但 8-cell 单驱动研究库的宽单元与 0.03/0.46µm site 组合使 legalizer 始终停在数千 violations，粗 site 只把最优值从约 16.5 万降到约 3.3 千，仍不足以 legalize，因此没有 IR/CTS/route/finish 数字，也没有正式的 4 坐标×2 重复与 48 点×3 seeds DOE。

当前建议是：要么修复 ACG emitter 并把研究库重做成官方 site 兼容版本后再继续 M02 的 C/D；要么按当前真实状态以 NOT PASSED 结项，把已完成的 A/B 部分与工具能力边界如实交付，并把物理 finish/DOE/7T 时序类拆入后续里程碑。任何继续长跑前都必须保留内存/进程守卫，避免再次出现共享机资源事故。

（全文完，含附录 A–M）
