# Experimental native selected-window router policy v2

`router_access_policy_v2.py` is an explicit, separate experimental consumer. It is not enabled by the runtime or UI and does not replace `router_access_policy.py` (v1). Do not enable it by default or substitute it for v1 before whole-library qualification.

V1 selects the requested count from all eligible actual APs on the full PIN metal. V2 selects only actual OpenROAD APs at the exact native-selected centers. It neither creates APs nor clips the full PIN metal in LEF. These are distinct policies; passing v1 does not establish native-window transmission.

## Supported contract

The MACRO property is `ACG_ROUTER_ACCESS_V2`, the PIN property is `ACG_ROUTER_PIN_V2`, and the encoded policy uses `v2:` with schema `acg.router-access-policy.v2`. Require `selectionMode: exact-native-centers` and one explicitly supported `geometryProfile` below.

The original `sky130-9t-origin0-m1m2-pr.v1` profile remains unchanged: height 2700 nm, master origin `[0,0]`, R0 generation, fixed grid `(xOrigin,xPitch,yOrigin,yPitch) = (230,460,170,340)` nm, count 1 or 2, and phase 0 or 1. The hashed source config must declare `tech=sky130`, `track_num=9`, the experimental contact plan, and the same count, phase and generation origin. Unsupported profiles, geometry or generation orientations fail closed. This is not a general geometry contract.

The policy binds the SHA-256 of the GDS, frozen profile, vector, native sidecar, unannotated LEF and canonical physical master geometry. The frozen profile schema is `acg.frozen-profile-inputs.v1`; every snapshot hash is verified, with exactly one source `config.json`. The vector schema is `acg.router-access-vector.v2`; it binds count, phase, fixed grid, native-sidecar hash, and each instance's exact orientation and bbox location. Unknown path fields are rejected. The sidecar is supplied explicitly by the operator, never read from an arbitrary vector path.

These are external hash bindings between existing artifacts. The producer's `acg.sky130.access-selection.v1` sidecar does not intrinsically attest the GDS or profile, and this contract does not introduce producer signatures.

Each signal pin must have exactly the requested count of distinct selected centers and windows. Sidecar top, units, integer-nm coordinates, grid indices and phase must agree. Versioned rectangles are M1 320×260 nm, VIA1 150×150 nm, and future M2 260×320 nm, centered on the selected point. Every rectangle must be inside the declared master boundary. Exact same-PIN M1 union coverage is required for the entire landing; a bounding box or another pin's metal is insufficient.

## Placement and actual AP selection

Native coordinates are R0 master-local. For master height `H` and instance bbox lower-left `(bx,by)`, R0 maps `(x,y)` to `(bx+x,by+y)`; MX maps to `(bx+x,by+H-y)`. Both window corners are transformed and normalized. OpenROAD AP orientation-class coordinates are already oriented: add the bbox once, without reflecting them again.

Each transformed center must lie on the fixed global grid and requested phase and match exactly one real active-pattern, same-PIN, met1/UP/OnGrid AP. V2 retains that AP's original ID, geometry and directions. It preserves inactive patterns and the full master geometry and rejects conflicting shared access classes. There is no fallback to another eligible full-PIN AP.

This is an exact-center policy for eligible fixed placements. An unsupported placement or transform fails closed. In particular, MX reflection of these heights at ordinary row coordinates generally moves centers off the fixed grid; MX support in the transform formula is not MX placement qualification. V2 does not move cells, legalize placements, change the grid, regenerate windows or claim access at every placement.

## Invocation and failure behavior

Use a frozen, mutually bound input set and an OpenROAD build with Python/OpenDB support. For example, from the repository root:

```sh
export ROUTER_ACCESS_ARGS='["--input","metadata.odb","--output","filtered.odb","--report","filter.json","--gds","cell.gds","--profile","profile.json","--vector","vector.json","--lef","annotated.lef","--native-access","native-access.json"]'
/path/to/openroad -no_init -exit -python scripts/acg_cellgen/router_access_policy_v2.py
```

`--native-access` is an explicit request and requires V2 annotations. Missing annotations, missing/unreadable sidecar, stale hashes, wrong vector, missing or duplicate pins/centers, phase mismatch, unsupported geometry, or access-class conflicts are errors. Legacy or mixed V1 metadata is rejected by this V2 consumer. Only genuinely no-policy/no-request inputs use byte-identical passthrough.

