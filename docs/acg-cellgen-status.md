# ACG cell generation: current status (M02)

Updated: 2026-11-25 02:00 (Asia/Singapore). Owner: Lead. Goal: M02 only; no M03+.
M02 verdict: **NOT PASSED** (must not be presented as passed). No git commits; live 3000/3001 untouched.

## 0. Scope and operating rules (new phase)
- Work only on M02. Do not expand research goals/metrics.
- Do not modify ACG source/binary/image internals or DRC/LVS rules.
- Use minimal falsifiable experiments: explicit hypothesis -> smallest sample -> fast run -> analyze -> local fix -> regression -> scale. No parameter-scan/full-run/longer-time loops.
- Stop condition: two consecutive failures without new information => stop and re-analyze.
- Restarting DPL from the same 3_4 ODB is deterministic replay, not progress; do not count it as continuation.
- Keep memory guards: autocell_guard.sh, flock, wall timeout, cgroup memory/pids limits, MemAvailable < 40 GiB stop. No `--cgroups=disabled`; no parallel ACG matrices.
- Full collector / full web build / full regression only at stage gates or final delivery.
- Do not modify v5 private config except by its designated owner; no git commit; do not touch live 3000/3001.

## 1. Current workstreams (active tasks)
| ID | Direction | Owner | State | Minimal first experiment |
|---|---|---|---|---|
| task-37 | 7T base-cell diagnosis / ACG boundary | seven-t | **completed: BLOCKED_BY_ACG** | Classified 265 DRC markers (MR108/FEOL157) into systematic contact-row/column errors; first short at A-gate stack (395,715)-(565,885)nm (licon/mcon/via coincident, touches met2), VDD/VSS/Y/net_1 merged; net_1 real internal diffusion but labeled/promoted; VDD disconnect = nwell lacks p+ tap; 2100nm = 7T site/LEF height vs 2695nm = 7T inverter GDS bbox (2.7 also 9T site, mis-citation). Platform/LEF/periphery excluded -> BLOCKED_BY_ACG minimal repro in evidence/acg-m02-7t-diagnosis-v1/ (handoff fc5d3290...) |
| task-38 | 9T research-library physical (HIGHEST) | paired-eng | **completed: B1/B2 PASS, B3 first-failure located** | B1 8 single-instance + 2-row manual legal and auto-DPL PASS; B2 global_connect 16/16 PG, analyze_power_grid VDD/VSS PASS (IR ~3.6e-9 V). B3 counter4: util5 stage1 PASS; normal PDN DPL fails DPL-0010 blocked layers on 4 DFF instances (PDN met2/met3 vertical straps vs DFF met2/met3 pin/OBS); met1-only PDN DPL PASS but CTS missing max_capacitance (CTS-0111) and route 4 DRC. Interface defects: DFF GDS offset +1.89/+3.40um vs LEF, 20um outline 235/4, PG pin USE INOUT |
| task-39 | Characterization/STA data audit | static-py | **completed: AUDIT + unit fix validated** | Timing identity explained (schematic netlist; PEX differences only affect leakage/post-layout); vth0 mechanism real but unpublished/disable; OpenSTA: research Liberty missing resistance_unit (1 ohm vs 1 kohm); 294.77 vs 11.14 not a valid speed comparison (diagnostic 1x1 NLDM, pre-CTS); power activity 0.1/0.5 global assumption. FIX-1 unit patch validated on same ODB: only +2.1% period, not the cause; landing in candidateAssembly/producer templates recommended |

