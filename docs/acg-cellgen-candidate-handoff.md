# ACG candidate handoff to paired Ibex

This is an implementation handoff and integration checklist, not a claim of completed candidate qualification.
The current workflow produces single-cell diagnostic artifacts; a completed workflow does not
by itself authorize a library, paired flow, or PPA result.

Implemented host-only preparation (2026-11-19): `candidateWorkflowInputs.ts` resolves owned completed
workflow artifacts, `candidateAssembly.ts` assembles compatible Liberty/LEF masters, and
`candidatePlanBuilder.ts` constructs and reloads immutable derived plans through a committed
manifest. `candidateRoutes.ts`, `candidateRepository.ts` and `candidateCoordinator.ts`
connect owner-scoped HTTP preparation to durable jobs and the real GDS/library/plan chain.
WorkerSupervisor polls under its exclusive generation fence and aborts on stop/fence loss.
Qualification jobs, per-run paired worker loading, candidate-specific HTTP submission
and the Results launch action are connected in source. `candidatePairedRoutes.ts` exposes
owner-scoped GET paired-options and POST paired-runs; POST accepts only an idempotency
key and rechecks the frozen candidate qualification through the real reservation path.
The Results action selects both returned branches. Focused route/UI tests cover this
handoff, but do not prove live deployment or native paired-Ibex completion. Both API
and worker use the same administrator-pinned `EDA_ACG_STAGED_CONFIG_PATH/SHA256` v3 config.

## Admission compatibility findings (2026-11-19)

The assembly `masters.json` array is only an inventory. The authoritative verifier
expects `acg.paired-support-master-catalog.v1`, binding common GDS, both selected
Liberty/LEF pairs and roles derived by the existing support-role materializer.
Qualification packaging must generate this catalog before freezing its final plan.

The measured-characterization verifier now accepts platform-backed workflow records,
recomputes the 5% comparison, checks selected-library coverage and binds treatment
variables and installed parser sources (33 Python and five TypeScript checks pass).
Geometry now has a workflow-backed registry builder and parser. Published artifacts
are resolved through the owner-scoped workflow, and actual retained LEF/GDS/PV outputs
are checked. Official reference records verify unchanged source content and actual
nominal conditions; they do not claim new measurements. Only unchanged official masters
may inherit those records into the treatment library; generated/replaced masters still
require their workflow PV and characterization. The final reference-rebinding fixture
passes four tests, including changed source bytes and nonzero DRC XML markers.
SITE/PDN has a managed R0 producer; its child-queue waiting, cancellation and admission
integration are being completed. Old latch-specific evidence is not required to construct
new workflow geometry records.
Configuration alone cannot make arbitrary candidates admissible. Generalized producer
validation is required, retaining the M2 whitepaper's hard PV gate and extracted
characterization with the 5% comparison gate. Research execution must stay distinct
from universal process/reliability claims. Fixed experimental receipts or diagnostic
success flags cannot replace these checks; this is an implementation gap, not a reason
to launch more manual experiments.

## Validation scope and known control limits

The delivery focus is automated handoff, parameter propagation, isolated task inputs,
recoverable failures and result collection. Short contract and integration tests validate
these paths; they do not establish successful native Ibex execution or repeatable PPA.
Do not launch manual characterization campaigns to compensate for missing workflow code.

The default generation path reports pin access, pin phase, arrangement and threshold
scaling as unapplied geometry controls. An optional administrator-configured NAND2_2
9T path now passes fold/interdigit placement replay into native generation and removes
arrangement from that list only after matching the output grid and source_identity_v2.
Older images without that output contract cannot validate this path. A requested vector
or identity.controls value alone does not establish a geometry change. The downstream
model-variant stage separately proves threshold changes used by characterization;
vth0 is not a layout-generation control.
The present combinational truth-table characterizer also cannot establish sequential
setup/hold or pulse-width coverage. These limitations must remain visible until the
corresponding producers and short regression tests demonstrate support.

## Existing entry points

- `server/modules/acgCellgen/workflowRepository.ts` records the ordered generate,
  model-variant, LEF, PV, and char-bridge stages. `finish` verifies the actual
  producer and required owner-scoped artifacts; completion ends in
  `awaiting-qualification`. `coordinator.ts` prepares and verifies stages under
  the worker fence.
