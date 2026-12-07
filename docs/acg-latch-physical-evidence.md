# Actual latch physical evidence

This package reconstructs one actual fixed 9T latch and its existing R0/MX two-copy context. It performs no DRC, LVS extraction, routing or SPICE. Native work is one read-only KLayout checker, single CPU affinity and thread environment, at most 25 seconds plus bounded owned-group cleanup within 30 seconds. Fresh explicit resource-owner GO is required.

## Trusted publication boundary

The administrator-only verification context optionally supplies physicalRegistry: {path,sha256}. The browser payload cannot supply it. The identical optional ref is passed to the authoritative Python verifier and native support gate. Candidate evidence can name a registered key but cannot select a registry or import cached PASS.

research_physical_prepare.py writes a new private directory and immutable registry only after the pinned checker reconstructs actual geometry and reads the real LVSDB. The registry binds request and witness hashes; the request key binds every artifact, checker source, executable, mounted PV driver/backend, retained image identity, profile, DRC/LVS decks and complete mounted PDK inventory. The image-internal FEOL deck is bound by immutable image ID, internal path and profile/deck hash, without inventing a host copy.

This registry is a trusted platform execution output under administrator control. It is not cryptographic execution attestation, and a party able to replace pinned administrator configuration is inside the trust boundary. Arbitrary candidate JSON with a matching key is insufficient without its exact witness/source closure being registered in the pinned platform inventory.

HTTP verification performs hashes and host-only XML/source checks, never launches KLayout. Registered geometry is reused only while the complete current input/checker closure still matches. Unsupported packages remain missing. Registry creation is an explicit offline operation and never a cache-miss side effect of an API request.

## Actual checks

Existing helper implementations are reused:
- gds_source_frame.signature, layer_regions and lef_geometry: exact source inverse, all shapes/text/properties, mapped routing/CUT union and same-name PORT labels.
- latch_row_pair.paired_reference: exact original 18-MOS to independent two-copy 36-MOS source cloning.
- latch_row_pair_flatten.world_records: reconstruct exact R0/MX pair transforms, relabel only D/GATE_N/Q, compare all-layer world records.
- pv_sky130.check_named_ports and its existing native LVSDB cross-reference mechanism: actual top pin identities and device/circuit matches.

Host checks parse both real XML item lists, actual extracted/reference MOS model/W/L multisets and source conversion; summary PASS flags are not accepted as results. The checker reads the real LVSDB through KLayout, verifies exact eight-pin identity and matching device/circuit pairs, and checks shared VDD seam overlap, distinct PORT separation and separate outer VSS geometry.

The existing reference-combine deck normalizes parallel reference devices. Global substrate VSS does not establish metal continuity. No full PDN, universal symmetry, pin-access, vth, PVT or production reliability claim follows. nominalHeightTracks=9 is the fixed package identity; geometric observations are integer DBU dimensions, source origin and transforms. Measurement producers must prove electrical vector/condition independently.

## Admission boundary

Only the exact actual latch GDS/normalized GDS/LEF/context hashes are supported initially. The reusable geometryPhysical envelope is {kind: registered-physical.v1, packages: [{master,key}]}. Every selected master must be covered. The selected LEF and common GDS must match the proven package; combined-library GDS membership needs a separate exact checker and currently remains missing. A latch witness cannot qualify a whole library, sequential timing, or site/PDN capability.

Actual revision-3 checker execution completed in 2.670 seconds with an empty owned process group. It reconstructed the geometry and read both retained zero-marker XML reports and all 36 matching LVSDB devices / eight identity port pairs. The platform registry is `/home/duhaochen/AI-Core-Workshop/evidence/acg-latch-physical-cache-v1/revision-3/attempt-1/registry.json`, SHA256 `baa427c3e0de48fe7c3e81be585e52ba4506d8876a0d8c024b0133b628752533`. The authoritative host consumer readback also completed. The preceding case-sensitive circuit-name failure remains retained under revision-2; source/extracted SPICE circuit identity is case-insensitive. This registry has not been inserted into an assembled-library admission manifest or live administrator config. Frozen prior implementation snapshots and all original physical parents remain unchanged.


The registry and admission envelope are master-independent. Producer request schema dispatch currently supports only acg.latch-physical-request.v1; later actual master producers can extend that dispatch and reuse the same master/key/coverage gate. No generic PASS is inferred for an unsupported producer. Standalone unit witness consumption for physical bringup does not require full PPA admission.