- v5 final (task-49 rollback): catalog `8e1cb3fc...`, recipe `5c3b1f1d...`, derivation `4e26866d...`, loader-check `093d8c99...`, readiness `accf562b...` (12 issues, h7 6/6, h9 issue-free, flags false); full collector after rollback: **24/24 checks PASS** (2142 s). latch collector checks all PASS; DFF_RESET/SET normalized GDS + Liberty units/data-limited maxcap retained. web-demo identities refreshed (v5 demo aa136a4f..., M02 demo 37dbfa2c...).
- counter4 closure: fixed profile 0.46 site + fixed LEF + normalized GDS + met1 track 0.03 + official PDN + real v5 maxcap gives route DRC 0, finish/merge PASS (small sample; KPI area 1414.64um2, power 3.46137e-05W, IR VDD 5.74e-08/VSS 2.69e-08V; timing report no launch/capture -> not PPA).
- counter16 scale: official 0.34 tracks + pin access experiments: GRT PASS; DRT best 6 (met1-only PDN), 12 (trim), 14 (align); cell-level on-track pads (buf/inv/DFF) cell-PV PASS but in-context route regressed 83 violations (pads at cell boundary/neighbor interactions); round-2 pad fix task-54 active; no Ibex yet.

## 2. Established true state (evidence-backed; do not redo)
- v5 final: catalog `409d5547...`, recipe `b63a1ac8...`, derivation `8d09b5ad...`, loader-check `2e8dcbdb...` (LOADER_PASS, 16 cells), readiness `631f0087...` (12 issues: h7 6/6, h9 two coordinates 0; flags false).
- First articles done: 9T DFF_RESET (compact 101.67x2.70 um, 274.509 um2, DRC 0/0, LVS exact, KPEX, post-layout 14/14; declared char area 274.509; platform 5/5) and 9T DFF_SET (wide 217.71 um; 5/5), 7T TIEHI/TIELO (real 7T derivation, DRC 0/0, LVS exact, KPEX, constant Liberty, platform 5/5). All awaiting-qualification, not qualified.
- 9T h9 x vth0 0.95/1.05: 8/8 functions configuration-dispatchable; 7T h7: 5/8 (missing LATCH_N/DFF_RESET/DFF_SET).
- Web auto-library: real browser-triggered research-library preparation/assembly, 8/8 constructed, eligible:false (E4 PASS).
- Research-library ABC defect fixed (union-context baseline); 6/8/compact/coarse-site libraries built; full Ibex synthesis: official 82,431.56 um2 vs wide 850,067.95 (10.31x) / compact 545,758.07 (6.62x) - synthesis only, NOT PPA.
- Control pair (official vs official) real and byte-identical KPIs; pairing mechanism valid.
- Acceptance matrix (current): PASS 22 / FAIL 2 (B6 8x4 incomplete at 7T, F5 verdict NOT PASSED) / BLOCKED 5 (A4 golden native cgroup, B7 7T sources 2/5, D2 research paired, D4 physical KPI, D5 DOE) / MISSING 2 (D3 4x2 matrix, F3 R1 human hours). Final summary `3f0c0e22...`; acceptance `17d2f8f3...`.

## 2b. G.M2 / R1 / AD.5 backfill (real records)

- **G.M2 machine-time record**: evidence/acg-m02-v5-interface-v1/receipt.json sha256 305ccb1f40dd68651f5e5bd98c27ab69bbc3fe794cc34669b4fee5f43dccfb03 (collector); see receipts for per-workflow wall times.
- **G.M2 (machine time)**: real platform five-stage durations recorded in this cycle include: 9T DFF_RESET ~106-108 s, 9T DFF_SET ~108 s, compact DFF_RESET ~tested, 7T TIEHI ~154-162 s, 7T TIELO ~153-158 s, latch 5-stage ~118-120 s, mixed 6-cell library preparation ~765-782 s, collector ~2035-2142 s, real paired control pair ~26 min/branch (1570 s). These are machine/tool wall times from receipts/logs, not human hours. Evidence: evidence/acg-m02-v5-interface-v1/receipt.json sha 50f569c16583e970e7c75e8994d1409bf1e9d9adc86cbc1acc6e3835b33d973f / collector logs.
- **R1 (human engineering hours)**: NOT instrumented; no reliable human-hour record exists. Do not substitute machine time. R1 remains open/missing in the acceptance matrix.
- **AD.5 (PV path replacement) limitation: the platform real DRC/LVS path (`pv_sky130.py` + pinned MR/FEOL/LVS decks/KLayout) is real and has passed on real cells (9T DFF, 7T ties, research library cells) and on normalized GDS; however golden-native execution is still BLOCKED by rootless cgroup cpu/cpuset delegation (needs admin `Delegate=cpu cpuset`), so AD.5 is only PARTIAL: the PV stub is implemented by the platform for the exercised cells, but the golden-native reference path is not executable in this environment and no full replacement claim is made.

