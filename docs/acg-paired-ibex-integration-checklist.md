# From retained cell evidence to paired Ibex

This is a staged integration checklist, not an admission manifest. The public paired job remains unavailable. A physical database/floorplan diagnostic can proceed before characterization is complete; its outputs must not be presented as paired timing/power results.

## Fixed comparison inputs

Reuse the actual official repeat's request at `/home/duhaochen/dtco-m2-inputs/paired-official-diagnostic-attempt4/request.json` (SHA 803de0094bcf7b8983f2bdfbad77d55000111750f7963bb58a91d6723cfc8d49) as an input-policy reference, not as a current runnable request. Its old helpers and support list predate the current integration.

The frozen baseline closure is `/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4`. Preserve its RTL/aliases, 100 ns SDC, TT/1.8 V/25 C reference Liberty, activity=0.1/duty=0.5, seed 0, utilization 30%, aspect ratio 1 and 1 µm margin. Aspect and margin are the frozen ORFS defaults in flow/scripts/variables.yaml; the utilization is explicit in inputs/config.mk. A later comparison must inventory a new immutable closure including the current common support/site/PDN helpers. Do not modify v4.

Both branches must use the same RTL, SDC, technology/RC, activity, seeds, stage policy, helper source, and area derivation algorithm. Different master sizes and site dimensions produce different core dimensions under the same frozen utilization policy. Do not reuse a small official fixed die for research composites. The proposed first checkpoint computes core area from actual LEF master dimensions plus instantiated ties, with identical site-outward rounding in both branches. Its dimensions are physical diagnostic inputs, not Liberty area/PPA metrics.

The intended first research architecture is nominal 9T, count 1, phase 0. Do not claim this vector is applied to every master until each selected master's actual producer/model/geometry provenance agrees. In particular, older measured INV/NAND libraries are reusable characterization-method examples, not measurements of newly composed FFs or a substitute for selected-source identity.

## Actual mapped basis and required interfaces

The reusable diagnostic mapping is `/home/duhaochen/dtco-m2-inputs/ibex-functional-basis-v1/{netlist.json,verification.json,receipt.json}`. It was mapped using an official Liberty subset, not the full ORFS synthesis settings; it has no formal sequential-equivalence claim. It can exercise a physical technology mapping when its explicit cell/port correspondence is retained.

| Source cell | Actual mapped count | Signal interface / behavior |
| --- | ---: | --- |
| sky130_fd_sc_hd__inv_1 | 6510 | A → Y, inversion |
| sky130_fd_sc_hd__nand2_1 | 23686 | A,B → Y, NAND |
| sky130_fd_sc_hd__dfrtp_1 | 1936 | D,CLK,RESET_B → Q; rising CLK, active-low asynchronous clear |
| sky130_fd_sc_hd__dfstp_1 | 9 | D,CLK,SET_B → Q; rising CLK, active-low asynchronous preset |
| sky130_fd_sc_hd__dlxtn_1 | 1 | D,GATE_N → Q; transparent when GATE_N=0 |

`$scopeinfo` records are metadata and are omitted. No other primitive may silently become an HD fallback. The actual JSON has 273 high constant connection occurrences, one low occurrence, and 17 constant-low top-port bits. The first checkpoint uses actual tie-high/tie-low instances, rather than electrically treating constants as power rails. Fanout repair is a later stage, not a claim about one tie driving an entire routed design.

The research FF ports are D/CLK/RN/Q and D/CLK/SN/Q respectively. Bind RESET_B→RN and SET_B→SN explicitly, including all body/PG ports; verify the selected source's polarity. A syntactic pin map and hash-bound semantic evidence reference are not a new functional-equivalence proof.

## Stage 1: offline package, then one bounded OpenDB/floorplan checkpoint

New scripts `physical_bringup_prepare.py`, `physical_bringup_native.py`, and `physical_bringup_run.py` under scripts/acg_cellgen are separate from public paired admission. The preparer consumes a hash-bound acg.physical-bringup-request.v1 request. Each branch supplies actual LEF files, an exact mapping for all five source types, explicit signal/PG correspondence, semantic evidence references, and an explicit support-role inventory. Only real ties are required at this first stage; absent CTS/buffer/tap/filler/antenna roles remain recorded for later stages.

