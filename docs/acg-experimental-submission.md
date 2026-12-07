# Experimental ACG cell submission

This opt-in research path does not qualify a cell library, establish site/row compatibility, or launch Ibex. Pin access and pin offset remain unavailable. An administrator may separately configure a limited SKY130 NAND2_2 9T arrangement replay using a hash-bound placement base; other topologies are unsupported. Results and native evidence remain owner-private and successful executions stay `awaiting-qualification`.

Both API and standalone worker must receive the same administrator-controlled environment:

- `EDA_ACG_EXPERIMENTAL_CATALOG_PATH`: absolute path to a frozen research catalog.
- `EDA_ACG_EXPERIMENTAL_CATALOG_SHA256`: lowercase SHA-256 of its exact bytes.
- `EDA_ACG_EXPERIMENTAL_OWNER_IDS`: comma-separated, explicitly authorized user IDs. Each user must also be enabled and have ACG access.

The catalog references immutable 7T/9T diagnostic configurations and is verified against its digest and source bindings. The six stage tools must be configured, enabled, and have a passing health/self-test record. Missing configuration, permission, or health makes options unavailable. The worker must be started with the same catalog and owner authorization as the API; changing process environment requires restarting the affected service.

`GET /api/acg-cellgen/experimental-options` reports availability. Authenticated requests with a CSRF token can `POST /api/acg-cellgen/experimental-workflows` with only `cellHeightTracks`, `nfetVth0Scale`, and a 16–128 character `idempotencyKey` containing letters, digits, underscores or hyphens. Values are limited to 7 or 9 tracks and NFET VTH0 scale 0.95, 1, or 1.05. The server constructs the rest of the identity from the pinned catalog. Reusing a key with a different frozen request is rejected.

No setting above enables general production admission; absence of the explicit catalog and owner allowlist keeps this path unavailable.

When the optional catalog `arrangement.config` reference is present, `experimental-options` lists the configured NAND2_2 capability. Submit the expanded request with `cellName: "sky130_fd_sc_hd__nand2_2"`, `cellHeightTracks: 9`, and `txArrangement: "fold"` or `"interdigit"`, alongside the existing scale and idempotency key. The server derives and validates the placement input; the native placement output must match the requested grid and source identity before arrangement is reported as applied. The configured image must support the source-identity-v2 placement contract; configuration alone does not demonstrate that it does. A routing failure remains a failure. The legacy inverter request and its unavailable arrangement control are unchanged.
