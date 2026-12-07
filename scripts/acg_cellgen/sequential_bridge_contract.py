#!/usr/bin/env python3
"""Pure sequential characterization declarations and fail-closed evidence checks.

No simulator, artifact reader, Liberty writer, runtime adapter, or qualification
authority lives here. Even a complete declaration check ALWAYS reports
eligibleForFlow=False. A future adapter must independently verify the actual
source/PV/PEX/model/tool artifacts and measurement producer before authorizing use.

Roles are D,Q,G for a negative-level latch, D,Q,C,R for a rising reset DFF,
and D,Q,C,S for a rising set DFF (plus VDD,VSS). Q is internal logical state
and the non-inverted output. Complementary outputs/scan are not silently covered.
Energy is signed integrated supply energy, NOT a default internal-power table.
"""
from fractions import Fraction
import hashlib
import itertools
import json
import math
import re

SCHEMA = "acg.sequential-bridge-contract.v1"
KINDS = ("negative_latch", "rising_reset_dff", "rising_set_dff")
_BINDINGS = ("source", "gds", "physicalPv", "pex", "modelClosure",
             "directProducer", "libcharxProducer", "simulator")
_SHA = re.compile(r"^[0-9a-f]{64}$")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def _positive(value):
    return finite(value) and value > 0


def _roles(kind):
    return ("D", "G") if kind == "negative_latch" else (
        "D", "C", "R" if kind == "rising_reset_dff" else "S")


def _state_id(state):
    return ",".join(k + str(state[k]) for k in sorted(state))


def quiet_states(kind, active_level=None):
    """Enumerate legal stable states, explicitly including retained internal Q."""
    require(kind in KINDS, "unsupported kind")
    if kind == "negative_latch":
        require(active_level is None, "latch has no asynchronous control polarity")
        return [dict(D=d, G=g, Q=q) for d, g, q in itertools.product((0, 1), repeat=3)
                if g == 1 or q == d]
    require(type(active_level) is int and active_level in (0, 1), "invalid activeLevel")
    control = "R" if kind == "rising_reset_dff" else "S"
    forced = int(control == "S")
    return [dict(D=d, C=c, Q=q, **{control: a})
            for d, c, q, a in itertools.product((0, 1), repeat=4)
            if a != active_level or q == forced]


def power_events(kind, active_level=None):
    """ALL legal pre-states x one input edge, including forced-Q no-toggle events."""
    result = []
    for before in quiet_states(kind, active_level):
        for role in _roles(kind):
            after = dict(before)
            after[role] = 1 - before[role]
            if kind == "negative_latch":
                if after["G"] == 0:
                    after["Q"] = after["D"]
            else:
                control = "R" if kind == "rising_reset_dff" else "S"
                if after[control] == active_level:
                    after["Q"] = int(control == "S")
                elif role == "C" and before["C"] == 0:
                    after["Q"] = after["D"]
            result.append({"id": _state_id(before) + "/" + role +
                           ("_rise" if after[role] else "_fall"),
                           "input": role, "before": before, "after": after,
                           "outputToggle": before["Q"] != after["Q"]})
    return result


def timing_arcs(kind):
    if kind == "negative_latch":
        return [{"id": source + "_to_Q_" + edge, "source": source,
                 "sourceEdge": edge if source == "D" else "fall", "outputEdge": edge}
                for source in ("D", "G") for edge in ("rise", "fall")]
    arcs = [{"id": "C_to_Q_" + edge, "source": "C", "sourceEdge": "rise",
             "outputEdge": edge} for edge in ("rise", "fall")]
    control = "R" if kind == "rising_reset_dff" else "S"
    arcs.append({"id": control + "_assert_to_Q", "source": control,
                 "sourceEdge": "assert", "outputEdge": "fall" if control == "R" else "rise"})
    return arcs


