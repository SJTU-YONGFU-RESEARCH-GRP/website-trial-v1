# DTCO scan native configuration

The scan is available only after a verified execution manifest, four working native stage runtimes, and a coordinator have been installed together. A missing or invalid input keeps the scan unavailable. The application does not supply default technology limits, models, cells, layouts, scores, or process conditions.

Set `EDA_DTCO_SCAN_LOCK` to the absolute path of the administrator-owned execution manifest understood by `loadScanLock`. The manifest must contain the 11-by-5 lock axes, bounds, normalized clock period and geometry variables; model, teaching-cells, Ibex RTL, SDC template, tech, LEF, GDS and RCX assets; tool paths, versions and SHA-256 hashes; and the intended supply, temperature, device and design identities. Asset paths are relative to the manifest; content is verified by SHA-256. The SDC template must contain exactly one `{{CLOCK_PERIOD_NS}}` placeholder. The loader hashes the complete manifest and asset/tool identities into its lock digest.

The early-stage configuration must itself be an `other` asset in that manifest. Its JSON object is matched exactly, independent of key order, to the `ScanEarlyConfig` passed to `createScanEarlyRuntimes`:

```json
{
  "iv": {
    "pythonToolId": "<configured-and-locked Python tool name>",
    "ngspiceToolId": "<configured-and-locked ngspice tool name>",
    "scriptPath": "<absolute path to scripts/dtco/scan_iv.py>",
    "scriptSha256": "<sha256 of that script>",
    "modelSection": null,
    "modelKind": "primitive",
    "frequencyHz": "<positive numeric measurement frequency>"
  },
  "substitute": {
    "pythonToolId": "<configured-and-locked Python tool name>",
    "scriptPath": "<absolute path to scripts/dtco/scan_substitute.py>",
    "scriptSha256": "<sha256 of that script>",
    "astRoot": "<absolute SPICE-Model-AST checkout>",
    "astFiles": {
      "pyproject.toml": "<sha256>",
      "src/spice_ast/lossless.py": "<sha256>",
      "<each other Python source under AST root>": "<sha256>"
    },
    "cells": { "INV": "<cell>", "NAND2": "<cell>", "XOR3": "<cell>" },
    "nmos": [{ "name": "<model>", "kind": "primitive" }],
    "pmos": [{ "name": "<model>", "kind": "primitive" }]
  }
}
```

The example is a schema illustration, not a valid configuration. Replace every placeholder with verified values and use a JSON number for frequency. Choose `primitive` or `subckt` from the actual model and use a section string when appropriate. Both stage tools need enabled, healthy and self-tested platform configurations, with the Python entry point set to the corresponding locked script. Tool executable hashes and the complete AST Python source set are checked again during execution.

The current IV stage accepts one locked model file and rejects transitive model includes because their closure is not yet proven. It ties source, bulk and VSS to zero, applies the locked positive supply and temperature, and measures at the explicitly configured frequency. The substitution stage accepts one standalone teaching-cell netlist, with the exact three names in the lock and explicit, disjoint NMOS/PMOS model identities. Native IV tables, deck, log, plot and metrics, and the rewritten netlist plus substitution audit, are retained as artifacts.

Characterization additionally needs an independently locked configuration defining its LibCharX installation and source hashes, model and include closure, LEF, characterization slew/load points, and each cell's pins, Boolean function and truth table. Physical execution needs a verified ORFS installation and all tool identities, ordered RTL, clock template, platform and RCX data, explicit support cell masters and activity policy, and per-point LEF/GDS with authoritative geometry provenance binding the canonical geometry-lock hash, width, length, S2 netlist hash and builder identity/hash. S3 provenance must bind the verified S2 netlist and audit to their source job/result and resulting Liberty. All files must be supplied by the operator; generic stock layouts cannot establish point-specific geometry.

`createScanNativeBootstrap` accepts the verified loaded lock, lock-bound early-stage config, repositories, and trusted server-side factories for S3 and S4. It returns adapters and coordinator preparation only if every factory succeeds; startup must register all four adapters and inject the returned coordinator runtime together. Until those factories and deployment wiring have been validated with real inputs, do not expose scan admission. Score definitions and units must also be explicitly established before reporting L1/L3 correlation; no score or complete 165-point acceptance is implied by the native fixture tests.


For automatic startup, set `EDA_DTCO_SCAN_EARLY_CONFIG`, `EDA_DTCO_SCAN_LIBCHAR_CONFIG`, and `EDA_DTCO_SCAN_IBEX_CONFIG` to the corresponding manifest-relative paths of the three `other` JSON assets. All named executable configurations must be enabled and have a current healthy probe and successful self-test. The API exposes scan admission only with its embedded worker (`EDA_EMBED_WORKER=1`); the standalone supervisor can execute configured stages but does not provide a cross-process readiness signal to the API.

An optional score policy is a separate `other` JSON asset with schema `dtco.scan.score-policy.v1`, `l1Formula: "idrive-a-per-cgg-f-v1"`, `l1Unit: "A/F"`, `l3Formula: "wns-ns-v1"`, `l3Unit: "ns"`, and `direction: "higher-is-better"`. When explicitly supplied and valid, L1 is measured Idrive divided by measured Cgg, with positive finite inputs. Its hash and complete policy accompany the score. Without the policy, no L1 score is invented.

The S3 and S4 point-layout maps must both cover every default width/length pair and reference the same physical provenance asset for each pair before startup enables the scan. Custom axes are accepted only when every requested pair has matching locked layouts; unsupported pairs are rejected before a batch is created.

The administrator tool catalog uses these fixed IDs and module bindings. Use the same IDs for tool names in the execution manifest and native configuration:

| Module | Tool IDs |
| --- | --- |
| `spice-iv-scan` | `scan-iv-helper`, `scan-iv-ngspice` |
| `cell-substitute` | `scan-substitute-helper` |
| `libcharx-lite` | `scan-libchar-python`, `scan-libchar-ngspice` |
| `ibex-flow` | `scan-ibex-python`, `scan-make`, `scan-klayout`, `scan-yosys`, `scan-openroad`, `scan-opensta` |

For the IV helper configure its Python interpreter and the `scan_iv.py` entry point; for substitution configure its Python interpreter, the absolute `scan_substitute.py` entry point and the SPICE-Model-AST checkout as root. The IV interpreter needs matplotlib in its isolated runtime environment. Configure the characterization and Ibex Python entries as raw interpreters without entry points. The catalog supplies each version-probe argument: helpers use `--help`, Python and Make use `--version`, ngspice and KLayout use `-v`, Yosys uses `-V`, and OpenROAD and OpenSTA use `-version`. Run the `scan-iv-ngspice` self-test before the IV helper self-test. The Python-only self-tests confirm the interpreter and required imports, not the complete flow.
