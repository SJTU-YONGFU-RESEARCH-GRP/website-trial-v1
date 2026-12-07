import hashlib
import itertools
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import scan_libchar as m

class TestContract(unittest.TestCase):
    def test_native_pinned_startup_checks_actual_threads_and_hash(self):
        ng = Path("/usr/local/bin/ngspice")
        if not ng.is_file(): self.skipTest("native ngspice unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            startup = d / "spinit"
            startup.write_text("set num_threads=1\n")
            asset = {"path": str(startup), "sha256": hashlib.sha256(startup.read_bytes()).hexdigest()}
            cfg = {"ngspiceStartup": asset, "ngspiceThreads": 1}
            observed = m.verify_ngspice_startup(cfg, ng, d / "preflight")
            self.assertEqual(observed["observedThreads"], 1)
            self.assertEqual(m.ngspice_environment(cfg)["SPICE_SCRIPTS"], str(d))
            with self.assertRaisesRegex(ValueError, "actual ngspice thread"):
                m.verify_ngspice_startup({**cfg, "ngspiceThreads": 2}, ng, d / "mismatch")
            for value in (None, True, 0, -1, 65, float("nan")):
                with self.assertRaises(ValueError): m.ngspice_environment({**cfg, "ngspiceThreads": value})
            with self.assertRaises(ValueError): m.ngspice_environment({"ngspiceThreads": 1})
            fake_home = d / "home"
            fake_home.mkdir()
            (fake_home / ".spiceinit").write_text("set num_threads=8\n")
            with patch.object(m.Path, "home", return_value=fake_home):
                with self.assertRaisesRegex(ValueError, "override pinned"):
                    m.ngspice_environment(cfg)
            startup.write_text("set num_threads=8\n")
            with self.assertRaises(ValueError): m.ngspice_environment(cfg)

    def test_batch_inventory_rejects_missing_duplicate_or_mismatched_conditions(self):
        dynamic = ["r0", "r1", "r2", "r3"]
        static = ["s0", "s1"]
        self.assertEqual(m.power_batch_plan(dynamic, static), [("power", dynamic + static)])
        batches = m.power_batch_plan(dynamic, static, 1)
        self.assertEqual(batches[0], ("power-static", static))
        self.assertEqual([p for _, group in batches for p in group], static + dynamic)
        for invalid in (True, False, 0, -1, 1.5, float("nan"), 5):
            with self.assertRaises(ValueError): m.power_batch_plan(dynamic, static, invalid)
        for bad in ([('a', ['r0', 'r1', 'r2', 's0', 's1'])],
                    [('a', ['r0', 'r1', 'r2', 'r3', 's0', 's1', 'r0'])],
                    [('a', ['r0', 'r1', 'r2', 'r3', 's0', 'unknown'])],
                    [('same', dynamic), ('same', static)]):
            with self.assertRaises(ValueError): m.validate_power_batches(dynamic + static, bad)
        with self.assertRaises(ValueError): m.power_batch_plan(dynamic, ['r0'], 1)

    def test_opt_in_pretransition_preserves_legacy_default_and_bounds(self):
        config={"powerWindowSeconds":1e-4,"powerTimeStepSeconds":6e-13,"slewSeconds":[1.2e-11]}
        self.assertEqual(m.power_pretransition(config),min(1e-4/2,max(100*1.2e-11,1e-9)))
        configured={**config,"powerPretransitionSeconds":20e-9}
        windows=m.power_measurement_windows(configured)
        self.assertEqual(windows["pretransitionSeconds"],20e-9)
        self.assertEqual(windows["energyIntegrationSeconds"][0],20e-9)
        self.assertEqual(windows["baselineSwitchSecondsBySlew"],[20e-9+1.2e-11/1.2])
        for invalid in (False,0,-1,float('nan'),float('inf'),1e-12,1e-3):
            with self.assertRaises(ValueError):m.power_pretransition({**config,"powerPretransitionSeconds":invalid})

    def test_xor_sensitization_and_tables_units(self):
        cell = {"name": "XOR3", "inputs": ["A", "B", "C"], "output": "Y",
                "function": "A ^ B ^ C",
                "truthTable": {''.join(map(str, bits)): sum(bits) % 2 for bits in itertools.product((0, 1), repeat=3)}}
        arcs = m.arcs_for(cell)
        self.assertEqual(len(arcs), 12)
        batches = m.arc_batches(arcs)
        self.assertEqual(len({json.dumps(v, sort_keys=True) for v in batches.values()}), 4)
        for index, arc in enumerate(arcs):
            self.assertEqual(batches[index][arc["input"]], arc["fixed"])
        self.assertEqual(sum(a["sense"] == "negative_unate" for a in arcs), 6)
        t = {"index_1": [1e-10], "index_2": [2e-15], "values": [[3e-10]]}
        text = m.emit({"supplyVolts": 1, "temperatureC": 25}, [(cell, 2, [(arcs[0], {k: t for k in ("cell_rise", "cell_fall", "rise_transition", "fall_transition")})], {pin: {"rise_capacitance": 1e-15, "fall_capacitance": 1e-15} for pin in cell["inputs"]}, {(arcs[0]["input"], tuple(arcs[0]["fixed"].values())): {"rise_power": t, "fall_power": t}}, {"000": 1e-9})])
        self.assertIn('time_unit : "1ns"', text)
        self.assertIn('capacitive_load_unit (1, pf)', text)
        self.assertIn('index_1 ("0.1")', text)
        self.assertIn('index_2 ("0.002")', text)
        self.assertIn('values ( "0.3" )', text)
        self.assertEqual(text.count('index_1 ("0.1")'), 8)
        self.assertEqual(text.count('index_2 ("0.002")'), 8)
        abc = Path("/usr/local/bin/yosys-abc")
        if abc.is_file():
            with tempfile.TemporaryDirectory() as work:
                lib = Path(work) / "measured.lib"
                lib.write_text(text)
                parsed = subprocess.run([str(abc), "-c", "read_lib " + str(lib)], capture_output=True, text=True)
                self.assertEqual(parsed.returncode, 0, parsed.stdout + parsed.stderr)
        self.assertIn('when : "!B & !C"', text)
        cell["truthTable"]["000"] = 1
        with self.assertRaises(ValueError): m.arcs_for(cell)
    def test_explicit_body_ties_cover_every_source_port(self):
        cell = {"name": "INV", "inputs": ["A"], "output": "Y", "power": "VPWR", "ground": "VGND",
                "bodyPins": {"VPB": "VPWR", "VNB": "VGND"}}
        ports = ["A", "VGND", "VNB", "VPB", "VPWR", "Y"]
        self.assertEqual(m.pin_mapping(cell, ports), cell["bodyPins"])
        nodes = {"VPWR": "measured_vdd", "VGND": "0"}
        m.bind_body_nodes(cell, nodes)
        self.assertEqual(nodes["VPB"], "measured_vdd")
        self.assertEqual(nodes["VNB"], "0")
        for bad in ({}, {"VPB": "VGND", "VNB": "VGND"}, {"VPB": "VGND"}, {"VPB": "A", "VNB": "VGND"}, {"VPB": "OTHER", "VNB": "VGND"}, {"A": "VPWR", "VNB": "VGND"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                m.pin_mapping({**cell, "bodyPins": bad}, ports)
        for badports in (ports + ["EXTRA"], ports + ["A"], ports[:-1]):
            with self.assertRaises(ValueError): m.pin_mapping(cell, badports)

    def test_delay_summary_covers_all_arcs_and_grid_excludes_slew(self):
        cell = {"name": "INV", "inputs": ["A"], "output": "Y", "power": "VPWR", "ground": "VGND",
                "function": "!A", "truthTable": {"0": 1, "1": 0}}
        config = {"cells": [cell], "slewSeconds": [1e-11, 2e-11], "loadFarads": [1e-15, 2e-15],
                  "supplyVolts": 1.8, "temperatureC": 25, "modelSection": "tt", "models": [{"sha256": "a" * 64}],
                  "modelEntry": {"sha256": "a" * 64}, "powerWindowSeconds": 5e-9, "powerTimeStepSeconds": 5e-13}
        table = lambda rows: {"values": rows}
        timing = {"cell_rise": table([[1e-10, 2e-10], [3e-10, 4e-10]]),
                  "cell_fall": table([[2e-10, 5e-10], [4e-10, 7e-10]]),
                  "rise_transition": table([[1e-7]]), "fall_transition": table([[1e-7]])}
        cells = [(cell, 1, [(m.arcs_for(cell)[0], timing)], {}, {}, {})]
        summary = m.measured_delay_summary(config, cells)
        self.assertAlmostEqual(summary["worstCellDelayNs"], 0.7)
        self.assertNotIn("measurementWindows", summary["characterizationIdentity"]["powerSampling"])
        batched = m.measured_delay_summary({**config,"powerReplicaBatchSize":1}, cells)
        self.assertEqual(batched["characterizationIdentity"]["powerSampling"]["replicaBatchSize"],1)
        self.assertNotEqual(summary["characterizationIdentitySha256"],batched["characterizationIdentitySha256"])
        opt_in = m.measured_delay_summary({**config,"powerPretransitionSeconds":2.2e-9}, cells)
        self.assertEqual(opt_in["characterizationIdentity"]["powerSampling"]["measurementWindows"]["pretransitionSeconds"],2.2e-9)
        self.assertNotEqual(summary["characterizationIdentitySha256"],opt_in["characterizationIdentitySha256"])
        self.assertEqual(summary["characterizationIdentity"]["cells"][0]["arcs"], m.arcs_for(cell))
        changed = m.measured_delay_summary({**config, "temperatureC": 26}, cells)
        self.assertNotEqual(changed["characterizationIdentitySha256"], summary["characterizationIdentitySha256"])
        relocated = {**config, "models": [{"sha256": "a" * 64, "path": "/different/path"}]}
        self.assertEqual(m.measured_delay_summary(relocated, cells)["characterizationIdentitySha256"], summary["characterizationIdentitySha256"])

    def test_fo4_is_frozen_from_stock_cap_and_full_ramp(self):
        definition = {"method": "FO4", "fullRampSeconds": 20e-12, "referenceCell": "INV", "referenceInput": "A",
                      "referenceRiseCapacitanceFarads": 1e-15, "referenceFallCapacitanceFarads": 2e-15,
                      "referenceCapacitanceFarads": 2e-15, "multiplier": 4, "referenceArtifactSha256": "a" * 64}
        config = {"loadDefinition": definition, "slewSeconds": [12e-12], "loadFarads": [8e-15]}
        m.validate_load_definition(config)
        for key, value in (("loadFarads", [4e-15]), ("slewSeconds", [20e-12])):
            with self.assertRaises(ValueError): m.validate_load_definition({**config, key: value})
        with self.assertRaises(ValueError):
            m.validate_load_definition({**config, "loadDefinition": {**definition, "referenceCapacitanceFarads": 1e-15}})

    def test_lef_area_requires_matching_cell(self):
        self.assertEqual(m.lef_area("MACRO INV\n SIZE 2 BY 3 ;\nEND INV\n", "INV"), 6)
        with self.assertRaises(ValueError): m.lef_area("MACRO INV\n SIZE 2 BY 3 ;\nEND INV\n", "OTHER")
    def test_rejects_rail_output_with_unsettled_supply_current(self):
        cell = {"name": "INV", "inputs": ["A"], "output": "Y", "power": "VDD", "ground": "VSS", "truthTable": {"0": 1, "1": 0}}
        arc = {"input": "A", "fixed": {}, "sense": "negative_unate"}
        config = {"supplyVolts": 1.0, "temperatureC": 25, "slewSeconds": [1e-10], "loadFarads": [1e-15], "powerWindowSeconds": 5e-9, "powerTimeStepSeconds": 5e-12}
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            def simulated(*args, **kwargs):
                stop = 3 * config["powerWindowSeconds"] + 2 * config["slewSeconds"][0] / 0.6
                fall = 2 * config["powerWindowSeconds"] + config["slewSeconds"][0] / 0.6
                for name in ("r0", "r1", "s0", "s1"):
                    rows = []
                    for i in range(1001):
                        t = stop * i / 1000
                        output = 1 if name == "s0" or (name == "r0" and (t < 5e-9 or t > fall + 1e-10 / 0.6)) else 0
                        current = -1e-6 if name == "r0" else 0
                        rows.append(f"{t:.17g} {output} {current}\n")
                    (work / (name + ".dat")).write_text(''.join(rows))
                return subprocess.CompletedProcess([], 0, "", "")
            with patch.object(m.subprocess, "run", side_effect=simulated):
                with self.assertRaisesRegex(ValueError, "supply current did not settle"):
                    m.power_tables(config, cell, [arc], ["A", "Y", "VDD", "VSS"], work / "net.sp", work / "model.sp", work / "ngspice", work, 1)

    def test_native_synthetic_inverter(self):
        root = Path("/home/duhaochen/LibCharX")
        python = root / ".venv/bin/python"
        ng = Path("/usr/local/bin/ngspice")
        if not python.is_file() or not ng.is_file(): self.skipTest("native tools unavailable")
        with tempfile.TemporaryDirectory() as directory:
            d = Path(directory)
            def source(name, text):
                p = d / name; p.write_text(text)
                return {"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
            model = source("model.sp", ".model n nmos level=1 vto=0.4 kp=100u\n.model p pmos level=1 vto=-0.4 kp=50u\n")
            netlist = source("inv.sp", ".subckt INV A Y VDD VSS VPB VNB\nMp Y A VDD VPB p w=2u l=1u\nMn Y A VSS VNB n w=1u l=1u\nCin A VSS 1f\n.ends INV\n")
            lef = source("cells.lef", "MACRO INV\n SIZE 2 BY 3 ;\nEND INV\n")
            cfg = {"models": [model], "modelEntry": model, "modelSection": None, "lef": lef,
                   "supplyVolts": 1.8, "temperatureC": 25, "slewSeconds": [1e-10], "loadFarads": [1e-15, 4e-15], "powerWindowSeconds": 50e-9, "powerTimeStepSeconds": 5e-12, "powerPlateauTimeStepSeconds": 1e-9,
                   "cells": [{"name": "INV", "inputs": ["A"], "output": "Y", "power": "VDD", "ground": "VSS",
                              "bodyPins": {"VPB": "VDD", "VNB": "VSS"}, "function": "!A", "truthTable": {"0": 1, "1": 0}, "netlist": netlist}]}
            config = d / "input.json"; config.write_text(json.dumps(cfg))
            proc = subprocess.run([str(python), str(Path(m.__file__)), "--input", str(config), "--output", str(d / "out"),
                                   "--libcharx-root", str(root), "--ngspice", str(ng), "--timeout", "90"],
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 0, proc.stderr + ((d / "out/cell-0-arc-0/worker.log").read_text() if (d / "out/cell-0-arc-0/worker.log").exists() else ""))
            # Compare actual independent MOS supply-power solves, with unchanged stimulus.
            cell = cfg["cells"][0]
            args = (cell, m.arcs_for(cell), ["A", "Y", "VDD", "VSS", "VPB", "VNB"],
                    Path(netlist["path"]), Path(model["path"]), ng)
            unbatched = m.power_tables(cfg, *args, d / "unbatched-power", 90)
            batched = m.power_tables({**cfg, "powerReplicaBatchSize": 1}, *args, d / "batched-power", 90)
            plan = json.loads((d / "batched-power/power-measurement-plan.json").read_text())
            self.assertEqual(len(plan["dynamicReplicas"]), 4)
            self.assertEqual(len(plan["staticReplicas"]), 2)
            self.assertEqual(len(plan["batches"]), 5)
            self.assertTrue(all(b["status"] == "MEASURED" for b in plan["batches"]))
            for left, right in zip(unbatched, batched):
                self.assertEqual(set(left), set(right))
            for key in unbatched[0]:
                for metric in ("rise_power", "fall_power"):
                    for row_a, row_b in zip(unbatched[0][key][metric]["values"], batched[0][key][metric]["values"]):
                        for a, b in zip(row_a, row_b):
                            self.assertLessEqual(abs(a-b)/max(abs(a),abs(b)) if a or b else 0, .05)
            for key, a in unbatched[1].items():
                b = batched[1][key]
                self.assertLessEqual(abs(a-b)/max(abs(a),abs(b)) if a or b else 0, .05)
            lib = (d / "out/characterized.lib").read_text()
            self.assertIn("negative_unate", lib)
            self.assertIn("cell_rise", lib)
            self.assertIn("internal_power", lib)
            self.assertIn("leakage_power", lib)
            self.assertIn("rise_capacitance", lib)
            sta = Path("/usr/local/bin/sta")
            if sta.is_file():
                script = d / "check.tcl"
                verilog = d / "top.v"
                verilog.write_text("module top(input A, output Y); INV u1(.A(A), .Y(Y)); endmodule\n")
                script.write_text(f'read_liberty {d / "out/characterized.lib"}\nread_verilog {verilog}\nlink_design top\ncreate_clock -period 10 [get_ports A]\nset_power_activity -global -activity 0.2\nreport_power\nexit\n')
                parsed = subprocess.run([str(sta), "-exit", str(script)], capture_output=True, text=True, timeout=20)
                self.assertEqual(parsed.returncode, 0, parsed.stdout + parsed.stderr)
                self.assertNotIn("Error:", parsed.stdout + parsed.stderr)
                self.assertIn("Total", parsed.stdout + parsed.stderr)

    def test_opensta_internal_energy_and_leakage_scaling(self):
        sta = Path("/usr/local/bin/sta")
        if not sta.is_file(): self.skipTest("OpenSTA unavailable")
        cell = {"name": "INV", "inputs": ["A"], "output": "Y", "function": "!A"}
        arc = {"input": "A", "fixed": {}, "sense": "negative_unate"}
        timing = {"index_1": [1e-10], "index_2": [1e-15], "values": [[1e-10]]}
        energy = {"index_1": [1e-10], "index_2": [1e-15], "values": [[1e-12]]}
        library = m.emit({"supplyVolts": 1.8, "temperatureC": 25}, [(cell, 1,
            [(arc, {k: timing for k in ("cell_rise", "cell_fall", "rise_transition", "fall_transition")})],
            {"A": {"rise_capacitance": 1e-15, "fall_capacitance": 1e-15}},
            {("A", ()): {"rise_power": energy, "fall_power": energy}}, {"0": 1e-9, "1": 1e-9})])
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "test.lib").write_text(library)
            (d / "top.v").write_text("module top(input A, output Y); INV u(.A(A),.Y(Y)); endmodule\n")
            (d / "run.tcl").write_text(f'read_liberty {d}/test.lib\nread_verilog {d}/top.v\nlink_design top\ncreate_clock -period 10 [get_ports A]\nset_power_activity -global -activity 0.2\nreport_power\nexit\n')
            proc = subprocess.run([str(sta), "-exit", str(d / "run.tcl")], capture_output=True, text=True, timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            total = next(line for line in proc.stdout.splitlines() if line.startswith("Total ")).split()
            # A 10 ns clock produces 2e8 output edges/s, each costing 1 pJ.
            self.assertAlmostEqual(float(total[1]), 2e-4, delta=1e-7)
            self.assertAlmostEqual(float(total[3]), 1e-9, delta=1e-12)

    def test_native_synthetic_xor3(self):
        root = Path("/home/duhaochen/LibCharX")
        python, ng = root / ".venv/bin/python", Path("/usr/local/bin/ngspice")
        if not python.is_file() or not ng.is_file(): self.skipTest("native tools unavailable")
        with tempfile.TemporaryDirectory() as directory:
            d = Path(directory)
            def source(name, text):
                p = d / name; p.write_text(text)
                return {"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
            model = source("model.sp", ".model n nmos level=1 vto=0.4 kp=100u\n.model p pmos level=1 vto=-0.4 kp=50u\n")
            netlist = source("xor.sp", """.subckt XOR2 A B Y VDD VSS
Mpa NA A VDD VDD p w=2u l=1u
Mna NA A VSS VSS n w=1u l=1u
Mpb NB B VDD VDD p w=2u l=1u
Mnb NB B VSS VSS n w=1u l=1u
M1 Y NB A VSS n w=2u l=1u
M2 Y B A VDD p w=4u l=1u
M3 Y B NA VSS n w=2u l=1u
M4 Y NB NA VDD p w=4u l=1u
.ends XOR2
.subckt XOR3 A B C Y VDD VSS
X1 A B T VDD VSS XOR2
X2 T C Y VDD VSS XOR2
CinA A VSS 1f
CinB B VSS 1f
CinC C VSS 1f
.ends XOR3
""")
            lef = source("cells.lef", "MACRO XOR3\n SIZE 4 BY 3 ;\nEND XOR3\n")
            cfg = {"models": [model], "modelEntry": model, "modelSection": None, "lef": lef,
                   "supplyVolts": 1.8, "temperatureC": 25, "slewSeconds": [1e-10], "loadFarads": [1e-15], "powerWindowSeconds": 5e-9, "powerTimeStepSeconds": 5e-12,
                   "cells": [{"name": "XOR3", "inputs": ["A", "B", "C"], "output": "Y", "power": "VDD", "ground": "VSS",
                              "function": "A ^ B ^ C", "truthTable": {''.join(map(str, bits)): sum(bits) % 2 for bits in itertools.product((0, 1), repeat=3)}, "netlist": netlist}]}
            config = d / "input.json"; config.write_text(json.dumps(cfg))
            proc = subprocess.run([str(python), str(Path(m.__file__)), "--input", str(config), "--output", str(d / "out"),
                                   "--libcharx-root", str(root), "--ngspice", str(ng), "--timeout", "90"], capture_output=True, text=True, timeout=180)
            logs = '\n'.join(p.read_text() for p in (d / "out").glob("*/worker.log"))
            self.assertEqual(proc.returncode, 0, proc.stderr + logs)
            lib = (d / "out/characterized.lib").read_text()
            self.assertEqual(lib.count("timing ()"), 12)
            self.assertEqual(lib.count("negative_unate"), 6)
            self.assertEqual(lib.count("positive_unate"), 6)
            sta = Path("/usr/local/bin/sta")
            if sta.is_file():
                script = d / "check.tcl"
                script.write_text(f'read_liberty {d / "out/characterized.lib"}\nexit\n')
                parsed = subprocess.run([str(sta), "-exit", str(script)], capture_output=True, text=True, timeout=20)
                self.assertEqual(parsed.returncode, 0, parsed.stdout + parsed.stderr)
                self.assertNotIn("Error:", parsed.stdout + parsed.stderr)

if __name__ == "__main__": unittest.main()