def constraint_arcs(kind):
    closing = "G" if kind == "negative_latch" else "C"
    result = [{"id": name + "_D_" + edge, "kind": name, "related": closing,
               "relatedEdge": "rise", "constrained": "D", "constrainedEdge": edge}
              for name in ("setup", "hold") for edge in ("rise", "fall")]
    result += [{"id": "pulse_" + closing + "_" + level, "kind": "pulse",
                "related": closing, "level": int(level == "high")}
               for level in ("high", "low")]
    if kind != "negative_latch":
        control = "R" if kind == "rising_reset_dff" else "S"
        result += [{"id": name + "_" + control, "kind": name, "related": "C",
                    "relatedEdge": "rise", "constrained": control,
                    "constrainedEdge": "release", "captureD": int(control == "R")}
                   for name in ("recovery", "removal")]
        result.append({"id": "pulse_" + control + "_active", "kind": "pulse",
                       "related": control, "level": "active"})
    return result


def _grid(values, name):
    require(isinstance(values, list) and values, "empty grid " + name)
    require(all(_positive(v) for v in values), "invalid grid " + name)
    require(len(set(values)) == len(values), "duplicate grid " + name)
    return list(values)


def make_contract(kind, pins, conditions, grids, bracket_policies, state_window_policy,
                  active_level=None):
    """Build expected coverage from semantics; callers cannot shrink expected sets.

    bracket_policies maps EVERY constraint arc ID to passDirection
    (increasing/decreasing raw signed sweep coordinate), resolutionSeconds and
    repeats>=2. Pulses necessarily pass with increasing positive width.
    Conditions/grids and minimum full-window duration/maximum sample gap are
    predeclared independently of output. Each policy declares a separate
    constraintAcceptanceCriterion: state_only, or state_and_delay with explicit
    maxRelativeDegradation and absoluteMarginSeconds (no inherited hidden floor).
    This trial criterion is NOT the fixed 5% cross-path comparison rule.
    """
    states = quiet_states(kind, active_level)
    roles = set(_roles(kind)) | {"Q", "VDD", "VSS"}
    require(isinstance(pins, dict) and set(pins) == roles, "pin-role set mismatch")
    require(all(isinstance(v, str) and v.strip() for v in pins.values()), "invalid pin name")
    require(len(set(pins.values())) == len(pins), "duplicate physical pin")
    require(isinstance(conditions, list) and conditions, "empty conditions")
    for pvt in conditions:
        require(isinstance(pvt, dict) and set(pvt) == {
            "vddV", "vssV", "temperatureC", "corner"}, "condition fields")
        require(all(finite(pvt[k]) for k in ("vddV", "vssV", "temperatureC")),
                "nonfinite condition")
        require(pvt["vddV"] > pvt["vssV"], "nonpositive supply")
        require(isinstance(pvt["corner"], str) and bool(pvt["corner"]), "invalid corner")
    require(len({canonical(p) for p in conditions}) == len(conditions), "duplicate PVT")
    require(isinstance(grids, dict) and set(grids) == {
        "slewsSeconds", "loadsFarads", "constraintSlewsSeconds"}, "grid fields")
    grids = {key: _grid(value, key) for key, value in grids.items()}
    require(isinstance(state_window_policy, dict) and set(state_window_policy) == {
        "minimumDurationSeconds", "maximumSampleGapSeconds"}, "state-window policy fields")
    require(_positive(state_window_policy["minimumDurationSeconds"]) and
            _positive(state_window_policy["maximumSampleGapSeconds"]) and
            state_window_policy["maximumSampleGapSeconds"] <=
            state_window_policy["minimumDurationSeconds"]/2, "state-window policy bounds")
    constraints = constraint_arcs(kind)
    require(isinstance(bracket_policies, dict) and set(bracket_policies) ==
            {a["id"] for a in constraints}, "bracket policy coverage mismatch")
    for arc in constraints:
        policy = bracket_policies[arc["id"]]
        require(isinstance(policy, dict) and set(policy) == {
            "passDirection", "resolutionSeconds", "repeats",
            "constraintAcceptanceCriterion"}, "bracket policy fields")
        criterion = policy["constraintAcceptanceCriterion"]
        require(isinstance(criterion, dict) and criterion.get("kind") in (
            "state_only", "state_and_delay"), "constraint acceptance criterion")
        fields = {"kind"} if criterion["kind"] == "state_only" else {
            "kind", "maxRelativeDegradation", "absoluteMarginSeconds"}
        require(set(criterion) == fields, "constraint criterion fields")
        if criterion["kind"] == "state_and_delay":
            require(all(finite(criterion[k]) and criterion[k] >= 0 for k in fields-{"kind"}),
                    "invalid declared delay criterion")
        require(policy["passDirection"] in ("increasing", "decreasing"), "pass direction")
        require(_positive(policy["resolutionSeconds"]), "bracket resolution")
        require(type(policy["repeats"]) is int and policy["repeats"] >= 2, "endpoint repeats")
        require(arc["kind"] != "pulse" or policy["passDirection"] == "increasing",
                "pulse width requires increasing acceptance")
    return json.loads(canonical({
        "schemaVersion": SCHEMA, "kind": kind, "pins": pins,
        "control": {"transparentLevel": 0, "closingEdge": "rise"} if kind == "negative_latch"
        else {"clockEdge": "rise", "role": "R" if kind == "rising_reset_dff" else "S",
              "activeLevel": active_level, "forcedQ": int(kind == "rising_set_dff")},
        "conditions": conditions, "grids": grids, "bracketPolicies": bracket_policies,
        "stateWindowPolicy": state_window_policy,
        "quietStates": states, "events": power_events(kind, active_level),
        "timingArcs": timing_arcs(kind), "constraintArcs": constraints}))


