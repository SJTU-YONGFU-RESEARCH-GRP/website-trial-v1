#!/usr/bin/env python3
"""Isolated producer tests. Synthetic traces/stub children are NOT SPICE evidence."""
import copy
import json
import math
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
import unittest

import sequential_bridge_contract as contract
import sequential_direct as direct


def make_contract(kind="negative_latch", active=0):
    roles = ["D", "Q", "VDD", "VSS", "G"] if kind == "negative_latch" else [
        "D", "Q", "VDD", "VSS", "C", "R" if kind == "rising_reset_dff" else "S"]
    policies = {a["id"]: {"passDirection": "increasing", "resolutionSeconds": 5e-12,
        "repeats": 2, "constraintAcceptanceCriterion": {"kind": "state_only"}}
        for a in contract.constraint_arcs(kind)}
    return contract.make_contract(kind, {r: r for r in roles}, [
        {"vddV": 1.9, "vssV": .1, "temperatureC": 85, "corner": "tt"}],
        {"slewsSeconds": [12e-12], "loadsFarads": [8e-15],
         "constraintSlewsSeconds": [20e-12]}, policies,
        {"minimumDurationSeconds": 100e-12, "maximumSampleGapSeconds": 5e-12},
        None if kind == "negative_latch" else active)


def simulation(c):
    return {"settleSeconds": 1e-9, "windowSeconds": 200e-12, "timeStepSeconds": .5e-12,
            "perRunTimeoutSeconds": 2, "totalTimeoutSeconds": 10, "maximumBracketTrials": 64,
            "constraintRangesSeconds": {a["id"]: ([6e-9, 12e-9] if a["kind"] == "pulse"
                else [-200e-12, 200e-12]) for a in c["constraintArcs"]}}


def state_at(c, plan, t):
    """Independent ideal state machine, NOT direct producer's phase declarations."""
    state = dict(plan["initial"])
    # Every bench begins with asserted FF control or a transparent latch.
    q = state["D"] if c["kind"] == "negative_latch" else int(c["kind"] == "rising_set_dff")
    for when, role, value, _ in plan["events"]:
        if when > t:
            break
        previous = dict(state)
        state[role] = value
        if c["kind"] == "negative_latch":
            if state["G"] == 0:
                q = state["D"]
        else:
            ctrl = "R" if c["kind"] == "rising_reset_dff" else "S"
            if state[ctrl] == c["control"]["activeLevel"]:
                q = int(ctrl == "S")
            elif role == "C" and previous["C"] == 0 and value == 1:
                q = state["D"]
    return dict(state, Q=q)


def selected(c, category, predicate=lambda m: True):
    return next(m for m in contract.expected_metrics(c).values()
                if m["category"] == category and predicate(m))


def physical_payload(folder, kind="negative_latch"):
    root = Path(folder)
    c = make_contract(kind)
    pins = [r for r in c["pins"]]
    source = root/"logical.sp"
    source.write_text(".subckt cell "+" ".join(pins)+"\nM0 Q D VSS VSS n W=1u L=.15u\n.ends cell\n")
    gds = root/"cell.gds"
    gds.write_bytes(b"TEST FILE ONLY; not physical qualification")
    pex = root/"cell.rc.sp"
    pex.write_text(source.read_text())
    pv = root/"pv.json"
    pv.write_text(json.dumps({"source": direct.reference(source), "gds": direct.reference(gds)}))
    extractor, technology = root/"extractor.py", root/"tech.py"
    extractor.write_text("# synthetic fixture\n")
    technology.write_text("# synthetic fixture\n")
    evidence = root/"pex.json"
    evidence.write_text(json.dumps({"schemaVersion": "acg.extracted-spice.v1", "tool": "KLayout",
        "status": "PASS", "gdsSha256": direct.sha(gds), "extractedNetlistSha256": direct.sha(pex),
        "extractionScope": "parasitic-rc", "parasiticsIncluded": True, "spiceScale": None,
        "extractor": direct.reference(extractor), "technology": direct.reference(technology)}))
    models = root/"models.sp"
    models.write_text(".lib tt\n.model n nmos level=1 vto=.4 kp=20u\n.endl tt\n")
    model = {"entry": direct.reference(models), "files": [direct.reference(models)],
             "sectionsByCorner": {"tt": "tt"}}
    closure = root/"models.json"
    closure.write_text(json.dumps(model))
    startup = root/"spinit"
    startup.write_text("set num_threads=1\n")
    refs = {"source": source, "gds": gds, "physicalPv": pv, "pex": evidence,
            "modelClosure": closure, "directProducer": Path(direct.__file__),
            "libcharxProducer": Path(__file__), "simulator": Path("/usr/bin/true")}
    return {"schemaVersion": direct.SCHEMA, "contract": c,
        "bindings": {k: direct.reference(p) for k, p in refs.items()},
        "extractedNetlist": direct.reference(pex), "extractionEvidence": direct.reference(evidence),
        "circuit": {"subckt": "cell", "portRoles": {p: p for p in pins}, "spiceScale": None},
        "models": model, "ngspiceStartup": direct.reference(startup), "simulation": simulation(c)}


