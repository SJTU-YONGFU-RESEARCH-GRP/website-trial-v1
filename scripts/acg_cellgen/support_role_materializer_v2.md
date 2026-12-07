# Diagnostic common-flow support materializer v2

This separately versioned foundation derives Make values from a common fixed policy, annotated selected LEF, selected Liberty and common tech LEF. It is not wired into the paired flow, does not qualify any cell or permit a research run, and never emits a CTS or antenna binding whose native consumption is unproven. Original `support_role_resolver.py` remains unchanged; `resolve_v2` is derived from it, adding an explicit required-role policy and verified signal input in the result. The output records SHA-256 hashes of the original resolver, this materializer, all inputs and the Make file. Use the same byte-identical policy on both sides.

Policy JSON is an exact object: `schemaVersion` must be `acg.support-role-policy.v2`; `requiredRoles` is a unique role list including `tie_high`, `tie_low`, `abc_driver`, `resize_buffer`, `well_tap` and `filler`; optional `cts_buffer`, `cts_inverter`, `antenna` can be declared required uniformly; `gapSites` is either null (coverage not checked) or an array of nonnegative integer gap widths in selected site units. A passed list checks only those declared gaps, never all possible row gaps. Declarations are not physical evidence. All declared roles, including optional roles, are validated and singleton ambiguity rejected.

Run with absolute paths and previously nonexistent outputs:

```
python3 support_role_materializer_v2.py --tech /locked/tech.lef --lef /selected/cells.lef --liberty /selected/cells.lib --policy /locked/policy.json --output-json /new/report.json --output-make /new/roles.mk
```

The adapter validates literal cell and pin identifiers against a conservative Make-safe ASCII subset and derives ties, ABC driver, resize input/output, tap and filler names. It rejects an API override argument. The output uses Make `override` assignments to beat ordinary platform and command-line variables when included after platform assignments. A later Make `override` can still supersede it; therefore this adapter alone cannot prevent hidden flow overrides. `verify_consumed(expected, consumed)` rejects incomplete, extra or differing values, but the caller must obtain a trusted complete independent capture at actual Make and tool consumption. No such capture is implemented here. The caller must also secure file provenance/TOCTOU, verify selected GDS masters, actual row-gap coverage, selected site/rail, pin access, CTS and antenna consumption and all physical/timing qualifications before any production integration. No flow readiness is claimed.

Focused tests use synthetic declarations plus the historical official and incomplete research diagnostic fixtures where available. `make` is invoked only on a tiny fixture and has a 15 second process timeout; it demonstrates both expected precedence and the later-override hazard. It does not launch the flow, synthesis or a simulator.
