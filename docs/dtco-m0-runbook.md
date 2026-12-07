# M0: NMOS W/L scan implementation and acceptance

Status: The whitepaper and real source assets are now available. The official-library Ibex baseline produced final physical artifacts and passed its normalized single-corner timing check. The characterized-library candidate has passed synthesis, but its full physical flow remains unverified. Production scan admission remains disabled pending the resolved width grid, production lock and complete runtime validation. No complete production 165-run batch, rho acceptance, or capacity acceptance has been established. Earlier checkpoints below are historical, not the current deployment status.

## Authoritative inputs

The whitepaper specifies 11 widths within 0.42–4.20 µm on a 0.42 µm grid, but that grid contains only 10 points in those bounds. The user is choosing between (1) the stated bounds and 11 selected points on a 0.21 µm grid, (2) the 0.42 µm grid and 11 points extending to 4.62 µm, or (3) the stated bounds and 0.42 µm grid with 10 widths and 150 runs. No option has yet been selected. The paper specifies 5 lengths within 0.15–0.50 µm on a 0.05 µm grid; the explicit five values also need to be locked. The earlier statement that both axes use 0.42 µm increments was incorrect.

Use one clock period for every point: measure the worst real path of the locked reference design, then set the normalized period to 1.1 times that measured delay. The baseline diagnostic and its single-corner normalized timing check below support a candidate period; production locking remains pending. The ORFS `ibex_core` reference constraint, byte-verified against commit `778c4e556a6f1d104621b92f6a851324bf34ff1a` (blob `b7ebd330aa79630393b8ab2dc933bfda927c7b42`), is retained at `/home/duhaochen/dtco-m0-inputs/ibex-orfs-official-constraint.sdc` (SHA-256 `2fb819cb8e9bcd2ff0fe825ed3f7d5a96ebfeea301d53c83bcf5225121255151`). The current `baseline-provisional.sdc` is an `ibex_top` adaptation using 100 ns solely to bring up the baseline; it is not the normalized production clock. The original whitepaper's illustrative values are not measured results and must not be copied into acceptance metrics.

The checked local input packages are:

- `/home/duhaochen/dtco-m0-inputs/sky130-bundle/source-manifest.json`: Ciel-installed SKY130A revision `0fe599b2afb6708d281543108caf8310912f54af`, with source paths, byte counts and SHA-256 hashes. `cells/teachingcells.sp` contains byte-preserved `sky130_fd_sc_hd__inv_1`, `__nand2_1` and `__xor3_1` source definitions; its SHA-256 is `4c95934364a4d289a5cc6feaa46f0debcd56de5461606f7f29c765406e639797`. The package contains the full HD transistor netlist, stock LEF and RCX rules, ORFS LEF/GDS/Liberty, platform files and licenses. The two PDK-named GDS and Liberty files are Git LFS pointers and unusable as inputs; use the ORFS-named assets recorded in the manifest. `cells/libchar-cell-config.json` records truth tables and explicit VPB/VNB ties.
- `/home/duhaochen/dtco-m0-inputs/sky130-models.inventory.json`: SHA-256 `0cfd1f0e8c91b88883b20e20e234bc053ae112a46a3717a2f10fd45a76f122b5`; the corresponding `sky130-models` directory preserves the complete transitive model closure and its relative paths. The model entry is `libs.tech/ngspice/sky130.lib.spice`, section `tt`. The Ciel distribution identifier is not a claim that unrelated local source-checkout revisions produced its files.
- `/home/duhaochen/dtco-m0-inputs/ibex-source-manifest.json`: official lowRISC Ibex `v2.1.0`, commit `38c070939183cc10940b66c8e9e04eeca6b65470`, with 41 individually git-blob-verified RTL inputs and SHA-256 hashes. The converted baseline uses pinned sv2v v0.0.13; its hierarchy check passed; the isolated baseline diagnostic and its constraints still require the checks below.
- `/home/duhaochen/dtco-m0-inputs/sky130-support/source-manifest.json`: ORFS stock Liberty with only the three characterized cells removed. OpenSTA parsed all 425 remaining cells and found none of the three target names. KLayout parsed the ORFS GDS and OpenROAD parsed the ORFS tech and merged LEF, including the target and sampled support masters. These parsing checks do not prove LEF/GDS equivalence or resized geometry.
- `/home/duhaochen/dtco-m0-inputs/tool-bindings.json`: 11 scan-specific configured tool bindings with executable paths, hashes, versions, probe and self-test records. Healthy probes establish tool availability, not physical-flow or batch acceptance.

