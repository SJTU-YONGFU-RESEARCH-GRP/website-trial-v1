# Experimental implant-seam overlay

This opt-in image layers the verified `wire-union-v2` image ID `sha256:34f5b06aeb0073985b15fe79649d218c1ebfaf003055c7ce7d82616138be9fe9`, without network access or a production-default change. It applies `wire-union-v2-to-implant-seam.patch` SHA-256 `10bc69d911febca9dff2641b770ff230e86a0c3f61d1af13320d73bd4b790383`, checks frozen source hashes and rebuilds and tests the native generator. The parent image recipe and ordered antecedent source patches are in `../wire-union-v2`. Build in the same rootless local Podman storage that contains the exact parent image:

```
podman build --network=none --pull=never -f Containerfile .
```

The patch was frozen from `seam-feasibility-unit140/implant-seam-snapshot`; its SHA256SUMS digest is `4a173cda115dae7d5f6f578b59c8d525cd78b362a6d7bbbe2208787cbfa2c7d4`. Native geometry also requires the frozen common 140 nm rules and separately selected 7T or 9T configuration; the image itself does not make those inputs authoritative. This experiment is not production eligible. Fresh generation, LEF, independent PV and matched-row results must be examined before drawing conclusions; earlier characterization does not transfer to changed geometry.

A separate two-copy unique-signal LVS diagnostic on the frozen source's R0/MX arrays found the two input signals shorted for both heights, despite zero geometric DRC markers. Evidence is `seam-feasibility-unit140/electrical-implant-seam/receipt.json` (SHA-256 `2f1d6fa13afce532a43ad9fdfd53fc78a3fa19ff5cd30ff5b0694c434d5a76fd`). This blocks electrical row qualification; single-cell checks do not resolve it.

Fresh image diagnostic on the shared 140 nm rules: both inverter heights pass the two selected open-PDK DRC decks and exact-pin LVS. NAND2 passes LVS but has 5 MR and 3 FEOL markers; NOR2 passes LVS but has 10 MR and 6 FEOL markers. These are failed physical checks, and no four-cell qualification is claimed.