def _rebuild(contract):
    require(isinstance(contract, dict) and contract.get("schemaVersion") == SCHEMA, "schema")
    kind = contract["kind"]
    active = None if kind == "negative_latch" else contract["control"]["activeLevel"]
    rebuilt = make_contract(kind, contract["pins"], contract["conditions"], contract["grids"],
                            contract["bracketPolicies"], contract["stateWindowPolicy"], active)
    require(rebuilt == contract, "contract semantic/type/polarity mismatch")
    # Python bool == int is not a valid schema equivalence.
    require(canonical(rebuilt) == canonical(contract), "contract type mismatch")
    return rebuilt


def _arc_states(c, arc, constraint=False):
    """Frozen representative state transitions, NOT a sequential bench producer."""
    latch = c["kind"] == "negative_latch"
    control = None if latch else c["control"]["role"]
    inactive = None if latch else 1-c["control"]["activeLevel"]
    forced = None if latch else c["control"]["forcedQ"]
    clock = "G" if latch else "C"
    before = {"D": 0, clock: 1 if latch else 0, "Q": 0}
    if control:
        before[control] = inactive
    after = dict(before)
    if not constraint:
        q = int(arc["outputEdge"] == "rise")
        before["Q"], after["Q"] = 1-q, q
        if arc["source"] == "D":
            before.update(D=1-q, G=0)
            after.update(D=q, G=0)
        elif arc["source"] in ("G", "C"):
            before["D"] = after["D"] = q
            after[clock] = 0 if latch else 1
        else:
            after[control] = c["control"]["activeLevel"]
    elif arc["kind"] in ("setup", "hold"):
        edge = int(arc["constrainedEdge"] == "rise")
        before["D"], after["D"] = 1-edge, edge
        before["Q"] = 1-edge if latch or arc["kind"] == "setup" else edge
        after["Q"] = edge if arc["kind"] == "setup" else 1-edge
        before[clock], after[clock] = 0, 1
    elif arc["kind"] in ("recovery", "removal"):
        before.update(Q=forced, D=1-forced)
        before[control] = c["control"]["activeLevel"]
        after.update(Q=1-forced if arc["kind"] == "recovery" else forced,
                     D=1-forced, C=1)
    elif arc["related"] == control:
        before.update(Q=1-forced, D=1-forced)
        after.update(Q=forced, D=1-forced)
        # A complete active pulse returns to the inactive level.
    else:
        # High/low clock pulse followed by one complete capture.
        before.update(D=1, Q=0)
        after.update(D=1, Q=1)
        before[clock] = after[clock] = 1-arc["level"]
        if latch and arc["level"] == 1:
            before["D"] = 0  # transparent pre-state must Q=D
    return before, after


