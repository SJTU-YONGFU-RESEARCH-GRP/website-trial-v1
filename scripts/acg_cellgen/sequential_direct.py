#!/usr/bin/env python3
"""Standalone measured sequential direct path, never a Liberty/runtime authority.

Consumes acg.sequential-bridge-contract.v1 and frozen actual files. This staged
producer intentionally leaves capacitance unavailable and ALWAYS reports
contractSatisfied/eligibleForFlow false. No installed LibCharX is imported.
All time coordinates are seconds, voltage thresholds relative to VDD/VSS.
"""
import argparse
import bisect
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import time
import uuid

import sequential_bridge_contract as contract

SCHEMA = "acg.sequential-direct.v1"
MEASUREMENT_EXPORT = {"method": "native-meas-stdout", "requestedPrecision": 17, "version": 2,
                      "verification": "per-run native format and analytic linear-PWL witness"}
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_$.-]*$")
SHA = re.compile(r"^[0-9a-f]{64}$")
PRECISION_PROBE = {"sd_probe_tin": 2e-9, "sd_probe_tout": 2e-9+33.12345678912345e-12,
                   "sd_probe_delay": 33.12345678912345e-12, "sd_probe_slew": 12e-12}
METHOD = {"timing": "transient_measurement", "constraint": "transient_measurement",
          "leakage": "steady_state_supply", "eventEnergy": "supply_integration"}


class Unavailable(ValueError):
    """An explicit unsupported definition/insufficient declared observation budget."""


def need(ok, message):
    if not ok:
        raise ValueError(message)


