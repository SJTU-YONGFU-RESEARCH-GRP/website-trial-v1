#!/usr/bin/env python3
"""LATCH_N characterization producer (declared measurement assembly).

The platform's transparent-latch class has no native MR generation and no LibCharX latch
flow. This producer integrates the existing REAL latch measurement kernels into one
versioned, configurable step:

* every input is an explicit ``{path, sha256}`` reference (contract, capacitance, timing,
  setup/hold, tested high-pulse, six leakage states, area evidence, extracted RC, netlist,
  GDS, LEF);
* the producer first authenticates every referenced artifact by hash, then builds the
  request document that ``sequential_latch_promotion_v1.assemble`` consumes and writes the
  scoped diagnostic Liberty, the actual-record result document and a manifest binding the
  produced bytes to the inputs;
* the tested high-pulse observation is censored (not a measured limit) and the result keeps
  that limitation explicit; nothing here establishes qualification, Ibex or PPA.

CLI: ``latch_producer.py --input request.json --output NEW_DIR`` (the output directory must
not exist). This is intentionally a declared assembly of real measurements, not a new
measurement run; the wire schema records the measurement provenance so an admission step can
distinguish it from freshly measured combinational/sequential producers.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))

import sequential_latch_promotion_v1 as producer  # noqa: E402  (real latch record assembly)


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ref(path: str) -> dict:
    return {"path": path, "sha256": sha(Path(path))}


def verify(value) -> None:
    if isinstance(value, dict):
        if set(value) == {"path", "sha256"}:
            path = Path(value["path"])
            if not path.is_file() or sha(path) != value["sha256"]:
                raise SystemExit(f"input differs: {path}")
            return
        for item in value.values():
            verify(item)
    elif isinstance(value, list):
        for item in value:
            verify(item)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    request = json.loads(Path(args.input).read_text())
    if request.get("schemaVersion") != "acg.latch-producer-request.v1":
        raise SystemExit("invalid request schema")
    out = Path(args.output)
    if out.exists():
        raise SystemExit("output directory must not exist")
    verify(request)
    assembly = {
        "contract": request["contract"],
        "capacitanceRequest": request["capacitanceRequest"],
        "capacitanceResult": request["capacitanceResult"],
        "timing": request["timing"],
        "constraints": request["constraints"],
        "testedHighPulse": request["testedHighPulse"],
        "leakage": request["leakage"],
        "cellName": request["cellName"],
        "areaUm2": request["areaUm2"],
        "areaEvidence": request["areaEvidence"],
    }
    if 'measuredHighPulse' in request:
        assembly = request
    result = producer.assemble(assembly)
    if result.get("status") != "SCOPED_DIAGNOSTIC_LIBERTY_READY":
        raise SystemExit(f"latch assembly did not complete: {result.get('status')}")
    if result.get("missing"):
        raise SystemExit(f"latch assembly missing records: {result['missing']}")
    liberty = result.get("liberty")
    if not isinstance(liberty, str) or not liberty.strip():
        raise SystemExit("latch assembly produced no Liberty")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.mkdir()
    (out / "result.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    (out / "candidate.lib").write_text(liberty)
    manifest = {
        "schemaVersion": "acg.latch-producer-manifest.v1",
        "cellName": request["cellName"],
        "charCategory": "transparent-latch",
        "producer": ref(str(Path(__file__).resolve())),
        "inputRequest": ref(args.input),
        "measurementSources": {
            key: assembly[key] for key in (
                "capacitanceRequest", "capacitanceResult", "timing", "constraints", "testedHighPulse", "leakage", "areaEvidence")
        },
        "extraction": {"extractedNetlist": request["extractedNetlist"], "extractionEvidence": request["extractionEvidence"]},
        "layout": {"netlist": request["netlist"], "gds": request["gds"], "lef": request["lef"]},
        "outputs": {
            "result": ref(str(out / "result.json")),
            "liberty": ref(str(out / "candidate.lib")),
        },
        "recordCount": len(result.get("records") or {}),
        "limitations": [
            "Declared assembly of real latch measurements; no new measurement run.",
            "Scoped diagnostic Liberty only; setup/hold and pulse observations carry their recorded bracket/censoring policies.",
            "The high-pulse threshold is censored at the tested value, not measured as a limit.",
            "Not qualification, not Ibex, not PPA, not foundry signoff.",
        ],
    }
    if "measuredHighPulse" in request:
        manifest["measurementSources"]["measuredHighPulse"] = request["measuredHighPulse"]
        manifest["limitations"][2] = "High-pulse limit measured at the declared operating point."
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"status": "LATCH_PRODUCER_READY", "records": manifest["recordCount"],
                      "libertySha256": manifest["outputs"]["liberty"]["sha256"],
                      "manifest": ref(str(out / "manifest.json"))}, sort_keys=True))


if __name__ == "__main__":
    main()