The M0 baseline may use **fixed official layout recharacterization**: characterize electrically modified devices while keeping the stock physical library and clearly label its fixed-layout limitation. It must not claim that stock LEF/GDS represents the resized devices. Geometry-matched layout generation and physical validation belong to the ACG M2 phase. In either mode the lock must record the selected methodology and the exact source, tool and artifact identities.


## Latest native and software evidence

Four real three-cell LibCharX/ngspice cases were characterized: the reference, W/L = 0.42/0.15 µm, 0.42/0.50 µm and 4.20/0.15 µm. Each has 15 sensitized arcs (1 INV, 2 NAND2, 12 XOR3), with a 100 µs settling window. `/home/duhaochen/dtco-m0-inputs/s3-native-smoke/final-100us-native-evidence.json` records source and final hashes, times and parser results. A renderer-only correction added the measured template axes; native ABC and OpenSTA accepted the resulting Liberty files. This is four-case characterization, not 55 points or production acceptance.

The characterization uses one sampled 20 ps full input ramp, corresponding to a 12 ps Liberty slew, and an FO4 load; it is not a multi-point slew/load sweep. PMOS devices and official physical cell geometry are fixed. The system ngspice initialization `/usr/local/share/ngspice/scripts/spinit` is now bound in the runtime configuration; the prior native measurements used its eight-thread setting. Retain the recorded initialization and environment with each run; these four cases do not establish full-batch reproducibility.

The same-baseline ORFS Yosys synthesis diagnostic used the actual 100 µs point Liberty and support library with a provisional 100 ns SDC. In 127.34 s it produced a flattened reachable `ibex_top` netlist with 13,867 SKY130 cells: 1,678 characterized NAND2, 46 characterized XOR3, zero characterized INV and 12,143 other cells. The mapped netlist passed the stock exception plus custom Liberty/LEF/GDS closure audit. Evidence: `/home/duhaochen/dtco-m0-inputs/diagnostic-orfs-yosys-evidence.json` (SHA-256 `445417ee87e4d4963ef9eff34399550fbe837ea0b3ecfc3ed1171284964eec4a`). This is synthesis only, not a routed timing result.

The chosen vectorless power assumption is 0.1 transitions per clock cycle, duty 0.5, at 1.8 V supply and 0 V ground. The frozen assumption and interpretation are in `/home/duhaochen/dtco-m0-inputs/configs/activity-assumption.json`. Power and IR drop obtained under it are activity-based estimates, not measurements from a real workload.

The integrated software checks passed 78 Vitest tests in 23 files, 37 Python tests with zero skipped, and both frontend and server TypeScript checks. After that broad run, the structured failure-gate test file passed all four focused tests and TypeScript checking passed again; no new broad-suite count is claimed. Logs are `final-current-vitest.log`, `final-current-python.log` and `final-current-typecheck.log` in `/home/duhaochen/AI-Core-Workshop/evidence/m0-scan-live/`. A targeted real Chromium check with mocked scan and authentication APIs passed chart open/close/reopen, weight-driven rank changes and visible `DRC_LVS_FAIL`, with no browser page or console errors. These checks do not establish a completed physical batch.