The shared request contains the actual mapped JSON, top, SDC reference, technology LEF, one common physical policy, optional common GDS, and per-branch individual GDS source inventories. Common GDS membership is recorded as pending when not assembled; it is not a database prerequisite because this checkpoint does not load GDS. Full paired finish still requires a real shared common GDS. GDS structure-name membership checks alone do not establish exact geometry or qualification.

The preparer validates source hashes, scalar mapped ports, complete pin sets/directions, real PG pin USE, one common site per branch, master presence and dimensions, ties, and exact role keys. It reports actual per-master counts, dimensions and total LEF geometry area. Synthetic unit fixtures validate failure behavior only.

After source review and explicit owner resource GO, invoke one branch with the frozen executable and preparation/source hashes:
```sh
python3 scripts/acg_cellgen/physical_bringup_run.py \
  --preparation /ABS/preparation.json --preparation-sha256 SHA \
  --executable /ABS/openroad --executable-sha256 SHA \
  --native /ABS/physical_bringup_native.py --native-sha256 SHA \
  --branch treatment --output /ABS/new-attempt
```
The runner permits one <=120 s single-thread checkpoint and bounded group cleanup. Two serial branches fit a separately allocated <=300 s budget; no retry is implicit. It does not obtain a resource lease. The native script links an empty top and populates its real OpenDB masters/nets/ITerms/BTerms directly from the mapped JSON. No synthetic Liberty, delay, energy, capacitance, or PG wires are created. VDD/VSS are real POWER/GROUND SpecialNets; PG connection is not PG continuity. It serializes ODB/DEF after floorplan creation and stops before placement, PDN, CTS, pin access, or routing. Native API compatibility remains untested until an approved actual checkpoint.

Required first-stage work: select complete all-metal FF LEFs, bind actual INV/NAND/latch/tie abstracts and explicit mappings, then prepare a fresh package. First FF exports were withdrawn because their layer map omitted met4/met5. Do not use the withdrawn physical-abstract-preparation-v1 package as a ready abstract.

## Stage 2: placement and power integration before routing

Use the same source-driven site/rail/PDN algorithm on both branches. HD is 460×2720 nm with 480 nm M1 rails; the research representative is 30×2700 nm with 140 nm rails. Bind derived site, rail, tap and PDN commands; do not inherit PLACE_SITE=unithd or HD PDN/TAPCELL_TCL for research. Inspect actual master widths, rail overhangs, orientation/adjacency permissions, row utilization and available core area first.

Before each further bounded native stage, resolve its actual required roles. Timing-driven resize/CTS needs chosen characterized buffers/inverters; full Ibex CTS is mandatory. Tap/fill geometry and antenna repair remain actual-flow requirements when that frozen flow invokes them. Disabling an optional antenna stage requires a common frozen policy for both branches; missing masters is not a reason to silently disable mandatory CTS. Physical placement without timing optimization can be an explicitly scoped diagnostic. PG continuity, upper-metal vias/straps, signals versus PG clearance, and actual route geometry need their own observed checks. No first-floorplan output implies these checks passed. The existing PDN fixture covers only its INV/NAND context: global strap/via positions must be checked against the actual FF met2–5 signal/OBS geometry. Built-in body taps may avoid a separate diagnostic tap master only under explicit selected-master policy; no hidden HD tap is permitted.

## Stage 3: single-TT Liberty sufficient for the stated timing/power result

The table below describes unrestricted reset/set use. The separately prepared `scoped-async-operation-v1` policy instead evaluates steady-state operation with `rst_ni=1` and excludes startup. Only after the actual linked consumer proves all 1,945 selected asynchronous control pins are constant high may that scoped run omit asynchronous assertion, recovery/removal, control-pulse and asserted-state power measurements. It must retain normal CLK-to-Q, data setup/hold, clock pulse, measured input capacitance, 16 normal event energies and eight quiet-state leakage entries at the emitted coordinates. Unsupported asynchronous operation remains unavailable, never zero-valued. Both branches require the same fresh scoped policy; previous official power results cannot be reused. See `acg-scoped-async-operation-v1.md` for actual proof status.

