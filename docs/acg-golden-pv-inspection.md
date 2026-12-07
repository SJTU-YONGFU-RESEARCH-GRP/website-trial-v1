# Read-only golden PV checker inspection

`GET /api/acg-cellgen/golden-pv` is a research checker regression on three official controls. It is separate from generated-candidate qualification and always reports `eligibleForCandidateQualification:false`. It neither starts a cell-generation workflow nor changes native control availability.

The route uses the existing ACG read authorization guard. Clients cannot supply evidence paths. With missing configuration, unavailable tools, changed hashes, incomplete controls, or failed independent checks, it returns `available:false`, an explanation, and no passing cells. Filesystem paths and raw process errors are not exposed.

An administrator may configure four environment values on a validation server:

- `EDA_ACG_GOLDEN_PV_RECEIPT_PATH`: absolute canonical path to the final `acg.pv.pin-bindings-evidence.v1` inventory receipt.
- `EDA_ACG_GOLDEN_PV_RECEIPT_SHA256`: exact receipt hash.
- `EDA_ACG_GOLDEN_PV_TRUST_PATH`: absolute canonical path to an independently reviewed `acg.pv.regression-trust.v1` trust manifest.
- `EDA_ACG_GOLDEN_PV_TRUST_SHA256`: exact trust-manifest hash.

The trust manifest pins `imageId`, `imageDigest`, `driver:{path,sha256}`, `podman:{path,sha256}`, canonical `evidenceRoot`, rootless container `storageRoot`, `runRoot`, `xdgRuntimeDir`, and exactly three `cases`. Each case pins its receipt key, exact official cell name, exact ordered `expectedPorts`, `gdsSha256`, `referenceSha256`, `extractedSha256`, and `sourceHashes:{drcMr,drcFeol,lvsDeck}`. Trust values must be reviewed independently; computing a new hash does not itself establish authenticity.

Verification checks receipt and source identities, all report hashes and DRC deck coverage, then independently imports the pinned strengthened driver in the pinned read-only image. It rechecks actual normalized/reference and extracted netlists, exact LVSDB pin cross-reference, and both native DRC XML marker counts. All retained files are rehashed after checking. Concurrent identical configuration reads share only the in-flight verification; completed success is not cached. The frontend fetches on mount and explicit Refresh Results, without polling the checker.

The isolated validation used inventory receipt `5f9f98845d5e19d6ebbec4f7784a6913fb6179c0eb846323f95911e27b7b0022` and driver `0b987829a5cebe7e345019a2a36a104313f82f83f1d548ed2d9c224e9b4b388a`. Real independent verifier output is retained at `/home/duhaochen/AI-Core-Workshop/evidence/acg-pv-pin-bindings/ui-verifier-result.json`. This documentation does not configure the production server or qualify generated cells.
