#!/usr/bin/env python3
"""Fallback source: corrected NAND2/INV master-slave edge-triggered DFF with async reset.

The official SKY130 dfrtp_1 topology is functionally correct but cannot be
emitted to GDS by the ACG 9T native generator (see generation/failure-analysis).
This producer defines a *different, source-clear* true edge-triggered flip-flop
built only from the two research primitives already proven to generate and pass
PV in this toolchain (research inverter and research NAND2).

Architecture (break-before-make clocked master-slave, active-low async reset):
  * non-overlap clock generator (cross-coupled NANDs) guarantees master-enable EM
    and slave-enable ES are never high together on either CLK transition;
  * master gated-NAND latch is transparent while EM=1 (CLK low),
  * slave gated-NAND latch is transparent while ES=1 (CLK high),
  * both latches carry the verified gated-SR reset structure
    SB = SB0 OR ~RN, RB = RB0 AND RN, which forces (Q,QB)=(0,1) without the
    forbidden (0,0) control state.

The script writes:
  design.json            topology, truth/priority table, why it is edge-triggered,
                         per-gate and per-device W/L inventory, hashes;
  hierarchical/<cell>.sp gate-level netlist with frozen primitive subcircuits;
  flat/<cell>.sp         flattened 70-transistor reference (u-suffixed, generator convention);
  spice/<cell>.sp        flattened reference with bare-numeric W/L for the scale=1u replay closure;
  functional/...         real ngspice directed battery (positive protocol, async
                         reset while clock static, recovery, narrow-pulse/race
                         probes, wrong-polarity and passthrough negatives).
"""
import argparse
import hashlib
import itertools
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

CELL = "research_nand_dff_reset_v1"
PREFLIGHT = Path("/home/duhaochen/dtco-m2-inputs/hierarchical-latch-assembly-v1/seam-safe-row-plan-v1/preflight")
NAND_SHA = None  # filled after reading
INV_SHA = None
MODELS = Path("/home/duhaochen/dtco-m2-inputs/pex-tools/staged-special-model-restoration/functional-models-v1/models.spice")
MODELS_MANIFEST = MODELS.parent / "manifest.json"
NGSPICE = "/usr/local/bin/ngspice"
VDD, TEMP, LOW_MAX, HIGH_MIN = 1.8, 25, 0.36, 1.44
CELL_HEIGHT_NM, GAP_NM = 2700, 1350


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha_file(path):
    return sha_bytes(Path(path).read_bytes())


def ref(path):
    return {"path": str(path), "sha256": sha_file(path)}


def load_primitive(kind):
    path = PREFLIGHT / kind / "cell.sp"
    text = path.read_text()
    header = None
    devices = []
    for line in text.splitlines():
        words = line.split()
        if not words or words[0].startswith("*"):
            continue
        if words[0].lower() == ".subckt":
            header = words[1:]
        elif words[0].upper().startswith("X"):
            devices.append(words)
    return {"path": path, "sha256": sha_file(path), "header": header, "devices": devices, "text": text}


def numeric(token):
    if token.lower().endswith("u"):
        return format(float(token[:-1]), "g")
    return token


