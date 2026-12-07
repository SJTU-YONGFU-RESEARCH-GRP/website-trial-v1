"""Prepare an expanded BUF measurement from a selected library and placement audit."""
import argparse
import hashlib
import json
import math
import os
import tempfile
import re
from decimal import Decimal, ROUND_CEILING
from pathlib import Path

import char_bridge


def read_bound(ref):
    data = Path(ref["path"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != ref["sha256"]:
        raise ValueError(f"Changed input: {ref['path']}")
    return data


def prepare(inputs, audit, request):
    selected = json.loads(read_bound(inputs["bufferDomain"]["measurement"]))
    config, assets = char_bridge.validate_input(request)
    original = json.loads(selected["artifacts"]["characterizationConditionsCanonicalJson"])
    current = json.loads(char_bridge.conditions_canonical_json(config))
    export = current.get("directMeasurementExport")
    if "directMeasurementExport" not in original:
        current.pop("directMeasurementExport", None)
    if (not selected["accepted"]
            or selected["artifacts"]["extractedNetlist"] != assets["extractedNetlist"]
            or original != current):
        raise ValueError("Request does not reproduce selected BUF measurement")
    report = read_bound(audit["report"]).decode()
    cell, = config["cells"]
    pins = read_bound(audit["pins"]).decode().splitlines()
    section = report.split("resizer report_check_types -max_slew -max_cap -max_fanout -violators\n")[1]
    cap_block = section.split("max capacitance\n", 1)[1].split("====", 1)[0]
    cap_pins = re.findall(r"^(\S+)\s+[.\d-]+\s+[.\d-]+\s+[.\d-]+ \(VIOLATED\)$", cap_block, re.M)
    if (not pins or cap_pins != pins or len(set(pins)) != len(pins)
            or audit["remainingViolatingOutputPins"] != {cell["name"]: len(pins)}
            or any(not pin.endswith("/" + cell["output"]) for pin in pins)):
        raise ValueError("Reported violating pins do not match the audited buffer outputs")

    def field(name):
        values = re.findall(r"^resizer max_capacitance_check_" + name
                            + r"\n-+\n([-+\d.eE]+)$", report, re.M)
        if len(values) != 1:
            raise ValueError(f"Expected one resizer {name}")
        return Decimal(values[0])

    limit, slack = field("limit"), field("slack")
    old = config["loadFarads"]
    if (slack >= 0 or len(old) != 1 or len(audit["bufferMeasuredLoadsPf"]) != 1
            or not math.isclose(old[0]*1e12, audit["bufferMeasuredLoadsPf"][0], rel_tol=1e-8)
            or not math.isclose(float(limit), old[0]*1e12, rel_tol=1e-6)):
        raise ValueError("Placement limit and selected single-load measurement disagree")
    peak_ff = (limit - slack)*1000
    upper_ff = peak_ff.to_integral_value(rounding=ROUND_CEILING)
    # The original FO4 definition denotes a singleton grid. Keep it in provenance.
    definition = config.pop("loadDefinition")
    config["loadFarads"] = sorted(set(old + [float(upper_ff * Decimal("1e-15"))]))
    char_bridge.validate_input(request)
    return {"sourceMeasurement": inputs["bufferDomain"]["measurement"], "report": audit["report"],
            "directMeasurementExport": export, "originalLoadDefinition": definition, "estimatedWorstLoadFf": str(peak_ff),
            "loadFarads": config["loadFarads"]}


def write_json(path, value):
    data = (json.dumps(value, indent=2) + "\n").encode()
    # Publish complete candidate inputs without replacing a different prior request.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.link(pending, path)
        except FileExistsError:
            if path.read_bytes() != data:
                raise ValueError("Existing candidate input differs: " + str(path))
        finally:
            pending.unlink(missing_ok=True)
    return {"path": str(path.resolve()), "sha256": hashlib.sha256(data).hexdigest()}


def apply_grid(grid, plan):
    if "originalSlews" in plan:
        if ("loadDefinition" in grid or grid["slewSeconds"] != plan["originalSlews"]
                or grid["loadFarads"] != plan["originalLoads"]):
            raise ValueError("Source buffer axes differ from the placement audit")
        for axis in ("slewSeconds", "loadFarads"):
            values = plan[axis]
            if (values != sorted(set(values)) or not all(math.isfinite(v) and v > 0 for v in values)
                    or not set(grid[axis]) <= set(values)):
                raise ValueError("Invalid expanded buffer axis: " + axis)
            grid[axis] = values
    else:
        if (grid.pop("loadDefinition") != plan["originalLoadDefinition"]
                or grid["loadFarads"] != plan["loadFarads"][:1]):
            raise ValueError("Platform buffer template differs from anchor")
        grid["loadFarads"] = plan["loadFarads"]


def write_platform_candidate(refs_path, request, plan, directory):
    refs = json.loads(refs_path.read_text())
    catalog = json.loads(read_bound(refs["catalog"]))
    read_bound(refs["recipe"])
    spec, = request["scanLibcharConfig"]["cells"]
    cell, = [item for item in catalog["cells"] if item["master"] == spec["name"]]
    if cell["function"] != "BUF":
        raise ValueError("Selected catalog entry is not a BUF")
    config = json.loads(read_bound(cell["config"]))
    runtime = config["charRuntime"]
    template = json.loads(read_bound(runtime["bridgeTemplate"]))
    grid = template["scanLibcharConfig"]
    if grid["cells"][0]["name"] != cell["subckt"]:
        raise ValueError("Platform buffer template master differs from catalog")
    apply_grid(grid, plan)
    if any(grid[key] != request["scanLibcharConfig"][key] for key in ("slewSeconds", "loadFarads")):
        raise ValueError("Platform buffer axes differ from measured request")
    runtime["bridgeTemplate"] = write_json(directory / "platform-bridge-template.json", template)
    cell["config"] = write_json(directory / "platform-config.json", config)
    refs["catalog"] = write_json(directory / "platform-catalog.json", catalog)
    write_json(directory / "platform-refs.json", refs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("inputs", "audit", "request", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--platform-refs", type=Path, help="Prepare a distinct platform candidate catalog")
    args = parser.parse_args()
    request = json.loads(args.request.read_text())
    plan = prepare(json.loads(args.inputs.read_text()), json.loads(args.audit.read_text()), request)
    plan["originalRequest"] = {"path": str(args.request.resolve()),
                               "sha256": hashlib.sha256(args.request.read_bytes()).hexdigest()}
    args.output.mkdir(parents=True, exist_ok=False)
    for name, data in (("request", request), ("plan", plan)):
        write_json(args.output / (name + ".json"), data)
    if args.platform_refs:
        write_platform_candidate(args.platform_refs, request, plan, args.output)