Baseline attempt 1 timed out after 900.16 s; the separately bounded continuation also timed out after 900 s. Logs are `/home/duhaochen/dtco-m0-inputs/baseline-attempt1.log` and `baseline-attempt2.log`. The placement-estimated path report is preliminary. A fresh low-utilization, eight-core flow also timed out after 900 s during detailed-route optimization; its log and timing are under `/home/duhaochen/dtco-m0-inputs/baseline-lowutil8/`. A separate checkpoint continuation completed successfully in 1,572.62 s GNU time after the prior 900.00 s timeout, totaling 2,472.62 s. The process wrappers recorded 1,572.77 s and 900.15 s, respectively (2,472.92 s including wrapper overhead). This diagnostic exceeds the per-run 900 s threshold and does not establish batch capacity. Its final OpenROAD router metrics report zero markers and zero antenna nets/pins after antenna repair. Final GDS, DEF, ODB, SPEF, SDC and Verilog are retained under `/home/duhaochen/dtco-m0-inputs/baseline-lowutil8/work/results/sky130hd/ibex_m0_baseline/baseline/`; native router metrics are under the corresponding `work/logs/sky130hd/ibex_m0_baseline/baseline/5_2_route.json`. The full-cycle register-path report records a worst delay of 11.728124 ns and candidate 1.1× period of 12.9009364 ns in `/home/duhaochen/dtco-m0-inputs/baseline-lowutil8/baseline-worst-path.json`, based on 2,185 eligible reported paths at a provisional 100 ns clock. A subsequent 6.24 s normalized STA diagnostic exited successfully at that period using the final ODB, Liberty and SPEF: setup worst slack +0.807900 ns, hold worst +0.197865 ns, setup and hold TNS both zero, negative-gating latch +3.867380 ns, gated-clock group +4.384900 ns and recovery +9.248829 ns. Requested violation reports contained no violators under the existing constraints at this single PVT corner. Evidence and hashes: `/home/duhaochen/dtco-m0-inputs/baseline-normalized-sta/`. This is not multi-corner signoff, and router markers do not constitute foundry DRC or LVS. The final GDS preview and provenance are `/home/duhaochen/dtco-m0-inputs/baseline-lowutil8/baseline-gds-preview.png` and `baseline-gds-preview-evidence.json`. No production normalized SDC, physical power/IR acceptance, completed 165-run batch, or rho pass has been established.

## Results and physical-flow limits

The collapsible measured ranking and Pareto view uses only geometry groups with exactly three distinct successful seeds and finite WNS, power and area. It averages each group, excludes incomplete groups, and labels incomplete scans provisional. Nonnegative display weights default to one; WNS is better when higher, power and area when lower. Each metric is normalized over the available mean range; constant metrics contribute zero, and lower weighted cost ranks higher. Pareto dominance uses all three measured metrics independently of the weights. The quadratic surface uses those same means; its center W/L sensitivities are signed dimensionless relative derivatives, unavailable when the predicted center value is near zero. These are fitted sensitivities, not measured derivatives or evidence that one dimension is more influential.

S4 requires a zero final OpenROAD detailed-router marker count. A verified nonzero count is classified `DRC_LVS_FAIL`, exposed as a sanitized per-stage code in selected run details. The gate concerns router markers only; it is not independent foundry DRC or LVS. Failure diagnostics remain in the job workspace and are not published as successful artifacts. S4 make and its children run in the dedicated driver process group so cancellation and timeout cleanup can terminate them; 15 focused tests cover the cleanup and failure behavior. This scan-specific path does not change the shared Benchmark runner.

## Pipeline invariants

- S1 `spice-iv-scan`: native ngspice IV and capacitance measurements, Idrive/Ioff/Cgg summary and IV PNG.
- S2 `cell-substitute`: SPICE-Model-AST rewrite of the locked teaching cells with explicit NMOS identity; preserve PMOS and connectivity.
- `benchmark-gate`: explicit pass-through insertion point between S2 and S3 for M1. Does not alter Benchmark.
- S3 `libcharx-lite`: characterize the substituted cells and emit a valid compact Liberty.
- S4 `ibex-flow`: locked RTL/SDC synthesis, physical implementation, RC extraction, timing, power and IR analysis; use the characterized cell Liberty and the explicitly declared physical methodology.
- Share S1/S2/S3 across the three seeds of each geometry. Include immutable source/model/tool/lock/parent hashes and tenant in cache identity; seed appears only in the final S4 suffix. Verify artifact bytes before reuse.
- Use `prepareModuleJob` with durable reservations and a cancellation/authorization fence. Concurrency and timeout limits must survive process restart. No detached untracked shell jobs.
- Each new adapter exposes `validate()` as well as the platform's `validateDraft()` contract. Reject invalid domains/grid points with code 4001 before queue admission.
- Variable vectors retain a parameter-source classification: geometry, model-card or proxy.