def restored_payload(folder):
    p = physical_payload(folder)
    raw = Path(p["extractedNetlist"]["path"])
    # Deliberately distinct raw/source models; only the named token may change.
    raw.write_text(".subckt cell D Q VDD VSS G\nX1 Q D VSS VSS n W=1 L=.15\n.ends cell\n")
    source = Path(p["bindings"]["source"]["path"])
    source.write_text(raw.read_text().replace("VSS n W=", "VSS special_n W="))
    restored = Path(folder)/"restored.rc.sp"
    restored.write_bytes(source.read_bytes())
    p["bindings"]["source"] = direct.reference(source)
    evidence_path = Path(p["extractionEvidence"]["path"])
    evidence = json.loads(evidence_path.read_text())
    evidence["extractedNetlistSha256"] = direct.sha(raw)
    evidence_path.write_text(json.dumps(evidence))
    p["extractionEvidence"] = p["bindings"]["pex"] = direct.reference(evidence_path)
    p["extractedNetlist"] = direct.reference(restored)
    assets = {"source": p["bindings"]["source"], "gds": p["bindings"]["gds"],
              "pvSummary": p["bindings"]["physicalPv"], "rawPex": direct.reference(raw),
              "pexEvidence": p["extractionEvidence"]}
    receipt = {"schemaVersion":"acg.pex-model-restoration.v1", "status":"PASS",
        "assets": assets, "request":{"schemaVersion":"acg.pex-model-restoration-input.v1",
            "assets":assets, "expectedModelCounts":{"special_n":1}},
        "sourceModelCounts":{"special_n":1}, "restoredModelCounts":{"special_n":1},
        "restoredNetlistSha256":direct.sha(restored), "deviceCount":1,
        "geometryAssignmentUnique":True, "connectivityAssignmentUnique":True,
        "allOtherBytesPreserved":True,
        "changedModelTokens":[{"device":"X1","from":"n","to":"special_n"}]}
    receipt_path = Path(folder)/"restoration.json"
    receipt_path.write_text(json.dumps(receipt))
    p["modelRestoration"] = direct.reference(receipt_path)
    return p


def actual_refs():
    return {name: {"path": "/synthetic-test/"+name, "sha256": "a"*64}
            for name in ("deck", "waveform", "rawMeasurement")}


def trace_for(c, plan, step=1e-12):
    pvt = c["conditions"][0]
    n = math.ceil(plan["stopSeconds"]/step)
    times = [i*plan["stopSeconds"]/n for i in range(n+1)]
    trace = {"time": times}
    for role in (*direct.input_roles(c), "Q"):
        trace["v(sd_"+role.lower()+")"] = [pvt["vssV"]+state_at(c, plan, t)[role]*(
            pvt["vddV"]-pvt["vssV"]) for t in times]
    trace["i(vsup)"] = [-1e-9 for _ in times]
    trace["i(vret)"] = [1e-9 for _ in times]
    return trace


def values_for(c, plan, meta):
    interval = plan["afterInterval"] if meta["category"] == "leakage" else plan["energyInterval"]
    duration = interval[1]-interval[0]
    return {"sd_charge_vsup": -1e-9*duration, "sd_charge_vret": 1e-9*duration,
            "sd_previous_vsup": -1e-9*duration, "sd_previous_vret": 1e-9*duration,
            "sd_delay": 33.12345678912345e-12, "sd_transition": 12.123456789e-12}


