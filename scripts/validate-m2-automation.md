# M2 自动化短验收

若要检查用户已经运行并保存的实际结果，使用 [只读证据汇总](verify-m2-evidence.md)。该入口复用生产结果读取器，不提交任务；缺失或未完成的证据显示 NOT_EVALUATED。下方短测试命令仍只检查代码和测试样例。

新增的只读汇总测试已纳入 paired 分组，单独 6 项通过。此前 186+23 是加入该文件前的联合结果，不能当作加入后的全组重跑记录。

在仓库根目录使用 Node 24+ 和 Python 3.10+：

```sh
node scripts/validate-m2-automation.mjs
```

此命令复用现有 Vitest 和 Python unittest，不启动工作流、EDA、容器、
服务或镜像构建。SQLite 数据和发布结果均为临时 fixture。
退出 0 仅表示 host/fixture 检查通过；最后的 JSON 明确输出
`native: NOT_RUN`、`nativeQualified: false` 和
`wholeChipAcceptance: NOT_EVALUATED`，不能当作真实金标或全芯片完成凭据。

```sh
node scripts/validate-m2-automation.mjs --list
node scripts/validate-m2-automation.mjs adapters
node scripts/validate-m2-automation.mjs paired
node scripts/validate-m2-automation.mjs repeat
node scripts/validate-m2-automation.mjs interaction
node scripts/validate-m2-automation.mjs frontend
```

可用 `M2_ACCEPTANCE_PYTHON=/absolute/python` 指定 host 测试解释器。
所有组共享 180 秒测试预算；失败立即返回非零，不重试。

| 组 | 已复用的检查 | 不代表的实际结果 |
| --- | --- | --- |
| adapters | acg-lef-writer 输入哈希、SITE/尺寸及几何发布/registry；acg-char-bridge PEX/模型/双路径表绑定、5%比较、结构化诊断；acg-pv-sky130 DRC/LVS分支、端口对应和 INV/NAND2/XOR3 金标收据拒绝/接受逻辑 | 新 GDS→LEF 原生测量、真实 PEX/LibCharX 双路径、三金标原生 DRC/LVS 全绿 |
| paired | 仅 Liberty/LEF 分支差异、共同 SDC/非库 lock、输入或产物被改拒绝 | 实际 Ibex PPA 或路由通过 |
| repeat | 真实 SQLite/HTTP 的两个稳定子 run、部分恢复、失败不新建；真实 final reader fixture 聚合及 exact KPI 比较 | 两次真实 native KPI 一致 |
| interaction | 四坐标提交/推进、真实结果边界聚合、差中差和独立分母5%负例 | 两个同向量重复可推导交互、统计显著性或物理签核 |
| frontend | paired radar 共同 plan 约束、单位、无数据/单分支状态、interaction/repeat/matrix 展示与轮询 | 浏览器端到端或 native 结果存在 |

Python bridge 方法使用显式 allowlist，避免 unittest 自动发现时执行同文件中的
ngspice/LibCharX 原生测试。LEF 的完整原生 layer/pin/OBS 几何回读仍在
`scripts/acg_cellgen/test_lef_writer.py`；其 setup 会启动 KLayout，故不纳入本入口。
PV host 检查复用 `test_pv_sky130.py` 和 golden receipt 测试；
golden receipt 中的 checker 回调是测试替身，绝不算实际 checker 可用。

原生验收应另行使用已有生产 verifier 和被授权的执行/资源流程，保留实际
工具版本、源哈希、原始输出、parent wait 和独立清理记录；本命令既不发起它，
也不从 fixture PASS 自动晋升资格。网页 Playwright 雷达测试另见
`test/frontend/dtco/pairedResults.browser.spec.ts`，不在本次短入口内启动服务。

interaction 分组还包括 recipe→library-preparation 自动接力、experimental catalog、动态单元功能与名称绑定、真实 SQLite 交接和旧 schema 增量迁移。最新全组短验收通过 26 个文件的 186 项 TypeScript 测试及 23 项 Python 测试，约 10 秒；日志保存在 `evidence/acg-m2-short-acceptance-v1/final-automation-tests.log`。首次 150+23 PASS 仍只对应保留的 `first-entry.mjs`，与最新结果分别记录。
