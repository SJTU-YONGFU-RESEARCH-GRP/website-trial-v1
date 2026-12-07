# Experimental GDS source-frame normalization

`gds_source_frame.py` produces a new, hash-bound flat GDS derivative aligned with an explicitly declared composite LEF origin. It preserves the original GDS and does not establish library eligibility or enable a production flow.

```sh
klayout -b -r scripts/acg_cellgen/gds_source_frame.py -rd request=/absolute/request.json
```

The request has exactly these fields: `schemaVersion: "acg.gds.source-frame.request.v1"`, `diagnosticOnly: true`, five references named `sourceGds`, `compositeBoundary`, `lef`, `lefEvidence`, and `layerMap`, plus new absolute `outputGds` and `evidence` paths. Each reference contains exactly an absolute `path` and lowercase SHA-256 `sha256`. Outputs must not exist. The map must explicitly permit the external composite boundary.

The transform is `normalized = source - declared source origin`; an R0 placement then adds the actual instance origin. The supported input is one flat cell. Hierarchy, rotation, scaling, renaming, new physical boundaries, clipping, and implicit fallback are unsupported.

The derivative retains every layer, shape, PATH, text, duplicate, shape property, cell property and layout property supported by GDS serialization. It verifies the serialized derivative and the inverse transform using complete signatures. It separately compares mapped routing and cut unions against LEF PORT plus OBS and checks actual external labels against their same-pin PORT. These checks bind trusted inputs; they are not intrinsic source attestation, DRC, LVS, or qualification.

Reads are bounded to 64 MiB GDS, 16 MiB LEF and 2 MiB JSON. Inputs are regular files with nonsymlink leaves and are revalidated around publication. Existing outputs are never overwritten; failed final revalidation removes outputs created by that invocation.

```sh
python3 scripts/acg_cellgen/test_gds_source_frame.py
```

The 13 unit fixtures are synthetic, including rotated text, duplicate geometry, properties, negative bindings, hierarchy, oversize inputs and publication-time replacement. They are not native integration evidence.

Recorded actual latch evidence is under `/home/duhaochen/AI-Core-Workshop/evidence/acg-latch-source-frame-v1/receipt.json`. It binds the unchanged source GDS, original composite LEF export and normalized derivative, and proves one actual R0 OpenDB placement at a nonzero origin against a serialized GDS merge. All mapped PORT/OBS physical unions, external label ownership and all-layer shapes/text/properties agree. Placing the unnormalized source at the LEF instance origin is an explicit negative control.

This validation performs no pin access, routing, DRC, LVS, MX placement, row, PDN or full-flow qualification. Consumers must use the bound normalized derivative with the bound LEF; adding the LEF instance origin directly to the original source frame is incorrect. Production defaults remain unchanged.
