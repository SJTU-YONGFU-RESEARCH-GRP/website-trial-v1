#!/usr/bin/env python3
"""Fail-closed Ibex library closure audit; this does not execute or validate a flow.

Manifest JSON keys: customLibertyFiles/customLefFiles/customGdsFiles are nonempty
lists of {path, sha256}; klayout is {path, sha256}; supportMasters is a nonempty
list of explicitly planned CTS/tie/buffer/tap/filler master names; resolvedConfig
has BC_LIB_FILES, WC_LIB_FILES, TC_LIB_FILES, LIB_FILES, SC_LEF and GDS_FILES
arrays as actually resolved by the runner, each matching its frozen custom list.
ADDITIONAL_LIBS, ADDITIONAL_LEFS, ADDITIONAL_GDS must be empty arrays, and
DFF_LIB_FILE an explicit array containing only frozen custom Liberty paths. Optional mappedVerilog and physicalDef are {path, sha256}.
Optional stockAreaDiscrepancies lists exact source discrepancies for explicitly
listed support masters, with decimal-string areas and a reason. The output is an audit only: provenance linkage from each cell's physical
geometry and Liberty characterization to the scan point remains required.
"""
import argparse
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import re
import subprocess
import sys
from pathlib import Path

IDENT = r"[A-Za-z_$][A-Za-z0-9_$./-]*"
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
HASH = re.compile(r"^[0-9a-f]{64}$")
TEACHING_CELLS = {"sky130_fd_sc_hd__inv_1", "sky130_fd_sc_hd__nand2_1", "sky130_fd_sc_hd__xor3_1"}


def verify(item):
    if not isinstance(item, dict) or set(item) != {"path", "sha256"} or not isinstance(item["path"], str) or not HASH.fullmatch(str(item["sha256"])):
        raise ValueError("Each input requires path and lowercase SHA256")
    path = Path(item["path"]).resolve(strict=True)
    if not path.is_file():
        raise ValueError("Input is not a file: " + str(path))
    if hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
        raise ValueError("SHA256 mismatch: " + str(path))
    return path


def without_comments(text):
    return re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)


def liberty_cells(text):
    text = without_comments(text)
    cells = {}
    for match in re.finditer(r"\bcell\s*\(\s*([\"\w.$/-]+)\s*\)\s*\{", text):
        name = match.group(1).strip('"')
        if name in cells:
            raise ValueError("Duplicate Liberty master: " + name)
        start, depth, end = match.end(), 1, match.end()
        while end < len(text) and depth:
            if text[end] == "{": depth += 1
            if text[end] == "}": depth -= 1
            end += 1
        if depth:
            raise ValueError("Unterminated Liberty cell: " + name)
        body = text[start:end - 1]
        # Only a top-level area belongs to the cell, not a nested group.
        area = None
        level = 0
        for part in re.split(r"([{}])", body):
            if part == "{": level += 1
            elif part == "}": level -= 1
            elif level == 0:
                found = re.findall(r"\barea\s*:\s*(" + NUMBER + r")\s*;", part)
                if found:
                    if area is not None or len(found) != 1:
                        raise ValueError("Ambiguous Liberty area: " + name)
                    try:
                        area = Decimal(found[0])
                    except InvalidOperation:
                        raise ValueError("Invalid Liberty area: " + name)
        if area is not None and (not math.isfinite(area) or area <= 0):
            raise ValueError("Invalid Liberty area: " + name)
        cells[name] = area
    if not cells:
        raise ValueError("No Liberty cells found")
    return cells


def lef_masters(text):
    text = re.sub(r"#[^\n]*", "", text)
    masters = {}
    pattern = r"(?ms)^\s*MACRO\s+(" + IDENT + r")\s*$"
    for match in re.finditer(pattern, text):
        name = match.group(1)
        ending = re.search(r"(?m)^\s*END\s+" + re.escape(name) + r"\s*$", text[match.end():])
        if not ending or name in masters:
            raise ValueError("Duplicate or unterminated LEF master: " + name)
        body = text[match.end():match.end() + ending.start()]
        sizes = re.findall(r"(?i)\bSIZE\s+(" + NUMBER + r")\s+BY\s+(" + NUMBER + r")\s*;", body)
        if len(sizes) != 1:
            raise ValueError("LEF master requires one SIZE: " + name)
        width, height = map(Decimal, sizes[0])
        if not all(math.isfinite(x) and x > 0 for x in (width, height)) or not math.isfinite(width * height):
            raise ValueError("Invalid LEF size: " + name)
        masters[name] = width * height
    if not masters:
        raise ValueError("No LEF masters found")
    return masters


