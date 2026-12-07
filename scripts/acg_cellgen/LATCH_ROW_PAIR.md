# Composite latch exact R0/MX pair qualification plan

This is an additive experimental geometry/PV fixture. Preserve original source GDS,
LEF, frame declaration and normalized derivative unchanged. No symmetry declaration,
parameter, wire, rail strap or technology rule is edited by this fixture.

## Frozen inputs and construction

`latch_row_pair.py` runs in KLayout embedded Python with `-rd request=...`.
The exact-key request `acg.latch-row-pair.request.v1` contains hash-bound normalized `sourceGds`, original `originalGds`,
`sourceLef`, `normalizationEvidence`, `sourceReference` and `boundary`, plus a new
absolute `outputDirectory`. GDS must be the proven zero-origin source-frame
translation. The producer proof must bind that exact normalized GDS, LEF, original
GDS, boundary, dimensions, original origin and exact inverse/mapped-layer unions.
The builder independently inverts the normalized GDS and compares every actual
shape/text/property with the original; it does not rely solely on producer booleans.
The sourceReference must be the original b3b473b2... latch source, not an arbitrary
hash-bound eighteen-card circuit.

Use two flat geometry-preserving clones of the normalized actual composite latch.
Lower copy is R0, affine `(x,y)->(x,y)`. Upper copy is MX with affine
`(x,y)->(x,2H-y)` where H is the frozen nominal height. At H=2700 nm the shared
boundary is Y=2700 nm and the upper affine displacement is (0,5400) nm. This is not
an MX translation by H. Clone only signal text D/GATE_N/Q to copy-specific names;
retain original supply names and all other text. Audit every text change, exact
per-layer clone geometry and assembled affine union, including serialization.

The reference is an explicit flat 36-MOS duplication of the unchanged original
18-MOS source. Each original model/W/L token is retained verbatim. D/GATE_N/Q and
all internal nodes are separated per copy; only VDD/VSS are common reference nodes.
The exact eight top ports are D0/GATE_N0/Q0/D1/GATE_N1/Q1/VDD/VSS. Source-card parsing
is deliberately bounded and rejects unknown syntax rather than dropping fields.

## Physical interpretation

Audit positive-area overlap of the actual met1 VDD conductor at the shared seam,
absence of VDD/VSS overlap and disjoint outer VSS metal conductors. The two outer
VSS rails are **not** physically strapped together. Common substrate/global VSS in
the pinned LVS deck does not prove metal continuity; no such claim is permitted.
A later PDN-connected fixture must prove global PG continuity with actual audited
routing. The pair scope is intended shared-VDD abutment and exact orientation only.

Independent pinned dual DRC checks must report actual marker counts. Strict source
LVS must verify exact eight-port correspondence and distinct three-signal groups,
using the same original-model identity and documented reference-parallel-device
combination as the prior single-latch proof. That normalization is not an unchanged
PDK LVS deck and must remain identified in the receipt. A zero DRC result cannot
substitute for LVS or signal separation. Preserve all failure evidence.

## Resource and independent review

Geometry serialization is separately permitted as one single-CPU KLayout job
under a 30-second hard limit, with no DRC/LVS/route/SPICE. No heavy PV launch until
quiet owner explicitly grants the exclusive native allocation. Root approved at most one ready candidate PV job, <=300 seconds,
existing 16 threads only while alone. There is one executor; independent reviewer
m0_analysis checks immutable inputs, source binding, geometry and PV reports without
duplicating the run. No SPICE or characterization jobs are part of this task.

Even a passing pair is not pin-access or native legal-placement qualification.
Only after physical transform/PV proof may a new explicitly experimental LEF add X
for separate native placement/AP tests. Keep the original LEF immutable; admit
symmetry only after exact candidate/origin/orientation and routing checks pass.

## Frozen actual geometry checkpoint

The actual fixture is recorded at
`/home/duhaochen/AI-Core-Workshop/evidence/acg-latch-r0-mx-rowpair-v1/`.
The normalized input is the immutable source-frame derivative SHA256
`963520b7b18bda047ded66a4a92aebb9a7975b93a670adff74dccf5d87561e42`.
The pair GDS SHA256 is
`c5323e61273e52b86e125e702eee9010a8ce81c4ebdf130551c24186a3b1e459`;
the 36-MOS reference SHA256 is
`74ccdb150aa4fed8f56206435c6a36aa765776757a95b192219d4c05bb1bdb13`.
`geometry/geometry.json` binds the 21-layer affine and serialization proof.
The successful geometry run took 2.456 seconds on one CPU. Seven bounded Python
tests pass. Failed attempts remain preserved alongside the successful evidence.

The independent reviewer rehashed the nine PV-plan references and compared all
36 source devices against the original eighteen-card circuit. PV readiness does
not constitute a DRC/LVS pass: consult the later execution and native reports.

## First actual PV outcome: not qualified

The single exclusive PV job completed in 18.706 seconds and released its container
and native processes. Both pinned DRC XML reports contain zero items. LVS exits
with TOOL_ERROR during `check_extraction_errors`: each hierarchical child
`latch_copy_0` and `latch_copy_1` has a VSS must-connect subnet without a pin,
with local bbox (2.71,-0.165) to (51.1,1.02) um. The extracted top has no ports;
children expose only VDD/VSS, while signal labels remain device-internal names.
No comparison, strict eight-port mapping or LVS verdict completed.

The independent reviewer confirmed both XML counts and the extraction failure.
This does not demonstrate a physical short or open, and it does not qualify MX
placement or permit X symmetry. Any flattening diagnostic must create a new
serialization derivative with independently exact world-geometry and label proof;
it must preserve this failed candidate and receive a separate native PV allocation.
