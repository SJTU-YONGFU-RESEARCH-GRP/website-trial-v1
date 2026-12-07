# Prepare private platform runtime configuration

`prepare_platform_runtime_config.py` prepares the staged v3 and SITE/PDN runtime configuration files without running EDA tools or activating a worker. It does not establish source authority, qualification, image compatibility or scientific validity. The operator must select a reviewed source package and its expected SHA-256. Do not substitute old diagnostic receipts for a production runtime source package.

The JSON package has exactly `schemaVersion: "acg.platform-runtime-source-package.v1"`, `staged`, and `site`. Every file reference below is `{ "path": "/canonical/file", "sha256": "<64 lowercase hex>" }`; directory values are existing canonical absolute paths. Closures are references to existing immutable JSON manifests with a nonempty `files` array, or `sources` map, of those references. The helper verifies the package hash, each manifest hash, and every file hash, rather than discovering or trusting arbitrary source files.

- `staged.metadata`: `python`, `cli`, `commandRoot`, `closureManifest`.
- `staged.dispatch`: `python`, `supervisor`, `controller`, `launcher`, `root`, `closureManifest`; the closure includes `/usr/bin/taskset`.
- `staged`: also `runRoot`, and `resourcePool`. The pool must be `acg.fresh-stage-resource-pool.v1`, one thread and CPU 11 as its sole unreserved CPU.
- `site`: `wrapper`, `openroad`, `klayout`, `fixtureSource`, `measurementSource`, `fixtureClosureManifest`, `measurementClosureManifest`, `timeoutSeconds` (1–7200). Each source must appear in its corresponding closure.

Given a fully assembled, reviewed package, use an existing empty directory owned by the operator with mode 0700:

```sh
python3 scripts/acg_cellgen/prepare_platform_runtime_config.py \
  --package /private/reviewed-source-package.json \
  --package-sha256 "$REVIEWED_PACKAGE_SHA256" \
  --output-dir /private/empty-preparation-directory
```

The command verifies references twice and creates mode-0600 `staged-worker-v3.json` and `site-pdn-runtime-v1.json`; its JSON output gives their paths and hashes. Output publication is not a transaction across both files: if interrupted, discard the incomplete private preparation directory and start with a new empty one. Existing outputs are never overwritten. The output is not enabled in any environment. Validate the resulting configuration through the existing TypeScript loaders, verify tool configuration and image availability separately, and review the live queue before normal worker startup so that deployment does not unexpectedly resume earlier experiments.

The retained `evidence/acg-research-site-pdn-producer-v1/execution-preparation-v2/execution-source-manifest-v4.json` describes a diagnostic measurement source set. It is not a complete package of the schema above: in particular it does not supply the staged metadata/dispatch, resource policy, SITE fixture closure and matching managed wrapper as one reviewed set. The preparation command rejects it instead of synthesizing the missing authority.
