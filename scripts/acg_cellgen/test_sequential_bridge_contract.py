"""Synthetic declaration tests only; no simulations or qualification claims."""
import copy
import math
import unittest

from sequential_bridge_contract import (
    KINDS, make_contract, quiet_states, power_events, constraint_arcs,
    expected_metrics, evaluate, digest, canonical, _phase_observations)


def reference(name):
    return {"path": "/synthetic-unit-test/" + name,
            "sha256": digest({"fixture": name})}


def contract(kind="rising_reset_dff", active=0, delay_criterion=False):
    roles = ("D", "G", "Q", "VDD", "VSS") if kind == "negative_latch" else (
        "D", "C", "R" if kind == "rising_reset_dff" else "S", "Q", "VDD", "VSS")
    policies = {}
    for arc in constraint_arcs(kind):
        policies[arc["id"]] = {
            "passDirection": "decreasing" if arc["kind"] == "hold" else "increasing",
            "resolutionSeconds": .125, "repeats": 2,
            "constraintAcceptanceCriterion": {"kind": "state_and_delay",
                "maxRelativeDegradation": .1, "absoluteMarginSeconds": 0}
            if delay_criterion else {"kind": "state_only"}}
    return make_contract(kind, {r: "pin_" + r for r in roles},
        [{"vddV": 1.8, "vssV": 0.1, "temperatureC": 25, "corner": "tt"}],
        {"slewsSeconds": [100e-12], "loadsFarads": [10e-15],
         "constraintSlewsSeconds": [100e-12]}, policies,
        {"minimumDurationSeconds": .25, "maximumSampleGapSeconds": .125},
        active_level=None if kind == "negative_latch" else active)


def windows(state, pvt, start=0):
    return {role: {"expectedLevel": level, "startSeconds": start, "endSeconds": start+.25,
                   "maxSampleGapSeconds": .125,
                   "samples": [[start+t, pvt["vddV"] if level else pvt["vssV"]]
                               for t in (0, .125, .25)]}
            for role, level in state.items()}


def evidence(meta, run, method, before, after):
    return {"origin": "measured", "method": method, "runId": run,
            "measurementContextSha256": digest(meta),
            "simulatorExitCode": 0, "timedOut": False,
            "deck": reference(run + "/deck"), "waveform": reference(run + "/wave"),
            "rawMeasurement": reference(run + "/meas"),
            "beforeWindows": windows(before, meta["condition"]),
            "afterWindows": windows(after, meta["condition"], 10)}


def fixture(c=None, mode="full"):
    c = c or contract()
    bindings = {name: reference(name) for name in (
        "source", "gds", "physicalPv", "pex", "modelClosure",
        "directProducer", "libcharxProducer", "simulator")}
    paths = []
    for side in ("direct", "libcharx"):
        records = {}
        for i, (key, meta) in enumerate(expected_metrics(c, mode).items()):
            category = meta["category"]
            method = {"timing": "transient_measurement", "constraint": "transient_measurement",
                      "capacitance": "charge_integration", "leakage": "steady_state_supply",
                      "eventEnergy": "supply_integration"}[category]
            if category == "constraint":
                policy = meta["bracketPolicy"]
                passed = 1 if meta["arc"]["kind"] == "pulse" else -1
                failed = passed + (-.0625 if policy["passDirection"] == "increasing" else .0625)
                bracket = {"passDirection": policy["passDirection"],
                           "resolutionSeconds": policy["resolutionSeconds"], "converged": True,
                           "passCoordinateSeconds": passed, "failCoordinateSeconds": failed}
                if policy["constraintAcceptanceCriterion"]["kind"] == "state_and_delay":
                    bracket.update(baselineClockToQSeconds=1e-9,
                                   baselineEvidence=reference(side + "/baseline/" + str(i)))
                for label, coord, outcome in (("pass", passed, True), ("fail", failed, False)):
                    trials = []
                    for repeat in range(2):
                        trial = evidence(meta, f"{side}/{i}/{label}/{repeat}", method,
                                         meta["before"], meta["after"])
                        trial.update(coordinateSeconds=coord, passed=outcome,
                                     failureReason=None if outcome else "output_state_window",
                                     phaseWindows={p["id"]: windows(p["state"], meta["condition"], 1.25)
                                                   for p in meta["observationPhases"]})
                        if meta["arc"]["kind"] == "pulse":
                            trial["sweepPulse"] = {"startSeconds": 1, "endSeconds": 1+coord}
                        if policy["constraintAcceptanceCriterion"]["kind"] == "state_and_delay":
                            trial.update(baselineClockToQSeconds=bracket["baselineClockToQSeconds"],
                                         baselineEvidence=bracket["baselineEvidence"],
                                         clockToQSeconds=1e-9)
                        if not outcome:
                            q = trial["afterWindows"]["Q"]
                            q["samples"][1][1] = meta["condition"][
                                "vssV" if q["expectedLevel"] else "vddV"]
                        trials.append(trial)
                    bracket[label + "Trials"] = trials
                record = {"value": passed, "origin": "measured", "method": method,
                          "measurementContextSha256": digest(meta), "bracket": bracket}
            else:
                if category == "eventEnergy":
                    before, after = meta["event"]["before"], meta["event"]["after"]
                elif "state" in meta:
                    before = after = meta["state"]
                else:
                    before, after = meta["before"], meta["after"]
                record = evidence(meta, f"{side}/{i}", method, before, after)
                record["value"] = {"timing": 1e-9, "capacitance": 1e-15,
                                   "leakage": 1e-12, "eventEnergy": -1e-18}[category]
            records[key] = record
        paths.append({"path": side, "contractSha256": digest(c),
                      "bindingsSha256": digest(bindings), "metrics": records})
    return c, bindings, *paths