def _observation_phases(c, arc, before, after):
    """Required in-pulse observations; final capture alone cannot prove a pulse.

    Latch opaque-high pulse explicitly changes D while Q must retain old data.
    Latch transparent-low pulse must capture D before the gate closes again.
    These are expected legal states, not claimed simulation results.
    """
    if arc.get("kind") != "pulse":
        return []
    during = dict(after)
    if c["kind"] == "negative_latch":
        if arc["level"] == 1:
            during.update(G=1, D=1, Q=0)
            identity = "data_changed_while_opaque_hold"
        else:
            during.update(G=0, D=1, Q=1)
            identity = "transparent_capture_before_closing"
    elif arc["related"] == "C":
        during["C"] = arc["level"]
        during["Q"] = 1 if arc["level"] == 1 else before["Q"]
        identity = "clock_pulse_capture" if arc["level"] else "clock_low_hold"
    else:
        during[c["control"]["role"]] = c["control"]["activeLevel"]
        identity = "async_active_forced_state"
    return [{"id": identity, "state": during, "insideSweepPulse": True}]


def expected_metrics(contract, mode="full"):
    """Key->metadata, rebuilt from the requested semantics, never output union."""
    c = _rebuild(contract)
    require(mode in ("full", "timing_only"), "unsupported scope")
    expected = {}
    def add(category, identity, pvt, coordinates, **extra):
        key = canonical([category, identity, pvt, coordinates])
        expected[key] = dict(category=category, identity=identity, condition=pvt,
                             coordinates=coordinates, windowPolicy=c["stateWindowPolicy"], **extra)
    for pvt in c["conditions"]:
        for arc in c["timingArcs"]:
            for slew, load in itertools.product(c["grids"]["slewsSeconds"],
                                               c["grids"]["loadsFarads"]):
                for metric in ("delaySeconds", "transitionSeconds"):
                    before, after = _arc_states(c, arc)
                    add("timing", arc["id"] + "/" + metric, pvt, [slew, load], arc=arc,
                        before=before, after=after)
        for arc in c["constraintArcs"]:
            second = [None] if arc["kind"] == "pulse" else c["grids"]["constraintSlewsSeconds"]
            for slew, constrained in itertools.product(c["grids"]["slewsSeconds"], second):
                before, after = _arc_states(c, arc, True)
                add("constraint", arc["id"], pvt, [slew, constrained], arc=arc,
                    before=before, after=after,
                    observationPhases=_observation_phases(c, arc, before, after),
                    bracketPolicy=c["bracketPolicies"][arc["id"]])
        if mode == "timing_only":
            continue
        for state in c["quietStates"]:
            add("leakage", _state_id(state), pvt, [], state=state)
            for role, slew in itertools.product(_roles(c["kind"]), c["grids"]["slewsSeconds"]):
                add("capacitance", _state_id(state) + "/" + role, pvt, [slew],
                    state=state, input=role)
        for event in c["events"]:
            for slew, load in itertools.product(c["grids"]["slewsSeconds"],
                                               c["grids"]["loadsFarads"]):
                add("eventEnergy", event["id"], pvt, [slew, load], event=event)
    return expected


def _reference(ref, label):
    require(isinstance(ref, dict) and set(ref) == {"path", "sha256"}, label + " reference")
    require(isinstance(ref["path"], str) and bool(ref["path"]), label + " path")
    require(isinstance(ref["sha256"], str) and bool(_SHA.fullmatch(ref["sha256"])),
            label + " sha256")