## 3. Known blockers and evidence (current best understanding)
- 7T multi-gate cells: **BLOCKED_BY_ACG confirmed (task-37)**: systematic contact-stack projection defect (licon/mcon/via coincident, contact spanning nwell+diff+poly, missing gate-finger connects, missing nwell tap, internal net label) makes the only routed NAND2 unusable (265 DRC, LVS A|B|Y, VDD disconnected); platform/LEF/periphery ruled out. 7T NAND2/BUF are NOT physically usable; only INV/TIE are real. Native generation fails `LVS0_MISSING_TERMINAL_ACCESS`; the one routed NAND2 GDS has A/B/Y shorted, internal net_1 promoted, VDD disconnected, 265 absolute-rule DRC markers; controlled KLayout post-processing made 0 changes -> projection/contact-plan defect, not platform post-processing. (task-37 to confirm minimal repro and stop if ACG-internal.)
- GDS/LEF interface (task-42): DFF_RESET/DFF_SET GDS content was offset +1.89/+3.40um vs LEF; normalized variants (`8c21e2d9...` reset, `95936c7c...` set, `8ce786b0...` latch) real DRC 0/0, LVS exact (RESET/SET), KPEX/post-layout unchanged; 235/4 is a 20um assembly frame artifact to strip; 2-instance merge test confirms zero offset after normalization. v5 binding by configs-v5 pending.
- counter4 closure (task-45): fixed profile 0.46 site + fixed LEF + normalized GDS + **met1 track 0.03** gives route DRC **0**, finish rc0, GDS merge rc0 (All LEF cells have matching GDS; no orphan). KPI area 1414.64um2/29 inst/5.5% util; power 3.46137e-05W; IR VDD 5.74e-08/VSS 2.69e-08V; timing report has no launch/capture paths (364MHz not a PPA). Root cause was off-track pin access (research pins 0.03 grid vs official met1 0.34/0.17), not pin-PG spacing.
- counter4 (task-41): official sky130hd PDN (met1 followpin + met4/met5, no met2/met3 vertical straps) makes DPL PASS (0 violations; was DPL-0033 blocked layers on 4 DFF). CTS still CTS-0111 without Liberty max_capacitance; diagnostic patch only (not signoff). Route: 4-6 metal-spacing DRC, no 5_2 odb/finish. GDS origin audit confirms DFF GDS delta +1.89/+3.33-3.40um vs LEF in real counter coordinates (would cross 1.26 rows). Next: LEF PG pin trim/USE + normalized GDS + real maxcap -> counter regression.
- 9T research physical: coarse-site 0.46 um reduced DPL best violations from ~165k to 3,310 (alt046, then legality check failed); u20 4,231, u15 4,166; 0.92 site worse; all no legal placement -> no IR/CTS/route/finish/PPA. Root cause under test by task-38 with minimal LEF/DEF samples; do NOT resume Ibex DPL.
- candidate full-flow web PPA: no real staged-submission-plan/candidate-config; not to be developed in this phase (only minimal M02 admission/candidate if needed after physical closes).
- A4 golden native: rootless cgroup cpu/cpuset delegation missing; needs admin; do not bypass.
- R1 human hours: not instrumented; do not substitute machine time.
- Memory incident 2026-11-23: pre-incident parallel autocell matrix, no pod memory cap, one `--cgroups=disabled` (cap ineffective), unbounded z3/enumeration; fixed with pod limits + guard + serialization; no OOM since. Do not reintroduce.

