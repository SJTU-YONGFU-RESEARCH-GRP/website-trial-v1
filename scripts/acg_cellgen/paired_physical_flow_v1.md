# Common paired physical overlay (preparation only)

This opt-in prepares a shared ORFS physical policy for both library branches. It does not admit a library or enable a native run. The existing support, characterization, closure and research admission checks remain in force. No production configuration has been changed.

The retained actual placement experiment is bound by request
/home/duhaochen/AI-Core-Workshop/evidence/acg-ibex-physical-placement-preparation-v1/prepared-v5/request.json
(SHA-256 c6a5a933d2d346305e11cb0f2981890e8a2b98efefe5d30155b49fe52001d754).
Its two placements passed scoped legality; they are not CTS/PG/full-flow results. This overlay translates their common physical policy into ORFS scripts. The Tcl bridge itself has mock tests, not a native ORFS consumption result.

## Input and preparation call

Use native-template.v3 with commonPhysicalIntegration and the identical request.physicalFlowIntegration. The server builds the identical commonPhysicalIntegration into both requests; legacy v1/v2 cannot carry unbound physical overrides. The administrator template is still hash-bound by the existing runtime configuration.

The integration object has exactly:
- schemaVersion: acg.paired-physical-input.v1
- policy: absolute path/SHA-256 reference to JSON exactly equal to paired_physical_flow_v1.POLICY
- helper: reference to paired_physical_flow_v1.py
- scripts: exact references for floorplan.tcl, global_place.tcl, detail_place.tcl, cts.tcl and pdn.tcl
- pdn: acg.paired-pdn-input.v1 with exact policy, ordered helper closure and supervisor references. The policy equals PDN_POLICY in the helper; paths/hashes must match the existing native stage implementation. No applied/qualified boolean is accepted.

The source scripts must match the already inventoried private flow copy. Originals, symlinks and hardlinks to originals cannot be overwritten.

After support.prepare and before Make resolution:
    physical_report, variables = physical.prepare(
        manifest, private_flow, variables, workdir, support_report)
Before each native stage:
    physical.recheck(physical_report)

This API is ready for the runner owner. The runner callsite has not yet been enabled: the post-CTS PDN stage is still under native diagnosis. An explicit require_post_cts_pdn call rejects finish even if a report's pdnApplied boolean is changed.

## Common algorithm and branch-derived geometry

Both branches retain existing R0 rows and remove MX rows without reflecting masters. The hook requires the real selected LEF/support SITE, single-height site-aligned masters, the alternate-row gap, and a longest-first/largest-space constructive packing witness. Capacity uses current instances and actual retained row area. Density is max(native uniform lower bound, actual occupation), plus 0.10 of remaining capacity and 0.01; impossible density fails.

The site name can differ because selected master geometry differs. The policy, helper, script preimages, density formula and 516 by 272 micrometre diamond displacement limits cannot differ. Both CTS legalization calls use the same explicit diamond limits. Mirroring and DPO are disabled for this first R0 policy. Timing/routability-driven global placement and port buffering are explicitly off. CTS, repair_design and legitimate resizing remain present. No diagnostic instance count is a full-flow invariant; newly inserted masters still need branch-owned support admission.

The private overlays preserve the floorplan PDN stage's ordinary database load/write and hooks but defer its pdngen invocation. Global placement sources the capacity/density bridge. Only expected exact script preimages are accepted.

## Post-CTS handoff and final audit (not enabled)

The required order is synth -> CTS -> actual post-CTS PG -> route/finish. The current full-design PG stage has not passed. The runner callsite remains disabled and require_post_cts_pdn still rejects finish; these APIs neither run a process nor grant admission.

After actual CTS success, call prepare_handoff(physical_report, actual_cts_odb_ref, source_manifest_ref, openroad_ref, technology_ref, fresh_workdir). File references are absolute path/SHA-256 pairs. The checkpoint must be 4_cts.odb; the tool/technology must equal the shared physical input bindings. The actual source manifest must bind the checkpoint, tool, technology and complete input closure. Preparation preserves byte-identical post-cts-source.odb before any later replacement, binds the existing pdn_landing_stage_prepare_v2 output and returns acg.paired-pdn-handoff.v1. Its policy/helper closure is identical across branches; actual source geometry and derived candidates may differ.

A separately scheduled bounded caller must execute the existing stage runner. verified_handoff(handoff, execution_ref) validates retained request, invocation/thread environment, cleanup, candidate/ledger identities, exact readback union and both actual PG graphs. It does not infer signoff from a boolean. These are pinned producer observations, not intrinsic attestation of an arbitrary executable. Every continuation rehashes the closure; there is no successful-result cache.

handoff_action(handoff, current_checkpoint_ref, execution_ref=None) returns run-pdn only for the original source bytes. With verified retained execution it returns publish-candidate for unchanged source bytes, or reuse-verified-candidate for the exact candidate bytes already installed. Any other checkpoint fails, even with an identical instance count. The eventual runner must atomically publish the candidate then rehash it before routing. Preserved source snapshots keep this verification valid after replacing 4_cts.odb. No blindly repeated pdngen call is permitted.

After route and final filler/tap/repair insertion, a separately bounded OpenROAD caller may invoke audit_final_native(final_odb_ref, manifest, support_report, handoff, execution_ref). It freshly loads that exact file and derives the actual selected master inventory and PG ITerms, allowing legitimate count changes only through the existing branch-owned selected/support catalog. It extracts all special wires, regular wire segments, tech/block vias, RECT geometry, master pin/OBS geometry and seeds. Unknown wire opcodes/layers/vias fail. It recomputes the actual VDD/VSS-to-M5 graph and conservative geometry screen, rechecking input hashes afterward. It does not regenerate PG merely because the instance count changed. A failed graph/screen requires diagnosis against that actual database, not reuse of an old PASS.

The conservative screen and native stage remain diagnostic and may reject physically valid candidates; no check has been waived for the current mcon ownership failure. Graph/geometry output is not DRC, LVS, IR, whole-flow or PPA qualification. Every returned report keeps eligibility false.

## Validation scope

test_paired_physical_flow_v1.py uses clearly synthetic LEF/script fixtures, harmless Tcl DB mocks and real GNU Make parsing. It checks row removal, gap/capacity/fragmentation, density, branch sites, conflicting settings, changed hashes/preimages, original preservation and false finish flags. TypeScript request tests verify the same common policy is bound to both branches. A separate read-only check applied the pure text transformation to the actual pinned ORFS preimages; it did not execute OpenROAD.


The additional handoff tests use explicitly synthetic retained runner outputs, not native evidence. They cover stale/mutated closure, unsupported technology, failed cleanup/readback/PG reachability, exact-hash resume after checkpoint publication, dynamically inserted allowed masters versus hidden masters, miswired PG, regular route decoding and final-file mutation. The fresh-read test mocks OpenROAD and does not execute it.

## Coordinated 600-second stage revision

The current handoff binds the additive stage/preparer/runner/policy v2 and readback v2; collector/planner/graph/audit and common-site dependencies remain v1. It forwards timeout_seconds=600 explicitly to preparation, with cleanupSeconds=4 and one native thread. Both branch requests carry exactly the same policy and ordered helper closure. A legacy 180-second request or mixed v1 stage in that closure is rejected. The older frozen revision-2 receipt retains its original 180-second sources and has not been rewritten. The larger timeout follows observed generation plus readback costs; it does not imply successful PG connectivity. Native and public flow enablement remain blocked pending actual reference and research results.