def _windows(windows, expected, condition, policy):
    """Check ALL declared sample values over the complete declared time window.

    This pure checker cannot attest a producer did not omit samples. A runtime
    adapter must compare these windows to the bound actual waveform. Requiring
    first/last coverage, strict time order and maxGap bounds prevents claiming a
    tiny sampled tail or a mean value as evidence for the entire declared window.
    """
    require(isinstance(windows, dict) and set(windows) == set(expected), "state-window roles")
    supply = condition["vddV"] - condition["vssV"]
    low = condition["vssV"] + .2 * supply
    high = condition["vssV"] + .8 * supply
    all_pass = True
    for role, level in expected.items():
        w = windows[role]
        require(isinstance(w, dict) and set(w) == {
            "expectedLevel", "startSeconds", "endSeconds", "maxSampleGapSeconds", "samples"},
            "state-window fields")
        require(type(w["expectedLevel"]) is int and w["expectedLevel"] == level,
                "state-window expected logic/polarity")
        start, end, gap = w["startSeconds"], w["endSeconds"], w["maxSampleGapSeconds"]
        require(finite(start) and finite(end) and end > start and _positive(gap)
                and gap <= (end-start)/2 and
                end-start >= policy["minimumDurationSeconds"] and
                gap <= policy["maximumSampleGapSeconds"], "state-window interval/coverage")
        samples = w["samples"]
        require(isinstance(samples, list) and len(samples) >= 3, "state-window samples")
        require(all(isinstance(s, list) and len(s) == 2 and all(finite(v) for v in s)
                    for s in samples), "state-window nonfinite samples")
        require(samples[0][0] == start and samples[-1][0] == end, "state-window incomplete time")
        require(all(0 < b[0]-a[0] <= gap*(1+1e-12) for a, b in zip(samples, samples[1:])),
                "state-window time order/gap")
        values = [s[1] for s in samples]
        # Functionality uses supply-relative thresholds, not a hidden rail clamp.
        # Any voltage-envelope qualification needs its own explicit policy.
        passed = max(values) <= low if level == 0 else min(values) >= high
        all_pass = all_pass and passed
    return all_pass


def _window_span(windows):
    spans = {(w["startSeconds"], w["endSeconds"]) for w in windows.values()}
    require(len(spans) == 1, "state roles use inconsistent observation intervals")
    return next(iter(spans))


def _expected_states(meta):
    if "event" in meta:
        return meta["event"]["before"], meta["event"]["after"]
    if "state" in meta:
        return meta["state"], meta["state"]
    if "before" in meta:
        return meta["before"], meta["after"]
    arc = meta["arc"]
    if meta["category"] == "timing":
        after = int(arc["outputEdge"] == "rise")
        return {"Q": 1-after}, {"Q": after}
    return None, None


def _measured_flags(record):
    for flag in ("synthetic", "estimated", "defaultZero", "default_zero"):
        require(flag not in record or record[flag] is False,
                "unmeasured provenance or invalid provenance flag type")


def _measurement(record, meta, seen_runs, expected_before=None, expected_after=None,
                 allow_state_failure=False):
    require(isinstance(record, dict), "measurement record")
    _measured_flags(record)
    require(record.get("measurementContextSha256") == digest(meta), "measurement context mismatch")
    require(record.get("origin") == "measured" and record.get("method") in (
        "transient_measurement", "charge_integration", "supply_integration",
        "steady_state_supply"), "unmeasured/synthetic/default-zero provenance")
    require(record.get("simulatorExitCode") == 0 and
            type(record.get("simulatorExitCode")) is int and record.get("timedOut") is False,
            "simulator unsuccessful")
    run_id = record.get("runId")
    require(isinstance(run_id, str) and run_id, "missing measurement run identity")
    seen_runs.add(run_id)
    for name in ("deck", "waveform", "rawMeasurement"):
        _reference(record.get(name), name)
    before, after = _expected_states(meta)
    before = before if expected_before is None else expected_before
    after = after if expected_after is None else expected_after
    require(before is not None and after is not None, "missing expected state declaration")
    pre = _windows(record.get("beforeWindows"), before, meta["condition"], meta["windowPolicy"])
    post = _windows(record.get("afterWindows"), after, meta["condition"], meta["windowPolicy"])
    before_span = _window_span(record["beforeWindows"])
    after_span = _window_span(record["afterWindows"])
    require(before_span[1] < after_span[0], "state windows overlap/reverse")
    require(pre, "invalid pre-state full window")
    if not allow_state_failure:
        require(post, "invalid post-state full window")
    else:
        inputs = {k: v for k, v in after.items() if k != "Q"}
        require(_windows({k: v for k, v in record["afterWindows"].items() if k != "Q"},
                         inputs, meta["condition"], meta["windowPolicy"]),
                "invalid stimulus is not an output failure")
    return post