A parser may accept missing timing or energy groups; that is not proof of valid STA or power. Missing setup/hold groups can yield unconstrained paths. Missing energy/leakage can yield incomplete power. This distinction lets physical bring-up proceed without presenting incomplete numbers as PPA.

| Selected master | Minimum timing/input data for honest mapped use | Data needed for stated power |
| --- | --- | --- |
| INV and buffer | Each functional input→output rise/fall delay and transition; input capacitance and limits | Rise/fall event internal energy and legal-state leakage |
| NAND2 | A→Y with B=1 and B→Y with A=1, both output directions, delay/transition; input capacitance | All event/state entries actually emitted, including non-output-switching events if represented; legal-state leakage |
| Reset FF | CLK↑→Q both directions; RESET_B assertion→Q; D rise/fall setup/hold to CLK↑; reset recovery/removal to CLK↑; clock high/low and reset pulse widths; relevant pin capacitances | Clock/data/reset events and leakage of the emitted legal state model |
| Set FF | Corresponding CLK↑/SET_B preset arcs, data setup/hold, set recovery/removal, clock/set pulse widths; relevant pin capacitances | Its own clock/data/set event and leakage model; reset-FF measurements cannot substitute |
| Negative latch | Transparent D→Q and GATE_N opening→Q, both output directions/delay/slew; D setup/hold rise/fall to closing GATE_N↑; high/low gate pulse widths; relevant pin capacitances | Legal latch-event energy and leakage entries actually emitted; current full event design has 12 events |
| Tie high/low | Real constant output function/PG interface and applicable load/fanout limits; no fabricated combinational delay | Measured static behavior/leakage for the chosen constant generator; no invented switching energy |
| CTS/resize/ABC support | Actual chosen buffer/inverter timing, slew, capacitance and drive limits | Corresponding internal energy and leakage if included in chip power |
| Tap/fill | Physical geometry/PG and actual role consumption, not fake timing arcs | Do not invent functional switching power; account for whatever physical model is actually represented |

Use the same independently implemented direct and LibCharX/independent path at identical actual RC/model/PVT/slew/load/threshold/event conditions for every compared emitted metric, with the existing <=5% rule. A single point may be a scoped measurement; a usable Liberty must cover the slew/load range the intended STA/CTS/resizer actually uses. Do not pad tables, copy a single value to unmeasured coordinates, or hide extrapolation. No universal extra grid size is prescribed here.

The current latch timing-only receipt at latch-pex-cut-aware-v1/timing-only-actual-v3/execution-receipt.json (037bb40d...) establishes eight delay/slew values at one slew/load coordinate. Coarse/fine simulation time steps are not extra grid points. Other setup/hold polarities and pulse constraints, event power/capacitance and complete leakage coverage remain separate work. The restored official reset-FF quiet grid (bd03d537...) belongs to that exact restored DFF and does not characterize a newly assembled research FF.

Dense PVT sweeps, additional architecture vectors, arbitrary VSS perturbations, repeated broad refinements at every point and global-placement residue sweeps are optional robustness work unless the selected library/flow explicitly claims those scopes. The current goal's <=5% paired characterization and truthful single-TT timing/power do remain required. Do not make optional sweeps new prerequisites for the first physical database diagnostic.

## Stage 4: actual public paired run

Assemble the selected branch-owned Liberty/LEF catalogs and one immutable common GDS containing both branches' exact masters. Bind the common master catalog and common support/flow/helper identity. Only Liberty and LEF differ between branches in acg.paired-ibex-plan.v1; source-derived site/PDN values must be produced by the same common policy, not unrelated branch scripts. Assemble a new observed closure/runtime config v2, with genuine candidate-bound admission evidence and the actual worker-tool health check.