class StimulusTests(unittest.TestCase):
    def test_all_three_kind_before_after_and_each_intermediate_phase(self):
        for kind in contract.KINDS:
            for active in ([None] if kind == "negative_latch" else [0, 1]):
                c = make_contract(kind, active)
                self.assertEqual(len(c["quietStates"]), 6 if kind == "negative_latch" else 12)
                self.assertEqual(len(c["events"]), 12 if kind == "negative_latch" else 36)
                for meta in contract.expected_metrics(c).values():
                    if meta["category"] == "capacitance":
                        continue
                    coord = (8e-9 if meta.get("arc", {}).get("kind") == "pulse" else 200e-12
                             ) if meta["category"] == "constraint" else None
                    plan = direct.make_plan(c, meta, simulation(c), coord)
                    for key, interval in (("before", plan["beforeInterval"]),
                                          ("after", plan["afterInterval"])):
                        self.assertEqual(state_at(c, plan, sum(interval)/2), plan[key],
                                         (kind, active, meta["identity"], key))
                    for phase in plan["phases"].values():
                        self.assertEqual(state_at(c, plan, (phase["start"]+phase["end"])/2),
                                         phase["state"])
                    # Build every PWL independently to detect redundant/overlap.
                    for role in direct.input_roles(c):
                        direct.pwl(plan["initial"][role], [(t, v, s) for t, r, v, s in
                            plan["events"] if r == role], meta["condition"], plan["stopSeconds"])

    def test_latch_opaque_high_requires_data_change_and_hold_before_open(self):
        c = make_contract()
        meta = selected(c, "constraint", lambda m: m["arc"]["id"] == "pulse_G_high")
        plan = direct.make_plan(c, meta, simulation(c), 8e-9)
        start, end = plan["sweepPulse"].values()
        self.assertEqual(state_at(c, plan, start-100e-12), {"D": 0, "G": 0, "Q": 0})
        phase = plan["phases"]["data_changed_while_opaque_hold"]
        self.assertEqual(state_at(c, plan, phase["start"]), {"D": 1, "G": 1, "Q": 0})
        self.assertLess(phase["end"], end)
        with self.assertRaisesRegex(direct.Unavailable, "too short"):
            direct.make_plan(c, meta, simulation(c), 100e-12)

    def test_signed_setup_hold_recovery_removal_schedule(self):
        c = make_contract("rising_reset_dff")
        for name in ("setup_D_rise", "hold_D_fall", "recovery_R", "removal_R"):
            meta = selected(c, "constraint", lambda m: m["arc"]["id"] == name)
            for coordinate in (-123e-12, 123e-12):
                p = direct.make_plan(c, meta, simulation(c), coordinate)
                recent = [(t, r) for t, r, _, _ in p["events"] if t > 9e-9]
                tclock = next(t for t, r in recent if r == "C")
                tdata = next(t for t, r in recent if r == ("D" if name.startswith(("setup", "hold")) else "R"))
                measured = tclock-tdata if name.startswith(("setup", "recovery")) else tdata-tclock
                self.assertAlmostEqual(measured, coordinate, delta=1e-23)

    def test_events_include_asserted_control_clock_and_data_no_toggle(self):
        for kind, control, forced in (("rising_reset_dff", "R", 0), ("rising_set_dff", "S", 1)):
            c = make_contract(kind)
            found = []
            for event in c["events"]:
                if event["before"][control] == 0 and event["input"] in ("C", "D"):
                    p = direct.make_plan(c, selected(c, "eventEnergy",
                        lambda m: m["event"]["id"] == event["id"]), simulation(c))
                    self.assertEqual(state_at(c, p, sum(p["afterInterval"])/2)["Q"], forced)
                    self.assertFalse(event["outputToggle"])
                    found.append(event)
            self.assertEqual(len(found), 8)

    def test_deck_exact_port_order_body_mapping_units_and_native_precision(self):
        with tempfile.TemporaryDirectory() as folder:
            payload = physical_payload(folder)
            c, _, ports = direct.validate_request(payload)
            payload["circuit"]["orderedPorts"] = ports
            meta = selected(c, "timing")
            plan = direct.make_plan(c, meta, payload["simulation"])
            deck = direct.build_deck(payload, c, meta, plan, 1e-12)
            self.assertIn("Xcell sd_d sd_g sd_q sd_vdd sd_vss cell", deck)
            self.assertIn("SD_MEAS_BEGIN", deck)
            self.assertIn("TRIG v(sd_d)", deck)
            self.assertIn("VAL=1", deck)  # half rail 0.1 + 0.5*1.8
            self.assertIn(".temp 85", deck)
            self.assertNotIn(".ic ", deck)
            self.assertNotIn("uic", deck.lower())
            self.assertIn("INTEG i(VRET)", deck)