All trusted inputs and profile snapshots are revalidated before ODB publication and after report publication. A detected post-publication mutation removes both outputs. Keep runtime snapshots immutable throughout execution. After successful filtering, routing must run in a fresh process using `detailed_route -no_pin_access`, so a new pin-access pass cannot undo the selection.

## Tests and retained integration evidence

Run the self-contained unit tests without OpenROAD or any evidence filesystem:

```sh
python3 scripts/acg_cellgen/test_router_access_policy_v2.py
python3 scripts/acg_cellgen/test_router_access_policy.py
```

The original 15 V2 tests use [recorded.json](../test/fixtures/acg-native-window-policy/recorded.json): recorded native selections, master geometry and actual AP records, plus explicitly synthetic hash bindings and mutations. They check exact A selection `(10350,4930)` and reject the former full-PIN fallback `(9890,4930)`, wrong-PIN coverage, holes, unsupported geometry, transformed phase/grid errors, stale inputs and class conflicts. Synthetic phase/count fixtures are unit tests, not native generation, routing or physical qualification.

The separately retained real integration receipt is [acg-combined-9t-native-window-route-v2/receipt.json](/home/duhaochen/AI-Core-Workshop/evidence/acg-combined-9t-native-window-route-v2/receipt.json), SHA-256 `546c8ec5402a9e4c0b4779224f0793cecf6e07d7ac3de57c1c42022124115062`. It records one fixed R0 9T count-1/phase-0 case at bbox `(4600,3400)` nm. The consumer retained A `(10350,4930)` and Y `(6670,4250)`; fresh-process routing used those actual vias. The merged actual route passed both pinned DRC decks with zero markers and strict exact-pin LVS. Inactive APs and master geometry were preserved, with distinct signal connectivity to external pins.

That integration evidence is not a CI dependency and establishes only this fixed case. It does not establish general placement, MX, row/abutment, power-grid, whole-library or full-chip qualification, nor chip PPA. The original 9T-only promotion was byte-identical to the reviewed experimental source, SHA-256 `07a59279e685a2074fca3726ca88c48aed0e4e778cd8423c039f30b7055c33fc`.

## Separate experimental 7T selected-site profile

`geometryProfile: sky130-7t-origin0-selected-site-v1` selects a separate, restricted path: SKY130, track 7, height 2100 nm, origin `[0,0]`, count 1, phase 0. Both `experimental_sky130_contact_plan` and `experimental_sky130_local_fixed_plan` must be literal `true`. The source config access object must additionally declare `shapeMode: selected-site-v1`; its count/phase and R0 generation origin `[0,0]` must exactly match the native sidecar. The sidecar must declare the same shape mode. Other combinations fail closed; height alone never enables this profile.

The sidecar's `nativeM1Envelopes` must match the selected windows' `(net,m1LandingNm)` list exactly, including multiplicity. Both `nativeM1Envelopes` and `nativeM1Connectors` must contain typed, positive-area, 5 nm aligned rectangles inside the declared boundary and covered by that same PIN's actual M1 union. Missing or inconsistent metadata is an error. These checks establish artifact correspondence and coverage, not electrical connectivity or independent physical verification.

The first 7T scope permits **actual R0 placement only**, with the existing fixed global grid and requested phase preserved. MX and other orientations reject. Translation is accepted only when the exact transformed native centers still match actual eligible same-PIN APs on the declared grid/phase; no legalizer, regenerated PA, or full-PIN fallback is introduced. Existing artifact hashes, frozen snapshots, shared-class checks, inactive-pattern preservation and revalidation remain mandatory.

[The 7T unit fixture](../test/fixtures/acg-native-window-policy/selected-site-7t.json) records the emitted sidecar/config with sidecar SHA-256 `56475a66cba8cf1b9a726d9991c5d77c12164a17806576e9ec55c8b810f1fa27`. Five additional tests build explicitly synthetic master/AP data around it and exercise profile, config, shape, envelope, connector, count, phase, orientation and placement failures. All 20 consumer tests remain independent of external evidence files.

The native candidate's separate independent single-cell PV receipt is [access-selected-site-v1/independent-pv-v1/receipt.json](/home/duhaochen/dtco-m2-inputs/sky130-phase2/stepped-well-v1/access-selected-site-v1/independent-pv-v1/receipt.json), SHA-256 `e5916fb3572dcb1c9fd784f00e3b6a23d5e8970cfc0fce5ebbde0d028b8d6e56`. It is not a consumer routing test. Actual 7T filtering/routing verification is separate from these synthetic unit tests. This extension stays disabled by default and carries no library, general-placement or full-chip qualification.