The current request path is DtcoPairedIbexInput → useDtcoPairedIbex → GET /api/acg-cellgen/paired-options → authenticated/CSRF POST /api/acg-cellgen/paired-runs → pairedRepository/coordinator → pairedNativeRequests → paired_ibex.py → synth/finish. The adapter verifies branch support before the first closure audit and rechecks after mapping/finish. It requires final route/STA/power/IR artifacts. Its current qualification gate is not the physical bring-up mechanism.

The optional physical registry is still only being implemented for the exact latch package; it does not establish combined GDS membership, all masters' characterization or site/PDN. Never turn the pending inventory into an admission manifest or manually flip flags. After a real paired run, inspect native support consumption and no-HD-fallback closure, route outputs and consistent finite KPIs in the existing unified Results area. Actual post-run consumption evidence is not required before the first run: requiring that would be circular.

## Actual offline package prepared for review

`/home/duhaochen/AI-Core-Workshop/evidence/acg-ibex-physical-bringup-preparation-v1/request.json` binds the corrected physical-abstract-preparation-v2 FFs (all met1–5/via1–4), actual native INV/NAND parents, normalized latch, real research HI/LO ties and the official reference LEF. Its semantic correspondence is explicitly a structural diagnostic map, not formal equivalence or a claim that every master applies the same architecture vector. The offline preparation is ready; no OpenROAD was run. Set-cell PV remains pending and is recorded, rather than turned into admission.

Actual LEF geometry sums are reference 162,049.168 µm² and research 1,715,829.804 µm². These include 32,142 mapped instances and two actual tie instances; the official complementary tie output on each instance gets its own unused net. Actual timing/fanout repair is not claimed. The same 30% utilization/site-rounding policy derives each core only after native LEF readback. Floorplan row construction is not an R0/MX placement-legality result; instances remain unplaced and later orientation checks remain mandatory. Common GDS assembly, characterized support roles, physical PG continuity, and global FF-versus-PDN clearance remain pending.

Both actual first database/floorplan checkpoints subsequently passed: reference in 5.428 s, research in 4.776 s, each 32,144 instances and 655 BTerms. Research has 885 rows versus reference 270. The initial research attempt failed because OpenROAD derived identical dbLib names from seven candidate.lef basenames; that failure remains preserved. The corrected consumer stages hash-verified byte-identical LEFs under unique index/SHA filenames without changing masters or source files. The frozen actual result is `.../acg-ibex-physical-bringup-preparation-v1/window28-treatment-corrected-attempt1/receipt.json` SHA 3185310c3c271f96cc0c160a3b40381237d33b3d533bb5df01cd1909aacf2b00. Both native groups were verified empty. These outputs contain no Liberty and remain unplaced: no timing, physical row qualification, PG continuity or PPA follows from this milestone.


## Actual placement checkpoint (2026-11-18)

Both branches subsequently passed the same R0-only, non-timing-driven placement policy with the diamond legalizer and common physical displacement bounds 516 by 272 micrometres. Each fresh run starts from its original floorplan; the earlier official placed output is not reused. Reference elapsed 100.145 s (GPL 92.516 s, legalization 0.466 s); research elapsed 65.269 s (GPL 17.548 s, legalization 36.479 s). Independent geometry checks confirm 32,144 legal R0 instances and 655 physical signal ports per branch, preserving exact masters, net connectivity and PG identities. GPL checkpoints are explicitly not legal-placement claims.

Receipt `/home/duhaochen/AI-Core-Workshop/evidence/acg-ibex-physical-placement-preparation-v1/v5-window28-placement-receipt.json` SHA `96fe478d5680b89f50747f2afa317c928f620c2f9e29345929dc39f509b7920c`; independent cleanup SHA `5bd22258b5c5dd4c182906b568347e8030da657e4bd43122393d99d977107b4c`. Original timeout and GPL numerical warnings remain retained. This establishes physical placement only. The first follow-on reference PDN attempt failed in the OpenDB transform adapter before generating any supply geometry; it is an interface failure, not evidence that the PDN is connected or physically invalid.