## Acceptance ledger

The current application and verifier require all 165 runs to succeed for acceptance. The whitepaper permits physical failures; this is a stricter implementation policy and remains an explicit difference, not a reported whitepaper pass.


| Requirement | Required evidence | Current status |
| --- | --- | --- |
| Authoritative 11 × 5 axes | Whitepaper reference, resolved width inconsistency, validated lock digest | Whitepaper supplied; width choice pending |
| Four adapters and validation | Registered production adapters, API 4001 invalid-input tests | Implemented; software checks passed; production configuration pending |
| Durable 165 runs | Registry export with 55 distinct geometries and 3 seeds each | Not run |
| Native upstream cache | Shared job/artifact identities and cache mutation tests | Not run |
| Complete native physical flow | Per-run Liberty, mapped netlist, DEF/GDS, SPEF, STA and IR outputs with SHA-256 | Not run |
| Reproducible timing | SDC rendered from one immutable lock period across all runs | Not run |
| Zero TOOL_CRASH | Full terminal registry export, no filtered/omitted failures | Not run |
| Quadratic response view | Normalized W/L fitted WNS, power and area; singular/insufficient data handled | Implemented; software checks passed; native measurements pending |
| Rank correlation | Paired measured L1/L3 values, Spearman rho >= 0.8; otherwise red | Not run |
| Capacity | All 165 wall-clock durations; median < 480 s, P95 < 900 s | Not run |
| Web regression | Six existing tabs plus scan input, run table, plots and artifact drill-down | Six route rendering smoke checks and mocked scan browser tests passed; native result acceptance pending |
| Documentation | Measured G.M0 timings and FAQ supported by completed runs | Whitepaper supplied; measurements pending |

## FAQ

**Can a missing measurement be replaced with an estimated value to pass the gate?** No. Missing, non-finite, constant or insufficient samples must be surfaced explicitly. Rank correlation is measured, not guaranteed by the implementation.

**What does fixed-layout M0 measure?** It propagates characterized electrical changes through a flow using explicitly retained stock cell geometry. It does not measure or validate resized physical geometry; ACG M2 must provide and validate that geometry.

**Are current native tools sufficient to claim completion?** No. Tool discovery is only a prerequisite. The complete chain and all 165 records, artifacts and timings remain to be verified.

The checkpoints below preserve pre-whitepaper development history. Their statements about missing source files, the grid, geometry policy and adapter availability are obsolete; use **Authoritative inputs** and **Present handoff** for current status.

## Historical checkpoint — 2026-11-14

Implemented foundational pieces: strict scan lock/request validation with 165-point expansion, source-classified variables, seed-independent upstream cache identities, numerical response/rank/capacity analysis, four new module IDs and additive result-table migration, and optional adapter preflight invocation. Production adapters and durable scan orchestration are not yet implemented. The new IDs intentionally report unavailable until adapters are registered.

Verified with Node 24.18.0: `vitest run test/modules/dtco-scan-analysis.test.ts test/modules/dtco-scan-contract.test.ts test/backend/m0-module-registry.test.ts test/modules/dtco-pipeline.test.ts` — 19 tests passed. These are software checks, not native 165-run acceptance or measured G.M0 timings. No production scan lock, native run output, or rho pass has been generated at this checkpoint.

Next integration: persistent scan/point/stage dependency tables (migration 008 onward), ownership-aware prepare/enqueue fence, actual adapters with tool health and immutable inputs, Web input and results wiring, then native and browser acceptance. Preserve current work and do not replace missing native evidence with synthetic metrics.

## Historical second checkpoint — persistent scan graph and Web input

The Web DTCO default is now NMOS W/L scan. GET `/api/dtco/scan/options` reports verified lock availability; POST `/api/dtco/scans` checks its digest and domain before reservation, and remains unavailable until real adapters and a durable execution coordinator are installed. Existing workflows remain accessible during migration. Live port 3000 options returned HTTP 200; this is not a native execution claim.