- `lefRuntime.ts`, `pvRuntime.ts`, and `charRuntime.ts` produce bound diagnostic
  evidence. Their outputs do not themselves establish library eligibility; LEF
  site compatibility and the complete qualification remain separate checks.
- `pairedPlan.ts` loads and rehashes an `acg.paired-ibex-plan.v1`. Its `common`
  fields are file references for `rtl`, `sdc`, `toolchain`, `flow`,
  `technology`, `gds`, `masterList`, and `activity`; each branch contains
  exactly `liberty` and `lef` references. A reference is a canonical absolute
  path and SHA-256, verified by the server.
- `stagedSubmissionPlan.ts` loads `acg.staged-submission-plan.v1`:
  `{schemaVersion, qualificationPlan, inputs}`. `inputs.common` contains
  `rtl[]`, `top`, `sdc`, `rc`, `activity`, `case`, `technologyLef`,
  `commonGds`, `toolchain`, `tracks`, `floorplanFixture`, and
  `physicalSupport`; both `inputs.branches` contain exactly `liberty` and
  `lef`. Branch references must match the qualification plan, as must
  SDC, common GDS, activity and toolchain. All referenced assets are rehashed.
- `researchAdmission.ts` invokes the pinned authoritative verifier with the
  qualification plan, admission evidence, Python and verifier references, plus
  the optional physical registry. The eight branch/capability checks must all
  pass; a single-cell diagnostic is not a substitute.
- `stagedPlatformClient.ts` invokes the existing `create_recipe` command from
  common and branch inputs; the staged initializer records the recipe and common
  lock for the run. Reuse this path instead of inventing a new flow format.
- `scripts/acg_cellgen/common_gds_assembly.py` can assemble a checked common GDS
  superset. Its evidence explicitly covers geometry assembly only; it does not
  qualify the library or establish physical support roles.

## Remaining qualification and execution handoff

Candidate preparation now assembles verified cell outputs and freezes derived plans,
but does not collect complete qualification evidence or enroll the result for execution. The selected merged Liberty and
LEF must cover the actual required masters and support roles, not only the new
cell. The common GDS and master catalog must describe the resulting package;
assembly must retain source provenance and reject missing or conflicting masters.
Do not infer that an existing specialized model-assembly helper is a general
library assembler.

Currently `pairedSubmissionRoutes.ts` selects an administrator-pinned submission
plan and checks it against the pinned worker configuration and admission context.
`stagedConfiguredBootstrap.ts` and `stagedProductionFactory.ts` likewise bind
one configured plan and its exact inputs. Merely accepting a different plan hash
from the UI cannot cause the existing worker to execute that candidate safely.

## Proposed implementation

1. Add a server-owned package assembly stage or service. Accept owner-scoped
   workflow and candidate identifiers, never client filesystem paths. Resolve
   completed producer artifacts through the existing repository and storage
   checks, rehash them, and combine them with an administrator-pinned baseline,
   technology and support-master catalog. Produce immutable branch Liberty/LEF,
   common GDS, master catalog and source/assembly manifests. Keep missing or
   conflicting inputs explicit.
2. Assemble candidate-specific admission evidence and run the existing
   `verifyResearchAdmission` against the actual qualification plan. Keep the
   candidate pending with actionable missing checks until all required evidence
   passes; do not convert diagnostic or GDS-assembly success into qualification.
3. Construct and freeze the qualification plan and staged submission plan using
   the existing schemas. Resolve shared RTL, SDC, RC, activity, technology,
   toolchain, physical support, case and floorplan inputs from a server-owned
   template. Reuse `loadPairedIbexPlan` and `loadStagedSubmissionPlan` before
   saving the owner-to-plan binding.
4. Extend submission and worker initialization to read the frozen plan bound to
   the owner and reserved run. Keep administrator-controlled metadata, dispatch,
   executable closure and resource pool separate from candidate data. Validate
   the same binding again on resume and finalization. Invoke the existing staged
   recipe initializer to create the common lock; do not rewrite the paired
   execution pipeline.
   Per-run integration decision: retain the administrator configuration as the fixed
   trust root for metadata, dispatch, run root and resource pool. Store each candidate's
   staged-plan reference in the owner/run binding; do not rewrite the global config.
   `reserveStaged` must atomically bind the run, controller job and enrollment after
   existing plan/admission validation. `stagedProductionFactory` must construct its
   initializer from that run's verified inputs, and both runtime and finalizer must
   validate the same plan and operator-config digests. Changing only the HTTP request
   or factory is insufficient: bootstrap and repository currently enforce the single
   global plan. Preserve controlled cleanup/cancellation when configuration changes
   prevent new dispatch or publication.
