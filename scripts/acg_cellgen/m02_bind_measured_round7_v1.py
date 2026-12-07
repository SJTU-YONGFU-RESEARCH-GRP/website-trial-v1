#!/usr/bin/env python3
"""Rebind accepted round7 tables for a diagnostic full-Ibex comparison.

The output limits bound the measured table domain; they are NOT characterized
physical maximum ratings. This does not grant flow/signoff eligibility.
"""
import argparse
from decimal import Decimal
import hashlib
import json
import re
from pathlib import Path
from repair_resize_semantics_v1 import (library_cells, validate_liberty_structure,
                                        parsed_groups, equal_expr, conditional_signatures)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def pin_artifact(record):
    path = Path(record["path"])
    if digest(path) != record["sha256"]:
        raise ValueError("source artifact hash mismatch: " + str(path))
    return path


def group(text, kind, name):
    # Match only known top-level templates in frozen generated characterizations.
    match = re.search(r"(?m)^  " + kind + r" \(" + name + r"\) \{.*?^  \}", text, re.S)
    if not match:
        raise ValueError("missing template " + name)
    return match.group()


def numbers(table, key, numeric_type=float):
    found = re.search(key + r"\s*\((.*?)\)\s*;", table, re.S)
    if not found:
        raise ValueError("missing " + key)
    return [numeric_type(v.strip()) for row in re.findall(r'"([^"\n]*)"', found.group(1))
            for v in row.split(",")]