Migration 008 and ScanRepository reserve 165 durable run records, 55 shared S1/S2/gate/S3 chains and 165 S4 stages (385 stage records total). The benchmark gate copies verified S2 references without running or modifying Benchmark. A coordinator still needs to bind/enqueue actual jobs, check bytes before completion, propagate cancellation and reconcile job status.

The execution manifest loader verifies asset/tool SHA-256 values, freezes the loaded snapshot, and renders one SDC clock placeholder from `normalizedClockPeriodNs`. Files must be reverified or copied into frozen workspaces at job preparation; loading alone does not prevent later mutation.

New focused checks: 15 tests across scan API unavailable/invalid admission, repository, lock loader, input and results components passed. Frontend submission/retry/Results-switch browser test passed against mocked API, not a complete native flow. The native IV script additionally passed 3 Python tests with ngspice on synthetic primitive/subcircuit fixtures; these fixtures are never production fallback models. It emits IV PNG, raw DC/AC data, Idrive/Ioff/Cgg and hashes in one ngspice invocation. Include closure remains an explicit adapter integration responsibility.

Still unverified: authoritative M0 axes, official teaching cells and Ibex assets; production adapter implementations; full job coordinator; real 165-run execution; rho/capacity acceptance; six-tab rendered regression; original whitepaper G.M0/FAQ update. No measured M0 timing or achieved rho is recorded.

## Historical third checkpoint — native stages and durable Web results

The scan coordinator now binds native child jobs through `prepareModuleJob`, verifies upstream artifact bytes, implements the S2/S3 pass-through gate and propagates terminal failure/cancellation. Worker startup uses an exclusive SQLite-database-scoped Linux `flock`; migration 009 adds generation fencing against stale enqueue. Generic draft/start/retry/clone/cancel endpoints reject scan-managed children. POST `/api/dtco/scans/:id/cancel` cancels the whole owned batch.

GET `/api/dtco/scans` and `/api/dtco/scans/:id` expose sanitized owner-scoped history and per-run status. Results selects a persisted batch, polls every five seconds, and displays actual run rows, measured response surfaces and artifact links. Missing metrics are not generated. Submission remains disabled without a complete trusted runtime and lock.

Native script tests have exercised ngspice IV, lossless AST substitution, and LibCharX characterization of synthetic INV/XOR3 circuits including conditional arcs. These fixtures are explicit tests, never the official teaching-cell fallback. Supply-current-derived power characterization is being integrated; native production Ibex execution remains unverified.

Six distinct site navigation routes (`/benchmark`, `/digital`, `/ppa`, `/acg`, `/dtco`, `/analog`) rendered without JavaScript page errors. Input/Results switching and loaded result views were checked where present. Evidence: `/home/duhaochen/AI-Core-Workshop/evidence/m0-scan-live/navigation.json` and navigation screenshots. The earlier `six-tabs.json` tests six browser instances of DTCO only and is **not** six-navigation coverage. These are rendering checks, not a rerun of every tool workflow.

The read-only acceptance verifier is `server/modules/dtco/scanAcceptance.ts`. With Node 24: `node --import tsx server/modules/dtco/scanAcceptance.ts --database PATH --storage PATH --batch ID --owner ID --lock PATH`. It exports every run and checks exact shared graph dependencies, lock/input bindings, all artifact references and file bytes, actual metrics and wall-clock distribution. Missing locked score definitions or rendered-SDC consumption evidence explicitly fail their gates. Synthetic verifier tests must never be recorded as the production M0 report.

Production acceptance remains outstanding: no official M0 input lock has been supplied, no complete production 165-run batch has executed, and no achieved rho/capacity values or G.M0 measured timing have been claimed. Physical LEF/GDS must correspond to each changed NMOS geometry; immutable fixed support cells may be included only when explicitly declared in the locked library closure.


## Historical integration checkpoint

