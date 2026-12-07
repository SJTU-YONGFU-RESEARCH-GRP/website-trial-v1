# Selected-branch support integration v1

This experimental adapter connects `support_role_materializer_v2.py` to
`paired_ibex.py`. It does not qualify a library or enable a paired run. Current
native admission deliberately fails closed: no reviewed verifier exists for the
complete pre-run support physical/characterization and site/PDN capability closure.
Existing public availability remains false. No native chip flow was run.

The new module derives the six base Make bindings from the hash-verified branch's exact
combined LEF and Liberty, plus the common technology LEF and role policy. It adds
`CTS_BUF_LIST` from the declared CTS buffer, clears `CTS_ARGS` (which can bypass
that list), and makes antenna stage flags explicit. Conflicting caller variables
fail. It never substitutes HD cells when a selected branch lacks a required role.
The same materializer/policy/stage configuration must be copied to both branches;
only selected LEF/Liberty inputs and consequently derived master names differ.

The trusted native request adds `supportRoleIntegration` with exact keys:

- `schemaVersion: "acg.support-integration-input.v1"`
- `technologyLef`, `rolePolicy`, `flowPolicy`: absolute `{path,sha256}` refs
- `helpers`: ordered refs to this integration module, materializer v2, resolver,
  and Make capture v1, at their installed adjacent paths

`rolePolicy` uses the existing `acg.support-role-policy.v2` schema. Ibex requires
`cts_buffer` and `cts_inverter` in addition to the six base roles.
`flowPolicy` has exactly `schemaVersion: "acg.support-flow-policy.v1"`,
`cts: "required"`, and `antenna: "required"` or
`"disabled-by-frozen-flow"`. Required antenna means a declared antenna role.
Disabled antenna is accepted only when all three corresponding skip flags are
already explicitly `1` in the immutable common Make variables. Missing masters
never authorize changing stage policy. Antenna master selection in this ORFS is
automatic, so no invented `DIODE_CELL` binding is emitted.

`prepare` verifies input/helper hashes and selected-branch closure, derives
bindings, and records `support-bindings.json`. `capture` runs trusted GNU Make
parse-only with those same command-line assignments, captures final expanded
values after all includes, and rejects hidden overrides, duplicate/missing
records, source changes and inherited Make control variables. It records
`support-capture.json`; Makefiles are executable even during parsing and must
be administrator-trusted. This is not a sandbox. The existing frozen full-flow
inventory and runtime closure are still required.

Every paired native stage is behind `require_native_qualification`; the adapter
passes derived bindings to its Make calls and repeats verification at each stage.
This gate currently always rejects. A supplied `qualified: true` or
`eligibleForFlow: true` flag has no authority.

## Remaining validator seam

Replace the closed gate only after a separately reviewed receipt verifier can
bind **pre-run** evidence to the exact common plan, policy, technology, selected
LEF/Liberty/GDS hashes and every resolved support master. That verifier must
check actual physical/function/characterization, adjacency/access, required
roles and candidate library closure, plus source-derived site/tap/PDN capability
receipts and their actual source/runtime/report identities. There is currently
no accepted complete schema for that authority; this module does not invent one.
Existing diagnostic receipts alone are insufficient.

**Post-run** consumption is separate: inspect actual inserted tie/buffer/CTS/tap/
filler/antenna masters and ports, native commands, final mapped netlist/DEF/GDS,
actual PDN application and PG connectivity against these bindings. Final stage
evidence must not inherit the parse-only report's authority. This audit is not
a circular precondition for the first independently authorized diagnostic run.
No current receipt establishes full native consumption or paired eligibility.

Tests use synthetic annotated role declarations and real GNU Make parsing,
including platform-default replacement and hidden override rejection. They are
diagnostics, not physical qualification or native chip consumption evidence.
Run:

```sh
python -m pytest -q scripts/acg_cellgen/test_support_role_integration_v1.py scripts/acg_cellgen/test_support_role_make_capture_v1.py scripts/acg_cellgen/test_support_role_materializer_v2.py scripts/acg_cellgen/test_support_role_resolver.py scripts/acg_cellgen/test_support_role_manifest.py scripts/acg_cellgen/test_support_readiness.py
```

## Common comparison binding and cancellation

Support-enabled requests require `acg.paired-native-template.v2`: its exact keys
are `schemaVersion`, `commonBindings`, `commonSupportIntegration`, and `request`.
The common support object uses the input schema above. The builder validates its
complete ordered helper closure and pinned refs, rejects extra branch options,
and requires exact equality with `request.supportRoleIntegration`. It copies
that object unchanged to treatment and validates both branches again. The whole
administrator-owned template is hash-bound by the existing runtime loader.
Legacy template v1 rejects support metadata; its missing integration is rejected
by the native driver. Existing plan-v1 assets and default admission stay unchanged.

The Make probe handles SIGTERM/SIGINT, defers cancellation across process spawn,
and kills the dedicated Make process group in `finally`. Reaping uses a one-second
timeout, with cancellation ignored only during that bounded cleanup. Harmless
Make/sleep regressions exercise both timeout and SIGTERM-to-Python cancellation;
they are not native chip execution.


## Exact branch support closure and common catalog

Support-enabled template v2 must omit `closureAudit.supportMasters`; a static HD
allowlist must never be copied into treatment. The builder binds
`commonMasterCatalog` to `plan.common.masterList` and `supportBranchBindings` to
both complete plan branch input refs, identically in both derived requests.
Conflicting supplied identities are rejected. Legacy template v1 construction
is unchanged; this does not enable its native admission.

The new catalog schema is `acg.paired-support-master-catalog.v1`, with exactly
`schemaVersion`, `commonGdsSha256`, and `branches`. `branches` has exactly
`reference` and `treatment`; each has exactly `liberty`, `lef` (the full plan
`{path,sha256}` refs), and `roles`. `roles` has every resolver role, including
explicit empty lists for absent optional roles. Each provider contains exactly
`cell`, `pin`, and `inputPin` (the latter two nullable). Unknown roles, duplicate
providers, hidden extra providers, stale branch identities and common GDS hash
mismatches fail closed. This is a semantic inventory, never qualification.

Before the first closure audit, `prepare` verifies selected inputs, derives the
entire role map, and compares it with the selected catalog branch. The private
audit projection receives exactly the sorted unique cells of that map. Any
supplied static allowlist must already match exactly; it cannot widen approval.
The source request is not mutated. The catalog is rehashed with the other inputs
before Make capture and every native stage. Tests bind distinct HD-style and
research-style names using synthetic geometry, not actual HD physical evidence.

Existing observed baseline master-list bytes are not this schema. A future
support-enabled plan needs a new immutable catalog, common union GDS and observed
runtime closure; this patch does not overwrite the frozen baseline inventory.
