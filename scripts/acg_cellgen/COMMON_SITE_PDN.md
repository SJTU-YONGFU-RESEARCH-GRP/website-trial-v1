# Common site and followpin geometry adapter (bounded diagnostic)

`common_site_pdn.py` is an additive OpenROAD/OpenDB integration slice. It does not
modify or activate the frozen paired flow, change the strict pair allowlist, certify
a library, or use stock HD support masters as a research fallback.

The identical Python algorithm reads selected OpenDB masters and derives a unique
single-height site and common horizontal PG edge-rail interface. It accepts segmented
rail coverage and preserves the actual rectangles, overhang and uncovered X intervals.
Supply names come from POWER/GROUND uses. The common policy chooses the highest
shared horizontal routing layer, intersects edge/polarity choices, and uses the
narrowest centered rail band rounded down to an even manufacturing-grid width.
It rejects a width below that layer's technology WIDTH. This is not a complete
technology DRC-rule evaluator. Opposite supply edges and aligned, zero-origin,
single-height master geometry are required. Ambiguity fails rather than choosing a
library-specific recipe. It never imports OpenROAD at module import time.

`derive_loaded_design(db, support_masters=())` derives from the actual mapped
instances plus an already resolved support-master list. A future shared flow hook
can invoke this after linking, before floorplan, and audit actual rows after it.
It does not resolve support roles itself. It must not be fed a branch-specific
master list as an additional uncontrolled input.

## Real geometry fixture

Run with the installed OpenROAD Python interpreter:

```sh
OPENROAD -python -exit /absolute/scripts/acg_cellgen/common_site_pdn.py \
  --tech /absolute/common-tech.lef --lef /absolute/selected-cell.lef \
  --liberty /absolute/selected.lib \
  --catalog /absolute/scripts/acg_cellgen/contracts/common_site_geometry_v1.json \
  --output /absolute/new-output-directory
```

Keep the adapter, technology and candidate catalog byte-identical. Only selected
Liberty/LEF differ between treatments. The catalog contains candidates from both
namespaces and filters solely by loaded-master membership; it is a **small geometry
fixture**, not a complete production cell selection policy. Liberty is hash-bound
but not parsed or used for timing; the research placeholder cannot establish any
functional or timing qualification.

The fixture links an empty common top, derives a four-row core from selected site
and master dimensions, calls native `initialize_floorplan`, checks actual row site,
height and orientations, places representative instances in R0 only, then invokes
native `pdngen` for followpins. It checks every actual row-edge stripe's supply
polarity and positive-area contact to every selected PG edge segment. It records
native rows and special-wire rectangles in `report.json` and emits `floorplan.def`.
No upper-metal strap, supply port, CTS, routing, GDS, IR or full connectivity claim
is made. A power-at-bottom interface currently fails explicitly: native followpins
ignore `-starts_with`, so the adapter does not pretend that flag reverses polarity.

Real river runs under `/home/duhaochen/dtco-m2-inputs/common-site-pdn-v1`:

| Input LEF | Derived site DBU | Followpin width / same-net pitch DBU | Row-orientation gate |
| --- | --- | --- | --- |
| installed HD merged LEF, selected inv_1 | 460 x 2720 | 480 / 5440 | X symmetry declared |
| actual cut-visibility INV LEF | 30 x 2700 | 140 / 5400 | MACRO X symmetry absent |
| actual composite latch LEF | 30 x 2700 | 140 / 5400 | MACRO X symmetry absent |

All three native floorplan/PDN fixtures complete, but **every report remains
`eligibleForFlow:false`**. Research MX rows are observed, not populated or declared
legal. `orientationUnsupportedMasters` makes this gap explicit. No X symmetry is
added to source LEFs. Row origins are derived and recorded; arbitrary-origin
pin-access witnesses and row abutment remain separate unresolved qualification.

The composite latch LEF is the exact file in
`/home/duhaochen/AI-Core-Workshop/evidence/acg-latch-composite-lef-v1/candidate.lef`.
Its original GDS source frame is (1890,3400) nm. This geometry fixture reads only the
local LEF frame and does **not** align or instantiate that raw GDS. A separately
verified normalization derivative is required for subsequent GDS integration.

## Verification and remaining integration

`python3 -m unittest -v test_common_site_pdn` from this directory covers segmented
rails, derived HD-like dimensions, missing/ambiguous supplies, mixed sites,
technology minimum width, polarity mismatch and unsupported geometry.

Before any small paired physical circuit, complete support-role resolution,
qualified row transforms/abutment/access, PG connectivity and full technology checks;
then install one identical hook/PDN policy in a newly reviewed flow snapshot.
Bind native output provenance and final master/stream closure. The existing frozen
`paired-common-closure-v4` is not changed by this implementation.

## Exact next placement-eligibility check

Do not add MACRO X symmetry merely to satisfy the row checker. Bind each placement
witness to the exact master GDS/LEF hashes, source-frame normalization, technology,
row origin and orientation. For each permitted R0/MX transform, verify that:

1. The native instance transform produces the intended boundary box and maps every
   PG edge segment onto the correct native row stripe with positive-area overlap;
   opposite supplies stay separate, and actual abutment wells/rails remain legal.
2. Native legalization/check_placement accepts the exact instance and declared
   symmetry. For research cells, this gate is currently unresolved.
3. A generator-bound, transformed same-pin access witness matches real OpenROAD APs
   at that origin/track residue; R0 origin-zero evidence cannot authorize another
   row or MX. Recheck the composite latch's internal wiring after reflection.
4. Independent dual-deck DRC and exact-pin LVS pass the actual transformed and
   heterogeneous-neighbor geometry. Parent INV/NAND R0/MX evidence cannot substitute
   for the composite latch or its changed source revision.

Only after these witnesses exist can an explicit reviewed LEF symmetry declaration
and a newly frozen common placement policy be considered. Current fixture receipts
retain `allRowOrientationsDeclaredByMasters:false` for both research masters.

Native receipt: `/home/duhaochen/dtco-m2-inputs/common-site-pdn-v1/receipt.json`.
Reproducer `run-fixtures.py`, three native logs, per-case reports and DEFs are adjacent.
The receipt compares hashes of common inputs and records exact native commands;
it is not an admitted paired-Ibex execution receipt.