The combined focused suite passed 64 tests in 21 files, covering scan contracts, locks, adapters, bootstrap, persistence, coordination, ownership/cancellation, worker fencing, analysis, read models, verifier rejection cases and Web components. Evidence: `/home/duhaochen/AI-Core-Workshop/evidence/m0-scan-live/focused-validation.txt`. The scan history browser suite passed two tests with mocked API responses; it is not native pipeline evidence. Frontend and server TypeScript checks passed.

S3 now derives internal power from native supply-current integration with leakage and output-load energy accounted for. S4 emits an actual GDS-derived PNG and binds it to the retained GDS hash. These have native fixture checks, but the complete locked Ibex P&R/RCX/STA/IR sequence has not executed. The verifier checks retained rendered-SDC bytes, normalized period, provenance and the make-resolved SDC path; this is not an independent trace of every tool file read.

Automatic bootstrap requires three manifest-bound stage configurations, healthy/self-tested tool entries, complete per-point physical inputs and the embedded worker. Missing layouts reject admission before batch creation. L1/L3 scores require an explicitly locked score policy; the application does not infer a policy to make correlation pass.

Remaining acceptance inputs are the whitepaper M0/AT/G.M0 source, official teaching cells, locked Ibex RTL/SDC and technology/model assets, and geometry-specific LEF/GDS with their declared builder provenance. Supplied physical provenance is checked for identity and hashes; independent LVS or LEF/GDS equivalence is not implemented. The IV stage currently rejects transitive model includes. No 165-run production distribution, achieved rho, median/P95, or G.M0 measured timing exists yet.

The administrator catalog now exposes 11 scan-specific tool entries with fixed module/probe identities. Catalog-derived health-service tests passed (2 tests) against real ngspice, Yosys, OpenROAD, OpenSTA, Make, KLayout and helper fixtures. These checks establish executable availability, not a production design run. Existing native self-tests are reused through scan-scoped aliases; Benchmark behavior is unchanged. Final frontend and server TypeScript checks passed.

## Installed ORFS compatibility audit (historical)

The installed `/home/duhaochen/OpenROAD-flow-scripts/flow/scripts/final_connect.tcl` runs the pre-report hook before `final_outputs.tcl` runs extraction and PDNSim; `final_outputs.tcl` invokes the post-report hook afterwards. `util.tcl` resolves these as `PRE_FINAL_REPORT_TCL` and `POST_FINAL_REPORT_TCL`. The driver supplies explicit activity in the pre-hook and reports metrics in the post-hook, checks the make-resolved hook paths, and retains the hashed scripts as artifacts. It still requires extracted SPEF and actual PDNSim evidence.

Installed `tools/OpenROAD/src/Metrics.tcl` distinguishes `timing__setup__wns` from worst slack `timing__setup__ws`. The driver requests negative slack, sets ns and W units, and parses its own metric stage. Ten focused Python tests passed, including a real installed OpenROAD metric-stage check, make override rejection and a PDNSim log fixture; the focused runtime test and frontend TypeScript check also passed. These checks do not establish a full locked Ibex run or a 165-run production result.

## Present handoff

One real ngspice IV smoke measurement at W=1 µm and L=0.15 µm, 1.8 V and 25 °C, is recorded in `/home/duhaochen/dtco-m0-inputs/iv-native-smoke/result/metrics.json`: Idrive = 0.000502534427 A, Ioff = 2.01551945e-12 A and Cgg = 1.34963904e-15 F. Its raw data and provenance are retained alongside it. This is one device test, not a full scan or gate result.

The source packages above are real local inputs, not a completed execution manifest. Assemble and hash the actual tool, model, RTL, SDC, cell and physical inputs into the production lock only after the width list and measured baseline clock are resolved. The isolated baseline uses a provisional SDC; its routed full-cycle path measurement and constrained single-corner normalized STA check are recorded above; production locking is pending. Record each result and limitation from native job artifacts rather than from fixture or whitepaper numbers.

The fixed-layout methodology makes M0 electrical recharacterization reviewable without asserting layout equivalence. ACG M2 is responsible for geometry-matched physical cells; neither fixed-layout provenance nor file hashes establish independent LVS or LEF/GDS equivalence. Do not claim a 165-run pass, a rho pass, or median/P95 performance until the verifier has checked the completed real batch.