def bind(base, source, out):
    if out.exists():
        raise ValueError("output directory must be fresh")
    original = base.read_text()
    if "m02_r7_" in original:
        raise ValueError("target template prefix already present")
    cells = library_cells(original)
    changed = original
    templates = []
    records = []
    names = set()
    for role in ("buf", "nand2"):
        result_path = source / "raw" / role / "result.json"
        result = json.loads(result_path.read_text())
        if result.get("accepted") is not True or result.get("code") != "PASS":
            raise ValueError("characterization not accepted")
        artifacts = result["artifacts"]
        for key in ("gds", "extractedNetlist", "extractionEvidence",
                    "scanLibcharManifest", "directPathLiberty"):
            pin_artifact(artifacts[key])
        lib = pin_artifact(artifacts["scanLibcharLiberty"])
        text = lib.read_text()
        for declaration in ('time_unit : "1ns";', 'capacitive_load_unit (1, pf);',
                            'leakage_power_unit : "1nW";', 'nom_voltage : 1.8;',
                            'nom_temperature : 25;'):
            if declaration not in original or declaration not in text:
                raise ValueError("incompatible library units or operating conditions")
        measured = library_cells(text)
        if len(measured) != 1:
            raise ValueError("expected one characterized cell")
        name, body = next(iter(measured.items()))
        source_body = body
        if name not in cells or name in names:
            raise ValueError("missing or duplicate target master")
        names.add(name)
        old_pins = parsed_groups(validate_liberty_structure(cells[name]), "pin")
        new_pins = parsed_groups(validate_liberty_structure(body), "pin")
        if set(old_pins) != set(new_pins):
            raise ValueError("cell pin inventory changed")
        for pin, before in old_pins.items():
            after = new_pins[pin]
            if before["attrs"].get("direction") != after["attrs"].get("direction"):
                raise ValueError("pin direction changed")
            if before["attrs"].get("direction") == "output":
                if not equal_expr(before["attrs"]["function"], after["attrs"]["function"], set(old_pins)):
                    raise ValueError("output Boolean function changed")
                if conditional_signatures(before) != conditional_signatures(after):
                    raise ValueError("conditional timing arc semantics changed")
        canonical = artifacts["characterizationConditionsCanonicalJson"]
        if hashlib.sha256(canonical.encode()).hexdigest() != artifacts["conditionsSha256"]:
            raise ValueError("characterization conditions hash mismatch")
        # Compare the published decimal grids in their declared units before
        # converting to JSON numbers. A float multiplication can introduce
        # a spurious extra digit, e.g. 1.9 fF expressed in pF.
        conditions = json.loads(canonical, parse_float=Decimal, parse_int=Decimal)
        load_grid = [v.scaleb(12) for v in conditions["loadFarads"]]
        slew_grid = [v.scaleb(9) for v in conditions["slewSeconds"]]
        load_pf = list(map(float, load_grid))
        slew_ns = list(map(float, slew_grid))
        transition = []
        tables = re.findall(r"(cell_rise|cell_fall|rise_transition|fall_transition|rise_power|fall_power) \(scan_(?:nldm|power)\) \{(.*?)\}", body, re.S)
        if len(tables) != (6 if role == "buf" else 12):
            raise ValueError("incomplete timing/power table inventory")
        for key, table in tables:
            if numbers(table, "index_1", Decimal) != slew_grid or numbers(table, "index_2", Decimal) != load_grid:
                raise ValueError("table grid differs from authenticated conditions")
            values = numbers(table, "values")
            if len(values) != len(slew_ns) * len(load_pf):
                raise ValueError("table dimensions differ from authenticated grid")
            if key.endswith("transition"):
                transition.extend(values)
        max_cap = max(load_pf)
        max_transition = max(transition)
        for kind, old, new in (("lu_table_template", "scan_nldm", "m02_r7_" + role + "_nldm"),
                               ("power_lut_template", "scan_power", "m02_r7_" + role + "_power")):
            templates.append(group(text, kind, old).replace(old, new))
            body = body.replace("(" + old + ")", "(" + new + ")")
        comment = "\n      /* Measured-domain ceiling only; not a physical maximum rating. */"
        limits = f"\n      max_capacitance : {max_cap:.12g};\n      max_transition : {max_transition:.12g};"
        body, count = re.subn(r"(pin \(Y\) \{)", lambda m: m.group(1) + comment + limits, body)
        recovered = body.replace(comment + limits, "", 1)
        recovered = recovered.replace("(m02_r7_" + role + "_nldm)", "(scan_nldm)")
        recovered = recovered.replace("(m02_r7_" + role + "_power)", "(scan_power)")
        if recovered != source_body:
            raise ValueError("measured cell content changed")
        if count != 1 or original.count(cells[name]) != 1:
            raise ValueError("ambiguous replacement")
        changed = changed.replace(cells[name], body)
        records.append({"role": role, "cell": name, "result": str(result_path),
                        "resultSha256": digest(result_path), "liberty": str(lib),
                        "libertySha256": digest(lib),
                        "measuredBodySha256": hashlib.sha256(source_body.encode()).hexdigest(),
                        "measuredBodyPreservedExactly": True, "slewNs": slew_ns,
                        "loadPf": load_pf, "tableCount": len(tables),
                        "measuredDomainLoadCeilingPf": max_cap,
                        "observedOutputTransitionCeilingNs": max_transition})
    first_cell = re.search(r"(?m)^\s*cell \(", changed)
    if not first_cell:
        raise ValueError("missing first cell insertion point")
    position = first_cell.start()
    changed = changed[:position] + "\n" + "\n".join(templates) + "\n" + changed[position:]
    after = library_cells(changed)
    if set(after) != set(cells) or any(after[n] != cells[n] for n in cells if n not in names):
        raise ValueError("unselected library cell changed")
    out.mkdir(parents=True)
    library = out / "merged_round7_measured.lib"
    library.write_text(changed)
    manifest = {"schemaVersion": "acg.m02-measured-rebinding.v1", "base": str(base),
                "baseSha256": digest(base), "output": str(library),
                "outputSha256": digest(library), "cells": records,
                "unchangedCells": sorted(set(cells) - names),
                "templatePolicy": "unique per-cell template names; authenticated explicit axes and units",
                "limits": "Measured domain only, not physical electrical maxima. Remaining six cells retain old data and limitations; diagnostic only; not signoff or closure.",
                "eligibleForPpa": False}
    (out / "binding.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(bind(args.base.resolve(), args.source.resolve(), args.output.resolve()), indent=2))
