# Restricted physical-only SKY130 support check

This validator checks a **flat**, single-top filler or two-contact tap in the
restricted 9-track support geometry used by the research flow. It reports
`PHYSICAL_ONLY`; it never reports LVS PASS, production eligibility, arbitrary
PDK device absence, DRC signoff, or row qualification. Existing strict LVS
behavior is unchanged.

The caller supplies an administrator-trusted manifest containing `role`
(`filler` or `tap`) and `gds`, `profile`, `summary` and `reports`.
Every file reference is `{"path":"/absolute/path","sha256":"..."}`;
`reports` must have exactly `sky130A_mr` and `sky130A_feol`. The profile,
DRC summary and reports must be retained from a trusted actual DRC run; a
hash alone does not authenticate a fabricated report. The summary must bind
the actual GDS hash, both pinned deck hashes, zero reported and XML markers,
and the FEOL/BEOL/OFFGRID groups. The profile must match the pinned KLayout
and deck hashes. The geometry check executes in the fixed digest-pinned
KLayout 0.30.5 image with no network.

Allowed polygon layers are boundary 81/12, nwell 64/20, p implant 94/20,
tap 65/44, licon 66/44, LI 67/20, mcon 67/44, M1 68/20 and n implant
93/44. 68/5 is reserved for exactly one VDD and one VSS text label. Any
other polygon, including active and poly, is rejected. This excludes the
supported SKY130 MOS construction within this deliberately narrow layer
contract; it is not a general-purpose extraction proof.

The checker constructs connected components across tap, licon, LI, mcon and
M1, verifies all components belong to exactly one of two distinct labelled
rails spanning the boundary, and verifies a single nwell spanning the upper
boundary. A filler must have no tap/contact/LI. A tap must have exactly one
n-implanted tap inside nwell connected to VDD and one p-implanted tap outside
nwell connected to VSS. Intersection must have positive area. Unknown layers,
ambiguous labels or disconnected metal fail closed.

Example:
`python3 support_physical.py manifest.json --podman-root /absolute/storage --podman-runroot /absolute/runroot`

`test_support_physical.py` uses the retained actual tap/filler and pinned
container, and checks modified copies with a supply short, removed licon, and
added active/poly. It requires the local retained evidence and rootless
Podman storage. This checker is standalone and is not wired to registry or
generation.