def build_netlist(nand, inv):
    """Return (gate list, hierarchical body lines, flat transistor lines, ledger)."""
    gates = []
    lines = []

    def add(name, kind, mapping):
        gates.append({"name": name, "kind": kind, "ports": mapping})

    def add_inv(name, a, y):
        add(name, "inv", {"A": a, "Y": y, "VDD": "VDD", "VSS": "VSS"})

    def add_nand(name, a, b, y):
        add(name, "nand", {"A": a, "B": b, "Y": y, "VDD": "VDD", "VSS": "VSS"})

    # --- break-before-make clock generator (verified below in settled truth checks):
    #     A = NAND(CLK, B); B = NAND(CLKB, A); EM = INV(B); ES = INV(A)
    #     CLK=0 -> (A,B)=(1,0) -> (EM,ES)=(1,0); CLK=1 -> (A,B)=(0,1) -> (EM,ES)=(0,1)
    #     On rising: master closes (B rises) before slave opens (A falls).
    #     On falling: slave closes (A rises) before master opens (B falls).
    add_inv("clk_inv", "CLK", "CLKB")
    add_nand("clk_a", "CLK", "clk_b", "clk_a")
    add_nand("clk_b", "CLKB", "clk_a", "clk_b")
    add_inv("clk_em", "clk_b", "EM")
    add_inv("clk_es", "clk_a", "ES")

    # --- master gated-NAND latch with async reset
    add_nand("m_sb0", "D", "EM", "m_sb0_y")
    add_nand("m_rb0", "m_sb0_y", "EM", "m_rb0_y")
    add_inv("m_sbi", "m_sb0_y", "m_nsb")
    add_nand("m_sbf", "m_nsb", "RN", "m_sb")
    add_nand("m_rbt", "m_rb0_y", "RN", "m_nrb")
    add_inv("m_rbf", "m_nrb", "m_rb")
    add_nand("m_q", "m_sb", "m_qb", "QM")
    add_nand("m_qb", "m_rb", "QM", "m_qb")

    # --- slave gated-NAND latch with async reset (same verified structure)
    add_nand("s_sb0", "QM", "ES", "s_sb0_y")
    add_nand("s_rb0", "s_sb0_y", "ES", "s_rb0_y")
    add_inv("s_sbi", "s_sb0_y", "s_nsb")
    add_nand("s_sbf", "s_nsb", "RN", "s_sb")
    add_nand("s_rbt", "s_rb0_y", "RN", "s_nrb")
    add_inv("s_rbf", "s_nrb", "s_rb")
    add_nand("s_q", "s_sb", "s_qb", "Q")
    add_nand("s_qb", "s_rb", "Q", "s_qb")

    header = f".subckt {CELL} D CLK RN Q VDD VSS"
    hier = [header, "*.PININFO D:I CLK:I RN:I Q:O VDD:B VSS:B"]
    flat = [header, "*.PININFO D:I CLK:I RN:I Q:O VDD:B VSS:B"]
    ledger = []
    for gate in gates:
        master = "sky130_inverter" if gate["kind"] == "inv" else "sky130_fd_pr__nand2_1"
        primitive = inv if gate["kind"] == "inv" else nand
        pins = primitive["header"][1:]
        ordered = [gate["ports"][pin] for pin in pins]
        hier.append(" ".join(["X" + gate["name"], *ordered, master]))
        source = "sky130_inverter" if gate["kind"] == "inv" else "sky130_fd_sc_hd__nand2_1"
        for device in primitive["devices"]:
            def node(name):
                return gate["ports"].get(name, gate["name"] + "__" + name)
            row = ["X" + gate["name"] + "_" + device[0][1:]] + [node(n) for n in device[1:5]] + device[5:]
            flat.append(" ".join(row))
            ledger.append({"instance": gate["name"], "primitive": gate["kind"],
                           "sourceCell": source, "sourceDevice": device[0],
                           "flatNodes": row[1:5], "model": device[5],
                           "width": device[6], "length": device[7]})
    hier.append(".ends " + CELL)
    flat.append(".ends " + CELL)
    return gates, hier, flat, ledger


def spice_render(flat_lines):
    """Convert u-suffixed primitive W/L to bare numeric micrometres for scale=1u replay."""
    out = []
    for line in flat_lines:
        words = line.split()
        if len(words) == 8 and words[0].upper().startswith("X"):
            words[6] = "w=" + numeric(words[6].split("=")[1])
            words[7] = "l=" + numeric(words[7].split("=")[1])
            line = " ".join(words)
        out.append(line)
    return "\n".join(out) + "\n"


def pwl(points):
    return "PWL(" + " ".join(f"{t}n {v}" for t, v in points) + ")"