def positive(x):
    return contract.finite(x) and x > 0


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def dump(path, value):
    Path(path).write_text(json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n")


def reference(path):
    return {"path": str(Path(path).resolve()), "sha256": sha(path)}


def pinned(item, inventory):
    contract._reference(item, "frozen artifact")
    p = Path(item["path"])
    need(p.is_absolute() and p.is_file(), "missing/nonabsolute frozen artifact")
    original = str(p.absolute())
    p = p.resolve()
    need(not re.search(r'[\x00"\r\n]', str(p)), "unsafe SPICE path")
    need(sha(p) == item["sha256"], "artifact hash mismatch: " + str(p))
    identity = {"sha256": item["sha256"], "resolvedPath": str(p)}
    previous = inventory.setdefault(original, identity)
    need(previous == identity, "conflicting frozen artifact references")
    return p


def revalidate(inventory):
    for path, identity in inventory.items():
        need(Path(path).is_file() and str(Path(path).resolve()) == identity["resolvedPath"] and
             sha(path) == identity["sha256"],
             "trusted input changed/missing: " + path)


def statements(text):
    result = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("*"):
            continue
        if line.startswith("+"):
            need(bool(result), "orphan SPICE continuation")
            result[-1] += " " + line[1:].strip()
        else:
            result.append(line)
    return result


def validate_closure(paths, inventory):
    """Every literal include/library dependency must be inside the pinned closure."""
    members = {p.resolve() for p in paths}
    for p in members:
        for line in statements(p.read_text()):
            need(not re.match(r"(?i)^\.(control|alter|shell|exec)\b", line),
                 "active control in frozen source/model")
            match = re.match(r"""(?ix)^\.(?:include|inc|lib)\s+(?:"([^"]+)"|'([^']+)'|(\S+))""", line)
            if not match:
                continue
            literal = next(v for v in match.groups() if v is not None)
            # .lib tt is a section declaration, not an external file.
            if line.lower().startswith(".lib ") and len(line.split()) == 2 and not (
                    "/" in literal or "." in literal):
                continue
            target = Path(literal)
            target = target if target.is_absolute() else p.parent / target
            need(target.resolve() in members, "include outside frozen closure: " + literal)
            pinned({"path": str(target.absolute()), "sha256": sha(target)}, inventory)


def pin_references(value, inventory):
    """Hash existing nested path/SHA references, without inventing authority."""
    if isinstance(value, dict):
        if set(value) == {"path", "sha256"}:
            pinned(value, inventory)
        else:
            for child in value.values():
                pin_references(child, inventory)
    elif isinstance(value, list):
        for child in value:
            pin_references(child, inventory)


def geometry_scale(paths, expected):
    """One explicit scale across the frozen closure, or one bench declaration."""
    found = []
    for path in set(paths):
        for line in statements(Path(path).read_text()):
            if re.match(r"(?i)^\.opt(?:ion)?s?\b", line):
                found += re.findall(r"(?i)\bscale\s*=\s*([^\s]+)", line)
    need(len(found) <= 1, "duplicate geometry scale in closure")
    if found:
        raw = found[0].lower()
        try:
            value = float(raw[:-1])*1e-6 if raw.endswith("u") else float(raw)
        except ValueError as exc:
            raise ValueError("unsupported geometry scale literal") from exc
        need(expected == "1u" and value == 1e-6, "closure geometry scale differs")
    return bool(found)


def mos_counts(text):
    counts = {}
    for line in statements(text):
        if line[:1].lower() in ("x", "m"):
            tokens = line.split()
            need(len(tokens) >= 6, "unsupported restored MOS record")
            model = tokens[5]
            need(NAME.fullmatch(model), "unsupported restored model identifier")
            counts[model] = counts.get(model, 0)+1
    return counts


def validate_restoration(payload, evidence, netlist, inventory):
    restoration = json.loads(pinned(payload["modelRestoration"], inventory).read_text())
    need(restoration.get("schemaVersion") == "acg.pex-model-restoration.v1" and
         restoration.get("status") == "PASS" and
         restoration.get("restoredNetlistSha256") == payload["extractedNetlist"]["sha256"],
         "model restoration binding mismatch")
    pin_references(restoration, inventory)
    assets = restoration.get("assets", {})
    for key, binding in (("source", "source"), ("gds", "gds"), ("pvSummary", "physicalPv")):
        need(assets.get(key) == payload["bindings"][binding], "restoration "+key+" binding differs")
    need(assets.get("pexEvidence") == payload["extractionEvidence"] and
         assets.get("rawPex", {}).get("sha256") == evidence.get("extractedNetlistSha256"),
         "restoration raw PEX chain differs")
    request = restoration.get("request", {})
    need(request.get("schemaVersion") == "acg.pex-model-restoration-input.v1" and
         request.get("assets") == assets, "restoration request assets differ")
    need(all(restoration.get(k) is True for k in (
        "geometryAssignmentUnique", "connectivityAssignmentUnique", "allOtherBytesPreserved")),
        "restoration assignment/preservation evidence unavailable")
    expected = request.get("expectedModelCounts")
    need(isinstance(expected, dict) and expected and
         all(isinstance(k, str) and NAME.fullmatch(k) and type(v) is int and v > 0
             for k, v in expected.items()) and
         restoration.get("sourceModelCounts") == expected == restoration.get("restoredModelCounts"),
         "restoration declared model counts differ")
    raw = pinned(assets["rawPex"], inventory).read_bytes()
    changed = restoration.get("changedModelTokens")
    need(isinstance(changed, list) and changed, "restoration model changes missing")
    seen = set()
    for change in changed:
        need(isinstance(change, dict) and set(change) == {"device", "from", "to"} and
             all(isinstance(v, str) and v and not re.search(r"\s", v) for v in change.values()),
             "invalid restoration change")
        device = change["device"]
        need(device.lower() not in seen and change["from"] != change["to"] and
             NAME.fullmatch(change["from"]) and NAME.fullmatch(change["to"]),
             "duplicate/invalid restoration change")
        seen.add(device.lower())
        pattern = rb"(?m)^([ \t]*"+re.escape(device.encode())+rb"(?:[ \t]+[^\s]+){4}[ \t]+)"+re.escape(change["from"].encode())+rb"(?=[\s\r\n]|$)"
        raw, count = re.subn(pattern, lambda m: m[1]+change["to"].encode(), raw)
        need(count == 1, "restoration device/model token missing or ambiguous")
    need(raw == netlist.read_bytes(), "restoration changed non-model bytes")
    source = pinned(assets["source"], inventory)
    need(mos_counts(source.read_text()) == expected == mos_counts(netlist.read_text()) and
         type(restoration.get("deviceCount")) is int and restoration["deviceCount"] == sum(expected.values()),
         "restoration actual model counts differ")
    # This checks bytes, references and receipt claims, not device-match geometry itself.


def validate_request(payload):
    need(isinstance(payload, dict) and payload.get("schemaVersion") == SCHEMA, "request schema")
    c = contract._rebuild(payload["contract"])
    inventory = {}
    bindings = payload["bindings"]
    need(set(bindings) == set(contract._BINDINGS), "binding coverage")
    for item in bindings.values():
        pinned(item, inventory)
    need(bindings["directProducer"]["sha256"] == sha(__file__),
         "direct producer identity differs")
    pinned(reference(contract.__file__), inventory)
    circuit = payload["circuit"]
    need(set(circuit) == {"subckt", "portRoles", "spiceScale"}, "circuit fields")
    need(isinstance(circuit["subckt"], str) and NAME.fullmatch(circuit["subckt"]), "unsafe subckt")
    need(circuit["spiceScale"] in (None, "1u"), "unsupported geometry scale")
    netlist = pinned(payload["extractedNetlist"], inventory)
    evidence_path = pinned(payload["extractionEvidence"], inventory)
    need(bindings["pex"] == payload["extractionEvidence"], "PEX evidence binding differs")
    evidence = json.loads(evidence_path.read_text())
    need(evidence.get("schemaVersion") == "acg.extracted-spice.v1" and
         evidence.get("tool") == "KLayout" and evidence.get("status") == "PASS",
         "unrecognized/failed extraction evidence")
    need(evidence.get("gdsSha256") == bindings["gds"]["sha256"], "PEX/GDS binding mismatch")
    if "modelRestoration" not in payload:
        need(evidence.get("extractedNetlistSha256") == payload["extractedNetlist"]["sha256"],
             "PEX/GDS binding mismatch")
    scope = evidence.get("extractionScope")
    need(scope in ("device-only", "parasitic-rc") and
         type(evidence.get("parasiticsIncluded")) is bool and
         evidence["parasiticsIncluded"] == (scope == "parasitic-rc"), "extraction scope")
    need(evidence.get("spiceScale") == circuit["spiceScale"], "PEX geometry units differ")
    pin_references(evidence, inventory)
    # Restored-model files require exact raw-to-restored bytes and existing receipt.
    if "modelRestoration" in payload:
        validate_restoration(payload, evidence, netlist, inventory)
    rows = statements(netlist.read_text())
    definitions = [r.split() for r in rows if re.match(
        r"(?i)^\.subckt\s+" + re.escape(circuit["subckt"]) + r"(?:\s|$)", r)]
    need(len(definitions) == 1, "missing/ambiguous extracted subckt")
    ports = definitions[0][2:]
    need(ports and all(NAME.fullmatch(p) for p in ports) and
         len({p.lower() for p in ports}) == len(ports), "invalid extracted ports")
    roles = circuit["portRoles"]
    need(isinstance(roles, dict) and set(roles) == set(ports), "exact extracted port-role map required")
    need(all(v in c["pins"] for v in roles.values()), "unknown port role")
    for role, pin in c["pins"].items():
        need(pin in roles and roles[pin] == role, "contract/extracted pin identity mismatch")
    need(all(pin == c["pins"][role] or role in ("VDD", "VSS")
             for pin, role in roles.items()), "extra signal port/body alias")
    models = payload["models"]
    need(set(models) == {"entry", "files", "sectionsByCorner"}, "model closure fields")
    model_paths = [pinned(item, inventory) for item in models["files"]]
    need(model_paths and len(set(model_paths)) == len(model_paths), "empty/duplicate model closure")
    entry = pinned(models["entry"], inventory)
    need(entry in model_paths, "model entry outside closure")
    closure = json.loads(Path(bindings["modelClosure"]["path"]).read_text())
    need(closure == {"entry": models["entry"], "files": models["files"],
                     "sectionsByCorner": models["sectionsByCorner"]}, "model closure inventory differs")
    for pvt in c["conditions"]:
        need(pvt["corner"] in models["sectionsByCorner"], "corner missing frozen model section")
        section = models["sectionsByCorner"][pvt["corner"]]
        need(section is None or (isinstance(section, str) and NAME.fullmatch(section)),
             "corner missing frozen model section")
        if section is None:
            need(not any(re.match(r"(?i)^\.lib\b", line) for path in model_paths
                         for line in statements(path.read_text())), "flat model closure contains library sections")
    validate_closure([netlist, *model_paths], inventory)
    geometry_scale([netlist, *model_paths], circuit["spiceScale"])
    startup = pinned(payload["ngspiceStartup"], inventory)
    need(startup.name == "spinit" and re.search(r"(?im)^\s*set\s+num_threads\s*=\s*1\s*$",
                                               startup.read_text()), "pinned one-thread startup required")
    need(not re.search(r"(?im)^\s*(source|shell|cd)\b", startup.read_text()), "startup external dependency")
    sim = payload["simulation"]
    required = {"settleSeconds", "windowSeconds", "timeStepSeconds", "perRunTimeoutSeconds",
                "totalTimeoutSeconds", "maximumBracketTrials", "constraintRangesSeconds"}
    need(set(sim) == required, "simulation policy fields")
    need(all(positive(sim[k]) for k in required - {
        "maximumBracketTrials", "constraintRangesSeconds"}), "invalid simulation bounds")
    need(type(sim["maximumBracketTrials"]) is int and 2 <= sim["maximumBracketTrials"] <= 256,
         "bracket trial cap")
    need(sim["windowSeconds"] >= c["stateWindowPolicy"]["minimumDurationSeconds"] and
         sim["timeStepSeconds"] <= c["stateWindowPolicy"]["maximumSampleGapSeconds"] and
         sim["timeStepSeconds"] <= min(c["grids"]["slewsSeconds"])/20 and
         sim["settleSeconds"] >= sim["windowSeconds"], "insufficient declared sampling/window")
    need(set(sim["constraintRangesSeconds"]) == {a["id"] for a in c["constraintArcs"]},
         "constraint range coverage")
    for arc in c["constraintArcs"]:
        lo, hi = sim["constraintRangesSeconds"][arc["id"]]
        need(contract.finite(lo) and contract.finite(hi) and lo < hi and
             (arc["kind"] != "pulse" or lo > 0), "invalid signed/pulse range")
        need(sim["timeStepSeconds"] <= c["bracketPolicies"][arc["id"]]["resolutionSeconds"]/4,
             "timestep too coarse for declared bracket resolution")
        criterion = c["bracketPolicies"][arc["id"]]["constraintAcceptanceCriterion"]
        if criterion["kind"] == "state_and_delay" and (
                c["kind"] == "negative_latch" or arc["kind"] == "removal" or
                (arc["kind"] == "pulse" and arc["related"] != "C")):
            raise Unavailable("no clock-to-Q delay criterion for latch/removal/async pulse; use state_only")
    revalidate(inventory)
    return c, inventory, ports


def input_roles(c):
    return ("D", "G") if c["kind"] == "negative_latch" else ("D", "C", c["control"]["role"])


def initialize(c, state, unit, slew):
    """Physical input history only; state is established before the observation."""
    if c["kind"] == "negative_latch":
        initial = {"D": state["Q"], "G": 0}
        events = []
        if state["G"]:
            events.append((2*unit, "G", 1, slew))
        if state["D"] != state["Q"]:
            events.append((3*unit, "D", state["D"], slew))
    else:
        a = c["control"]["activeLevel"]
        r = c["control"]["role"]
        initial = {"D": state["Q"], "C": 0, r: a}
        events = [(2*unit, r, 1-a, slew), (3*unit, "C", 1, slew)]
        if state["C"] == 0:
            events.append((4*unit, "C", 0, slew))
        if state[r] == a:
            events.append((5*unit, r, a, slew))
        if state["D"] != state["Q"]:
            events.append((6*unit, "D", state["D"], slew))
    return initial, events, 9*unit


def make_plan(c, meta, sim, coordinate=None):
    """Independent stimulus builder, checked against frozen expected states."""
    before, after = contract._expected_states(meta)
    slew = meta["coordinates"][0] if meta["coordinates"] else c["grids"]["slewsSeconds"][0]
    second_slew = (meta["coordinates"][1] if meta["category"] == "constraint" and
                   meta["coordinates"][1] is not None else slew)
    unit = max(sim["settleSeconds"], sim["windowSeconds"], 2*max(slew, second_slew))
    window = sim["windowSeconds"]
    initial, events, ready = initialize(c, before, unit, slew)
    anchor = ready + 3*unit + (abs(coordinate) if coordinate is not None else 0)
    phases, pulse, trigger = {}, None, None
    if meta["category"] == "timing":
        arc = meta["arc"]
        source = arc["source"]
        events.append((anchor, source, after[source], slew))
        trigger = (source, anchor, after[source])
    elif meta["category"] == "eventEnergy":
        source = meta["event"]["input"]
        events.append((anchor, source, after[source], slew))
    elif meta["category"] == "constraint":
        need(contract.finite(coordinate), "missing constraint coordinate")
        arc = meta["arc"]
        clock = "G" if c["kind"] == "negative_latch" else "C"
        if arc["kind"] in ("setup", "hold"):
            dtime = anchor-coordinate if arc["kind"] == "setup" else anchor+coordinate
            events += [(dtime, "D", after["D"], second_slew), (anchor, clock, 1, slew)]
            trigger = (clock, anchor, 1)
        elif arc["kind"] in ("recovery", "removal"):
            rtime = anchor-coordinate if arc["kind"] == "recovery" else anchor+coordinate
            r = c["control"]["role"]
            events += [(rtime, r, 1-c["control"]["activeLevel"], second_slew),
                       (anchor, "C", 1, slew)]
            trigger = ("C", anchor, 1)
        else:
            end = anchor + coordinate
            pulse = {"startSeconds": anchor, "endSeconds": end}
            r = arc["related"]
            level = c["control"]["activeLevel"] if arc["level"] == "active" else arc["level"]
            events += [(anchor, r, level, slew), (end, r, 1-level, slew)]
            phase_start = anchor + slew/.6/2 + unit
            if c["kind"] == "negative_latch" and arc["level"] == 1:
                change = anchor + slew/.6/2 + unit
                events.append((change, "D", 1, second_slew))
                phase_start = change + second_slew/.6/2 + unit
            phase_end = phase_start + window
            if not phase_end < end-slew/.6/2:
                raise Unavailable("pulse too short for declared full intermediate observation window")
            for phase in meta["observationPhases"]:
                phases[phase["id"]] = {"state": phase["state"], "start": phase_start, "end": phase_end}
            if r == "C":
                trigger = ("C", anchor if level else end, 1)
    measurement_events = [e for e in events if e[0] > ready]
    first = min((t-s/.6/2 for t, _, _, s in measurement_events), default=anchor)
    last = max((t+s/.6/2 for t, _, _, s in measurement_events), default=anchor)
    need(first > ready+window, "initialization overlaps measurement")
    pre = (first-unit-window, first-unit)
    post = (last+2*unit, last+2*unit+window)
    if meta["category"] == "leakage":
        pre = (ready+unit, ready+unit+window)
        post = (ready+2*unit+window, ready+2*unit+2*window)
    return {"initial": initial, "events": sorted(events), "before": before, "after": after,
            "beforeInterval": pre, "afterInterval": post, "phases": phases,
            "sweepPulse": pulse, "trigger": trigger, "energyInterval": (first-unit, post[1]),
            "stopSeconds": post[1]+unit, "slewSeconds": slew}


def pwl(initial, events, pvt, stop):
    level = initial
    out = [(0.0, level)]
    for center, target, slew in events:
        half = slew/.6/2
        need(center-half > out[-1][0] and target != level, "overlapping/redundant PWL transitions")
        out += [(center-half, level), (center+half, target)]
        level = target
    out.append((stop, level))
    return " ".join(format(t, ".17g")+" "+format(v*(
        pvt["vddV"]-pvt["vssV"]), ".17g") for t, v in out)


def precision_probe(stop):
    """Uncoupled analytic linear PWL; native raw results, never printed scalars."""
    need(stop > PRECISION_PROBE["sd_probe_tout"]+20e-12, "bench too short for precision witness")
    rows = []
    for name, center in (("in", PRECISION_PROBE["sd_probe_tin"]),
                         ("out", PRECISION_PROBE["sd_probe_tout"])):
        rows.append("VPROBE_"+name+" sd_probe_"+name+" 0 PWL(0 0 %.17g 0 %.17g 1 %.17g 1)" %
                    (center-10e-12, center+10e-12, stop))
    measures = [
        "meas tran sd_probe_tin WHEN v(sd_probe_in)=.5 RISE=1",
        "meas tran sd_probe_tout WHEN v(sd_probe_out)=.5 RISE=1",
        "meas tran sd_probe_delay TRIG v(sd_probe_in) VAL=.5 RISE=1 TARG v(sd_probe_out) VAL=.5 RISE=1",
        "meas tran sd_probe_slew TRIG v(sd_probe_out) VAL=.2 RISE=1 TARG v(sd_probe_out) VAL=.8 RISE=1"]
    return rows, measures


def validate_precision(values):
    for key, expected in PRECISION_PROBE.items():
        need(key in values and abs(values[key]-expected) <= 1e-23,
             "native precision capability witness failed: "+key)
    return {"method": "independent ideal linear PWL raw measurements",
            "expected": PRECISION_PROBE, "observed": {k: values[k] for k in PRECISION_PROBE},
            "absoluteToleranceSeconds": 1e-23, "passed": True}


def build_deck(payload, c, meta, plan, step):
    pvt = meta["condition"]
    roles = (*input_roles(c), "Q")
    nodes = {r: "sd_"+r.lower() for r in (*roles, "VDD", "VSS")}
    net = str(Path(payload["extractedNetlist"]["path"]).resolve())
    model = str(Path(payload["models"]["entry"]["path"]).resolve())
    section = payload["models"]["sectionsByCorner"][pvt["corner"]]
    model_line = '.include "'+model+'"' if section is None else '.lib "'+model+'" '+section
    rows = ["Sequential direct independent physical-history bench",
            model_line, '.include "'+net+'"',
            ".temp "+format(pvt["temperatureC"], ".17g"),
            "VSUP sd_vdd sd_vss "+format(pvt["vddV"]-pvt["vssV"], ".17g"),
            "VRET sd_vss 0 "+format(pvt["vssV"], ".17g")]
    scale_in_closure = geometry_scale(
        [Path(net), *(Path(item["path"]).resolve() for item in payload["models"].get("files", []))],
        payload["circuit"]["spiceScale"])
    if payload["circuit"]["spiceScale"] and not scale_in_closure:
        rows.append(".option scale="+payload["circuit"]["spiceScale"])
    for role in input_roles(c):
        events = [(t, level, slew) for t, r, level, slew in plan["events"] if r == role]
        rows.append("VIN_"+role+" "+nodes[role]+" sd_vss PWL("+pwl(
            plan["initial"][role], events, pvt, plan["stopSeconds"])+")")
    ports = payload["circuit"]["orderedPorts"]
    rows.append("Xcell "+" ".join(nodes[payload["circuit"]["portRoles"][p]] for p in ports)+
                " "+payload["circuit"]["subckt"])
    load = meta["coordinates"][1] if meta["category"] in ("timing", "eventEnergy") else c["grids"]["loadsFarads"][0]
    probes, probe_measures = precision_probe(plan["stopSeconds"])
    rows += probes
    rows += ["CLOAD sd_q sd_vss "+format(load, ".17g"),
             ".save "+" ".join("v("+nodes[r]+")" for r in roles)+" i(VSUP) i(VRET) v(sd_probe_in) v(sd_probe_out)", ".control",
             "set noaskquit", "set numdgt=17", "set wr_vecnames", "set wr_singlescale",
             "set", "option method=gear maxord=2",
             "tran %.17g %.17g 0 %.17g" % (step, plan["stopSeconds"], step),
             "wrdata waveform.dat "+" ".join("v("+nodes[r]+")" for r in roles)+" i(VSUP) i(VRET)",
             "echo SD_MEAS_BEGIN", *probe_measures]
    lo, hi = plan["afterInterval"] if meta["category"] == "leakage" else plan["energyInterval"]
    for name in ("VSUP", "VRET"):
        rows.append("meas tran sd_charge_"+name.lower()+" INTEG i("+name+") FROM=%.17g TO=%.17g" % (lo, hi))
    if plan["trigger"] and (meta["category"] == "timing" or
            meta["bracketPolicy"]["constraintAcceptanceCriterion"]["kind"] == "state_and_delay"):
        source, center, level = plan["trigger"]
        q = plan["after"]["Q"]
        vss, supply = pvt["vssV"], pvt["vddV"]-pvt["vssV"]
        td = center-plan["slewSeconds"]/.6
        direction = "RISE" if q else "FALL"
        rows += ["meas tran sd_delay TRIG v("+nodes[source]+") VAL=%.17g %s=1 TD=%.17g TARG v(sd_q) VAL=%.17g %s=1 TD=%.17g" %
                 (vss+.5*supply, "RISE" if level else "FALL", td, vss+.5*supply, direction, td),
                 "meas tran sd_transition TRIG v(sd_q) VAL=%.17g %s=1 TD=%.17g TARG v(sd_q) VAL=%.17g %s=1 TD=%.17g" %
                 (vss+(.2 if q else .8)*supply, direction, td,
                  vss+(.8 if q else .2)*supply, direction, td)]
    if meta["category"] == "leakage":
        previous = (plan["afterInterval"][0]-(hi-lo), plan["afterInterval"][0])
        for name in ("VSUP", "VRET"):
            rows.append("meas tran sd_previous_"+name.lower()+" INTEG i("+name+") FROM=%.17g TO=%.17g" % previous)
    rows += ["echo SD_MEAS_END", "quit", ".endc", ".end"]
    return "\n".join(rows)+"\n"


def measurement_values(text):
    need(text.count("SD_MEAS_BEGIN") == 1 and text.count("SD_MEAS_END") == 1,
         "missing/duplicate raw measurement markers")
    block = text.split("SD_MEAS_BEGIN", 1)[1].split("SD_MEAS_END", 1)[0]
    values = {}
    for line in block.splitlines():
        match = re.match(r"^\s*(sd_[a-z0-9_]+)\s*=\s*([^\s]+)", line)
        if match:
            name, raw = match.groups()
            need(name not in values, "duplicate native measurement")
            try:
                value = float(raw)
            except ValueError as exc:
                raise ValueError("nonnumeric native measurement") from exc
            need(contract.finite(value), "nonfinite native measurement")
            need(re.fullmatch(r"[+-]?\d\.\d{17}[eE][+-]\d+", raw),
                 "native raw measurement is not precision17 scientific output")
            values[name] = value
    return values, block


def read_wave(path, roles):
    """Actual wr_singlescale output: one exact time axis, no aliases/omitted columns."""
    names = ["time", *["v(sd_"+r.lower()+")" for r in roles], "i(vsup)", "i(vret)"]
    traces = {name: [] for name in names}
    with Path(path).open() as stream:
        header = stream.readline().lower().split()
        need(header == names, "waveform columns/aliases differ")
        for line in stream:
            tokens = line.split()
            if not tokens:
                continue
            need(len(tokens) == len(names), "waveform row width")
            try:
                row = [float(v) for v in tokens]
            except ValueError as exc:
                raise ValueError("nonnumeric waveform") from exc
            need(all(contract.finite(v) for v in row), "nonfinite waveform")
            need(not traces["time"] or row[0] > traces["time"][-1], "waveform time not increasing")
            for name, value in zip(names, row):
                traces[name].append(value)
    need(len(traces["time"]) >= 3, "insufficient actual waveform")
    return traces


def interpolate(times, values, t):
    need(times[0] <= t <= times[-1], "waveform incomplete time coverage")
    i = bisect.bisect_left(times, t)
    if i < len(times) and times[i] == t:
        return values[i]
    a, b = i-1, i
    return values[a]+(values[b]-values[a])*(t-times[a])/(times[b]-times[a])


def window_samples(times, values, start, end, maximum_gap):
    need(times[0] <= start < end <= times[-1], "clipped waveform window")
    left, right = bisect.bisect_right(times, start), bisect.bisect_left(times, end)
    # Check actual spanning intervals too; interpolation cannot hide missing data.
    a, b = max(0, left-1), min(len(times)-1, right)
    need(all(0 < y-x <= maximum_gap*(1+1e-12)
             for x, y in zip(times[a:b], times[a+1:b+1])), "actual waveform sample gap")
    return [[start, interpolate(times, values, start)],
            *[[times[i], values[i]] for i in range(left, right)],
            [end, interpolate(times, values, end)]]


def windows(trace, state, interval, policy):
    start, end = interval
    gap = policy["maximumSampleGapSeconds"]
    return {role: {"expectedLevel": level, "startSeconds": start, "endSeconds": end,
                   "maxSampleGapSeconds": gap, "samples": window_samples(trace["time"],
                   trace["v(sd_"+role.lower()+")"], start, end, gap)}
            for role, level in state.items()}


def integrate(trace, name, interval, gap):
    samples = window_samples(trace["time"], trace[name], *interval, gap)
    return sum((b[0]-a[0])*(a[1]+b[1])/2 for a, b in zip(samples, samples[1:]))


def relative(a, b):
    return abs(a-b)/max(abs(a), abs(b)) if a or b else 0.0


def run_child(argv, work, env, timeout, cancel=None):
    """Bound whole process group, including descendants after the leader exits."""
    work = Path(work)
    start = time.monotonic()
    stdout, stderr = work/"stdout.log", work/"stderr.log"
    child = None
    timed_out = cancelled = False
    launch_error = None
    with stdout.open("wb") as out, stderr.open("wb") as err:
        try:
            child = subprocess.Popen(argv, cwd=work, env=env, stdout=out, stderr=err,
                                     start_new_session=True)
            while child.poll() is None:
                cancelled = cancel is not None and cancel()
                timed_out = time.monotonic()-start >= timeout
                if cancelled or timed_out:
                    break
                time.sleep(.02)
        except OSError as exc:
            launch_error = str(exc)
        finally:
            if child is not None:
                # Always clean the original group; leader exit does not prove
                # descendants exited. Never signal an unowned process group.
                if child.poll() is None or cancelled or timed_out:
                    try:
                        os.killpg(child.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    try:
                        child.wait(timeout=.2)
                    except subprocess.TimeoutExpired:
                        pass
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
    result = {"argv": list(argv), "cwd": str(work.resolve()), "processId": child.pid if child else None,
              "processGroupId": child.pid if child else None,
              "exitCode": child.returncode if child else None, "launchError": launch_error,
              "timedOut": timed_out, "cancelled": cancelled,
              "elapsedSeconds": time.monotonic()-start,
              "stdout": reference(stdout), "stderr": reference(stderr)}
    dump(work/"process.json", result)
    return result


def bracket_search(meta, bounds, maximum, measure):
    """No inferred endpoints, no simulator-error-to-electrical-fail conversion."""
    policy = meta["bracketPolicy"]
    increasing = policy["passDirection"] == "increasing"
    lo, hi = bounds
    history = []
    def trial(x):
        need(len(history) < maximum, "maximum bracket trial count reached")
        record = measure(x)
        need(type(record.get("passed")) is bool, "trial missing measured outcome")
        history.append(record)
        return record
    lower, upper = trial(lo), trial(hi)
    need(lower["passed"] != upper["passed"], "unbracketed: endpoints have same measured outcome")
    need(upper["passed"] == increasing, "measured bracket violates declared acceptance direction")
    failed, passed = (lo, hi) if increasing else (hi, lo)
    while not contract.bracket_within_resolution(failed, passed, policy["resolutionSeconds"]):
        middle = (passed+failed)/2
        need(middle not in (passed, failed), "floating-point bracket cannot converge")
        if trial(middle)["passed"]:
            passed = middle
        else:
            failed = middle
    repeats = {}
    for name, value, expected in (("fail", failed, False), ("pass", passed, True)):
        repeats[name+"Trials"] = [trial(value) for _ in range(policy["repeats"])]
        need(all(t["passed"] is expected for t in repeats[name+"Trials"]),
             "endpoint repeat disagreement; retain evidence without a limit")
    return {"passDirection": policy["passDirection"],
            "resolutionSeconds": policy["resolutionSeconds"], "converged": True,
            "failCoordinateSeconds": failed, "passCoordinateSeconds": passed,
            **repeats}, history


def measured_record(meta, plan, trace, values, artifacts, run_id, coordinate=None,
                    baseline=None, baseline_probe=False):
    """Derive behavior from actual samples, not the producer's declared passed flag."""
    policy = meta["windowPolicy"]
    before = windows(trace, plan["before"], plan["beforeInterval"], policy)
    after = windows(trace, plan["after"], plan["afterInterval"], policy)
    need(contract._windows(before, plan["before"], meta["condition"], policy),
         "actual pre-state invalid")
    after_inputs = {r: v for r, v in plan["after"].items() if r != "Q"}
    need(contract._windows({r: after[r] for r in after_inputs}, after_inputs,
                           meta["condition"], policy), "actual stimulus invalid")
    state_pass = contract._windows(after, plan["after"], meta["condition"], policy)
    phase_windows = {}
    for identity, phase in plan["phases"].items():
        w = windows(trace, phase["state"], (phase["start"], phase["end"]), policy)
        inputs = {r: v for r, v in phase["state"].items() if r != "Q"}
        need(contract._windows({r: w[r] for r in inputs}, inputs, meta["condition"], policy),
             "actual pulse-phase stimulus invalid")
        state_pass = contract._windows(w, phase["state"], meta["condition"], policy) and state_pass
        phase_windows[identity] = w
    record = {"measurementContextSha256": contract.digest(meta), "origin": "measured",
              "method": METHOD[meta["category"]], "runId": run_id,
              "simulatorExitCode": 0, "timedOut": False, **artifacts,
              "beforeWindows": before, "afterWindows": after}
    gap = policy["maximumSampleGapSeconds"]
    interval = plan["afterInterval"] if meta["category"] == "leakage" else plan["energyInterval"]
    for name in ("vsup", "vret"):
        key = "sd_charge_"+name
        need(key in values, "native supply integration absent")
        numerical = integrate(trace, "i("+name+")", interval, gap)
        need(relative(numerical, values[key]) <= .05,
             "native integration versus waveform trapezoid exceeds fixed5%")
    pvt = meta["condition"]
    energy = -(pvt["vddV"]-pvt["vssV"])*values["sd_charge_vsup"]
    record["energyDefinition"] = "signed differential supply only; VRET diagnostic excluded"
    if meta["category"] == "constraint":
        delay_pass = True
        criterion = meta["bracketPolicy"]["constraintAcceptanceCriterion"]
        if criterion["kind"] == "state_and_delay":
            if baseline is None and baseline_probe:
                need(positive(values.get("sd_delay")), "baseline delay absent/nonpositive")
                baseline = {"delaySeconds": values["sd_delay"], "evidence": artifacts["rawMeasurement"]}
            need(baseline is not None, "missing independently measured baseline")
            # A missing crossing with the expected output state is a measurement
            # error; with failed output it is already an electrical state failure.
            if state_pass:
                need(positive(values.get("sd_delay")), "missing positive endpoint clock-to-Q")
            delay = values.get("sd_delay")
            if not positive(delay):
                delay_pass = False
            else:
                record.update(clockToQSeconds=delay,
                              baselineClockToQSeconds=baseline["delaySeconds"],
                              baselineEvidence=baseline["evidence"])
                delay_pass = delay <= baseline["delaySeconds"] * (
                    1+criterion["maxRelativeDegradation"]) + criterion["absoluteMarginSeconds"]
        record.update(coordinateSeconds=coordinate, phaseWindows=phase_windows,
                      passed=state_pass and delay_pass,
                      failureReason=None if state_pass and delay_pass else (
                          "output_state_window" if not state_pass else "delay_degradation"))
        if plan["sweepPulse"]:
            record["sweepPulse"] = plan["sweepPulse"]
        # Contract requires delay evidence even on failed endpoints with delay
        # criterion. Missing crossings cannot produce a compatible bracket.
        if criterion["kind"] == "state_and_delay" and not positive(values.get("sd_delay")):
            raise Unavailable("constraint delay crossing absent; no complete measured delay bracket")
    else:
        need(state_pass, "actual post-state/phase invalid")
        if meta["category"] == "timing":
            key = "sd_transition" if meta["identity"].endswith("/transitionSeconds") else "sd_delay"
            need(positive(values.get(key)), "missing/nonpositive native timing")
            record["value"] = values[key]
        elif meta["category"] == "leakage":
            value = energy/(interval[1]-interval[0])
            need(contract.finite(value) and value >= 0, "invalid signed quiet supply power")
            prior = (interval[0]-(interval[1]-interval[0]), interval[0])
            previous_windows = windows(trace, plan["after"], prior, policy)
            need(contract._windows(previous_windows, plan["after"], pvt, policy),
                 "previous quiet full window invalid")
            charges = {}
            for name in ("vsup", "vret"):
                key = "sd_previous_"+name
                need(key in values, "previous quiet integration absent")
                numerical = integrate(trace, "i("+name+")", prior, gap)
                need(relative(numerical, values[key]) <= .05, "previous quiet integration mismatch")
                charges[name] = values[key]
            previous_power = -(pvt["vddV"]-pvt["vssV"])*charges["vsup"]/(prior[1]-prior[0])
            need(previous_power >= 0 and relative(previous_power, value) <= .05,
                 "adjacent quiet windows not converged at fixed5%")
            record.update(value=value, previousQuietWindows=previous_windows,
                          adjacentQuietPowerWatts=previous_power,
                          adjacentQuietRelativeDifference=relative(previous_power, value))
        else:
            need(contract.finite(energy), "invalid signed supply energy")
            record["value"] = energy
    return record


class DirectProducer:
    """Sequential, deadline-bound native measurements in an exclusively new directory."""
    def __init__(self, payload, output, cancel=None):
        self.payload = copy.deepcopy(payload)
        self.c, self.inventory, ports = validate_request(self.payload)
        self.payload["circuit"]["orderedPorts"] = ports
        self.output = Path(output).resolve()
        need(not self.output.exists(), "output directory must be fresh")
        self.output.mkdir(parents=True)
        self.cancel = cancel
        self.deadline = time.monotonic()+payload["simulation"]["totalTimeoutSeconds"]
        self.runs = []
        self.environment = {"PATH": "/usr/bin:/bin", "OMP_NUM_THREADS": "1",
                            "OPENBLAS_NUM_THREADS": "1", "NGSPICE_MEAS_PRECISION": "17"}
        # Frozen startup is copied privately. HOME and SPICE_SCRIPTS never point
        # at the user's config; no ambient .spiceinit or environment inheritance.
        self.private = self.output/"private"
        self.private.mkdir()
        startup = pinned(payload["ngspiceStartup"], self.inventory)
        (self.private/"spinit").write_bytes(startup.read_bytes())
        need(sha(self.private/"spinit") == payload["ngspiceStartup"]["sha256"],
             "private startup copy differs from frozen source")
        self.environment.update(HOME=str(self.private), SPICE_SCRIPTS=str(self.private))
        pinned(reference(self.private/"spinit"), self.inventory)
        dump(self.output/"request.json", payload)
        pinned(reference(self.output/"request.json"), self.inventory)
        revalidate(self.inventory)

    def once(self, meta, step, coordinate=None, baseline=None, baseline_probe=False):
        need(self.cancel is None or not self.cancel(), "cancelled before native launch")
        revalidate(self.inventory)
        remaining = self.deadline-time.monotonic()
        need(remaining > 0, "overall deadline exhausted")
        plan = make_plan(self.c, meta, self.payload["simulation"], coordinate)
        run_id = str(uuid.uuid4())
        folder = self.output/("run-%04d" % len(self.runs))
        folder.mkdir()
        deck = folder/"bench.cir"
        deck.write_text(build_deck(self.payload, self.c, meta, plan, step))
        dump(folder/"plan.json", {"meta": meta, "plan": plan, "maximumTimeStepSeconds": step,
                                 "measurementExport": MEASUREMENT_EXPORT})
        result = run_child([str(Path(self.payload["bindings"]["simulator"]["path"]).resolve()), "-b", str(deck)],
                           folder, self.environment,
                           min(remaining, self.payload["simulation"]["perRunTimeoutSeconds"]), self.cancel)
        run = {"runId": run_id, "process": result, "deck": reference(deck),
               "plan": reference(folder/"plan.json"), "coordinateSeconds": coordinate}
        self.runs.append(run)
        dump(self.output/"runs.json", self.runs)
        revalidate(self.inventory)
        need(result["exitCode"] == 0 and not result["timedOut"] and not result["cancelled"],
             "native process failed/timed out/cancelled; not an electrical failure")
        log = Path(result["stdout"]["path"]).read_text()+"\n"+Path(result["stderr"]["path"]).read_text()
        observed = re.findall(r"(?m)^\s*num_threads\s+(\d+)\s*$", log)
        need(observed == ["1"], "native startup thread count not observed as one")
        values, raw = measurement_values(log)
        precision = validate_precision(values)
        raw_path = folder/"raw-measurement.txt"
        raw_path.write_text(raw)
        waveform = folder/"waveform.dat"
        trace = read_wave(waveform, (*input_roles(self.c), "Q"))
        artifacts = {"deck": reference(deck), "waveform": reference(waveform),
                     "rawMeasurement": reference(raw_path)}
        record = measured_record(meta, plan, trace, values, artifacts, run_id, coordinate, baseline, baseline_probe)
        record["nativeProcess"] = result
        record["precisionCapability"] = precision
        dump(folder/"measurement.json", record)
        run["measurement"] = reference(folder/"measurement.json")
        dump(self.output/"runs.json", self.runs)
        return record, reference(folder/"measurement.json")

    def converged(self, meta):
        step = self.payload["simulation"]["timeStepSeconds"]
        coarse, _ = self.once(meta, step)
        fine, _ = self.once(meta, step/2)
        need(relative(coarse["value"], fine["value"]) <= .05,
             "time-step convergence exceeds fixed5%")
        result = fine
        result["timeStepConvergence"] = {"coarse": coarse, "relativeDifference": relative(
            coarse["value"], fine["value"]), "limit": .05, "fineMaximumTimeStepSeconds": step/2}
        if meta["category"] == "leakage":
            # Adjacent windows are checked in each run. Also perform a fresh
            # longer-settling run so a stable-looking short plateau is not enough.
            extended = copy.deepcopy(self.payload["simulation"])
            extended["settleSeconds"] += extended["windowSeconds"]
            original = self.payload["simulation"]
            try:
                self.payload["simulation"] = extended
                later, _ = self.once(meta, step/2)
            finally:
                self.payload["simulation"] = original
            need(relative(fine["value"], later["value"]) <= .05,
                 "quiet settling extension exceeds fixed5%; not settled")
            result["quietSettlingConvergence"] = {"extended": later,
                "relativeDifference": relative(fine["value"], later["value"]), "limit": .05,
                "scope": "declared finite windows; not equilibrium proof"}
        return result

    def constraint(self, meta):
        policy = meta["bracketPolicy"]
        bounds = self.payload["simulation"]["constraintRangesSeconds"][meta["arc"]["id"]]
        maximum = self.payload["simulation"]["maximumBracketTrials"]
        step = self.payload["simulation"]["timeStepSeconds"]
        baseline = None
        if policy["constraintAcceptanceCriterion"]["kind"] == "state_and_delay":
            coordinate = bounds[1] if policy["passDirection"] == "increasing" else bounds[0]
            # Measure the generous endpoint with its actual release/capture
            # history and positive native delay, then freeze that evidence.
            first, evidence = self.once(meta, step/2, coordinate, baseline_probe=True)
            need(first["passed"], "declared baseline endpoint does not pass criterion")
            baseline = {"delaySeconds": first["clockToQSeconds"], "evidence": evidence}
        def search(resolution_step):
            def measure(x):
                value, _ = self.once(meta, resolution_step, x, baseline)
                return value
            return bracket_search(meta, bounds, maximum, measure)
        coarse, coarse_trials = search(step)
        fine, fine_trials = search(step/2)
        a, b = coarse["passCoordinateSeconds"], fine["passCoordinateSeconds"]
        need(relative(a, b) <= .05, "signed constraint time-step convergence exceeds fixed5%")
        record = {"origin": "measured", "method": "transient_measurement",
                  "measurementContextSha256": contract.digest(meta), "value": b, "bracket": fine,
                  "timeStepConvergence": {"coarseBracket": coarse, "relativeDifference": relative(a, b),
                                          "limit": .05},
                  "trialRuns": [t["runId"] for t in coarse_trials+fine_trials]}
        if baseline:
            fine.update(baselineClockToQSeconds=baseline["delaySeconds"],
                        baselineEvidence=baseline["evidence"])
        contract._bracket(record, meta, set())
        return record

    def run(self):
        expected = contract.expected_metrics(self.c)
        result = {"schemaVersion": SCHEMA, "path": "direct", "contractSatisfied": False,
                  "eligibleForFlow": False, "status": "running", "metrics": {}, "unavailable": {},
                  "contractSha256": contract.digest(self.c),
                  "bindingsSha256": contract.digest(self.payload["bindings"]),
                  "scope": "staged direct measurements only; no dual-path or Liberty authority",
                  "measurementExport": MEASUREMENT_EXPORT}
        for key, meta in expected.items():
            if meta["category"] == "capacitance":
                result["unavailable"][key] = "state-preserving charge-probe/deembedding policy not defined"
        dump(self.output/"result.json", result)
        try:
            for key, meta in expected.items():
                if meta["category"] == "capacitance":
                    continue
                try:
                    result["metrics"][key] = (self.constraint(meta) if meta["category"] == "constraint"
                                              else self.converged(meta))
                except Unavailable as exc:
                    result["unavailable"][key] = str(exc)
                dump(self.output/"result.json", result)
            result["status"] = "partial"
            result["implementedCoverageComplete"] = not any(
                expected[k]["category"] != "capacitance" for k in result["unavailable"])
        except BaseException as exc:
            result.update(status="failed", error=str(exc), errorType=type(exc).__name__)
            raise
        finally:
            try:
                revalidate(self.inventory)
                result["finalInputRevalidation"] = "passed"
            except ValueError as exc:
                result.update(status="failed", error=str(exc), finalInputRevalidation="failed")
                dump(self.output/"result.json", result)
                raise
            finally:
                result["runs"] = self.runs
                result["frozenInputs"] = self.inventory
                dump(self.output/"result.json", result)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True, help="new, nonexistent directory")
    args = parser.parse_args()
    payload = json.loads(Path(args.input).read_text())
    cancelled = [False]
    def stop(_signal, _frame):
        cancelled[0] = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    result = DirectProducer(payload, args.output, lambda: cancelled[0]).run()
    print(json.dumps({"status": result["status"], "eligibleForFlow": False,
                      "contractSatisfied": False}, allow_nan=False))


if __name__ == "__main__":
    main()
