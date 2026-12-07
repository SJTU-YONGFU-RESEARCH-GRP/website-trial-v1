#!/usr/bin/env python3
"""Directed, hash-bound functional validation of the official dfrtp_1 DFF binding.

Runs real ngspice transient simulations at TT / 1.8 V / 25 C and evaluates a
fixed sample-window protocol that exercises, in order:

  1. power-up / async reset low active,
  2. reset release and capture of a logic 0 on a rising CLK edge,
  3. hold across a falling edge while D toggles (no transparency),
  4. capture of a logic 1 on a rising CLK edge,
  5. hold of the stored 1 while D toggles,
  6. asynchronous reset of a stored 1,
  7. reset dominance over a rising clock edge,
  8. recovery: release reset, then sample on the next rising edge,
  9. capture 0, hold 0, capture 1 again after release.

Cases:
  * ``original``  - unmodified official 28-transistor subcircuit (special NFET
                    closure) driven on its official 8-port interface;
  * ``converted`` - ACG-bound 6-port equivalent netlist (special .36u NFET
                    normalised to standard .42u NFET) used for 9T generation;
  * ``extracted`` - optional PEX-extracted RC netlist of the generated GDS.

Negative controls (must FAIL, proving the protocol is sensitive):
  * ``wrong_reset_polarity`` - converted netlist with an explicit RN inverter,
    i.e. an active-high reset mutation;
  * ``passthrough``          - converted netlist with a deliberate 1 ohm D-Q
    data short, i.e. a transparent passthrough mutation.

The receipt records SHA256 of every input, deck, log and raw trace and the
per-sample voltages; nothing is measured that was not simulated.
"""
import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

MODELS_ENTRY_SHA = "5b782ee80a266f2ae1caf6979f433cef3171b50bf21bddc9250a0e23a6b9294c"
NGSPICE = "/usr/local/bin/ngspice"
VDD = 1.8
TEMP = 25
LOW_MAX = 0.36
HIGH_MIN = 1.44
STIMULUS_TOLERANCE = 0.02

# (time ns, expected bit, purpose)
SAMPLES = [
    (5.0, 0, "async reset asserted from power-up (RN=0)"),
    (9.5, 0, "reset released, no clock edge yet"),
    (15.0, 0, "capture D=0 on rising edge 10n"),
    (25.0, 0, "hold zero across falling edge 20n while D changed to 1 at 22n"),
    (35.0, 1, "capture D=1 on rising edge 30n"),
    (42.0, 1, "hold one while D changed to 0 at 38n"),
    (47.0, 0, "asynchronous reset from stored one (RN=0 at 44n)"),
    (55.0, 0, "reset dominates rising edge 50n (RN=0, D=1)"),
    (62.0, 0, "reset released at 58n, clock low"),
    (75.0, 1, "recovery: rising edge 70n captures D=1"),
    (82.0, 1, "hold one across falling edge 80n while D=0"),
    (95.0, 0, "capture D=0 on rising edge 90n"),
    (105.0, 0, "hold zero across falling edge 100n while D=1"),
    (115.0, 1, "capture D=1 on rising edge 110n"),
]

RESET_SAMPLES = {"async reset asserted from power-up (RN=0)",
                 "asynchronous reset from stored one (RN=0 at 44n)",
                 "reset dominates rising edge 50n (RN=0, D=1)"}
HOLD_SAMPLES = {"hold zero across falling edge 20n while D changed to 1 at 22n",
                "hold one while D changed to 0 at 38n",
                "hold one across falling edge 80n while D=0",
                "hold zero across falling edge 100n while D=1"}


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha_file(path):
    return sha_bytes(Path(path).read_bytes())


def ref(path):
    return {"path": str(path), "sha256": sha_file(path)}


def pwl(initial, transitions):
    parts = ["0n", str(initial * VDD)]
    for time_ns, value in transitions:
        parts += [f"{time_ns}n", str(value * VDD)]
    return "PWL(" + " ".join(parts) + ")"


def clock_wave():
    high = 1.8
    points = [(0.0, 0.0)]
    for rising in (10.0, 30.0, 50.0, 70.0, 90.0, 110.0):
        points += [(rising - 0.02, 0.0), (rising + 0.02, high)]
        points += [(rising + 9.98, high), (rising + 10.02, 0.0)]
    points.append((120.0, 0.0))
    return "PWL(" + " ".join(f"{t}n {v}" for t, v in points) + ")"


