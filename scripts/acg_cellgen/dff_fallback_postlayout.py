#!/usr/bin/env python3
"""Post-layout equivalence: KPEX extracted RC of the composed fallback DFF vs its gate netlist.

Runs the same directed protocol used for the fallback functional validation on the
real parasitic-RC netlist extracted from the generated GDS, and compares the
sampled output voltages with the pre-layout flat transistor netlist trace.
This is a directed logic-equivalence check, not a timing or PVT claim.
"""
import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

NGSPICE = "/usr/local/bin/ngspice"
VDD, TEMP = 1.8, 25
LOW_MAX, HIGH_MIN = 0.36, 1.44
TOLERANCE = 0.20

SAMPLES_RESET = [
    (5.0, 0, "async reset asserted from power-up (RN=0)"),
    (9.5, 0, "reset released, no clock edge yet"),
    (15.0, 0, "capture D=0 on rising edge 10n"),
    (25.0, 0, "hold zero across falling edge 20n with D toggled to 1 at 22n"),
    (35.0, 1, "capture D=1 on rising edge 30n"),
    (42.0, 1, "hold one while D toggled to 0 at 38n"),
    (47.0, 0, "asynchronous reset from stored one while CLK low (RN=0 at 44n)"),
    (55.0, 0, "reset dominates rising edge 50n (RN=0, D=1)"),
    (62.0, 0, "reset released at 58n, CLK low"),
    (75.0, 1, "recovery: rising edge 70n captures D=1 after reset release"),
    (82.0, 1, "hold one across falling edge 80n with D=0"),
    (95.0, 0, "capture D=0 on rising edge 90n"),
    (105.0, 0, "hold zero across falling edge 100n with D=1"),
    (115.0, 1, "capture D=1 on rising edge 110n"),
]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def pwl(points):
    return "PWL(" + " ".join(f"{t}n {v}" for t, v in points) + ")"


SAMPLES_SET = [
    (5.0, 1, "async set asserted from power-up (SN=0)"),
    (9.5, 1, "set released, no clock edge yet"),
    (15.0, 0, "capture D=0 on rising edge 10n"),
    (25.0, 0, "hold zero across falling edge 20n with D toggled to 1 at 22n"),
    (35.0, 1, "capture D=1 on rising edge 30n"),
    (42.0, 1, "hold one while D toggled to 0 at 38n"),
    (55.0, 0, "capture D=0 on rising edge 50n"),
    (62.0, 1, "asynchronous set from stored zero while CLK low (SN=0 at 58n)"),
    (75.0, 1, "set dominates rising edge 70n (SN=0, D=0)"),
    (82.0, 1, "set released at 78n while CLK high: Q holds 1"),
    (95.0, 0, "recovery: rising edge 90n captures D=0 after set release"),
    (105.0, 0, "hold zero across falling edge 100n with D=1"),
    (115.0, 1, "capture D=1 on rising edge 110n"),
]

def deck(models, definition, instance, variant="reset"):
    clk = [(0.0, 0.0), (9.98, 0.0), (10.02, 1.8), (19.98, 1.8), (20.02, 0.0),
           (29.98, 0.0), (30.02, 1.8), (39.98, 1.8), (40.02, 0.0),
           (49.98, 0.0), (50.02, 1.8), (59.98, 1.8), (60.02, 0.0),
           (69.98, 0.0), (70.02, 1.8), (79.98, 1.8), (80.02, 0.0),
           (89.98, 0.0), (90.02, 1.8), (99.98, 1.8), (100.02, 0.0),
           (109.98, 0.0), (110.02, 1.8), (120.0, 1.8)]
    if variant == "set":
        control = "SN"
        data = [(0.0, 0.0), (21.98, 0.0), (22.02, 1.8), (37.98, 1.8), (38.02, 0.0),
                (97.98, 0.0), (98.02, 1.8), (120.0, 1.8)]
        ctrl = [(0.0, 0.0), (7.98, 0.0), (8.02, 1.8), (57.98, 1.8), (58.02, 0.0),
                (77.98, 0.0), (78.02, 1.8), (120.0, 1.8)]
    else:
        control = "RN"
        data = [(0.0, 1.8), (6.98, 1.8), (7.02, 0.0), (21.98, 0.0), (22.02, 1.8),
                (37.98, 1.8), (38.02, 0.0), (56.98, 0.0), (57.02, 1.8),
                (77.98, 1.8), (78.02, 0.0), (97.98, 0.0), (98.02, 1.8), (120.0, 1.8)]
        ctrl = [(0.0, 0.0), (7.98, 0.0), (8.02, 1.8), (43.98, 1.8), (44.02, 0.0),
                (57.98, 0.0), (58.02, 1.8), (120.0, 1.8)]
    return (
        "* post-layout directed equivalence: extracted RC netlist\n"
        f'.include "{models}"\n.options method=gear maxord=2\n.temp {TEMP}\n'
        ".param fnoicor=0 sw_stat_mismatch=0\n"
        + definition
        + f"VDD VDD 0 {VDD}\nVSS VSS 0 0\n"
        f"VCLK CLK 0 {pwl(clk)}\n"
        f"VD D 0 {pwl(data)}\n"
        f"V{control} {control} 0 {pwl(ctrl)}\n"
        f"{instance}\n"
        ".control\nset wr_singlescale\ntran 5p 120n 0 5p\n"
        f"wrdata trace.dat v(Q) v(CLK) v(D) v({control})\nquit\n.endc\n.end\n"
    )