## 4. Eliminated / do-not-repeat
- Do not run longer DPL guards or deterministic replays from same 3_4; no further Ibex DPL until task-38 proves legal placement + power on minimal samples.
- Do not try more ACG parameter matrices for 7T; after task-37, only minimal fixes at platform/LEF/periphery or BLOCKED_BY_ACG.
- Do not treat 2-seed DOE plan as 3-seed evidence; do not call synthesis-level or same-stage numbers finish PPA.
- Do not modify LEF height to 2.72 alone to fit official platform.

## 5. Next decisions (gates)
1. task-38 B1: if manual legal placement fails -> fix physical interface (LEF/DEF/SITE/ORIGIN/GDS outline); if manual passes but auto DPL fails -> inspect OpenROAD config/algorithm. If small sample passes -> B2 power -> B3 4-bit counter -> only then single-coordinate Ibex.
2. task-37: if platform/periphery fixable -> minimal fix + regression; if ACG-internal -> BLOCKED_BY_ACG minimal repro, stop.
3. task-39: if measurement error -> minimal re-char; if correct -> accept real numbers.
4. Only after all three: update acceptance/report; run full collector/verify at a stage gate only.

## 6. Archive
- Previous long history: `docs/acg-cellgen-status-archive-2026-11-25.md` (superseded; retained for audit).
- Detailed review report: `docs/M02-detailed-review-report-2026-11-25.md`; final report: `docs/M02-final-delivery-report.md`; evidence index: `evidence/` and `evidence/acg-m02-acceptance-v1/status.json`.

## 7. Current best state and remaining blockers (2026-11-25 12:45)

- **v5**: catalog `8e1cb3fc...`, recipe `5c3b1f1d...`, derivation `4e26866d...`, loader-check `093d8c99...`,
  readiness `accf562b...` (12 issues: h7 6/6, h9 issue-free, flags false); full collector **24/24 PASS** (2142 s);
  web evidence refreshed. G.M2/R1/AD.5 backfill recorded honestly (R1 human hours remain missing; AD.5 partial,
  golden-native cgroup blocked).
- **9T physical minimal flow**: counter4 closure (fixed profile: 0.46 site + fixed LEF + normalized GDS + met1
  track 0.03 + official PDN + real v5 maxcap) = route DRC 0, finish/merge PASS, KPI area 1414.64um2/power
  3.46137e-05W/IR VDD 5.74e-08V; counter16 scale sample still blocked at detailed route (best 6 met1-only PDN, 12-14
  full PDN; GRT boundary congestion solved by official tracks+pin work, but pin access/PDN via shorts remain) -> no
  single-coordinate Ibex finish/KPI yet.
- **7T**: BLOCKED_BY_ACG (task-37 minimal repro: licon/mcon/via coincident, contact across nwell+diff+poly, missing
  nwell tap/gate-finger connect, internal net label; 265 DRC and LVS A|B|Y). Only 7T INV/TIEHI/TIELO physically real.
- **Characterization**: compact/wide timing identity explained; vth0 variants unpublished (keep disabled); unit fix
  validated (+2.1% period); real max-capped Liberty from measured single load/slew eliminates CTS-0111 (data-limited,
  not signoff); recovery/removal/pulse arcs still missing.