def bracket_within_resolution(first, second, resolution):
    """Compare the declared JSON coordinates exactly at the resolution boundary."""
    if not (finite(first) and finite(second) and _positive(resolution)) or first == second:
        return False
    distance = abs(Fraction(str(first)) - Fraction(str(second)))
    return distance <= Fraction(str(resolution))


def _duration_matches(start, end, coordinate):
    # Timestamp arithmetic only: bounded by one ULP per represented operand.
    # This is not a physical width tolerance or the cross-path 5% rule.
    return (all(finite(v) for v in (start, end, coordinate)) and end > start and
            abs((end-start)-coordinate) <=
            math.ulp(start)+math.ulp(end)+math.ulp(coordinate))


def _phase_observations(trial, meta):
    required = meta["observationPhases"]
    observations = trial.get("phaseWindows")
    require(isinstance(observations, dict) and set(observations) ==
            {p["id"] for p in required}, "missing/extra required observation phase")
    if not required:
        return True
    pulse = trial.get("sweepPulse")
    require(isinstance(pulse, dict) and set(pulse) == {"startSeconds", "endSeconds"} and
            _duration_matches(pulse["startSeconds"], pulse["endSeconds"],
                              trial["coordinateSeconds"]),
            "pulse time/coordinate mismatch")
    before = _window_span(trial["beforeWindows"])
    after = _window_span(trial["afterWindows"])
    require(before[1] < pulse["startSeconds"] < pulse["endSeconds"] < after[0],
            "pulse not between declared observation windows")
    ok, previous_end = True, pulse["startSeconds"]
    for phase in required:
        windows = observations[phase["id"]]
        state = phase["state"]
        passed = _windows(windows, state, meta["condition"], meta["windowPolicy"])
        start, end = _window_span(windows)
        require(previous_end < start < end < pulse["endSeconds"], "phase outside pulse/order")
        previous_end = end
        inputs = {k: v for k, v in state.items() if k != "Q"}
        require(_windows({k: v for k, v in windows.items() if k != "Q"}, inputs,
                         meta["condition"], meta["windowPolicy"]), "invalid phase stimulus")
        ok = ok and passed
    return ok


def _bracket(record, meta, seen_runs):
    b = record.get("bracket")
    require(isinstance(b, dict), "missing measured bracket")
    policy = meta["bracketPolicy"]
    require(b.get("passDirection") == policy["passDirection"], "bracket sweep direction")
    require(finite(b.get("resolutionSeconds")) and
            b.get("resolutionSeconds") == policy["resolutionSeconds"] and
            b.get("converged") is True, "bracket resolution/convergence")
    failed, passed = b.get("failCoordinateSeconds"), b.get("passCoordinateSeconds")
    require(bracket_within_resolution(failed, passed, policy["resolutionSeconds"]), "bracket width")
    increasing = policy["passDirection"] == "increasing"
    require((passed > failed) == increasing, "bracket acceptance direction")
    arc = meta["arc"]
    if arc["kind"] == "pulse":
        require(failed > 0 and passed > 0, "unbracketed/nonpositive pulse width")
    require(record["value"] == passed, "reported limit must be measured passing bound")
    expected_pre, expected_post = meta["before"], meta["after"]
    endpoint_runs = set()
    for label, coordinate, outcome in (("fail", failed, False), ("pass", passed, True)):
        trials = b.get(label + "Trials")
        require(isinstance(trials, list) and len(trials) >= policy["repeats"],
                "insufficient bracket endpoint repeats")
        for trial in trials:
            require(isinstance(trial, dict), "endpoint record")
            require(trial.get("runId") not in endpoint_runs, "reused bracket endpoint run")
            endpoint_runs.add(trial.get("runId"))
            require(finite(trial.get("coordinateSeconds")) and
                    trial.get("coordinateSeconds") == coordinate and
                    trial.get("passed") is outcome, "endpoint coordinate/outcome mismatch")
            require(trial.get("method") == "transient_measurement", "constraint trial method")
            post = _measurement(trial, meta, seen_runs, expected_pre, expected_post, True)
            post = _phase_observations(trial, meta) and post
            criterion = policy["constraintAcceptanceCriterion"]
            delay_ok = True
            if criterion["kind"] == "state_and_delay":
                require(_positive(trial.get("baselineClockToQSeconds")) and
                        _positive(trial.get("clockToQSeconds")), "missing measured endpoint delay")
                _reference(b.get("baselineEvidence"), "constraint baseline")
                require(_positive(b.get("baselineClockToQSeconds")) and
                        trial.get("baselineEvidence") == b["baselineEvidence"] and
                        trial["baselineClockToQSeconds"] == b["baselineClockToQSeconds"],
                        "endpoint baseline changed within bracket")
                delay_ok = trial["clockToQSeconds"] <= trial["baselineClockToQSeconds"] * (
                    1+criterion["maxRelativeDegradation"]) + criterion["absoluteMarginSeconds"]
            require((post and delay_ok) == outcome, "endpoint behavior contradicts acceptance criterion")
            reason = None if outcome else ("output_state_window" if not post else "delay_degradation")
            require(trial.get("failureReason") == reason,
                    "endpoint failure must be measured criterion failure, not tool failure")