def rows(path):
    result = []
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        try:
            result.append([float(x) for x in parts[:5]])
        except ValueError:
            continue
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--extracted", required=True)
    parser.add_argument("--models", required=True)
    parser.add_argument("--reference-trace", required=True)
    parser.add_argument("--topcell", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--variant", choices=["reset", "set"], default="reset")
    args = parser.parse_args()
    extracted = Path(args.extracted).resolve()
    text = extracted.read_text()
    ports = None
    for line in text.splitlines():
        if line.strip().upper().startswith(".SUBCKT"):
            words = line.split()
            ports = words[2:]
            break
    if not ports:
        raise SystemExit("extracted netlist has no subcircuit")
    mapping = {"VGND": "VSS", "VNB": "VSS", "VPWR": "VDD", "VPB": "VDD",
               "RESET_B": "RN", "SET_B": "SN"}
    samples = SAMPLES_SET if args.variant == "set" else SAMPLES_RESET
    nodes = [mapping.get(port, port) for port in ports]
    work = Path(tempfile.mkdtemp(prefix="acg-dff-postlayout-"))
    try:
        deck_path = work / "post.cir"
        deck_path.write_text(deck(args.models, text, f"Xdut {' '.join(nodes)} {args.topcell}", args.variant))
        process = subprocess.run([NGSPICE, "-b", deck_path.name], cwd=work, text=True,
                                 capture_output=True, timeout=600)
        (work / "post.log").write_text(process.stdout + "\n" + process.stderr)
        post_rows = rows(work / "trace.dat") if process.returncode == 0 else []
        reference = rows(args.reference_trace)
        if not post_rows or not reference:
            raise SystemExit("missing simulation trace")
        checks = []
        for time_ns, bit, purpose in samples:
            target = time_ns * 1e-9
            post = min(post_rows, key=lambda r: abs(r[0] - target))
            before = min(reference, key=lambda r: abs(r[0] - target))
            logic_ok = post[1] <= LOW_MAX if bit == 0 else post[1] >= HIGH_MIN
            diff = abs(post[1] - before[1])
            checks.append({"timeNs": time_ns, "expected": bit, "purpose": purpose,
                           "preLayoutV": before[1], "postLayoutV": post[1],
                           "logicPass": logic_ok, "differenceV": diff,
                           "match": logic_ok and diff <= TOLERANCE})
        passed = process.returncode == 0 and all(c["match"] for c in checks)
        receipt = {
            "schemaVersion": "acg.m02-dff-postlayout-equivalence.v1",
            "variant": args.variant,
            "status": "PASS" if passed else "FAIL",
            "scope": "Directed logic equivalence on the fallback DFF protocol; no timing/PVT claim.",
            "extracted": {"path": str(extracted), "sha256": sha(extracted), "ports": ports,
                          "nodeMapping": mapping},
            "referenceTrace": {"path": str(Path(args.reference_trace).resolve()),
                               "sha256": sha(args.reference_trace)},
            "models": {"path": str(Path(args.models).resolve()), "sha256": sha(args.models)},
            "ngspice": {"path": NGSPICE, "sha256": sha(NGSPICE)},
            "conditions": {"vddVolts": VDD, "temperatureC": TEMP, "toleranceVolts": TOLERANCE,
                           "logicLowMaxVolts": LOW_MAX, "logicHighMinVolts": HIGH_MIN},
            "checks": checks,
            "artifacts": {"deckSha256": sha(deck_path), "logSha256": sha(work / "post.log")},
        }
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(receipt, indent=2) + "\n")
        print(json.dumps({"status": receipt["status"],
                          "checks": len(checks),
                          "maxDifferenceV": max(c["differenceV"] for c in checks),
                          "allLogicPass": all(c["logicPass"] for c in checks)}, indent=2))
        if not passed:
            raise SystemExit(1)
    finally:
        import shutil
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