- **task-55/56**: nand2 B extension formalized (round3, merged LEF `1e748b58...`, nand2 GDS `60897fec...`, cell PV/LVS/KPEX/postlayout + 3 abutted rows 0/0); in counter16 it is neutral-to-worse (align baseline 14-17 -> final 20 records, 0 nand2B-related). buf A extension similar (20 records, no buf-A-adjacent). Residual = research_buf A/VSS + nand2 A/Y access geometry + PDN met2 via-stack vs cell met2 pin; no route DRC 0, no Ibex.
- **task-61/62/63**: round4 remains best counter16 (4 DRC, finish/merge rc0, diagnostic KPI); seed/iter unchanged; round5 13, round6 17, met2 routing ~925 fail. Residual V2/V3 = clknet wire vs buf met1 OBS (VSS with mcon/via stack); trimming/deleting fails PV/LVS -> needs cell-level OBS+via-stack redesign (decision pending). No route DRC 0, no Ibex.
- **task-64/65/66**: round7 OBS trim makes **counter16 route DRC 0 + finish/merge PASS** (empty DRC report; progression 14->20->4->0; diagnostic KPI area 8012.14um2/power 1.62679e-4W/IR VDD 4.99e-8V). Ibex h9-v095 same profile: synth/GP/**DPL PASS (96s, 84,210 inst/818 rows/3.93M sites)**/**CTS PASS (91s)**; detailed route stalls in pin-access pattern generation at 577 pins/100 of 126 patterns (DRT-0089), independent of threads/min_access_points/pre-pass skip -> no route/finish/KPI. Tool/runtime limitation, not DRC; round7 geometry frozen; next: pin-access option variants/smaller Ibex/DRT-0089 fix.
- **task-67/68**: DRT-0089 bypassed by VIA_IN_PIN_MIN_LAYER=met2 (126/126 patterns); next wall GRT-0228 congestion. V1 (util10, die3129) buffers 74k/DRC113k; V2 (assumption maxcap 0.0436pF/0.5ns, diagnostic) buffers 8k but DRC~1.5k. Counter16 remains only route-DRC-0/finish/merge PASS. Ibex finish KPI/IR/PPA blocked by placement/flow congestion + single-drive library buffering; next: buffer-light flow + met4/met5 resources/util-die tuning or tool/library redesign.
- **task-69**: Ibex V3/V4/V5 all complete GRT but detailed route plateaus ~1.5k met1 DRC (V2 1,555; V3 1,710; V5 1,583; V4 worse). Floor not removable by util/die/min-layer/track; attributed to Ibex-scale congestion/pin-access with single-drive library. Counter16 only clean result; Ibex finish KPI/IR/PPA blocked; next requires smaller netlist/die partition/custom metal stack/real char or OpenROAD fix.
- **task-70/71/72**: round7 actual char (buf `548fe9e4...`/nand2 `bff4468f...`, area 13.662um2, verify PASS; DFF unchanged) + v5 binding (derivation `06c8125d...`, loader `e948ba6d...`, readiness `5c19dbf0...`; catalog/recipe stable); web refreshed; full collector **24/24 PASS (2169s)**. Ibex finish remains blocked (DRT-0089 bypass + ~1.5k congestion/met1 DRC floor); counter16 only route-DRC-0 clean flow.
- **task-73**: met1-only PDN Ibex route DRC ~1.6k, identical to official PDN -> PDN excluded; floor = cell pin/met1 access density at Ibex scale (met1 1,293/1,811 at iter10). No further minimal path; needs smaller Ibex/die partition or library pin/OBS architecture change (round7 frozen) or OpenROAD access-density fix. Counter16 still only clean result; M02 NOT PASSED.
- **task-74**: real round7 maxcap -> V2-real inst 117,623/buf 80,759/area 2.089M, DPL timeout at util20; util15 DPL/CTS/GRT PASS but route DRC 727k->489k. ~1.5k floor is assumption-driven; real-data Ibex needs much larger die/drive strength/library architecture or design reduction, beyond minimal scope. Counter16 (real data-limited, 297 inst) still only clean result; M02 NOT PASSED.
- **Next minimal work** (not done): true on-track pin-shape redesign editing existing rectangles/OBS + PDN via-stack
  avoidance; counter16 regression; then single 9T coordinate Ibex; then paired KPI/IR/DOE. No M03+ work; no commits;
  live untouched.
## 8. Final closure (2026-11-26)
User explicitly accepted **M02 NOT PASSED 结项**. Delivered: counter16 clean flow + round7 physical/real-char evidence + v5 integration + collector 24/24; Ibex real-char INFEASIBLE/BLOCKED; 7T BLOCKED_BY_ACG; acceptance PASS 22/FAIL 2/BLOCKED 5/MISSING 2. No M03+; no commits; live untouched. This is the accepted final record.
