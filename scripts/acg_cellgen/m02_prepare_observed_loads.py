"""Prepare dual-path characterization requests covering placement-estimated loads."""
import argparse
import csv
import hashlib
import io
import json
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path

from char_bridge import validate_input


def observed_slews(directory, checkpoint):
    hashes = json.loads((directory / "inventory.json").read_bytes())["files"]
    def checked(name):
        data = (directory / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != hashes[name]:
            raise ValueError(f"Changed slew audit artifact: {name}")
        return data
    sources = json.loads(checked("inputs.json"))["files"]
    if not any(s["path"] == checkpoint["path"] and s["sha256"] == checkpoint["sha256"] for s in sources):
        raise ValueError("Slew and load checkpoints differ")
    summary = json.loads(checked("summary.json"))
    if summary["unit"] != "ns" or not summary["unitEvidence"]["nsToPsConversionVerifiedWithinDisplayedRounding"]:
        raise ValueError("Unverified slew unit")
    values = {}
    pins = set()
    for row in csv.DictReader(io.StringIO(checked("input_slew.tsv").decode()), delimiter="\t"):
        if not row["pin"] or row["pin"] in pins:
            raise ValueError("Missing or repeated input pin")
        pins.add(row["pin"])
        samples = values.setdefault(row["master"], [])
        for edge in ("rise", "fall"):
            value = Decimal(row[edge + "_raw"])
            if row[edge + "_status"] != "OK" or not value.is_finite() or value < 0:
                raise ValueError("Invalid input slew observation")
            samples.append(value.scaleb(-9))
    if len(pins) != summary["inputPinCount"]:
        raise ValueError("Incomplete slew audit")
    return values, hashes["input_slew.tsv"]


def prepare(loads, counts, inputs, output, slew_audit=None):
    source = loads.read_bytes()
    checkpoint = json.loads(counts.read_bytes())["measured"]["3_4_place_resized"]
    bounds = {}
    drivers = set()
    rows = csv.DictReader(io.StringIO(source.decode()), delimiter="\t")
    if rows.fieldnames != ["instance", "master", "net", "load_pf"]:
        raise ValueError("Unexpected placement-load TSV columns")
    for row in rows:
        load = Decimal(row["load_pf"])
        driver = row["instance"]
        if not driver or not row["net"] or driver in drivers or not load.is_finite() or load <= 0:
            raise ValueError(f"Invalid or repeated load observation: {driver}")
        drivers.add(driver)
        master = row["master"]
        low, high, count = bounds.get(master, (load, load, 0))
        bounds[master] = min(low, load), max(high, load), count + 1
    requests = {}
    receipt = {"checkpointSha256": checkpoint["sha256"], "placementLoadsSha256": hashlib.sha256(source).hexdigest(), "cells": {}}
    slews = {}
    if slew_audit:
        slews, receipt["inputSlewSha256"] = observed_slews(slew_audit, checkpoint)
    for role in ("buf", "nand2"):
        original = (inputs / f"{role}-input.json").read_bytes()
        payload = json.loads(original)
        config = payload["scanLibcharConfig"]
        cell, = config["cells"]
        low, high, count = bounds.pop(cell["name"])
        if count != checkpoint["masters"][cell["name"]]:
            raise ValueError("Incomplete driver inventory: " + cell["name"])
        # Two significant digits, rounded outward in pF. Retain original calibration points.
        lower = low.quantize(Decimal(1).scaleb(low.adjusted()-1), rounding=ROUND_FLOOR)
        upper = high.quantize(Decimal(1).scaleb(high.adjusted()-1), rounding=ROUND_CEILING)
        config["loadFarads"] = sorted(set(config["loadFarads"] + [float(v.scaleb(-12)) for v in (lower, upper)]))
        slew_domain = {}
        if slew_audit:
            samples = sorted(slews.pop(cell["name"]))
            if len(samples) != count * len(cell["inputs"]) * 2:
                raise ValueError("Incomplete input-edge inventory")
            # The existing direct measurement requires at least 20 time steps per ramp.
            lower_s = Decimal(str(config["powerTimeStepSeconds"])) * 20
            peak = samples[-1]
            upper_s = peak.quantize(Decimal(1).scaleb(peak.adjusted()-1), rounding=ROUND_CEILING)
            config["slewSeconds"] = sorted(set(config["slewSeconds"] + [float(lower_s), float(upper_s)]))
            slew_domain = {"slewSeconds": config["slewSeconds"], "observedEdges": len(samples),
                          "zeroEdges": samples.count(0), "belowGrid": sum(v < Decimal(str(config["slewSeconds"][0])) for v in samples),
                          "aboveGrid": sum(v > Decimal(str(config["slewSeconds"][-1])) for v in samples)}
        validate_input(payload)
        raw = (json.dumps(payload, indent=2) + "\n").encode()
        requests[role] = raw
        receipt["cells"][role] = {"master": cell["name"], "observations": count,
            "observedRangePf": [str(low), str(high)], "loadFarads": config["loadFarads"],
            "sourceRequestSha256": hashlib.sha256(original).hexdigest(),
            "requestSha256": hashlib.sha256(raw).hexdigest(), **slew_domain}
    if bounds or slews:
        raise ValueError("Unexpected masters in the load observations")
    output.mkdir(parents=True, exist_ok=True)
    for role, raw in requests.items():
        dest = output / f"{role}-input.json"
        if dest.exists() and dest.read_bytes() != raw:
            raise ValueError("Existing request differs: " + str(dest))
    for role, raw in requests.items():
        (output / f"{role}-input.json").write_bytes(raw)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("loads", "counts", "inputs", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--slew-audit", type=Path, help="Verified transition-time audit for the same placement checkpoint")
    args = parser.parse_args()
    print(json.dumps(prepare(args.loads, args.counts, args.inputs, args.output, args.slew_audit), indent=2))