def mapped_masters(text, library_masters=()):
    text = without_comments(text)
    # Attributes may occur inline, contain semicolons, and contain quoted strings.
    # Remove only complete attribute groups; malformed syntax is rejected below.
    text = re.sub(r'\(\*(?:"(?:\\.|[^"\\])*"|[^*]|\*(?!\)))*\*\)', ' ', text, flags=re.S)
    if '(*' in text or '*)' in text:
        raise ValueError("Malformed mapped Verilog attribute")
    name = r"(?:\\\S+|" + IDENT + r")"
    header = r"\bmodule\s+(" + name + r")\s*\([^;]*?\)\s*;"
    modules = re.findall(header, text, flags=re.S)
    modules = [item.removeprefix("\\") for item in modules]
    if len(modules) != len(set(modules)) or set(modules) & set(library_masters):
        raise ValueError("Duplicate or library-shadowing Verilog module")
    text = re.sub(header, "", text, flags=re.S)
    if len(modules) != len(re.findall(r"\bendmodule\b", text)):
        raise ValueError("Invalid mapped Verilog module boundaries")
    text = re.sub(r"\bendmodule\b", "", text)
    masters = set()
    for statement in text.split(";"):
        statement = statement.strip()
        if not statement: continue
        if re.match(r"^(?:input|output|inout|wire|tri|supply0|supply1|assign)\b", statement):
            continue
        match = re.fullmatch(r"(" + name + r")\s+" + name + r"\s*\(.*\)", statement, re.S)
        if not match:
            raise ValueError("Unsupported mapped Verilog statement: " + statement[:100])
        masters.add(match.group(1).removeprefix("\\"))
    # Every helper definition is inspected above; only leaf cells need Liberty.
    masters.difference_update(modules)
    if not masters:
        raise ValueError("Mapped Verilog has no leaf instances")
    return masters


def def_masters(text):
    match = re.search(r"(?is)\bCOMPONENTS\s+(\d+)\s*;(.*?)\bEND\s+COMPONENTS\b", text)
    if not match:
        raise ValueError("DEF COMPONENTS section is missing")
    entries = [part.strip() for part in match.group(2).split(";") if part.strip()]
    if len(entries) != int(match.group(1)):
        raise ValueError("DEF component count mismatch")
    masters = set()
    for entry in entries:
        row = re.match(r"^-\s+\S+\s+(\S+)(?:\s|$)", entry)
        if not row: raise ValueError("Malformed DEF component")
        masters.add(row.group(1))
    if not masters: raise ValueError("DEF has no components")
    return masters


def gds_cells(klayout, paths):
    result = subprocess.run([str(klayout), "-b", "-r", str(Path(__file__).resolve()), "-rd",
                             "scan_ibex_gds_json=" + json.dumps([str(p) for p in paths])],
                            capture_output=True, text=True, timeout=120, check=False)
    prefix = "SCAN_IBEX_GDS_CELLS="
    lines = [line[len(prefix):] for line in result.stdout.splitlines() if line.startswith(prefix)]
    if result.returncode != 0 or len(lines) != 1:
        raise ValueError("KLayout GDS audit failed: " + (result.stderr or result.stdout)[-1000:])
    return set(json.loads(lines[0]))


