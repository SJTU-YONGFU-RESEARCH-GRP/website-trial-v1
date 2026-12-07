"""Compare offline NAND2 timing across threshold variants of one extracted layout."""
import argparse
import hashlib
import json
from pathlib import Path


def checked(ref):
    data = Path(ref["path"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != ref["sha256"]:
        raise ValueError(f"Artifact digest mismatch: {ref['path']}")
    return data


def compare(receipts):
    rows = []
    controls = None
    for path in receipts:
        receipt = json.loads(path.read_bytes())
        model = json.loads(checked(receipt["model"]))
        result = json.loads(checked(receipt["result"]))
        if not result["accepted"] or result["code"] != "PASS":
            raise ValueError(f"Measurement did not pass: {path}")
        artifacts = result["artifacts"]
        conditions = json.loads(artifacts["characterizationConditionsCanonicalJson"])
        files = model["files"]
        changed = [f["path"] for f in files if f["sourceSha256"] != f["sha256"]]
        if sorted(conditions.pop("models")) != sorted(f["sha256"] for f in files):
            raise ValueError("Measurement models differ from variant manifest")
        variables = dict(receipt["variables"])
        scale = variables.pop("vth0Scale")
        if float(model["scale"]) != scale or changed != [
            "libs.ref/sky130_fd_pr/spice/sky130_fd_pr__nfet_01v8__tt.pm3.spice"
        ] or model["parameter"] != "nominal BSIM4 vth0":
            raise ValueError("Unexpected model variation")
        physical = {}
        for key in ("gds", "extractedNetlist"):
            checked(artifacts[key])
            physical[key] = artifacts[key]["sha256"]
        common = dict(conditions=conditions, variables=variables, physical=physical,
                      modelSource=model["sourceInventorySha256"], writer=model["writerSha256"],
                      bridge=artifacts["bridgeScriptSha256"], scan=artifacts["scanLibcharScriptSha256"])
        if controls is not None and controls != common:
            raise ValueError("Geometry, model source, tools or measurement conditions differ")
        controls = common
        metrics = result["kpi_snapshot"]
        delays = {}
        for key in metrics["directMetrics"]:
            cell, arc, metric, slew, load = json.loads(key)
            if metric in ("cell_fall", "cell_rise"):
                delays[key] = {method: metrics[method][key] * 1e12
                               for method in ("directMetrics", "libcharxMetrics")}
        if not delays or (rows and delays.keys() != rows[0]["delayPs"].keys()):
            raise ValueError("Timing arcs or grid differ")
        rows.append(dict(point=receipt["point"], scale=scale, result=receipt["result"],
                         model=receipt["model"], delayPs=delays))
    if len(set(r["scale"] for r in rows)) < 2:
        raise ValueError("At least two distinct threshold scales required")
    return dict(controls=controls, measurements=sorted(rows, key=lambda r: r["scale"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path, nargs="+")
    print(json.dumps(compare(parser.parse_args().receipts), indent=2))
