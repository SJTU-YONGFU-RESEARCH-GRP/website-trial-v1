#!/usr/bin/env python3
"""Fallback DFF_SET: asynchronous-set (SN active low) variant of the validated 70T DFF.

Same break-before-make master-slave NAND2/INV architecture as the reset fallback;
only the asynchronous gating of both latches changes from reset to set:

    set  :  SB = SB0 AND SN      (NAND(SB0,SN) then invert)
            RB = RB0 OR  ~SN     (invert RB0 then NAND(.,SN))
    SN=0 forces (SB,RB)=(0,1) => (Q,QB)=(1,0), without the forbidden (0,0) state.

Gate count and transistor count are unchanged (21 gates / 70 MOS); the inverters
and NANDs swap roles inside the two gating pairs.

Writes design.json, hierarchical/flat/spice netlists and a real ngspice directed
battery: async set from power-up, set from a stored 0, set priority over a clock
edge, set release while CLK is static high + recovery sampling, narrow pulse
probe, and wrong-polarity / passthrough negative controls.
"""
import argparse
import hashlib
import itertools
import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dff_official_fallback as base  # noqa: E402

CELL = "research_nand_dff_set_v1"
CONTROL = "SN"

SAMPLES = [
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


def build_netlist(nand, inv):
    gates = []

    def add(name, kind, mapping):
        gates.append({"name": name, "kind": kind, "ports": mapping})

    def add_inv(name, a, y):
        add(name, "inv", {"A": a, "Y": y, "VDD": "VDD", "VSS": "VSS"})

    def add_nand(name, a, b, y):
        add(name, "nand", {"A": a, "B": b, "Y": y, "VDD": "VDD", "VSS": "VSS"})

    # break-before-make clock generator (same as validated reset fallback)
    add_inv("clk_inv", "CLK", "CLKB")
    add_nand("clk_a", "CLK", "clk_b", "clk_a")
    add_nand("clk_b", "CLKB", "clk_a", "clk_b")
    add_inv("clk_em", "clk_b", "EM")
    add_inv("clk_es", "clk_a", "ES")

    # master gated-NAND latch with async SET: SB = SB0 AND SN, RB = RB0 OR ~SN
    add_nand("m_sb0", "D", "EM", "m_sb0_y")
    add_nand("m_rb0", "m_sb0_y", "EM", "m_rb0_y")
    add_nand("m_sbi", "m_sb0_y", CONTROL, "m_nsb")
    add_inv("m_sbf", "m_nsb", "m_sb")
    add_inv("m_rbt", "m_rb0_y", "m_nrb")
    add_nand("m_rbf", "m_nrb", CONTROL, "m_rb")
    add_nand("m_q", "m_sb", "m_qb", "QM")
    add_nand("m_qb", "m_rb", "QM", "m_qb")

    # slave gated-NAND latch with async SET
    add_nand("s_sb0", "QM", "ES", "s_sb0_y")
    add_nand("s_rb0", "s_sb0_y", "ES", "s_rb0_y")
    add_nand("s_sbi", "s_sb0_y", CONTROL, "s_nsb")
    add_inv("s_sbf", "s_nsb", "s_sb")
    add_inv("s_rbt", "s_rb0_y", "s_nrb")
    add_nand("s_rbf", "s_nrb", CONTROL, "s_rb")
    add_nand("s_q", "s_sb", "s_qb", "Q")
    add_nand("s_qb", "s_rb", "Q", "s_qb")

    header = f".subckt {CELL} D CLK {CONTROL} Q VDD VSS"
    pininfo = f"*.PININFO D:I CLK:I {CONTROL}:I Q:O VDD:B VSS:B"
    hier = [header, pininfo]
    flat = [header, pininfo]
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


def deck(definition, instance, models_path, trace_name):
    clock = [(0.0, 0.0), (9.98, 0.0), (10.02, 1.8), (19.98, 1.8), (20.02, 0.0),
             (29.98, 0.0), (30.02, 1.8), (39.98, 1.8), (40.02, 0.0),
             (49.98, 0.0), (50.02, 1.8), (59.98, 1.8), (60.02, 0.0),
             (69.98, 0.0), (70.02, 1.8), (79.98, 1.8), (80.02, 0.0),
             (89.98, 0.0), (90.02, 1.8), (99.98, 1.8), (100.02, 0.0),
             (109.98, 0.0), (110.02, 1.8), (120.0, 1.8)]
    data = [(0.0, 0.0), (21.98, 0.0), (22.02, 1.8), (37.98, 1.8), (38.02, 0.0),
            (97.98, 0.0), (98.02, 1.8), (120.0, 1.8)]
    control = [(0.0, 0.0), (7.98, 0.0), (8.02, 1.8), (57.98, 1.8), (58.02, 0.0),
               (77.98, 0.0), (78.02, 1.8), (120.0, 1.8)]
    return (
        "* fallback DFF_SET (active-low async set) directed validation\n"
        f'.include "{models_path}"\n'
        ".options method=gear maxord=2\n.temp 25\n.param fnoicor=0 sw_stat_mismatch=0\n"
        + definition
        + f"VDD VDD 0 {base.VDD}\nVSS VSS 0 0\n"
        f"VCLK CLK 0 {base.pwl(clock)}\n"
        f"VD D 0 {base.pwl(data)}\n"
        f"V{CONTROL} {CONTROL} 0 {base.pwl(control)}\n"
        f"{instance}\n"
        ".control\nset wr_singlescale\ntran 5p 120n 0 5p\n"
        f"wrdata {trace_name} v(Q) v(CLK) v(D) v({CONTROL})\nquit\n.endc\n.end\n"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", default=str(base.MODELS))
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    models_path = Path(args.models).resolve()
    manifest = json.loads(base.MODELS_MANIFEST.read_text())
    if base.sha_file(models_path) != manifest["entry"]["sha256"]:
        raise SystemExit("model closure differs from the retained manifest")
    out = Path(args.output_dir)
    if not out.is_absolute() or out.exists():
        raise SystemExit("new absolute output directory required")

    nand = base.load_primitive("nand")
    inv = base.load_primitive("inv")
    gates, hier, flat, ledger = build_netlist(nand, inv)
    spice_flat = base.spice_render(flat)
    if len(gates) != 21 or len(ledger) != 70:
        raise SystemExit("unexpected gate/device count")

    # settled truth/priority model: SN=0 forces (SB,RB)=(0,1) => (Q,QB)=(1,0)
    def n(a, b):
        return 1 - (a & b)

    checks = 0
    for control, clk, d in itertools.product((0, 1), repeat=3):
        em, es = (1 - clk, clk)
        sb0 = n(d, em); rb0 = n(sb0, em)
        if control == 0:
            qm = 1
        else:
            qm = d
        s_sb0 = n(qm, es); s_rb0 = n(s_sb0, es)
        if control == 0:
            s_sb, s_rb = 0, 1
        else:
            s_sb, s_rb = s_sb0, s_rb0
        q = None
        for qq, qb in ((0, 1), (1, 0)):
            if qq == n(s_sb, qb) and qb == n(s_rb, qq):
                q = qq
        expected = 1 if control == 0 else (d if clk else None)
        if expected is not None and q != expected:
            raise SystemExit(f"settled truth mismatch sn={control} clk={clk} d={d}: q={q}")
        checks += 1

    design = {
        "schemaVersion": "acg.m02-dff-fallback-design.v1",
        "cell": CELL,
        "variant": "set",
        "rationale": "Async-set companion of the validated reset fallback, built only from the research INV/NAND2 cards.",
        "topology": "break-before-make clock generator (cross-coupled NAND2) + master gated-NAND latch + slave "
                    "gated-NAND latch + gated-SR async SET (active low) in both latches",
        "edgeTriggerMechanism": base.__dict__.get("EDGE_TEXT", "") or
        "Master enable EM and slave enable ES are produced by cross-coupled NAND2 gates so that both transitions pass "
        "through the (EM,ES)=(0,0) state: slave opens only after master closes on a rising CLK, and master opens only "
        "after slave closes on a falling CLK. Between edges one latch is transparent and the other holds, giving edge "
        "capture/hold rather than latch transparency.",
        "asyncSetPriority": "SN=0 forces each latch to (SB,RB)=(0,1) => (Q,QB)=(1,0). The master is set too, so "
                            "releasing SN while CLK is high cannot capture stale master data (recovery requirement).",
        "ports": {"D": "INPUT", "CLK": "INPUT", CONTROL: "INPUT", "Q": "OUTPUT", "VDD": "POWER", "VSS": "GROUND"},
        "primitiveCards": {"nand": base.ref(nand["path"]), "inv": base.ref(inv["path"])},
        "gateCount": len(gates), "transistorCount": len(ledger),
        "gateInventory": gates, "deviceInventory": ledger,
        "settledTruthChecks": checks,
        "nominalSpanUm": round((len(gates) * 8400 + 1350 * (len(gates) - 1)) / 1000.0, 2),
        "frozenPrimitiveModels": sorted({entry["model"] for entry in ledger}),
        "limitations": "Nominal transistor simulation only; physical assembly/PV/PEX are produced separately.",
    }

    work = Path(tempfile.mkdtemp(prefix="acg-m02-dff-set-"))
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
        instance = f"Xdut D CLK {CONTROL} Q VDD VSS {CELL}"

        process, rows, hashes = base.run_ngspice(
            work, "positive", deck(definition, instance, models_path, "positive.trace"))
        samples = base.evaluate(rows, SAMPLES) if rows else []
        positive_pass = process.returncode == 0 and bool(samples) and all(s["pass"] for s in samples)
        functional = {"positive": {"exitCode": process.returncode, "samples": samples,
                                   "allSamplesPass": bool(samples) and all(s["pass"] for s in samples),
                                   "pass": positive_pass, "artifacts": hashes}}

        # asynchronous set while CLK is statically high, then release and recovery
        static = (
            "* async set while CLK static high, release, then capture on next rising edge\n"
            f'.include "{models_path}"\n.options method=gear maxord=2\n.temp 25\n'
            ".param fnoicor=0 sw_stat_mismatch=0\n" + definition
            + f"VDD VDD 0 {base.VDD}\nVSS VSS 0 0\n"
            "VCLK CLK 0 PWL(0 1.8 20.02n 1.8 20.04n 0 24.98n 0 25.02n 1.8 34n 1.8)\n"
            "VD D 0 PWL(0 0 34n 0)\n"
            f"V{CONTROL} {CONTROL} 0 PWL(0 1.8 9.98n 1.8 10.02n 0 14.98n 0 15.02n 1.8 34n 1.8)\n"
            f"{instance}\n"
            ".control\nset wr_singlescale\ntran 5p 34n 0 5p\n"
            f"wrdata set_static_high.trace v(Q) v(CLK) v(D) v({CONTROL})\nquit\n.endc\n.end\n"
        )
        process2, rows2, hashes2 = base.run_ngspice(work, "set_static_high", static)
        static_samples = []
        if rows2:
            for time_ns, bit, purpose in [(12.0, 1, "set while CLK static high forces Q=1"),
                                          (18.0, 1, "set released while CLK still high: Q holds 1"),
                                          (23.0, 1, "CLK low, D=0, before next rising edge: Q still 1"),
                                          (30.0, 0, "rising edge 25n after release captures D=0")]:
                row = min(rows2, key=lambda r: abs(r[0] - time_ns * 1e-9))
                voltage = row[1]
                static_samples.append({"timeNs": time_ns, "expected": bit, "observedV": voltage,
                                       "pass": voltage <= base.LOW_MAX if bit == 0 else voltage >= base.HIGH_MIN,
                                       "purpose": purpose})
        functional["set_static_high"] = {
            "exitCode": process2.returncode, "samples": static_samples,
            "allSamplesPass": bool(static_samples) and all(s["pass"] for s in static_samples),
            "pass": process2.returncode == 0 and bool(static_samples) and all(s["pass"] for s in static_samples),
            "artifacts": hashes2,
        }

        # 100 ps clock pulse with Q set to 1 and D=0: must not capture
        narrow = (
            "* narrow clock pulse/race probe on the set variant\n"
            f'.include "{models_path}"\n.options method=gear maxord=2\n.temp 25\n'
            ".param fnoicor=0 sw_stat_mismatch=0\n" + definition
            + f"VDD VDD 0 {base.VDD}\nVSS VSS 0 0\n"
            f"V{CONTROL} {CONTROL} 0 PWL(0 0 4.98n 0 5.02n 1.8 20n 1.8)\n"
            "VD D 0 0\n"
            "VCLK CLK 0 PWL(0 0 9.98n 0 10.02n 1.8 10.12n 1.8 10.16n 0 20n 0)\n"
            f"{instance}\n"
            ".control\nset wr_singlescale\ntran 2p 20n 0 2p\n"
            f"wrdata narrow_pulse.trace v(Q) v(CLK) v({CONTROL}) v(D)\nquit\n.endc\n.end\n"
        )
        process3, rows3, hashes3 = base.run_ngspice(work, "narrow_pulse", narrow)
        narrow_observation = None
        if rows3:
            hold = min(rows3, key=lambda r: abs(r[0] - 15e-9))[1]
            narrow_observation = {"qAt15ns": hold, "captured": hold <= base.LOW_MAX,
                                  "note": "100 ps CLK pulse with D=0 while Q was async-set to 1; a truly "
                                          "edge-triggered cell with this clocking must not capture below its "
                                          "minimum pulse width. Observed value recorded, not assumed."}
        functional["narrow_pulse"] = {"exitCode": process3.returncode,
                                      "observation": narrow_observation, "artifacts": hashes3}

        def mutate_wrong_polarity(flat_text):
            lines = flat_text.splitlines()
            final = []
            for line in lines:
                if line.strip().lower().startswith(".ends"):
                    final.append(f"Xneg_n {CONTROL}B {CONTROL} VSS VSS sky130_fd_pr__nfet_01v8 w=0.42 l=0.15")
                    final.append(f"Xneg_p {CONTROL}B {CONTROL} VDD VDD sky130_fd_pr__pfet_01v8_hvt w=0.42 l=0.15")
                    final.append(line)
                    continue
                words = line.split()
                if words and words[0].upper().startswith("X") and f" {CONTROL} " in (" " + line + " "):
                    line = " ".join((CONTROL + "B") if w == CONTROL else w for w in words)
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

        for label, mutation in [("wrong_set_polarity", mutate_wrong_polarity),
                                ("passthrough", mutate_passthrough)]:
            mutated = mutation(spice_flat)
            process4, rows4, hashes4 = base.run_ngspice(
                work, label,
                deck(nand["text"].strip() + "\n" + inv["text"].strip() + "\n" + mutated,
                     instance, models_path, label + ".trace"))
            samples4 = base.evaluate(rows4, SAMPLES) if rows4 else []
            failing = [s["purpose"] for s in samples4 if not s["pass"]]
            functional[label] = {"exitCode": process4.returncode, "samples": samples4,
                                 "failingPurposes": failing,
                                 "caught": process4.returncode == 0 and bool(failing),
                                 "artifacts": hashes4}

        (out / "functional").mkdir()
        for label in ["positive", "set_static_high", "narrow_pulse", "wrong_set_polarity", "passthrough"]:
            for suffix in ("cir", "log", "trace"):
                source = work / (label + "." + suffix)
                if source.is_file():
                    shutil.copyfile(source, out / "functional" / (label + "." + suffix))
        positive_ok = functional["positive"]["pass"] and functional["set_static_high"]["pass"]
        negatives_ok = functional["wrong_set_polarity"]["caught"] and functional["passthrough"]["caught"]
        status = "PASS" if positive_ok and negatives_ok else "FAIL"
        receipt = {
            "schemaVersion": "acg.m02-dff-fallback-functional.v1",
            "status": status, "cell": CELL, "variant": "set",
            "scope": "Real ngspice directed validation at TT/1.8 V/25 C of the async-SET fallback DFF. "
                     "No physical assembly, PV, PEX or characterization is claimed here.",
            "conditions": {"vddVolts": base.VDD, "temperatureC": base.TEMP, "maxTimeStepSeconds": 5e-12,
                           "logicLowMaxVolts": base.LOW_MAX, "logicHighMinVolts": base.HIGH_MIN},
            "inputs": {"design": base.ref(out / "design.json"), "flatSpice": base.ref(out / f"spice/{CELL}.sp"),
                       "models": base.ref(models_path)},
            "functional": functional,
            "positiveCasesPass": positive_ok,
            "negativeControlsCaught": negatives_ok,
            "narrowPulseLimitation": narrow_observation,
        }
        (out / "functional" / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(json.dumps({"status": status, "cell": CELL, "gates": len(gates), "transistors": len(ledger),
                      "positive": functional["positive"]["pass"],
                      "set_static_high": functional["set_static_high"]["pass"],
                      "negatives": {"wrong_set_polarity": functional["wrong_set_polarity"]["caught"],
                                    "passthrough": functional["passthrough"]["caught"]},
                      "narrow_pulse": narrow_observation}, indent=2))
    if status != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