def audit(manifest):
    if not isinstance(manifest, dict):
        raise ValueError("Manifest must be an object")
    inputs = {}
    for key in ("customLibertyFiles", "customLefFiles", "customGdsFiles"):
        items = manifest.get(key)
        if not isinstance(items, list) or not items:
            raise ValueError(key + " must be a nonempty frozen file list")
        inputs[key] = [verify(item) for item in items]
        if len(set(inputs[key])) != len(inputs[key]):
            raise ValueError("Duplicate file in " + key)
    klayout = verify(manifest.get("klayout"))
    support = manifest.get("supportMasters")
    if not isinstance(support, list) or not support or any(not isinstance(x, str) or not re.fullmatch(IDENT, x) for x in support) or len(set(support)) != len(support):
        raise ValueError("supportMasters must list unique explicitly planned masters")
    resolved = manifest.get("resolvedConfig")
    if not isinstance(resolved, dict):
        raise ValueError("resolvedConfig is required")
    for key, source in (("BC_LIB_FILES", "customLibertyFiles"), ("WC_LIB_FILES", "customLibertyFiles"),
                        ("TC_LIB_FILES", "customLibertyFiles"), ("LIB_FILES", "customLibertyFiles"), ("SC_LEF", "customLefFiles"),
                        ("GDS_FILES", "customGdsFiles")):
        value = resolved.get(key)
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            raise ValueError("Resolved " + key + " must be an explicit file list")
        paths = [Path(x).resolve(strict=True) for x in value]
        if len(paths) != len(inputs[source]) or set(paths) != set(inputs[source]):
            raise ValueError("Resolved " + key + " differs from frozen custom inputs")
    for key in ("ADDITIONAL_LIBS", "ADDITIONAL_LEFS", "ADDITIONAL_GDS"):
        if resolved.get(key) != []:
            raise ValueError("Resolved " + key + " must be explicitly empty")
    dff = resolved.get("DFF_LIB_FILE")
    if not isinstance(dff, list) or not all(isinstance(x, str) for x in dff) or any(Path(x).resolve(strict=True) not in inputs["customLibertyFiles"] for x in dff):
        raise ValueError("Resolved DFF_LIB_FILE must be an explicit subset of frozen custom Liberty")
    discrepancies = manifest.get("stockAreaDiscrepancies", [])
    if not isinstance(discrepancies, list):
        raise ValueError("stockAreaDiscrepancies must be a list")
    declared = {}
    for item in discrepancies:
        if not isinstance(item, dict) or set(item) != {"cell", "libertyAreaUm2", "lefAreaUm2", "reason", "libertySha256", "lefSha256"}:
            raise ValueError("Invalid stock area discrepancy")
        name = item["cell"]
        if not isinstance(name, str) or name not in support or name in TEACHING_CELLS or name in declared:
            raise ValueError("Stock area discrepancy must name a unique non-teaching support master")
        if any(not isinstance(item[key], str) or not HASH.fullmatch(item[key]) for key in ("libertySha256", "lefSha256")):
            raise ValueError("Stock area discrepancy requires source hashes")
        if not isinstance(item["reason"], str) or not item["reason"].strip():
            raise ValueError("Stock area discrepancy requires a reason")
        values = []
        for key in ("libertyAreaUm2", "lefAreaUm2"):
            value = item[key]
            if not isinstance(value, str) or not re.fullmatch(NUMBER, value):
                raise ValueError("Stock area discrepancy requires exact decimal strings")
            number = Decimal(value)
            if not number.is_finite() or number <= 0:
                raise ValueError("Invalid stock area discrepancy area")
            values.append(number)
        if values[0] == values[1]:
            raise ValueError("Stock area discrepancy must describe differing areas")
        declared[name] = (item, values)
    libs, lefs, lib_hashes, lef_hashes = {}, {}, {}, {}
    for path in inputs["customLibertyFiles"]:
        source_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        for name, area in liberty_cells(path.read_text()).items():
            if name in libs: raise ValueError("Duplicate Liberty master across files: " + name)
            libs[name] = area
            lib_hashes[name] = source_hash
    for path in inputs["customLefFiles"]:
        source_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        for name, area in lef_masters(path.read_text()).items():
            if name in lefs: raise ValueError("Duplicate LEF master across files: " + name)
            lefs[name] = area
            lef_hashes[name] = source_hash
    gds = gds_cells(klayout, inputs["customGdsFiles"])
    approved = set(libs) | set(support)
    missing = sorted(approved - set(lefs) | approved - gds)
    if missing: raise ValueError("Missing LEF or nonempty GDS cell for masters: " + ", ".join(missing))
    evidence = []
    for name, area in libs.items():
        if area is not None and area != lefs[name]:
            entry = declared.get(name)
            if entry is None or entry[1] != [area, lefs[name]] or entry[0]["libertySha256"] != lib_hashes[name] or entry[0]["lefSha256"] != lef_hashes[name]:
                raise ValueError("Liberty/LEF area mismatch: " + name)
            evidence.append(entry[0])
    if set(declared) != {item["cell"] for item in evidence}:
        raise ValueError("Declared stock area discrepancy does not match source areas")
    mapped = mapped_masters(verify(manifest["mappedVerilog"]).read_text(), libs) if manifest.get("mappedVerilog") else set()
    physical = def_masters(verify(manifest["physicalDef"]).read_text()) if manifest.get("physicalDef") else set()
    if mapped - set(libs):
        raise ValueError("Mapped masters missing from custom Liberty: " + ", ".join(sorted(mapped - set(libs))))
    if physical - approved:
        raise ValueError("DEF contains unapproved masters: " + ", ".join(sorted(physical - approved)))
    return {"ok": True, "approvedMasters": sorted(approved), "mappedMasters": sorted(mapped),
            "physicalMasters": sorted(physical), "supportMasters": sorted(support),
            "stockAreaDiscrepancies": sorted(evidence, key=lambda x: x["cell"]),
            "mappedVerilogAudited": bool(manifest.get("mappedVerilog")),
            "physicalDefAudited": bool(manifest.get("physicalDef")),
            "geometryProvenance": "requires linkage to scan point; not established by this audit",
            "nativeFlowExecuted": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args()
    try:
        result = audit(json.loads(Path(args.manifest).read_text()))
    except (ValueError, OSError, json.JSONDecodeError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"ok": False, "error": str(error), "nativeFlowExecuted": False}, allow_nan=False))
        return 1
    print(json.dumps(result, allow_nan=False))
    return 0


# KLayout executes this file as a Python macro and provides -rd variables as globals.
if "scan_ibex_gds_json" in globals():
    import pya
    all_tops = []
    all_cells = set()
    for filename in json.loads(scan_ibex_gds_json):
        layout = pya.Layout()
        layout.read(filename)
        all_tops.extend(cell.name for cell in layout.top_cells())
        # A valid master may also be instantiated by another GDS cell.
        # Ignore empty placeholder cells, including unresolved references.
        all_cells.update(cell.name for cell in layout.each_cell() if not cell.bbox().empty())
    if not all_tops or len(set(all_tops)) != len(all_tops):
        raise ValueError("Empty or duplicate GDS top cells")
    print("SCAN_IBEX_GDS_CELLS=" + json.dumps(sorted(all_cells)))
elif __name__ == "__main__":
    sys.exit(main())