5. Offer the owner a candidate selection and its readiness/missing checks. Submit
   an opaque candidate ID, plan hash and idempotency key; never accept a client
   path or qualification flag as authority.

Preserve asset rehashing, ownership and authorization checks, immutable run and
configuration bindings, the qualification verifier, the common-input and
branch-difference constraints, and the worker's fencing and cleanup rules.
Identical shared controls must remain bound to both branches; library and LEF
differences are not permission to alter SDC, RC, or other common inputs.

## Focused verification

- Two owners cannot select or submit each other's workflows, candidates, or plans.
- Missing masters, conflicting assembly inputs, altered artifacts, wrong hashes,
  and incomplete or changed qualification evidence fail closed with useful status.
- The staged and qualification plans reject a branch mismatch or a changed common
  SDC/GDS/activity/toolchain; the recipe records one shared lock for the pair.
- Duplicate submission is idempotent; after restart the worker resumes only the
  original frozen owner/run/plan/config binding and rejects substituted inputs.
- A diagnostic-only cell, GDS assembly, or unfinished admission cannot enable
  paired submission or create a qualified/PPA result.

## Candidate preparation configuration and API

Set `EDA_ACG_CANDIDATE_CONFIG_PATH` and `EDA_ACG_CANDIDATE_CONFIG_SHA256` to an
administrator-owned immutable JSON reference. Routes capture this reference at registration;
reserved jobs retain the exact reference and verified workflow selection. Configuration schema:

```json
{"schemaVersion":"acg.candidate-config.v1","templates":[{"id":"research","label":"Research candidate","profile":"sky130-legacy","template":{"path":"/admin/staged.json","sha256":"<64 hex>"},"baseline":{"liberty":{"path":"/admin/base.lib","sha256":"<64 hex>"},"lef":{"path":"/admin/base.lef","sha256":"<64 hex>"}},"requiredMasters":["cell"],"expectedSite":"unithd","nativeProfiles":{},"gds":null}]}
```

Baseline must equal the staged template's treatment branch. `nativeProfiles` maps approved
profile hashes to canonical file references. Optional `gds` contains hash-bound `python`,
`sources` (the five fixed assembly helpers), `baselineGds`, and `timeoutMs` (1000–120000).
No such paths are accepted from HTTP. Conflicting same-name GDS structures are unsupported;
an administrator must provide a compatible baseline. Missing GDS configuration gives an
actionable pending result rather than a fabricated file.

Owners with both ACG and DTCO access use GET `candidate-options`, GET/POST `candidates`,
GET `candidates/:id`, and POST `candidates/:id/cancel` or `:id/retry`, under
`/api/acg-cellgen/`. POST requires CSRF. Create accepts only templateId, workflowIds and
idempotencyKey; retry only idempotencyKey; cancel no parameters. Retry creates one immutable
child linked by retryOf and can use refreshed administrator configuration. Replaying its key
returns that same child. Existing pending/failed attempts and their frozen snapshots remain.
Options should be fetched on mount/manual refresh, not on each progress poll.

Only the committed manifest is readiness for a constructed package. Construction always
returns eligibleForFlow=false and qualification=NOT_EVALUATED; it cannot submit a paired run.
Recovery uses exclusive worker generation plus PID/boot/start-bound stale-lock checks; it
neither terminates nor claims cleanup of orphaned GDS subprocesses. Cancellation and fence
loss prevent subsequent publication/terminal success through synchronous ownership guards.

## Persisted candidate qualification checks

Constructed candidates are checked once automatically by the existing worker. GET
`candidates/:id/qualification` only returns saved checks. POST to that path accepts
`{idempotencyKey}` and queues one owner-scoped check; POST
`candidates/:id/qualification/:checkId/cancel` accepts an empty body. Writes require CSRF.
Missing configuration is saved as eight actionable missing checks rather than repeatedly
running a verifier. A new explicit check key permits a new attempt; existing snapshots remain.