# D: 1 at power-up, 0 at 7n, 1 at 22n, 0 at 38n, 1 at 57n, 0 at 78n, 1 at 98n
DATA_TRANSITIONS = [(6.98, 1.8), (7.02, 0.0), (21.98, 0.0), (22.02, 1.8),
                    (37.98, 1.8), (38.02, 0.0), (56.98, 0.0), (57.02, 1.8),
                    (77.98, 1.8), (78.02, 0.0), (97.98, 0.0), (98.02, 1.8), (120.0, 1.8)]
# RN active low: 0 at power-up, 1.8 at 8n, 0 at 44n, 1.8 at 58n
RESET_TRANSITIONS = [(7.98, 0.0), (8.02, 1.8), (43.98, 1.8), (44.02, 0.0),
                     (57.98, 0.0), (58.02, 1.8), (120.0, 1.8)]


def deck(case, definition, instance, trace_name, models_path):
    data = " ".join(f"{t}n {v}" for t, v in DATA_TRANSITIONS)
    reset = " ".join(f"{t}n {v}" for t, v in RESET_TRANSITIONS)
    return (
        f"* ACG M02 dfrtp_1 directed functional validation: {case}\n"
        f'.include "{models_path}"\n'
        ".options method=gear maxord=2\n"
        f".temp {TEMP}\n"
        ".param fnoicor=0 sw_stat_mismatch=0\n"
        + definition
        + f"VDD VDD 0 {VDD}\n"
        "VSS VSS 0 0\n"
        f"VCLK CLK 0 {clock_wave()}\n"
        f"VD D 0 PWL({data})\n"
        f"VRN RN 0 PWL({reset})\n"
        f"{instance}\n"
        ".control\nset wr_singlescale\n"
        "tran 5p 120n 0 5p\n"
        f"wrdata {trace_name} v(Q) v(CLK) v(D) v(RN)\n"
        "quit\n.endc\n.end\n"
    )


def parse_trace(path):
    rows = []
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        try:
            values = [float(part) for part in parts[:5]]
        except ValueError:
            continue
        rows.append(values)
    if not rows:
        raise ValueError("empty trace")
    return rows


def sample(rows, time_ns):
    target = time_ns * 1e-9
    row = min(rows, key=lambda r: abs(r[0] - target))
    if abs(row[0] - target) > 30e-12:
        raise ValueError(f"no trace row near {time_ns} ns")
    return row


def evaluate(rows):
    results = []
    for time_ns, bit, purpose in SAMPLES:
        row = sample(rows, time_ns)
        voltage = row[1]
        passed = voltage <= LOW_MAX if bit == 0 else voltage >= HIGH_MIN
        results.append({"timeNs": time_ns, "expected": bit, "observedV": voltage,
                        "pass": passed, "purpose": purpose})
    return results


def compare(reference_rows, candidate_rows):
    differences = []
    for time_ns, _, _ in SAMPLES:
        a = sample(reference_rows, time_ns)[1]
        b = sample(candidate_rows, time_ns)[1]
        differences.append(abs(a - b))
    return {"maxSampleDifferenceV": max(differences),
            "withinTolerance": max(differences) <= STIMULUS_TOLERANCE}


def mutation_wrong_polarity(definition, cell):
    """Add an RN inverter and re-drive every reset gate from the inverted net.

    The logic topology is unchanged; only the reset gate net is inverted, so the
    resulting cell is an active-high-reset mutation of the same transistor
    network.  A correct directed protocol must reject it.
    """
    final = []
    for line in definition.splitlines():
        if line.strip().lower().startswith(".ends"):
            final.append("Xneg_n RNB RN VSS VSS sky130_fd_pr__nfet_01v8 w=0.42 l=0.15")
            final.append("Xneg_p RNB RN VDD VDD sky130_fd_pr__pfet_01v8_hvt w=0.42 l=0.15")
            final.append(line)
            continue
        if line.strip().upper().startswith("X") and " RN " in (" " + line + " "):
            line = " ".join("RNB" if word == "RN" else word for word in line.split())
        final.append(line)
    return "\n".join(final) + "\n"


def mutation_passthrough(definition):
    """Deliberate D-Q data short: a 1 ohm resistor inside the subcircuit."""
    lines = definition.splitlines()
    rebuilt = []
    for line in lines:
        if line.strip().lower().startswith(".ends"):
            rebuilt.append("Rpass D Q 1")
        rebuilt.append(line)
    return "\n".join(rebuilt) + "\n"


