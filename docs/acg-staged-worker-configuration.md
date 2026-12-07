# Private staged worker configuration

The stock worker accepts an optional administrator-owned staged configuration. It is disabled when both `EDA_ACG_STAGED_CONFIG_PATH` and `EDA_ACG_STAGED_CONFIG_SHA256` are unset. Setting either requires a complete valid package; invalid opt-in configuration fails worker startup.

This change installs the existing staged runtime and scientific finalizer into `WorkerSupervisor`. It does not start or restart a worker, submit a run, grant qualification, or publish diagnostic results. Existing ownership, journal fencing, cleanup, paired barriers and final scientific verification still apply.

The configuration is a UTF-8 JSON regular file, at most 1 MiB. Its path must be absolute, normalized, canonical and not a symlink. SHA-256 is checked against the same bytes parsed. Artifact references are streamed for hashing and do not inherit the JSON size limit. Protect the configuration, source closure and referenced inputs with operator filesystem permissions.

## Candidate-bound mode (v3)

For candidates prepared through the Web interface, use `schemaVersion: acg.staged-worker-config.v3`. Its exact top-level keys are `schemaVersion`, `metadata`, `dispatch`, `runRoot` and `resourcePool`. It deliberately has no global `inputs` or `submissionPlan`: each reserved candidate supplies its own qualified immutable plan. The loader binds the worker configuration path and hash to the candidate reservation. Both the API service and dedicated worker need the same configuration reference for this submission path.

This does not configure generation or SITE checks by itself. The dedicated `server/worker/main.ts` entry point also loads their separately pinned runtime configurations. The embedded worker loads the experimental generation runtime and library coordinator when both a research library recipe and an experimental catalog are configured. Before changing worker mode, inspect existing queued/running jobs: starting a worker can resume earlier requests. Do not start a long experiment merely to check deployment wiring.

The v1 schema below remains supported for administrator-fixed inputs. Version v2 additionally requires a `submissionPlan` reference and verifies that its inputs match the configured inputs. Do not copy the v1 `inputs` field into a v3 configuration; unknown fields are rejected.

## Fixed-input mode (v1)

The exact top-level schema is:

| Key | Required value |
| --- | --- |
| `schemaVersion` | `acg.staged-worker-config.v1` |
| `metadata` | `{python, pythonSha256, cli, cliSha256, commandRoot, closure}` |
| `dispatch` | `{python, supervisor, controller, launcher, closure, root}` |
| `runRoot` | Existing canonical absolute directory for fresh runs |
| `inputs` | `{common, branches}` with shared inputs below |
| `resourcePool` | Exact `{path, sha256}` reference to the private resource-pool JSON |

`metadata.python` and `metadata.cli` are canonical file paths with their corresponding hashes. Every dispatch executable/helper and each closure item is an exact `{path, sha256}` file reference. Both closures must be nonempty and have unique paths; dispatch closure includes the authenticated `/usr/bin/taskset`. `commandRoot` and dispatch `root` must be existing canonical directories. No shell command, HTTP field or environment override supplies these pins.

`inputs.common` has exactly `top`, nonempty `rtl` (ordered `.v`/`.sv` references), and these shared file references: `sdc`, `rc`, `activity`, `case`, `technologyLef`, `commonGds`, `toolchain`, `tracks`, `floorplanFixture`, `physicalSupport`. The SDC and RC files use `.sdc` and `.tcl`. `branches` has exactly `reference` and `treatment`, each with only `.lib` `liberty` and `.lef` `lef` references. Branch-specific SDC, RTL, scripts or policies are rejected. Referenced manifests retain their pinned metadata CLI validation; the loader does not claim scientific validity from file hashes.

The existing factory additionally requires a hash-bound `acg.fresh-stage-resource-pool.v1` with `threadsPerNative: 1`. After external reservations are removed, CPU 11 must be the sole available CPU. This dedicated diagnostic transport policy is unchanged by the bootstrap. A valid configuration must use the coherent reviewed runtime/toolchain closure and genuine selected-library inputs; historical mapped checkpoints are not bootstrap inputs.

Operator preparation:

1. Prepare the private directories and source-bound JSON outside the HTTP application. Use the existing reviewed metadata and dispatch pins; do not substitute a historical diagnostic request.
2. Hash the final configuration bytes and set both environment variables in the worker's private service configuration. Keep them out of browser payloads and public application settings.
3. Review the complete pinned runtime and qualification readiness before deliberately starting the worker through the normal operational procedure. This implementation does not perform that operational action.
4. To keep staged processing disabled, leave both variables unset. Partial variables are a configuration error, not an implicit fallback.

Focused host validation uses `npx vitest run test/modules/acg-staged-configured-bootstrap.test.ts test/modules/acg-staged-embedded-bootstrap.test.ts test/modules/acg-staged-production-factory.test.ts`. These tests authenticate loader behavior and wiring with a mocked factory; they run no metadata/native controller and establish no full-chip completion or scientific admission.

This bootstrap is wired to the dedicated `server/worker/main.ts` entry point and the `EDA_EMBED_WORKER=1` path in `server/index.ts` / `server/app/app.ts`. The embedded path loads and validates staged configuration only when workers are enabled. A staged configuration alone does not enable experimental generation. The embedded library path uses the same catalog runtime, workflow ownership checks and fenced library coordinator as the dedicated worker.