class ArtifactTests(unittest.TestCase):
    def test_flat_tt_include_and_single_geometry_scale(self):
        for scale in (None, "1u"):
            with self.subTest(scale=scale), tempfile.TemporaryDirectory() as folder:
                p = physical_payload(folder)
                model_path = Path(p["models"]["entry"]["path"])
                model_path.write_text((".option scale=1u\n" if scale else "")+
                                      ".model n nmos level=1\n")
                p["models"].update(entry=direct.reference(model_path),
                    files=[direct.reference(model_path)], sectionsByCorner={"tt":None})
                closure = Path(p["bindings"]["modelClosure"]["path"])
                closure.write_text(json.dumps(p["models"]))
                p["bindings"]["modelClosure"] = direct.reference(closure)
                p["circuit"]["spiceScale"] = scale
                evidence_path = Path(p["extractionEvidence"]["path"])
                evidence = json.loads(evidence_path.read_text())
                evidence["spiceScale"] = scale
                evidence_path.write_text(json.dumps(evidence))
                p["extractionEvidence"] = p["bindings"]["pex"] = direct.reference(evidence_path)
                c, _, ports = direct.validate_request(p)
                p["circuit"]["orderedPorts"] = ports
                meta = selected(c, "timing")
                deck = direct.build_deck(p, c, meta, direct.make_plan(c, meta, p["simulation"]), .5e-12)
                self.assertIn('.include "'+str(model_path)+'"', deck)
                self.assertNotIn(".lib ", deck)
                self.assertNotIn(".option scale=", deck)  # closure owns it, or no scale
        with tempfile.TemporaryDirectory() as folder:
            model_path = Path(folder)/"scale.sp"
            for content, expected in ((".option scale=1u\n.option scale=1u\n","duplicate"),
                                      (".option scale=1\n","differs"),
                                      (".option scale=bogus\n","unsupported")):
                model_path.write_text(content)
                with self.assertRaisesRegex(ValueError, expected):
                    direct.geometry_scale([model_path], "1u")
            model_path.write_text(".option scale=1u\n")
            with self.assertRaisesRegex(ValueError, "differs"):
                direct.geometry_scale([model_path], None)

    def test_restoration_exact_raw_chain_and_model_only_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            p = restored_payload(folder)
            _, inventory, _ = direct.validate_request(p)
            self.assertIn(str(Path(folder)/"cell.rc.sp"), inventory)
        for corrupt in ("raw_binding", "source_binding", "gds_binding", "pv_binding",
                        "pex_binding", "status", "unique", "count", "extra_bytes", "token"):
            with self.subTest(corrupt=corrupt), tempfile.TemporaryDirectory() as folder:
                p = restored_payload(folder)
                path = Path(p["modelRestoration"]["path"])
                r = json.loads(path.read_text())
                if corrupt.endswith("_binding"):
                    field = {"raw_binding":"rawPex","source_binding":"source",
                             "gds_binding":"gds","pv_binding":"pvSummary","pex_binding":"pexEvidence"}[corrupt]
                    other = Path(folder)/"wrong"
                    other.write_text("hash-valid wrong artifact")
                    r["assets"][field] = direct.reference(other)
                    r["request"]["assets"] = copy.deepcopy(r["assets"])
                elif corrupt == "status":
                    r["status"] = "FAIL"
                elif corrupt == "unique":
                    r["connectivityAssignmentUnique"] = False
                elif corrupt == "count":
                    r["deviceCount"] = 2
                elif corrupt == "token":
                    r["changedModelTokens"][0]["device"] = "X99"
                else:
                    netlist = Path(p["extractedNetlist"]["path"])
                    netlist.write_text(netlist.read_text().replace("W=1", "W=2"))
                    p["extractedNetlist"] = direct.reference(netlist)
                    r["restoredNetlistSha256"] = p["extractedNetlist"]["sha256"]
                path.write_text(json.dumps(r))
                p["modelRestoration"] = direct.reference(path)
                with self.assertRaises(ValueError):
                    direct.validate_request(p)

    def test_retargeted_alias_rejected_even_when_original_target_is_unchanged(self):
        for field in ("extractedNetlist", "ngspiceStartup", "simulator", "model"):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as folder:
                p = physical_payload(folder)
                ref = (p["bindings"]["simulator"] if field == "simulator" else
                       p["models"]["entry"] if field == "model" else p[field])
                original = Path(ref["path"])
                alias = Path(folder)/("alias-"+field)
                alias.symlink_to(original)
                replacement = Path(folder)/("replacement-"+field)
                replacement.write_bytes(original.read_bytes())  # same bytes, different identity
                aliased = {"path": str(alias), "sha256": ref["sha256"]}
                if field == "simulator":
                    p["bindings"]["simulator"] = aliased
                elif field == "model":
                    p["models"]["entry"] = aliased
                    p["models"]["files"] = [aliased]
                    closure = Path(p["bindings"]["modelClosure"]["path"])
                    closure.write_text(json.dumps(p["models"]))
                    p["bindings"]["modelClosure"] = direct.reference(closure)
                else:
                    p[field] = aliased
                _, inventory, _ = direct.validate_request(p)
                alias.unlink()
                alias.symlink_to(replacement)
                self.assertEqual(direct.sha(original), ref["sha256"])
                with self.assertRaisesRegex(ValueError, "changed/missing"):
                    direct.revalidate(inventory)

    def test_include_alias_is_bound_and_startup_copy_is_pinned(self):
        with tempfile.TemporaryDirectory() as folder:
            p = physical_payload(folder)
            model = Path(p["models"]["entry"]["path"])
            leaf = Path(folder)/"leaf.sp"
            leaf.write_text(".model n nmos level=1\n")
            alias = Path(folder)/"leaf-alias.sp"
            alias.symlink_to(leaf)
            model.write_text('.lib tt\n.include "leaf-alias.sp"\n.endl tt\n')
            p["models"]["entry"] = direct.reference(model)
            p["models"]["files"] = [direct.reference(model), direct.reference(leaf)]
            closure = Path(p["bindings"]["modelClosure"]["path"])
            closure.write_text(json.dumps(p["models"]))
            p["bindings"]["modelClosure"] = direct.reference(closure)
            producer = direct.DirectProducer(p, Path(folder)/"runs")
            self.assertEqual(direct.sha(producer.private/"spinit"), p["ngspiceStartup"]["sha256"])
            alternate = Path(folder)/"alternate.sp"
            alternate.write_bytes(leaf.read_bytes())
            alias.unlink()
            alias.symlink_to(alternate)
            with self.assertRaisesRegex(ValueError, "changed/missing"):
                direct.revalidate(producer.inventory)

    def test_actual_file_inventory_and_final_rehash(self):
        with tempfile.TemporaryDirectory() as folder:
            payload = physical_payload(folder)
            _, inventory, _ = direct.validate_request(payload)
            direct.revalidate(inventory)
            Path(payload["models"]["entry"]["path"]).write_text("changed")
            with self.assertRaisesRegex(ValueError, "changed/missing"):
                direct.revalidate(inventory)

    def test_hash_valid_pex_units_gds_and_port_semantics_rejected(self):
        for field in ("spiceScale", "gdsSha256", "extractedNetlistSha256", "parasiticsIncluded"):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as folder:
                p = physical_payload(folder)
                path = Path(p["extractionEvidence"]["path"])
                evidence = json.loads(path.read_text())
                evidence[field] = "bad"
                path.write_text(json.dumps(evidence))
                p["extractionEvidence"] = direct.reference(path)
                p["bindings"]["pex"] = p["extractionEvidence"]
                with self.assertRaises(ValueError):
                    direct.validate_request(p)
        with tempfile.TemporaryDirectory() as folder:
            p = physical_payload(folder)
            p["circuit"]["portRoles"]["D"] = "VSS"
            with self.assertRaisesRegex(ValueError, "pin identity"):
                direct.validate_request(p)

    def test_include_outside_closure_rejected_with_correct_file_hashes(self):
        with tempfile.TemporaryDirectory() as folder:
            p = physical_payload(folder)
            path = Path(p["models"]["entry"]["path"])
            path.write_text('.include "/etc/passwd"\n')
            model = direct.reference(path)
            p["models"]["entry"] = model
            p["models"]["files"] = [model]
            closure = Path(p["bindings"]["modelClosure"]["path"])
            closure.write_text(json.dumps(p["models"]))
            p["bindings"]["modelClosure"] = direct.reference(closure)
            with self.assertRaisesRegex(ValueError, "outside frozen"):
                direct.validate_request(p)

    def test_latch_delay_criterion_and_missing_supported_corner_fail_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            p = physical_payload(folder)
            key = "setup_D_rise"
            p["contract"]["bracketPolicies"][key]["constraintAcceptanceCriterion"] = {
                "kind": "state_and_delay", "maxRelativeDegradation": .1, "absoluteMarginSeconds": 0}
            with self.assertRaisesRegex(direct.Unavailable, "state_only"):
                direct.validate_request(p)
        with tempfile.TemporaryDirectory() as folder:
            p = physical_payload(folder)
            p["models"]["sectionsByCorner"] = {}
            closure = Path(p["bindings"]["modelClosure"]["path"])
            closure.write_text(json.dumps(p["models"]))
            p["bindings"]["modelClosure"] = direct.reference(closure)
            with self.assertRaisesRegex(ValueError, "corner missing"):
                direct.validate_request(p)

    def test_startup_and_sampling_require_explicit_one_thread_and_resolution(self):
        with tempfile.TemporaryDirectory() as folder:
            p = physical_payload(folder)
            startup = Path(p["ngspiceStartup"]["path"])
            startup.write_text("set num_threads=2\n")
            p["ngspiceStartup"] = direct.reference(startup)
            with self.assertRaisesRegex(ValueError, "one-thread"):
                direct.validate_request(p)
        with tempfile.TemporaryDirectory() as folder:
            p = physical_payload(folder)
            p["simulation"]["timeStepSeconds"] = 2e-12
            with self.assertRaisesRegex(ValueError, "sampling|coarse"):
                direct.validate_request(p)


