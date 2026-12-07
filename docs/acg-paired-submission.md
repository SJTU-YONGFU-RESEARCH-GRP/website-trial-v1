# Paired Ibex web submission

In DTCO Input, choose **Paired Ibex research**, inspect availability and submit the administrator-pinned comparison plan. An accepted request opens the existing Results selector with reference and treatment selected side by side. The same comparison exposes cancellation while the pair is queued or running. Details remain collapsed. Missing results have no inferred PPA.

This is additive web wiring, not candidate qualification or production activation. The genuine `pairedIbexAvailability` remains unavailable for current assets. No account, service, native runtime or eligibility setting is changed by this integration.

## Read and mutation contracts

- `GET /api/acg-cellgen/paired-options`: authenticated, enabled owner with both ACG and DTCO permission. Returns `available`, actionable `reasons`, `planSha256` (or null), and research `scopeNotice`.
- `POST /api/acg-cellgen/paired-runs`: same authorization plus existing session CSRF. Exact body: `{planSha256, idempotencyKey}`. No client file paths or qualification overrides. A stale plan or unavailable admission fails before journal allocation.
- `POST /api/acg-cellgen/paired-runs/:id/cancel`: same authorization and CSRF, owner scoped, no parameters. Existing journal cancellation propagates to child jobs through their normal lifecycle.
- Existing owner-filtered paired list/detail, artifact download and preview contracts remain unchanged.

Options resolve only the existing immutable admin configuration named by `EDA_ACG_PAIRED_CONFIG_PATH` and `EDA_ACG_PAIRED_CONFIG_SHA256`. The bounded/hash-verified config references the frozen plan. Optional config v2 additionally binds `researchAdmission: {admission, python, verifier, physicalRegistry?}` and an explicit immutable `closureRoot`. The context is read only from that pinned administrator config, its Python must match the runtime interpreter, and its exact same value is passed to options and journal admission. Client-supplied admission is rejected. Config v1 without this context remains unavailable. If a future genuine qualifier admits that exact plan, options also validate the complete existing worker runtime and matching healthy paired Python tool. The worker revalidates immutable input closure through its existing coordinator/runtime/adapter. No new queue, job store or independent executor is introduced.

Submission reserves the existing `AcgPairedIbexRepository` journal; `PairedIbexCoordinator` prepares/enqueues its reference and treatment children through existing module jobs. Permission revocation is checked again around asynchronous preparation and enqueue. A previously accepted owner/key retry returns the original run even if admission subsequently becomes unavailable; a different plan under that key conflicts. Cancelled or failed pairs are not silently relaunched.

The browser coalesces pending submits and preserves an unresolved request key per owner and plan in session storage. Owner changes clear visible state immediately; generation fencing and aborted reads discard old-owner completions. Availability refresh never launches work. Refresh/loading blocks submit against the stale displayed plan.

## Validation scope

`test/modules/acg-paired-submission.test.ts` checks real unavailable admission, authentication, permission, CSRF, strict payload, stale plan, owner isolation, concurrent idempotency, child cancellation, health failure and owner revocation. A clearly test-only readiness dependency and process-free module adapter exercise the real journal/coordinator/prepare/enqueue path. They do not assert qualified production inputs or native consumption.

`test/modules/acg-paired-input.test.ts` covers unavailable rendering and unresolved owner/plan keys. `test/frontend/dtco/pairedSubmission.browser.spec.ts` uses explicitly intercepted test-only responses to exercise the real hook and DTCO page, including owner switches, retry/refresh races and the shared sibling comparison. It does not submit a native chip job.

## Remaining native admission work

A candidate-bound qualification validator must replace the current genuine denial only after its physical/characterization/support closure is proved. Both branches must use the same policy/helper identities and common catalog; branch-owned support names are derived from their verified selected library closure. The existing support materializer's pre-run qualification seam remains unavailable, not a manual boolean. Common source-derived site/PDN integration and actual post-run support/PG consumption are separate outstanding checks. A shared immutable GDS may contain a namespaced superset, but name membership alone proves neither geometry nor qualification. Current frozen runtime roots must not be rewritten to impersonate new complete inputs.