def run_deck(work, label, text, ngspice):
    deck_path = work / (label + ".cir")
    deck_path.write_text(text)
    trace_path = work / (label + ".trace")
    log_path = work / (label + ".log")
    process = subprocess.run([ngspice, "-b", deck_path.name], cwd=work, text=True,
                             capture_output=True, timeout=300)
    log_path.write_text(process.stdout + "\n" + process.stderr)
    rows = parse_trace(trace_path) if process.returncode == 0 and trace_path.exists() else []
    return process, rows, {"deck": sha_bytes(deck_path.read_bytes()),
                           "log": sha_bytes(log_path.read_bytes()),
                           "trace": sha_bytes(trace_path.read_bytes()) if trace_path.exists() else None}


def verify_models(models_path, manifest_path):
    models_path = Path(models_path).resolve()
    manifest_path = Path(manifest_path).resolve()
    manifest = json.loads(manifest_path.read_text())
    entry = manifest["entry"]
    if sha_file(models_path) != entry["sha256"] or entry["sha256"] != MODELS_ENTRY_SHA:
        raise SystemExit("model entry differs from the retained closure hash")
    for record in manifest["records"]:
        selected = Path(record["selected"])
        if not selected.is_file() or sha_file(selected) != record["selectedSha256"]:
            raise SystemExit("selected model differs: " + str(selected))
    if not Path(NGSPICE).is_file():
        raise SystemExit("ngspice missing")
    return {"modelsEntry": ref(models_path), "manifest": ref(manifest_path),
            "ngspice": ref(NGSPICE),
            "modelFiles": [ref(Path(record["selected"])) for record in manifest["records"]]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-dir", required=True, help="dff_official_source.py output directory")
    parser.add_argument("--models", required=True, help="verified functional model closure entry")
    parser.add_argument("--models-manifest", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--extracted", default=None, help="optional PEX extracted RC netlist")
    parser.add_argument("--extracted-subckt", default=None)
    args = parser.parse_args()

    source_dir = Path(args.source_dir).resolve()
    mapping = json.loads((source_dir / "mapping.json").read_text())
    for relative, expected in mapping["renders"].items():
        if sha_file(source_dir / relative) != expected:
            raise SystemExit("render differs: " + relative)
    cell = mapping["cell"]
    closure = verify_models(args.models, args.models_manifest)

    out = Path(args.output_dir)
    if not out.is_absolute() or out.exists():
        raise SystemExit("new absolute output directory required")
    work = Path(tempfile.mkdtemp(prefix="acg-m02-dff-functional-"))
    cases = {}
    try:
        original_block = (source_dir / "original" / (cell + ".sp")).read_text()
        original_replay = (source_dir / "originalReplay" / (cell + ".sp")).read_text()
        converted_block = (source_dir / "spice" / (cell + ".sp")).read_text()

        cases["original"] = {
            "kind": "positive",
            "definition": original_replay,
            "instance": f"Xdut CLK D RN VSS VSS VDD VDD Q {cell}",
            "expectPass": True,
            "definitionNote": "official topology/ports/models; numeric W/L for the scale=1u teaching closure",
        }
        cases["converted"] = {
            "kind": "positive",
            "definition": converted_block,
            "instance": f"Xdut D CLK RN Q VDD VSS {cell}",
            "expectPass": True,
        }
        cases["wrong_reset_polarity"] = {
            "kind": "negative",
            "definition": mutation_wrong_polarity(converted_block, cell),
            "instance": f"Xdut D CLK RN Q VDD VSS {cell}",
            "expectPass": False,
            "expectedFailPurposes": sorted(RESET_SAMPLES),
        }
        cases["passthrough"] = {
            "kind": "negative",
            "definition": mutation_passthrough(converted_block),
            "instance": f"Xdut D CLK RN Q VDD VSS {cell}",
            "expectPass": False,
            "expectedFailPurposes": sorted(HOLD_SAMPLES),
        }
        if args.extracted:
            extracted = Path(args.extracted).resolve()
            if not extracted.is_file():
                raise SystemExit("extracted netlist missing")
            text = extracted.read_text()
            match = re.search(r"(?im)^\.subckt\s+(\S+)\s+([^\n]*)", text)
            if not match:
                raise SystemExit("extracted subcircuit header missing")
            subckt = args.extracted_subckt or match.group(1)
            ports = match.group(2).split()
            mapping_nodes = {"VGND": "VSS", "VNB": "VSS", "VPWR": "VDD", "VPB": "VDD",
                             "RESET_B": "RN", "SET_B": "SN"}
            nodes = [mapping_nodes.get(port, port) for port in ports]
            cases["extracted"] = {
                "kind": "positive",
                "definition": text,
                "instance": f"Xdut {' '.join(nodes)} {subckt}",
                "expectPass": True,
                "ports": ports,
            }

        results = {}
        rows_by_case = {}
        artifacts = {}
        for label, case in cases.items():
            text = deck(label, case["definition"], case["instance"], label + ".trace",
                        closure["modelsEntry"]["path"])
            process, rows, hashes = run_deck(work, label, text, NGSPICE)
            samples = evaluate(rows) if process.returncode == 0 and rows else []
            all_pass = bool(samples) and all(item["pass"] for item in samples)
            failing = [item["purpose"] for item in samples if not item["pass"]]
            result = {
                "case": label,
                "kind": case["kind"],
                "expectPass": case["expectPass"],
                "exitCode": process.returncode,
                "samples": samples,
                "allSamplesPass": all_pass,
                "failingPurposes": failing,
                "artifacts": hashes,
            }
            if case["kind"] == "negative":
                expected = set(case["expectedFailPurposes"])
                result["expectedFailPurposes"] = case["expectedFailPurposes"]
                result["caughtExpectedFailure"] = bool(expected.intersection(failing))
                # A negative control is caught when the directed battery rejects it:
                # at least one sample misses, in addition to a clean simulation exit.
                result["pass"] = process.returncode == 0 and bool(failing)
            else:
                result["pass"] = process.returncode == 0 and all_pass
            results[label] = result
            if rows:
                rows_by_case[label] = rows
            artifacts[label] = hashes

        consistency = {}
        if "original" in rows_by_case and "converted" in rows_by_case:
            consistency["original_vs_converted"] = compare(rows_by_case["original"], rows_by_case["converted"])
        if "extracted" in rows_by_case and "converted" in rows_by_case:
            consistency["converted_vs_extracted"] = compare(rows_by_case["converted"], rows_by_case["extracted"])
        consistency_ok = all(item["withinTolerance"] for item in consistency.values()) if consistency else False

        positive_ok = all(result["pass"] for result in results.values() if result["kind"] == "positive")
        negative_ok = all(result["pass"] for result in results.values() if result["kind"] == "negative")
        overall = positive_ok and negative_ok and (consistency_ok if consistency else True)

        out.parent.mkdir(parents=True, exist_ok=True)
        out.mkdir()
        for label, hashes in artifacts.items():
            for suffix in ("cir", "log", "trace"):
                source = work / (label + "." + suffix)
                if source.exists():
                    shutil.copyfile(source, out / (label + "." + suffix))
        receipt = {
            "schemaVersion": "acg.m02-dff-official-functional.v1",
            "status": "PASS" if overall else "FAIL",
            "scope": "Directed transient logic validation at TT/1.8 V/25 C only. No setup/hold, "
                     "recovery/removal timing, clock-to-Q, power, Liberty or PVT claim.",
            "conditions": {"vddVolts": VDD, "temperatureC": TEMP, "corner": "tt",
                           "maxTimeStepSeconds": 5e-12, "stopSeconds": 120e-9,
                           "logicLowMaxVolts": LOW_MAX, "logicHighMinVolts": HIGH_MIN,
                           "sampleToleranceSeconds": 30e-12,
                           "stimulusToleranceVolts": STIMULUS_TOLERANCE},
            "inputs": {"mapping": ref(source_dir / "mapping.json"),
                       "originalVerbatim": ref(source_dir / "original" / (cell + ".sp")),
                       "models": closure, "extracted": ref(args.extracted) if args.extracted else None},
            "results": results,
            "crossCaseConsistency": consistency,
            "crossCaseConsistencyPass": consistency_ok if consistency else None,
            "positiveCasesPass": positive_ok,
            "negativeControlsCaught": negative_ok,
            "artifacts": {label: {name: hashes[name] for name in ("deck", "log", "trace")}
                          for label, hashes in artifacts.items()},
        }
        (out / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print(json.dumps({
        "status": receipt["status"],
        "positiveCasesPass": receipt["positiveCasesPass"],
        "negativeControlsCaught": receipt["negativeControlsCaught"],
        "crossCaseConsistencyPass": receipt["crossCaseConsistencyPass"],
        "cases": {label: {"pass": value["pass"], "allSamplesPass": value["allSamplesPass"],
                          "failing": value.get("failingPurposes", [])[:4]}
                  for label, value in receipt["results"].items()},
    }, indent=2))
    if receipt["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