class MeasurementsTests(unittest.TestCase):
    def test_native_precision_requires_observed_accuracy_not_env_or_padded_digits(self):
        values = dict(direct.PRECISION_PROBE)
        log = "SD_MEAS_BEGIN\n"+"\n".join(k+" = "+format(v, ".17e") for k, v in values.items())+"\nSD_MEAS_END"
        parsed, _ = direct.measurement_values(log)
        self.assertTrue(direct.validate_precision(parsed)["passed"])
        rounded = {k: float(format(v, ".5e")) for k, v in values.items()}
        padded = "SD_MEAS_BEGIN\n"+"\n".join(k+" = "+format(v, ".17e") for k, v in rounded.items())+"\nSD_MEAS_END"
        parsed, _ = direct.measurement_values(padded)
        with self.assertRaisesRegex(ValueError, "precision capability"):
            direct.validate_precision(parsed)
        short = log.replace(format(values["sd_probe_delay"], ".17e"), format(values["sd_probe_delay"], ".5e"))
        with self.assertRaisesRegex(ValueError, "precision17"):
            direct.measurement_values(short)
        with self.assertRaises(ValueError):
            direct.validate_precision({})

    def test_supply_energy_is_commonmode_invariant_and_excludes_input_return(self):
        c = make_contract()
        for category in ("eventEnergy", "leakage"):
            outputs = []
            for vss in (0.0, .125, -.5):
                shifted = copy.deepcopy(c)
                shifted["conditions"][0].update(vssV=vss, vddV=vss+1.8)
                meta = selected(shifted, category)
                plan = direct.make_plan(shifted, meta, simulation(shifted))
                trace = trace_for(shifted, plan)
                values = values_for(shifted, plan, meta)
                trace["i(vret)"] = [v*37 for v in trace["i(vret)"]]
                values["sd_charge_vret"] *= 37
                values["sd_previous_vret"] *= 37
                measured = direct.measured_record(meta, plan, trace, values, actual_refs(), "commonmode")
                outputs.append(measured["value"])
                with tempfile.TemporaryDirectory() as folder:
                    payload = physical_payload(folder)
                    payload["circuit"]["orderedPorts"] = list(shifted["pins"])
                    deck = direct.build_deck(payload, shifted, meta, plan, .5e-12)
                self.assertIn("VSUP sd_vdd sd_vss ", deck)
                self.assertIn("VIN_D sd_d sd_vss PWL(", deck)
                self.assertEqual(direct.pwl(0, [(1e-9, 1, 12e-12)], meta["condition"], 2e-9),
                                 direct.pwl(0, [(1e-9, 1, 12e-12)], {"vssV":0,"vddV":1.8}, 2e-9))
            self.assertTrue(all(abs(v-outputs[0]) <= 4*math.ulp(outputs[0]) for v in outputs))

    def test_raw_meas_preserves_seventeen_digits_ignores_later_print(self):
        text = "SD_MEAS_BEGIN\nsd_delay = 3.31234567891234500e-11\nSD_MEAS_END\nsd_delay = 3.3e-11"
        values, raw = direct.measurement_values(text)
        self.assertEqual(values["sd_delay"], 3.312345678912345e-11)
        self.assertIn("3.31234567891234500e-11", raw)
        for bad in ("sd_delay = NaN", "sd_delay = 1\nsd_delay = 2"):
            with self.assertRaises(ValueError):
                direct.measurement_values("SD_MEAS_BEGIN\n"+bad+"\nSD_MEAS_END")
        with self.assertRaises(ValueError):
            direct.measurement_values(text+"SD_MEAS_BEGIN")

    def test_actual_waveform_header_nonfinite_time_order_and_gap(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"wave.dat"
            good = "time v(sd_d) v(sd_q) i(vsup) i(vret)\n0 0 0 -1 1\n1 0 0 -1 1\n2 0 0 -1 1\n"
            path.write_text(good)
            trace = direct.read_wave(path, ("D", "Q"))
            self.assertAlmostEqual(direct.integrate(trace, "i(vsup)", (.1, 1.9), 1), -1.8, delta=math.ulp(1.8))
            for bad in (good.replace("time", "time time"), good.replace("1 0 0", "NaN 0 0"),
                        good.replace("2 0 0", "1 0 0")):
                path.write_text(bad)
                with self.assertRaises(ValueError):
                    direct.read_wave(path, ("D", "Q"))
            with self.assertRaisesRegex(ValueError, "gap"):
                direct.window_samples([0, 1, 2], [0, 0, 0], .2, 1.8, .2)

    def test_full_window_logic_glitch_wrong_input_and_small_rail_excursion(self):
        c = make_contract()
        meta = selected(c, "timing")
        plan = direct.make_plan(c, meta, simulation(c))
        trace = trace_for(c, plan)
        values = values_for(c, plan, meta)
        record = direct.measured_record(meta, plan, trace, values, actual_refs(), "test")
        self.assertGreater(record["value"], 0)
        # Harmless overshoot satisfies logic, not a hidden exact rail clamp.
        trace["v(sd_q)"] = [v+.000001 if v > 1 else v-.000001 for v in trace["v(sd_q)"]]
        direct.measured_record(meta, plan, trace, values, actual_refs(), "test2")
        index = next(i for i, t in enumerate(trace["time"]) if
                     plan["afterInterval"][0] < t < plan["afterInterval"][1])
        trace["v(sd_q)"][index] = .1
        with self.assertRaisesRegex(ValueError, "post-state"):
            direct.measured_record(meta, plan, trace, values, actual_refs(), "test3")
        trace = trace_for(c, plan)
        trace["v(sd_d)"][index] = .1
        with self.assertRaisesRegex(ValueError, "stimulus"):
            direct.measured_record(meta, plan, trace, values, actual_refs(), "test4")

    def test_signed_event_energy_and_two_quiet_windows(self):
        c = make_contract()
        for category in ("eventEnergy", "leakage"):
            meta = selected(c, category)
            plan = direct.make_plan(c, meta, simulation(c))
            trace = trace_for(c, plan)
            values = values_for(c, plan, meta)
            record = direct.measured_record(meta, plan, trace, values, actual_refs(), "test")
            expected = 1.8e-9 if category == "leakage" else 1.8e-9*(
                plan["energyInterval"][1]-plan["energyInterval"][0])
            self.assertAlmostEqual(record["value"], expected, delta=4*math.ulp(expected))
            if category == "eventEnergy":
                trace["i(vsup)"] = [-v for v in trace["i(vsup)"]]
                trace["i(vret)"] = [-v for v in trace["i(vret)"]]
                values = {k: -v for k, v in values.items()}
                self.assertLess(direct.measured_record(meta, plan, trace, values,
                    actual_refs(), "negative")["value"], 0)

    def test_latch_pulse_wrong_opaque_output_fails_even_with_final_capture(self):
        c = make_contract()
        meta = selected(c, "constraint", lambda m: m["arc"]["id"] == "pulse_G_high")
        plan = direct.make_plan(c, meta, simulation(c), 8e-9)
        trace = trace_for(c, plan)
        phase = next(iter(plan["phases"].values()))
        for i, t in enumerate(trace["time"]):
            if phase["start"] < t < phase["end"]:
                trace["v(sd_q)"][i] = 1.9
        record = direct.measured_record(meta, plan, trace, values_for(c, plan, meta),
                                        actual_refs(), "bad-hold", 8e-9)
        self.assertFalse(record["passed"])
        self.assertEqual(record["failureReason"], "output_state_window")
        self.assertTrue(contract._windows(record["afterWindows"], plan["after"],
                                          meta["condition"], meta["windowPolicy"]))

    def test_decimal_grid_boundary_preserves_native_endpoints(self):
        failed, passed, resolution = 1.16e-9, 1.18e-9, 2e-11
        self.assertGreater(passed-failed,resolution)
        meta = {'bracketPolicy':{'passDirection':'increasing','resolutionSeconds':resolution,'repeats':2}}
        bracket, history = direct.bracket_search(meta,[failed,passed],6,lambda t:{'passed':t>=passed})
        self.assertEqual(len(history),6)
        self.assertEqual(bracket['failCoordinateSeconds'],failed)
        self.assertEqual(bracket['passCoordinateSeconds'],passed)
        self.assertTrue(contract.bracket_within_resolution(-failed,-passed,resolution))
        self.assertFalse(contract.bracket_within_resolution(failed,math.nextafter(passed,math.inf),resolution))
        self.assertFalse(contract.bracket_within_resolution(failed,failed,resolution))

    def test_brackets_signed_endpoints_repeated_and_no_allpass_boundary(self):
        meta = selected(make_contract(), "constraint", lambda m: m["arc"]["kind"] == "setup")
        counter = [0]
        def trial(x):
            counter[0] += 1
            return {"runId": str(counter[0]), "coordinateSeconds": x, "passed": x >= -33e-12}
        bracket, history = direct.bracket_search(meta, [-200e-12, 200e-12], 64, trial)
        self.assertLess(bracket["passCoordinateSeconds"], 0)
        self.assertEqual(len(bracket["passTrials"]), 2)
        self.assertEqual(len({t["runId"] for t in history}), len(history))
        with self.assertRaisesRegex(ValueError, "unbracketed"):
            direct.bracket_search(meta, [-1, 1], 20, lambda x: {"passed": True})
        calls = [0]
        def flaky(x):
            calls[0] += 1
            return {"passed": (x >= 0) if calls[0] < 4 else False}
        policy = copy.deepcopy(meta)
        policy["bracketPolicy"]["resolutionSeconds"] = 2
        with self.assertRaisesRegex(ValueError, "repeat disagreement"):
            direct.bracket_search(policy, [-1, 1], 20, flaky)

    def test_signed_five_percent_has_no_floor_or_absolute_value_conversion(self):
        self.assertEqual(direct.relative(0, 0), 0)
        self.assertGreater(direct.relative(-1e-15, 1e-15), .05)
        self.assertGreater(direct.relative(0, 1e-30), .05)


@unittest.skipUnless(os.name == "posix", "process groups are POSIX")
class ProcessTests(unittest.TestCase):
    def test_missing_executable_retains_launch_failure_without_fabricated_pid(self):
        with tempfile.TemporaryDirectory() as folder:
            result = direct.run_child(["/nonexistent/test-only-simulator"], Path(folder), {}, 1)
            self.assertIsNone(result["processId"])
            self.assertIsNone(result["exitCode"])
            self.assertTrue(result["launchError"])
            self.assertTrue((Path(folder)/"process.json").is_file())

    def test_bounded_stub_child_actual_pid_exit_and_private_environment(self):
        with tempfile.TemporaryDirectory() as folder:
            result = direct.run_child([sys.executable, "-c",
                "import os;print(os.environ['NGSPICE_MEAS_PRECISION']);print(os.environ['HOME'])"],
                Path(folder), {"PATH": "/usr/bin:/bin", "HOME": folder,
                               "NGSPICE_MEAS_PRECISION": "17"}, 2)
            self.assertEqual(result["exitCode"], 0)
            self.assertEqual(result["processGroupId"], result["processId"])
            self.assertIn("17", Path(result["stdout"]["path"]).read_text())
            self.assertFalse(result["timedOut"])

    def test_timeout_kills_descendant_even_if_leader_exits_on_term(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder)/"survivor"
            code = ("import os,signal,time\n"
                    "pid=os.fork()\n"
                    "if pid==0:\n"
                    " signal.signal(signal.SIGTERM,signal.SIG_IGN)\n"
                    " time.sleep(.7)\n"
                    " open("+repr(str(marker))+",'w').write('escaped')\n"
                    "else: time.sleep(5)\n")
            result = direct.run_child([sys.executable, "-c", code], Path(folder),
                                      {"PATH": "/usr/bin:/bin"}, .1)
            time.sleep(.8)
            self.assertTrue(result["timedOut"])
            self.assertFalse(marker.exists())

    def test_cancel_is_recorded_and_never_an_electrical_fail(self):
        with tempfile.TemporaryDirectory() as folder:
            start = time.monotonic()
            result = direct.run_child([sys.executable, "-c", "import time;time.sleep(5)"],
                Path(folder), {"PATH": "/usr/bin:/bin"}, 2, lambda: time.monotonic()-start > .05)
            self.assertTrue(result["cancelled"])
            self.assertFalse(result["timedOut"])
            self.assertNotEqual(result["exitCode"], 0)


if __name__ == "__main__":
    unittest.main()