A template may include `qualification` with hash-bound `python`, `sources`, `policies`,
`scope`, `evidence`, `physicalRegistry`, and optional `characterizationRegistry`. Sources are
ordered: candidate_support_catalog.py, research_admission.py, support_role_materializer_v2.py,
support_role_resolver.py, research_physical_registry.py, at their fixed repository paths.
Policies contain technologyLef, rolePolicy and flowPolicy refs; scope contains exactly
condition and placement. Evidence is an administrator-owned reference containing reference
and treatment capability maps. Neither expected results nor registry authority come from HTTP.

The worker uses the real support-role parser to replace the assembly's diagnostic master
array with an `acg.paired-support-master-catalog.v1` catalog bound to both selected libraries
and common GDS. It publishes a separate catalog-bound candidate plan and immutable admission
package. Status reports all eight reference/treatment × capability checks; availability
requires the exact complete set to pass. Missing evidence and unsupported parsers remain
explicit. Per-run resolution revalidates this package and verifier result before returning
server-owned plan refs. Construction alone continues to grant no qualification.

Common GDS preserves the official reference GDS from the frozen template qualification plan;
configured baselineGds is the treatment baseline. Add/replace operations and the official
reference master set are parsed server-side. Conflicting same-name reference geometry fails
closed. Normal routed generation includes its generation-verification artifact; the workflow
resolver authenticates that same computed job/result/artifact chain and hard gate. Reported
unappliedControls remain visible and are never treated as applied merely because the requested
identity includes them.

### Automatic workflow characterization registry

Optional `qualification.workflowCharacterization` contains administrator-pinned
`parserSources: {measuredCharacterization, bridge, scanLibchar}`, `processCorner` and
`modelSection`. The three sources must be the installed fixed parsers. With this authority,
the qualification worker re-resolves the frozen owned workflows and constructs the registry
from their actual published six-role characterization outputs, model-file closure, source
conditions and RC extraction evidence. It invokes the authoritative measured-characterization
parser; accepted report flags alone cannot pass the check. The selected merged Liberty is
bound to every record. No user supplies source paths, expected metrics or a PASS result.

An optional administrator `characterizationRegistry` supplies existing baseline records.
Only records bound to the template treatment baseline, with unchanged parsed cell bodies and
library context and the same condition, are inherited into the final treatment library.
New workflow masters replace their baseline record authority. Original records remain intact;
reference evidence is never synthesized from treatment records. Uncovered masters, absent
official provenance and unapplied controls stay explicit missing/limited states. Entry/exit
artifact hashes and workflow ownership/result bindings are rechecked before saving checks.

Official reference libraries need no artificial regeneration or complete-library dual
remeasurement. An administrator-pinned `official-library-provenance.v1` record binds
provider/version/upstream commit, source inventory, source Liberty bytes and the actual
nominal voltage/temperature. Its proof explicitly reports `measurementPerformed:false`;
it does not waive generated/replaced treatment-cell characterization or physical gates.
The optional fixed `parserSources.officialLibrary` authenticates the installed source
verifier; an automatically extended registry preserves its original `officialBaselines`.

### Managed SITE/PG qualification children

Optional `qualification.sitePdnRuntime` binds an administrator-owned
`acg.site-pdn-runtime.v1` configuration by path and SHA256. `sitePdnSources` must
bind the installed `scoped`, `geometry` and `common` parsers. The existing worker
registers the `acg-site-pdn` module and runs fixture then measurement children for
both branches through normal module queues; client requests cannot supply tools,
physical inputs or passing results. Successful child job/result/artifact identities
are verified before constructing each branch registry and invoking admission.

This implementation supports the explicitly fixed R0, two-row-pitch,
continuous-followpin policy. Other scope orientations fail closed. It checks
selected-master geometry/PG under that scope, not historical body-contact distance
or foundry signoff. Missing operator tools/configuration or evidence cannot pass.
Parent cancellation, worker stop and fence loss request cancellation through the
existing runner; interrupted children terminate the qualification wait. Exclusive
worker recovery cancels old queued children before retrying under a new claim.
Previously successful children are verified instead of enqueued again. No native
experiment or service restart is performed by the development tests.