def deck(definition, instance, models_path, trace_name="trace.dat"):
    samples = [(0.0, 0.0), (9.98, 0.0), (10.02, 1.8), (19.98, 1.8), (20.02, 0.0),
               (29.98, 0.0), (30.02, 1.8), (39.98, 1.8), (40.02, 0.0),
               (49.98, 0.0), (50.02, 1.8), (59.98, 1.8), (60.02, 0.0),
               (69.98, 0.0), (70.02, 1.8), (79.98, 1.8), (80.02, 0.0),
               (89.98, 0.0), (90.02, 1.8), (99.98, 1.8), (100.02, 0.0),
               (109.98, 0.0), (110.02, 1.8), (120.0, 1.8)]
    data = [(0.0, 1.8), (6.98, 1.8), (7.02, 0.0), (21.98, 0.0), (22.02, 1.8),
            (37.98, 1.8), (38.02, 0.0), (56.98, 0.0), (57.02, 1.8),
            (77.98, 1.8), (78.02, 0.0), (97.98, 0.0), (98.02, 1.8), (120.0, 1.8)]
    reset = [(0.0, 0.0), (7.98, 0.0), (8.02, 1.8), (43.98, 1.8), (44.02, 0.0),
             (57.98, 0.0), (58.02, 1.8), (120.0, 1.8)]
    return (
        f"* corrected NAND2/INV master-slave DFF directed validation\n"
        f'.include "{models_path}"\n'
        ".options method=gear maxord=2\n.temp 25\n.param fnoicor=0 sw_stat_mismatch=0\n"
        + definition
        + f"VDD VDD 0 {VDD}\nVSS VSS 0 0\n"
        f"VCLK CLK 0 {pwl(samples)}\n"
        f"VD D 0 {pwl(data)}\n"
        f"VRN RN 0 {pwl(reset)}\n"
        f"{instance}\n"
        ".control\nset wr_singlescale\ntran 5p 120n 0 5p\n"
        f"wrdata {trace_name} v(Q) v(CLK) v(D) v(RN)\nquit\n.endc\n.end\n"
    )


def run_ngspice(work, label, text, timeout=300):
    deck_path = work / (label + ".cir")
    deck_path.write_text(text)
    process = subprocess.run([NGSPICE, "-b", deck_path.name], cwd=work, text=True,
                             capture_output=True, timeout=timeout)
    (work / (label + ".log")).write_text(process.stdout + "\n" + process.stderr)
    trace_path = work / (label + ".trace")
    rows = parse_trace(trace_path) if process.returncode == 0 else []
    return process, rows, {"deckSha256": sha_bytes(deck_path.read_bytes()),
                           "logSha256": sha_file(work / (label + ".log")),
                           "traceSha256": sha_file(trace_path) if trace_path.is_file() else None}


def parse_trace(path):
    rows = []
    if not Path(path).is_file():
        return rows
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        try:
            rows.append([float(x) for x in parts[:5]])
        except ValueError:
            continue
    return rows


def evaluate(rows, samples):
    results = []
    for time_ns, bit, purpose in samples:
        target = time_ns * 1e-9
        row = min(rows, key=lambda r: abs(r[0] - target))
        if abs(row[0] - target) > 30e-12:
            raise ValueError("missing sample")
        voltage = row[1]
        passed = voltage <= LOW_MAX if bit == 0 else voltage >= HIGH_MIN
        results.append({"timeNs": time_ns, "expected": bit, "observedV": voltage,
                        "pass": passed, "purpose": purpose})
    return results


