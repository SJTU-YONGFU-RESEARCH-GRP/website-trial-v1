# Read-only retained M2 evidence

Requires Node 24+. Run from the repository:

```sh
node --import tsx scripts/verify-m2-evidence.ts /absolute/input.json
```

Input (omit selectors without actual evidence):

```json
{
  "database": "/absolute/existing.sqlite",
  "storageRoot": "/absolute/existing-storage",
  "ownerId": "actual-owner-id",
  "repeat": {"candidateId": "actual-candidate-id", "firstRunId": "actual-first-repeat-run-id"},
  "interactionId": "actual-four-coordinate-parent-id",
  "golden": {
    "receipt": {"path": "/absolute/receipt.json", "sha256": "actual-64-digit-hash"},
    "trust": {"path": "/absolute/trust.json", "sha256": "actual-64-digit-hash"}
  }
}
```

The database opens read-only with query_only and a read transaction. No migrations, recovery, storage initialization, worker, workflow submission, native checker or container is started. Current files are authenticated by the existing production repeat/final readers, including required GDS bytes, SHA and size; the comparison reports shared SDC/non-library lock and seven exact KPIs. Evidence references include actual candidate/run identities and comparison hashes. Interaction also rereads all four live repeats and compares them to the saved source-bound descriptive summary; it does not establish statistical/signoff qualification.

Golden checks stop at the initial pre-native source/report boundary using a callback that always returns false. This deliberately does not run final production rehash/Podman verification or native cross-reference checks. Both golden statuses remain NOT_EVALUATED when that boundary is reached, with preNativeReached recorded. Rejected bindings are FAIL. A retained receipt's PASS strings alone never make golden native PASS.

Exit 1 means FAIL; exit 2 means NOT_EVALUATED (including missing/pending evidence); exit 0 is reserved for all checks PASS. Because golden native is intentionally unevaluated, this version cannot return overall PASS. Empty `{}` input is a useful no-evidence check, never a qualification result.

Short host tests (fixtures, not native evidence):

```sh
node node_modules/vitest/vitest.mjs run test/modules/acg-m2-readonly-evidence.test.ts
```