def _path_report(path, expected, contract_hash, binding_hash, side):
    require(isinstance(path, dict) and path.get("path") == side, "measurement path identity")
    require(path.get("contractSha256") == contract_hash and
            path.get("bindingsSha256") == binding_hash, "path source/condition binding")
    records = path.get("metrics")
    require(isinstance(records, dict) and set(records) == set(expected),
            side + " expected metric set mismatch (including two-sided omission)")
    values, seen = {}, set()
    methods = {"timing": "transient_measurement", "constraint": "transient_measurement",
               "capacitance": "charge_integration", "leakage": "steady_state_supply",
               "eventEnergy": "supply_integration"}
    for key, meta in expected.items():
        record = records[key]
        require(isinstance(record, dict) and finite(record.get("value")), "nonfinite/nonnumeric value")
        _measured_flags(record)
        require(record.get("measurementContextSha256") == digest(meta), "metric context mismatch")
        require(record.get("origin") == "measured" and record.get("method") == methods[meta["category"]],
                "wrong measurement provenance/method")
        value = record["value"]
        if meta["category"] in ("timing", "capacitance"):
            require(value > 0, "nonpositive measured timing/capacitance")
        if meta["category"] == "leakage":
            require(value >= 0, "negative leakage")
        if meta["category"] == "constraint":
            _bracket(record, meta, seen)
        else:
            _measurement(record, meta, seen)
        values[key] = value
    return values, seen


def evaluate(contract, bindings, direct, libcharx, mode="full"):
    """Validate serialized declarations only. Never authorize flow/Liberty use."""
    result = {"schemaVersion": SCHEMA, "contractSatisfied": False,
              "eligibleForFlow": False, "scope": mode,
              "authority": "declaration-check-only; actual artifact/producer verification required",
              "issues": [], "mismatches": []}
    try:
        expected = expected_metrics(contract, mode)
        require(isinstance(bindings, dict) and set(bindings) == set(_BINDINGS),
                "incomplete source/PV/PEX/model/tool binding declarations")
        for name, ref in bindings.items():
            _reference(ref, name)
        ch, bh = digest(contract), digest(bindings)
        a, runs_a = _path_report(direct, expected, ch, bh, "direct")
        b, runs_b = _path_report(libcharx, expected, ch, bh, "libcharx")
        require(not runs_a.intersection(runs_b), "paths reuse measurement runs")
        for key in sorted(expected):
            relative = abs(a[key]-b[key])/max(abs(a[key]), abs(b[key])) if a[key] or b[key] else 0.0
            if relative > .05:
                result["mismatches"].append({"metric": key, "direct": a[key],
                                            "libcharx": b[key], "relativeDifference": relative})
        result.update(contractSha256=ch, bindingsSha256=bh, expectedMetricCount=len(expected),
                      metricCounts={category: sum(m["category"] == category for m in expected.values())
                                    for category in ("timing", "constraint", "capacitance",
                                                     "leakage", "eventEnergy")},
                      relativeDifferenceDefinition="abs(a-b)/max(abs(a),abs(b)); zero/zero=0",
                      limit=.05, contractSatisfied=not result["mismatches"])
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        result["issues"].append(str(exc))
    return result