def metric_key(c, category, predicate=lambda m: True, mode="full"):
    return next(k for k, m in expected_metrics(c, mode).items()
                if m["category"] == category and predicate(m))


def change_boundary(record, new_pass):
    b = record["bracket"]
    shift = new_pass - b["passCoordinateSeconds"]
    record["value"] = new_pass
    for label in ("pass", "fail"):
        b[label + "CoordinateSeconds"] += shift
        for t in b[label + "Trials"]:
            t["coordinateSeconds"] += shift


class CoverageTests(unittest.TestCase):
    def test_three_kinds_complete_declared_sets_never_authorize(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                args = fixture(contract(kind))
                result = evaluate(*args)
                self.assertTrue(result["contractSatisfied"], result)
                self.assertFalse(result["eligibleForFlow"])
                self.assertEqual(result["limit"], .05)
                self.assertEqual(len(args[0]["quietStates"]), 6 if kind == "negative_latch" else 12)
                self.assertEqual(result["metricCounts"]["eventEnergy"],
                                 12 if kind == "negative_latch" else 36)

    def test_latch_semantics_opening_and_closing(self):
        events = power_events("negative_latch")
        closing = [e for e in events if e["input"] == "G" and e["before"]["G"] == 0]
        self.assertEqual(len(closing), 2)
        self.assertTrue(all(not e["outputToggle"] for e in closing))
        opening = [e for e in events if e["input"] == "G" and e["before"]["G"] == 1]
        self.assertEqual(sum(e["outputToggle"] for e in opening), 2)
        for e in events:
            self.assertIn(e["after"], quiet_states("negative_latch"))
        c = contract("negative_latch")
        self.assertEqual({a["sourceEdge"] for a in c["timingArcs"] if a["source"] == "G"}, {"fall"})

    def test_ff_asserted_control_clock_data_events_and_release(self):
        for kind in KINDS[1:]:
            for active in (0, 1):
                c = contract(kind, active)
                role, forced = c["control"]["role"], c["control"]["forcedQ"]
                forced_events = [e for e in c["events"] if e["before"][role] == active
                                 and e["input"] in ("C", "D")]
                self.assertEqual(len(forced_events), 8)
                self.assertTrue(all(not e["outputToggle"] and e["after"]["Q"] == forced
                                    for e in forced_events))
                self.assertTrue(all(e["after"] in c["quietStates"] for e in c["events"]))
                self.assertTrue(evaluate(*fixture(c))["contractSatisfied"])

    def test_double_omission_rejected_in_each_category(self):
        for category in ("timing", "constraint", "capacitance", "leakage", "eventEnergy"):
            with self.subTest(category=category):
                c, b, d, l = fixture()
                key = metric_key(c, category)
                del d["metrics"][key]
                del l["metrics"][key]
                result = evaluate(c, b, d, l)
                self.assertFalse(result["contractSatisfied"])
                self.assertIn("expected metric set mismatch", str(result["issues"]))

    def test_no_toggle_forced_event_cannot_be_omitted(self):
        c, b, d, l = fixture()
        key = metric_key(c, "eventEnergy", lambda m: m["event"]["input"] == "C" and
                         m["event"]["before"]["R"] == 0)
        del d["metrics"][key]
        del l["metrics"][key]
        self.assertFalse(evaluate(c, b, d, l)["contractSatisfied"])

    def test_grid_and_pvt_expansion_and_missing_point(self):
        c = contract()
        c = make_contract(c["kind"], c["pins"], c["conditions"] + [
            dict(c["conditions"][0], temperatureC=85, corner="ss")],
            dict(c["grids"], loadsFarads=[10e-15, 20e-15]),
            c["bracketPolicies"], c["stateWindowPolicy"], active_level=0)
        args = fixture(c)
        self.assertTrue(evaluate(*args)["contractSatisfied"])
        _, b, d, l = args
        key = metric_key(c, "eventEnergy", lambda m: m["condition"]["corner"] == "ss"
                         and m["coordinates"][1] == 20e-15)
        del d["metrics"][key]
        self.assertFalse(evaluate(c, b, d, l)["contractSatisfied"])

    def test_edited_coverage_kind_polarity_and_types_rejected(self):
        for mutate in (
            lambda c: c["control"].update(activeLevel=True),
            lambda c: c["control"].update(activeLevel="0"),
            lambda c: c["control"].update(forcedQ=1),
            lambda c: c["control"].update(clockEdge="fall"),
            lambda c: c["control"].update(role="S"),
            lambda c: c["events"].pop(),
            lambda c: c["quietStates"].pop(),
            lambda c: c["pins"].update(D=c["pins"]["Q"]),
        ):
            args = list(fixture())
            mutate(args[0])
            self.assertFalse(evaluate(*args)["contractSatisfied"])

    def test_declared_states_and_pulse_phases_are_independently_legal(self):
        # Independent Boolean invariants, not quiet_states() or _arc_states().
        for kind in KINDS:
            c = contract(kind)
            all_states = list(c["quietStates"])
            for meta in expected_metrics(c).values():
                if "before" in meta:
                    all_states += [meta["before"], meta["after"]]
                all_states += [p["state"] for p in meta.get("observationPhases", [])]
            for state in all_states:
                if kind == "negative_latch":
                    self.assertTrue(state["G"] == 1 or state["Q"] == state["D"], state)
                else:
                    control = "R" if kind == "rising_reset_dff" else "S"
                    if state[control] == 0:
                        self.assertEqual(state["Q"], 0 if control == "R" else 1, state)
        c = contract("negative_latch")
        metas = list(expected_metrics(c).values())
        holds = [m for m in metas if m["category"] == "constraint" and m["arc"]["kind"] == "hold"]
        self.assertEqual(len(holds), 2)
        for m in holds:
            self.assertEqual(m["before"]["Q"], m["before"]["D"])
            self.assertEqual(m["after"]["Q"], m["before"]["D"])
            self.assertNotEqual(m["after"]["Q"], m["after"]["D"])
        high = next(m for m in metas if m["identity"] == "pulse_G_high")
        self.assertEqual(high["before"], {"D": 0, "G": 0, "Q": 0})
        self.assertEqual(high["observationPhases"][0]["state"], {"D": 1, "G": 1, "Q": 0})
        self.assertEqual(high["after"], {"D": 1, "G": 0, "Q": 1})

    def test_timing_diagnostic_scope_still_non_authorizing(self):
        args = fixture(mode="timing_only")
        result = evaluate(*args, mode="timing_only")
        self.assertTrue(result["contractSatisfied"], result)
        self.assertFalse(result["eligibleForFlow"])
        self.assertEqual(result["metricCounts"]["eventEnergy"], 0)
        self.assertFalse(evaluate(*args, mode="full")["contractSatisfied"])


class EvidenceTests(unittest.TestCase):
    def test_unmeasured_flags_and_nonfinite_values(self):
        for invalid in (float("nan"), float("inf"), True, "1"):
            args = list(fixture())
            key = metric_key(args[0], "eventEnergy")
            args[2]["metrics"][key]["value"] = invalid
            self.assertFalse(evaluate(*args)["contractSatisfied"])
        for origin in ("synthetic", "estimated", "default_zero", None):
            args = list(fixture())
            key = metric_key(args[0], "leakage")
            args[2]["metrics"][key]["origin"] = origin
            self.assertFalse(evaluate(*args)["contractSatisfied"])
        for flag in ("estimated", "synthetic", "defaultZero", "default_zero"):
            for invalid in (True, 1, "false", None):
                args = list(fixture())
                args[2]["metrics"][metric_key(args[0], "leakage")][flag] = invalid
                self.assertFalse(evaluate(*args)["contractSatisfied"])
            args = list(fixture())
            args[2]["metrics"][metric_key(args[0], "leakage")][flag] = False
            self.assertTrue(evaluate(*args)["contractSatisfied"])

    def test_bindings_missing_changed_and_cross_path_runs(self):
        for name in ("source", "gds", "physicalPv", "pex", "modelClosure",
                     "directProducer", "libcharxProducer", "simulator"):
            args = list(fixture())
            del args[1][name]
            self.assertFalse(evaluate(*args)["contractSatisfied"])
        args = list(fixture())
        args[1]["pex"]["sha256"] = "bad"
        self.assertFalse(evaluate(*args)["contractSatisfied"])
        args = list(fixture())
        key = metric_key(args[0], "timing")
        args[3]["metrics"][key]["runId"] = args[2]["metrics"][key]["runId"]
        self.assertFalse(evaluate(*args)["contractSatisfied"])

    def test_tiny_rail_excursion_still_has_valid_logic(self):
        args = list(fixture())
        key = metric_key(args[0], "eventEnergy")
        rec = args[2]["metrics"][key]
        for collection in ("beforeWindows", "afterWindows"):
            for w in rec[collection].values():
                for sample in w["samples"]:
                    sample[1] += 1e-10 if w["expectedLevel"] else -1e-10
        self.assertTrue(evaluate(*args)["contractSatisfied"])

    def test_full_window_glitch_cannot_hide_in_mean(self):
        args = list(fixture())
        key = metric_key(args[0], "timing")
        rec = args[2]["metrics"][key]
        q = rec["afterWindows"]["Q"]
        q["samples"][1][1] = args[0]["conditions"][0]["vssV"] if q["expectedLevel"] else 1.8
        self.assertFalse(evaluate(*args)["contractSatisfied"])

    def test_incomplete_time_sampling_wrong_control_and_short_window(self):
        for action in ("tail", "gap", "short", "control"):
            args = list(fixture())
            key = metric_key(args[0], "eventEnergy")
            rec = args[2]["metrics"][key]
            q = rec["afterWindows"]["Q"]
            if action == "tail":
                q["samples"] = q["samples"][1:]
            elif action == "gap":
                q["samples"].pop(1)
            elif action == "short":
                q["startSeconds"], q["endSeconds"], q["maxSampleGapSeconds"] = 10, 10.125, .0625
                q["samples"] = [[10, .1], [10.0625, .1], [10.125, .1]]
            else:
                rec["afterWindows"]["R"]["expectedLevel"] = 1-rec["afterWindows"]["R"]["expectedLevel"]
            self.assertFalse(evaluate(*args)["contractSatisfied"], action)

    def test_simulation_failure_is_not_electrical_bracket_failure(self):
        args = list(fixture())
        key = metric_key(args[0], "constraint")
        args[2]["metrics"][key]["bracket"]["failTrials"][0]["simulatorExitCode"] = 1
        self.assertFalse(evaluate(*args)["contractSatisfied"])

    def test_signed_limits_five_percent_exact_zero_and_no_floor(self):
        args = list(fixture())
        key = metric_key(args[0], "constraint", lambda m: m["arc"]["kind"] == "setup")
        change_boundary(args[2]["metrics"][key], -100)
        change_boundary(args[3]["metrics"][key], -95)
        self.assertTrue(evaluate(*args)["contractSatisfied"])
        change_boundary(args[3]["metrics"][key], 95)
        self.assertFalse(evaluate(*args)["contractSatisfied"])
        args = list(fixture())
        key = metric_key(args[0], "eventEnergy")
        args[2]["metrics"][key]["value"] = args[3]["metrics"][key]["value"] = 0
        self.assertTrue(evaluate(*args)["contractSatisfied"])
        args[3]["metrics"][key]["value"] = 1e-30
        result = evaluate(*args)
        self.assertFalse(result["contractSatisfied"])
        self.assertEqual(result["mismatches"][0]["relativeDifference"], 1)

    def test_wrong_energy_capacitance_measurement_method_rejected(self):
        for category in ("eventEnergy", "capacitance"):
            args = list(fixture())
            args[2]["metrics"][metric_key(args[0], category)]["method"] = "transient_measurement"
            self.assertFalse(evaluate(*args)["contractSatisfied"])


class BracketTests(unittest.TestCase):
    def test_decreasing_signed_hold_is_accepted(self):
        args = fixture()
        key = metric_key(args[0], "constraint", lambda m: m["arc"]["kind"] == "hold")
        b = args[2]["metrics"][key]["bracket"]
        self.assertLess(b["passCoordinateSeconds"], b["failCoordinateSeconds"])
        self.assertLess(b["passCoordinateSeconds"], 0)
        self.assertTrue(evaluate(*args)["contractSatisfied"])

    def test_invalid_brackets_endpoint_behavior_repeats_and_convergence(self):
        for action in ("direction", "zero_width", "too_wide", "unconverged",
                       "one_repeat", "reused", "wrong_behavior", "wrong_stimulus",
                       "unmeasured", "wrong_method", "different_resolution", "wrong_reported"):
            args = list(fixture())
            key = metric_key(args[0], "constraint")
            rec = args[2]["metrics"][key]
            b = rec["bracket"]
            if action == "direction":
                b["passDirection"] = "decreasing"
            elif action == "zero_width":
                b["failCoordinateSeconds"] = b["passCoordinateSeconds"]
            elif action == "too_wide":
                b["failCoordinateSeconds"] -= 1
            elif action == "unconverged":
                b["converged"] = False
            elif action == "one_repeat":
                b["passTrials"].pop()
            elif action == "reused":
                b["passTrials"][1]["runId"] = b["passTrials"][0]["runId"]
            elif action == "wrong_behavior":
                b["failTrials"][0]["afterWindows"]["Q"] = copy.deepcopy(
                    b["passTrials"][0]["afterWindows"]["Q"])
            elif action == "wrong_stimulus":
                t = b["failTrials"][0]
                role = next(r for r in t["afterWindows"] if r != "Q")
                w = t["afterWindows"][role]
                w["samples"][1][1] = 1.8 if w["expectedLevel"] == 0 else .1
            elif action == "unmeasured":
                b["failTrials"][0]["origin"] = "estimated"
            elif action == "wrong_method":
                b["failTrials"][0]["method"] = "supply_integration"
            elif action == "different_resolution":
                b["resolutionSeconds"] *= 2
            else:
                rec["value"] += .001
            self.assertFalse(evaluate(*args)["contractSatisfied"], action)

    def test_unbracketed_pulse_rejected_even_if_both_paths_agree(self):
        args = list(fixture())
        key = metric_key(args[0], "constraint", lambda m: m["arc"]["kind"] == "pulse")
        for path in args[2:]:
            b = path["metrics"][key]["bracket"]
            b["failCoordinateSeconds"] = 0
        self.assertFalse(evaluate(*args)["contractSatisfied"])

    def test_declared_degradation_criterion_is_separate_and_baseline_frozen(self):
        args = list(fixture(contract(delay_criterion=True)))
        self.assertTrue(evaluate(*args)["contractSatisfied"])
        key = metric_key(args[0], "constraint", lambda m: m["arc"]["kind"] == "hold")
        b = args[2]["metrics"][key]["bracket"]
        # Valid electrical failure despite all final state samples being correct.
        for t in b["failTrials"]:
            t["afterWindows"] = copy.deepcopy(b["passTrials"][0]["afterWindows"])
            t["clockToQSeconds"] = 1.11e-9
            t["failureReason"] = "delay_degradation"
        self.assertTrue(evaluate(*args)["contractSatisfied"])
        b["failTrials"][0]["clockToQSeconds"] = 1.09e-9
        self.assertFalse(evaluate(*args)["contractSatisfied"])
        b["failTrials"][0]["clockToQSeconds"] = 1.11e-9
        b["passTrials"][0]["baselineClockToQSeconds"] *= 2
        self.assertFalse(evaluate(*args)["contractSatisfied"])

    def test_latch_high_pulse_requires_opaque_hold_not_just_final_capture(self):
        args = list(fixture(contract("negative_latch")))
        key = metric_key(args[0], "constraint", lambda m: m["identity"] == "pulse_G_high")
        b = args[2]["metrics"][key]["bracket"]
        # Passing endpoint final Q is correct, but wrong hold-state must reject.
        trial = b["passTrials"][0]
        phase = trial["phaseWindows"]["data_changed_while_opaque_hold"]
        phase["Q"]["samples"][1][1] = 1.8
        self.assertFalse(evaluate(*args)["contractSatisfied"])
        # Correct final capture can accompany a measured failing hold phase.
        args = list(fixture(contract("negative_latch")))
        b = args[2]["metrics"][key]["bracket"]
        for trial in b["failTrials"]:
            trial["afterWindows"] = copy.deepcopy(b["passTrials"][0]["afterWindows"])
            trial["phaseWindows"]["data_changed_while_opaque_hold"]["Q"]["samples"][1][1] = 1.8
        self.assertTrue(evaluate(*args)["contractSatisfied"])

    def test_required_pulse_observation_cannot_be_omitted_or_moved(self):
        for action in ("omit", "outside", "stimulus", "coordinate"):
            args = list(fixture(contract("negative_latch")))
            key = metric_key(args[0], "constraint", lambda m: m["identity"] == "pulse_G_low")
            trial = args[2]["metrics"][key]["bracket"]["passTrials"][0]
            phase_name = "transparent_capture_before_closing"
            if action == "omit":
                trial["phaseWindows"] = {}
            elif action == "outside":
                trial["phaseWindows"][phase_name] = windows({"D": 1, "G": 0, "Q": 1},
                                                           args[0]["conditions"][0], 3)
            elif action == "stimulus":
                trial["phaseWindows"][phase_name]["G"]["samples"][1][1] = 1.8
            else:
                trial["sweepPulse"]["endSeconds"] += .1
            self.assertFalse(evaluate(*args)["contractSatisfied"], action)

    def test_nanosecond_pulse_roundoff_is_not_a_physical_width_tolerance(self):
        meta = next(m for m in expected_metrics(contract("negative_latch")).values()
                    if m["identity"] == "pulse_G_high")
        meta["windowPolicy"] = {"minimumDurationSeconds": 2e-12,
                                "maximumSampleGapSeconds": 1.1e-12}
        def short_window(state, start):
            w = windows(state, meta["condition"], start)
            for item in w.values():
                item.update(endSeconds=start+3e-12, maxSampleGapSeconds=1.1e-12)
                v = item["samples"][0][1]
                item["samples"] = [[start+t, v] for t in (0, 1e-12, 2e-12, 3e-12)]
            return w
        phase = meta["observationPhases"][0]
        trial = {"coordinateSeconds": 100e-12,
                 "sweepPulse": {"startSeconds": 1e-9, "endSeconds": 1e-9+100e-12},
                 "beforeWindows": short_window(meta["before"], 0),
                 "afterWindows": short_window(meta["after"], 2e-9),
                 "phaseWindows": {phase["id"]: short_window(phase["state"], 1.02e-9)}}
        self.assertNotEqual(trial["sweepPulse"]["endSeconds"]-1e-9, 100e-12)
        self.assertTrue(_phase_observations(trial, meta))
        trial["sweepPulse"]["endSeconds"] += 1e-12
        with self.assertRaisesRegex(ValueError, "pulse time/coordinate mismatch"):
            _phase_observations(trial, meta)

    def test_context_and_window_chronology_cannot_be_relabelled(self):
        for action in ("context", "overlap", "inconsistent"):
            args = list(fixture())
            key = metric_key(args[0], "timing")
            rec = args[2]["metrics"][key]
            if action == "context":
                rec["measurementContextSha256"] = "0"*64
            elif action == "overlap":
                rec["afterWindows"] = windows(expected_metrics(args[0])[key]["after"],
                                               args[0]["conditions"][0])
            else:
                q = rec["afterWindows"]["Q"]
                q["startSeconds"], q["endSeconds"] = 11, 11.25
                q["samples"] = [[11, 1.8], [11.125, 1.8], [11.25, 1.8]]
            self.assertFalse(evaluate(*args)["contractSatisfied"], action)

    def test_constraint_criterion_is_in_shared_contract_digest(self):
        args = list(fixture())
        args[0]["bracketPolicies"]["setup_D_rise"]["constraintAcceptanceCriterion"] = {
            "kind": "state_and_delay", "maxRelativeDegradation": .2, "absoluteMarginSeconds": 0}
        self.assertFalse(evaluate(*args)["contractSatisfied"])


if __name__ == "__main__":
    unittest.main()