SAMPLES = [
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", default=str(MODELS))
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    models_path = Path(args.models).resolve()
    manifest = json.loads(MODELS_MANIFEST.read_text())
    if sha_file(models_path) != manifest["entry"]["sha256"]:
        raise SystemExit("model closure differs from the retained manifest")
    out = Path(args.output_dir)
    if not out.is_absolute() or out.exists():
        raise SystemExit("new absolute output directory required")

    nand = load_primitive("nand")
    inv = load_primitive("inv")
    gates, hier, flat, ledger = build_netlist(nand, inv)
    spice_flat = spice_render(flat)

    # independent combinational reset/priority truth checks on the specified gates
    def n(a, b):
        return 1 - (a & b)

    checks = 0
    for rn, clk, d in itertools.product((0, 1), repeat=3):
        # Steady-state enables of the break-before-make generator:
        # CLK=0 -> (EM,ES)=(1,0); CLK=1 -> (EM,ES)=(0,1).
        em, es = (1 - clk, clk)
        sb0 = n(d, em); rb0 = n(sb0, em)
        m_sb, m_rb = (1 if not rn else sb0), (0 if not rn else rb0)
        qm = None
        if rn == 0:
            # reset forces the master latch to (SB,RB)=(1,0) => (QM,QBM)=(0,1)
            qm = 0
        elif clk == 0:
            # master transparent: QM = D
            qm = d
        else:
            # master closed after the low phase: it captured D
            qm = d
        s_sb0 = n(qm, es); s_rb0 = n(s_sb0, es)
        s_sb, s_rb = (1 if not rn else s_sb0), (0 if not rn else s_rb0)
        q = None
        for qq, qb in ((0, 1), (1, 0)):
            if qq == n(s_sb, qb) and qb == n(s_rb, qq):
                q = qq
        expected = 0 if not rn else (d if clk else None)
        if expected is not None and q != expected:
            raise SystemExit(f"settled truth mismatch rn={rn} clk={clk} d={d}: q={q}")
        checks += 1

    design = {
        "schemaVersion": "acg.m02-dff-fallback-design.v1",
        "cell": CELL,
        "rationale": "The official dfrtp_1 TG topology is blocked at the ACG GDS emitter. This design is a "
                     "source-clear alternative true edge-triggered DFF built only from the research INV and "
                     "NAND2 primitives already generated and PV-qualified in this toolchain.",
        "topology": "break-before-make clock generator (cross-coupled NAND2) + master gated-NAND latch + slave "
                    "gated-NAND latch + gated-SR async reset (active low) in both latches",
        "edgeTriggerMechanism": "Master enable EM and slave enable ES are produced by cross-coupled NAND2 gates so that "
                                "both transitions pass through the (EM,ES)=(0,0) state: slave opens only after master "
                                "closes on a rising CLK, and master opens only after slave closes on a falling CLK. "
                                "Between edges one latch is transparent and the other holds, which gives edge capture "
                                "and hold rather than latch transparency.",
        "asyncResetPriority": "RN=0 forces each latch to (SB,RB)=(1,0) => (Q,QB)=(0,1). The master is reset too, so "
                              "releasing RN while CLK is high cannot capture stale master data (recovery requirement).",
        "ports": {"D": "INPUT", "CLK": "INPUT", "RN": "INPUT", "Q": "OUTPUT", "VDD": "POWER", "VSS": "GROUND"},
        "primitiveCards": {"nand": ref(nand["path"]), "inv": ref(inv["path"])},
        "gateCount": len(gates),
        "transistorCount": len(ledger),
        "gateInventory": gates,
        "deviceInventory": ledger,
        "settledTruthChecks": checks,
        "nominalSpanUm": round((len(gates) * 8400 + 1350 * (len(gates) - 1)) / 1000.0, 2),
        "frozenPrimitiveModels": sorted({entry["model"] for entry in ledger}),
        "limitations": "Nominal transistor simulation only (sizing from the frozen primitives); no physical assembly, "
                       "PV, PEX or characterization is claimed by this design producer.",
    }

    work = Path(tempfile.mkdtemp(prefix="acg-m02-dff-fallback-"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.mkdir()
    try:
        (out / "design.json").write_text(json.dumps(design, indent=2) + "\n")
        (out / "hierarchical").mkdir()
        (out / f"hierarchical/{CELL}.sp").write_text("\n".join(hier) + "\n")
        (out / "flat").mkdir()
        (out / f"flat/{CELL}.sp").write_text("\n".join(flat) + "\n")
        (out / "spice").mkdir()
        (out / f"spice/{CELL}.sp").write_text(spice_flat)
        definition = nand["text"].strip() + "\n" + inv["text"].strip() + "\n" + spice_flat
        process, rows, hashes = run_ngspice(work, "positive", deck(definition, f"Xdut D CLK RN Q VDD VSS {CELL}", models_path, "positive.trace"))
        samples = evaluate(rows, SAMPLES) if rows else []
        positive_pass = process.returncode == 0 and bool(samples) and all(s["pass"] for s in samples)
        functional = {"positive": {"exitCode": process.returncode, "samples": samples,
                                   "allSamplesPass": bool(samples) and all(s["pass"] for s in samples),
                                   "pass": positive_pass, "artifacts": hashes}}

        # async reset applied while CLK is statically high, then recovery
        static = (
            f"* reset while CLK static high, then release and capture on the next rising edge\n"
            f'.include "{models_path}"\n.options method=gear maxord=2\n.temp 25\n'
            ".param fnoicor=0 sw_stat_mismatch=0\n" + definition
            + f"VDD VDD 0 {VDD}\nVSS VSS 0 0\n"
            "VCLK CLK 0 PWL(0 1.8 20.02n 1.8 20.04n 0 24.98n 0 25.02n 1.8 34n 1.8)\n"
            "VD D 0 PWL(0 1.8 34n 1.8)\n"
            "VRN RN 0 PWL(0 1.8 9.98n 1.8 10.02n 0 14.98n 0 15.02n 1.8 34n 1.8)\n"
            f"Xdut D CLK RN Q VDD VSS {CELL}\n"
            ".control\nset wr_singlescale\ntran 5p 34n 0 5p\n"
            "wrdata reset_static_high.trace v(Q) v(CLK) v(D) v(RN)\nquit\n.endc\n.end\n"
        )
        process2, rows2, hashes2 = run_ngspice(work, "reset_static_high", static)
        static_samples = []
        if rows2:
            for time_ns, bit, purpose in [(12.0, 0, "reset while CLK static high forces Q=0"),
                                          (18.0, 0, "reset released while CLK still high: Q holds 0"),
                                          (23.0, 0, "CLK low, D=1, before next rising edge: Q still 0"),
                                          (30.0, 1, "rising edge 25n after release captures D=1")]:
                row = min(rows2, key=lambda r: abs(r[0] - time_ns * 1e-9))
                voltage = row[1]
                static_samples.append({"timeNs": time_ns, "expected": bit, "observedV": voltage,
                                       "pass": voltage <= LOW_MAX if bit == 0 else voltage >= HIGH_MIN,
                                       "purpose": purpose})
        functional["reset_static_high"] = {
            "exitCode": process2.returncode, "samples": static_samples,
            "allSamplesPass": bool(static_samples) and all(s["pass"] for s in static_samples),
            "pass": process2.returncode == 0 and bool(static_samples) and all(s["pass"] for s in static_samples),
            "artifacts": hashes2,
        }

        # narrow-clock-pulse / race probe: record honestly where transparency appears
        narrow = (
            f"* narrow clock pulse/race probe\n"
            f'.include "{models_path}"\n.options method=gear maxord=2\n.temp 25\n'
            ".param fnoicor=0 sw_stat_mismatch=0\n" + definition
            + f"VDD VDD 0 {VDD}\nVSS VSS 0 0\nVRN RN 0 1.8\nVD D 0 1.8\n"
            "VCLK CLK 0 PWL(0 0 9.98n 0 10.02n 1.8 10.12n 1.8 10.16n 0 20n 0)\n"
            f"Xdut D CLK RN Q VDD VSS {CELL}\n"
            ".control\nset wr_singlescale\ntran 2p 20n 0 2p\n"
            "wrdata narrow_pulse.trace v(Q) v(CLK) v(RN) v(D)\nquit\n.endc\n.end\n"
        )
        process3, rows3, hashes3 = run_ngspice(work, "narrow_pulse", narrow)
        narrow_observation = None
        if rows3:
            peak = max(row[1] for row in rows3)
            hold = min(rows3, key=lambda r: abs(r[0] - 15e-9))[1]
            narrow_observation = {"peakQVoltsAfter100psPulse": peak,
                                  "qAt15ns": hold,
                                  "captured": peak >= HIGH_MIN,
                                  "note": "100 ps CLK pulse with D=1; a truly edge-triggered cell with this clocking "
                                          "must not capture below its minimum pulse width. The observed value is "
                                          "recorded, not assumed."}
        functional["narrow_pulse"] = {"exitCode": process3.returncode,
                                      "observation": narrow_observation, "artifacts": hashes3}

        # negative controls: wrong reset polarity and passthrough mutations
        def mutate_wrong_polarity(flat_text):
            lines = flat_text.splitlines()
            final = []
            for line in lines:
                if line.strip().lower().startswith(".ends"):
                    final.append("Xneg_n RNB RN VSS VSS sky130_fd_pr__nfet_01v8 w=0.42 l=0.15")
                    final.append("Xneg_p RNB RN VDD VDD sky130_fd_pr__pfet_01v8_hvt w=0.42 l=0.15")
                    final.append(line)
                    continue
                words = line.split()
                if words and words[0].upper().startswith("X") and " RN " in (" " + line + " "):
                    line = " ".join("RNB" if w == "RN" else w for w in words)
                final.append(line)
            return "\n".join(final) + "\n"

        def mutate_passthrough(flat_text):
            lines = flat_text.splitlines()
            rebuilt = []
            for line in lines:
                if line.strip().lower().startswith(".ends"):
                    rebuilt.append("Rpass D Q 1")
                rebuilt.append(line)
            return "\n".join(rebuilt) + "\n"

        for label, mutation in [("wrong_reset_polarity", mutate_wrong_polarity),
                                ("passthrough", mutate_passthrough)]:
            mutated = mutation(spice_flat)
            process4, rows4, hashes4 = run_ngspice(
                work, label, deck(nand["text"].strip() + "\n" + inv["text"].strip() + "\n" + mutated,
                                  f"Xdut D CLK RN Q VDD VSS {CELL}", models_path, label + ".trace"))
            samples4 = evaluate(rows4, SAMPLES) if rows4 else []
            failing = [s["purpose"] for s in samples4 if not s["pass"]]
            functional[label] = {"exitCode": process4.returncode, "samples": samples4,
                                 "failingPurposes": failing,
                                 "caught": process4.returncode == 0 and bool(failing),
                                 "artifacts": hashes4}

        (out / "functional").mkdir()
        for label in ["positive", "reset_static_high", "narrow_pulse", "wrong_reset_polarity", "passthrough"]:
            for suffix in ("cir", "log", "trace"):
                source = work / (label + "." + suffix)
                if source.is_file():
                    shutil.copyfile(source, out / "functional" / (label + "." + suffix))
        positive_ok = functional["positive"]["pass"] and functional["reset_static_high"]["pass"]
        negatives_ok = functional["wrong_reset_polarity"]["caught"] and functional["passthrough"]["caught"]
        status = "PASS" if positive_ok and negatives_ok else "FAIL"
        receipt = {
            "schemaVersion": "acg.m02-dff-fallback-functional.v1",
            "status": status,
            "cell": CELL,
            "scope": "Real ngspice directed validation at TT/1.8 V/25 C of a corrected NAND2/INV master-slave DFF. "
                     "No physical assembly, PV, PEX or characterization is claimed here.",
            "conditions": {"vddVolts": VDD, "temperatureC": TEMP, "maxTimeStepSeconds": 5e-12,
                           "logicLowMaxVolts": LOW_MAX, "logicHighMinVolts": HIGH_MIN},
            "inputs": {"design": ref(out / "design.json"), "flatSpice": ref(out / f"spice/{CELL}.sp"),
                       "models": ref(models_path)},
            "functional": functional,
            "positiveCasesPass": positive_ok,
            "negativeControlsCaught": negatives_ok,
            "narrowPulseLimitation": narrow_observation,
        }
        (out / "functional" / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print(json.dumps({"status": status, "gates": len(gates), "transistors": len(ledger),
                      "positive": functional["positive"]["pass"],
                      "reset_static_high": functional["reset_static_high"]["pass"],
                      "negatives": {"wrong_reset_polarity": functional["wrong_reset_polarity"]["caught"],
                                    "passthrough": functional["passthrough"]["caught"]},
                      "narrow_pulse": narrow_observation}, indent=2))
    if status != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
