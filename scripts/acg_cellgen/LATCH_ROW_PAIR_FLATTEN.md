# Exact flattened row-pair diagnostic

The original hierarchical pair and its failed PV receipt remain immutable at
`evidence/acg-latch-r0-mx-rowpair-v1`. Both DRC decks reported zero markers,
but LVS extraction failed on child VSS must-connect nets. No LVS comparison
or eight-pin mapping completed. This does not establish a physical short/open.

The pinned deck attaches labels at lines 1656–1668, globally connects substrate
at line 1674 and invokes `connect_implicit("*")` at line 1679. A new fully flat
serialization can test the hierarchy interface without modifying this deck, rails,
labels, device geometry or the source circuit. It is a diagnostic, not a waiver.

`latch_row_pair_flatten.py` accepts only a hash-bound failed-pair receipt, GDS
and exact same 36-MOS reference. It rejects nonempty child-cell or instance
properties that flattening would silently discard. Before and after flattening,
it compares an independent recursive world-coordinate multiset of every box,
polygon, path and text, including type, layer/datatype, text orientation and shape
properties. It also compares every polygon layer by empty XOR and compares all
serialized layout records. Parent files are rehashed after execution.

Actual new evidence lives at `evidence/acg-latch-r0-mx-rowpair-flat-v1`: 1,100
world records and 21 polygon layers match exactly, output has one cell and no
instances. The single-CPU geometry job took 2.437 seconds. The flat GDS SHA256 is
`83c5f794c08d368908faeda07e7fb5419a1344b22b30d98f09233354c15b74c0`.
The reference is unchanged SHA256
`74ccdb150aa4fed8f56206435c6a36aa765776757a95b192219d4c05bb1bdb13`.

A separate independently reviewed PV plan and explicit exclusive-resource GO are
required before native DRC/LVS. Geometry parity does not grant X symmetry, native
placement, pin access, global VSS metal continuity, timing or full-flow admission.
No physical straps or rail changes are introduced.

## Actual flat diagnostic PV

The separately authorized exclusive lease7 run completed in 20.561 seconds with
exit code zero. Both pinned native DRC reports have zero items. The LVS comparison
completed and reported exact self-correspondence for D0, GATE_N0, Q0, D1, GATE_N1,
Q1, VDD and VSS, with no missing, extra or disconnected named port. The container
and all recorded native process IDs were absent after cleanup. The original
hierarchical failure remains immutable and is not replaced by this result.

This supports the exact two-copy transform and intended shared-VDD abutment under
the pinned decks, including the documented reference parallel-device combination.
Outer VSS rails remain separate metal conductors despite substrate/global LVS
connectivity. Native legal placement and pin access require separate experiments
with an explicitly new symmetry-test LEF and remain unqualified here.
