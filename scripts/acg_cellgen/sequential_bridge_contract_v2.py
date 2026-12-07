"""Declaration-only sequential characterization bridge, legal-event policy v2.

No artifact is authenticated here and no library or flow is authorized.
A future verifier MUST authenticate contracts, paths, waveforms, producers,
execution records and numerical recomputation before publication.
"""
import itertools

import sequential_bridge_contract as v1
import sequential_event_metrics_v2 as events

SCHEMA = "acg.sequential-bridge-contract.v2"
BINDINGS = tuple(v1._BINDINGS) + ("configuration", "directEventProducer", "libcharxEventProducer")


def make_contract(base_contract):
    c = v1._rebuild(base_contract)
    active = None if c["kind"] == "negative_latch" else c["control"]["activeLevel"]
    pvts = [{"vddVolts": p["vddV"], "vssVolts": p["vssV"],
             "temperatureC": p["temperatureC"], "corner": p["corner"]}
            for p in c["conditions"]]
    domain = {"kind": c["kind"], "activeLevel": active, "pvts": pvts,
              "slewsSeconds": c["grids"]["slewsSeconds"],
              "loadsFarads": c["grids"]["loadsFarads"]}
    events.expected_points(domain["kind"], active, pvts,
                           domain["slewsSeconds"], domain["loadsFarads"])
    return {"schemaVersion": SCHEMA, "baseContract": c, "eventDomain": domain,
            "eventDomainSha256": v1.digest(domain)}


def _rebuild(contract):
    v1.require(isinstance(contract, dict) and set(contract) == {
        "schemaVersion", "baseContract", "eventDomain", "eventDomainSha256"},
        "v2 contract fields")
    v1.require(contract["schemaVersion"] == SCHEMA, "v2 contract schema")
    rebuilt = make_contract(contract["baseContract"])
    v1.require(v1.canonical(rebuilt) == v1.canonical(contract), "v2 semantic contract mismatch")
    return rebuilt


def expected_metrics(contract):
    c = _rebuild(contract)
    base = {k: m for k, m in v1.expected_metrics(c["baseContract"]).items()
            if m["category"] in ("timing", "constraint", "leakage")}
    d = c["eventDomain"]
    return {"base": base, "events": events.expected_points(
        d["kind"], d["activeLevel"], d["pvts"], d["slewsSeconds"], d["loadsFarads"])}


def _base_path(report, expected, contract_hash, binding_hash, side):
    v1.require(report.get("path") == side and report.get("contractSha256") == contract_hash
               and report.get("bindingsSha256") == binding_hash, "base path binding")
    records = report.get("metrics")
    v1.require(isinstance(records, dict) and set(records) == set(expected),
               side + " expected metric set mismatch")
    values, seen = {}, set()
    for key, meta in expected.items():
        r = records[key]
        v1.require(isinstance(r, dict) and v1.finite(r.get("value")), "nonfinite metric")
        v1._measured_flags(r)
        v1.require(r.get("measurementContextSha256") == v1.digest(meta)
                   and r.get("origin") == "measured", "base measurement binding")
        category = meta["category"]
        method = "steady_state_supply" if category == "leakage" else "transient_measurement"
        v1.require(r.get("method") == method, "base measurement method")
        if category == "timing" and meta["identity"].endswith("/transitionSeconds"):
            v1.require(r["value"] > 0, "nonpositive transition")
        if category == "leakage":
            v1.require(r["value"] >= 0, "negative leakage")
        if category == "constraint":
            v1._bracket(r, meta, seen)
        else:
            v1._measurement(r, meta, seen)
        values[key] = r["value"]
    return values, seen


def evaluate(contract, bindings, direct, independent):
    """Validate declarations and compute projections, but never authorize flow.

    Each path contains {path,contractSha256,bindingsSha256,metrics,eventMetrics}.
    Timing/constraint/leakage records use v1 evidence structure. Event records
    use the direct producer convergence wrapper with distinct coarse/fine
    baseline evidence; values remain signed and all legal events are required.
    """
    result = {"schemaVersion": SCHEMA, "contractSatisfied": False,
              "eligibleForFlow": False, "issues": [], "mismatches": [],
              "authority": "declaration-only; independent artifact and waveform verification required"}
    try:
        expected = expected_metrics(contract)
        v1.require(isinstance(bindings, dict) and set(bindings) == set(BINDINGS),
                   "source/model/configuration/tool binding fields")
        for name, ref in bindings.items():
            v1._reference(ref, name)
        ch, bh = v1.digest(contract), v1.digest(bindings)
        values, runsets, event_paths = [], [], []
        for report, side, producer in ((direct, "direct", "directEventProducer"),
                                       (independent, "libcharx", "libcharxEventProducer")):
            v1.require(isinstance(report, dict) and set(report) == {
                "path", "contractSha256", "bindingsSha256", "metrics", "eventMetrics"},
                "path report fields")
            base_report = {k: report[k] for k in
                           ("path", "contractSha256", "bindingsSha256", "metrics")}
            vals, runs = _base_path(base_report, expected["base"], ch, bh, side)
            records = report["eventMetrics"]
            v1.require(isinstance(records, dict) and set(records) == set(expected["events"]),
                       "event coverage mismatch")
            event_runs, event_waveforms = set(), set()
            for key, wrapped in records.items():
                v1.require(isinstance(wrapped, dict) and set(wrapped) == {
                    "schemaVersion","metrics","relativeDifferences","limit","coarse","fine",
                    "coarseExecution","fineExecution","quietBaselineReferences","status",
                    "contractSatisfied","eligibleForFlow"}, "convergence wrapper fields")
                v1.require(wrapped["schemaVersion"] == "acg.sequential-direct-event-convergence.v1"
                           and wrapped["status"] == "measured_timestep_convergence_only"
                           and wrapped["contractSatisfied"] is False
                           and wrapped["eligibleForFlow"] is False and wrapped["limit"] == .05,
                           "convergence wrapper status")
                for name in ("coarse","fine"):
                    v1._reference(wrapped[name], name + " measurement")
                v1.require(wrapped["coarse"]["sha256"] != wrapped["fine"]["sha256"], "coarse/fine artifacts reused")
                diff=wrapped["relativeDifferences"]
                v1.require(isinstance(diff, dict) and set(diff)=={"capacitanceFarads","eventEnergyJoules"}
                           and all(v1.finite(x) and 0 <= x <= .05 for x in diff.values()),
                           "coarse/fine convergence")
                record=wrapped["metrics"]
                v1.require(isinstance(record, dict) and record.get("schemaVersion")==events.SCHEMA
                           and record.get("origin")=="measured" and record.get("pointIdentity")==key
                           and record.get("eligibleForFlow") is False, "event measurement identity")
                refs = record.get("references", {})
                required_refs = {"source":"source", "gds":"gds", "physicalPv":"physicalPv",
                                 "pex":"pex", "models":"modelClosure", "configuration":"configuration",
                                 "simulator":"simulator", "producer":producer}
                v1.require(isinstance(refs, dict) and set(refs)=={
                    "source","gds","physicalPv","pex","models","configuration","simulator",
                    "producer","waveform","quietBaselines"}, "event reference fields")
                for event_ref, binding in required_refs.items():
                    v1.require(refs.get(event_ref) == bindings[binding]["sha256"],
                               "event binding mismatch: " + event_ref)
                v1.require(record.get("sharedReferences")=={k:refs[k] for k in (
                    "source","gds","physicalPv","pex","models","configuration","simulator")},
                    "event shared references")
                baselines=wrapped["quietBaselineReferences"]
                v1.require(isinstance(baselines,list) and len(baselines)==2
                           and all(isinstance(x,str) and events.SHA.fullmatch(x) for x in baselines)
                           and baselines[1]==refs["quietBaselines"], "quiet baseline bindings")
                coarse=wrapped["coarseExecution"]; fine=wrapped["fineExecution"]
                v1.require(fine==record.get("execution"), "fine execution mismatch")
                events._execution_valid(fine,refs)
                v1.require(isinstance(coarse,dict) and coarse.get("waveformSha256")!=refs["waveform"],
                           "coarse waveform reused")
                events._execution_valid(coarse,dict(refs,waveform=coarse.get("waveformSha256")))
                for e in (coarse,fine):
                    v1.require(isinstance(e.get("runId"), str) and e["runId"] not in event_runs,
                               "event run reused")
                    event_runs.add(e["runId"])
                    v1.require(e["waveformSha256"] not in event_waveforms, "event waveform reused")
                    event_waveforms.add(e["waveformSha256"])
                v1.require(all(v1.finite(record.get(field)) for field in
                               ("capacitanceFarads","eventEnergyJoules"))
                           and record["capacitanceFarads"]>0, "event metric invalid")
            v1.require(not runs.intersection(event_runs), "base/event run reused")
            values.append(vals); runsets.append(runs | event_runs); event_paths.append(records)
        v1.require(not runsets[0].intersection(runsets[1]), "independent paths reuse runs")
        for key in sorted(expected["base"]):
            a, b = values[0][key], values[1][key]
            rel = abs(a-b)/max(abs(a),abs(b)) if a or b else 0.0
            if rel > .05:
                result["mismatches"].append({"metric":key,"direct":a,"libcharx":b,
                                               "relativeDifference":rel})
        d = contract["eventDomain"]
        capacitance, energy, event_table = {}, {}, []
        for key, (event, pvt, slew, load) in expected["events"].items():
            a, b = (path[key]["metrics"] for path in event_paths)
            v1.require(a.get("sharedReferences")==b.get("sharedReferences")
                       and a.get("window")==b.get("window")
                       and a.get("supplyRails")==b.get("supplyRails")==[pvt["vddVolts"],pvt["vssVolts"]]
                       and a.get("samplingPolicy")==b.get("samplingPolicy"),
                       "cross-path event conditions differ")
            v1.require(a["references"]["producer"]!=b["references"]["producer"],
                       "event producer not independent")
            for field in ("capacitanceFarads","eventEnergyJoules"):
                av,bv=a[field],b[field]
                relative=abs(av-bv)/max(abs(av),abs(bv)) if av or bv else 0.0
                v1.require(relative <= .05, "5% raw comparison " + field)
            direction = "rise" if event["after"][event["input"]] else "fall"
            pk = v1.canonical([pvt, event["input"], direction])
            event_table.append({"pointIdentity":key, "event":event, "condition":pvt,
                                "slewSeconds":slew, "loadFarads":load,
                                "directCapacitanceFarads":a["capacitanceFarads"],
                                "independentCapacitanceFarads":b["capacitanceFarads"],
                                "directEventEnergyJoules":a["eventEnergyJoules"],
                                "independentEventEnergyJoules":b["eventEnergyJoules"]})
            cap = max(a["capacitanceFarads"], b["capacitanceFarads"])
            value = max(a["eventEnergyJoules"], b["eventEnergyJoules"])
            capacitance[pk] = max(capacitance[pk],cap) if pk in capacitance else cap
            energy[pk] = max(energy[pk],value) if pk in energy else value
        result.update(contractSha256=ch, bindingsSha256=bh,
                      eventDomainSha256=contract["eventDomainSha256"],
                      metricCounts={name: sum(m["category"] == name for m in expected["base"].values())
                                    for name in ("timing", "constraint", "leakage")},
                      eventPointCount=len(expected["events"]), crossPathLimit=.05,
                      writerHandoff={"status":"unverified-declaration-only",
                          "pins":contract["baseContract"]["pins"],
                          "conditions":contract["baseContract"]["conditions"],
                          "baseMeasurements":[{"key":k, "metadata":expected["base"][k],
                                               "directValue":values[0][k],
                                               "independentValue":values[1][k]}
                                              for k in sorted(expected["base"])],
                          "eventMeasurements":event_table,
                          "energyConvention":"signed event energy, not yet Liberty-qualified",
                          "requiresArtifactVerification":True},
                      eventProjection={"capacitanceFarads":capacitance,
                                       "eventEnergyJoules":energy,
                                       "policy":"max-both-paths-legal-event-state-slew-load-by-pvt-pin-direction",
                                       "signedEnergyPreserved":True},
                      verifierRequirements=[
                          "authenticate source, GDS, physical PV, PEX, model closure, configuration and simulator hashes",
                          "authenticate distinct direct and independent producers and execution records, and authenticate waveform bytes (which may match across paths)",
                          "recompute every coarse and fine event from authenticated waveforms and quiet baselines",
                          "verify timing, constraint and quiet-state measurements against authenticated artifacts",
                          "bind pin roles, PVT, legal event domain and projected Liberty tables to the frozen contract",
                          "independently check fixed 5 percent agreement and convergence before any publication"],
                      contractSatisfied=not result["mismatches"])
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        result["issues"].append(str(exc))
    return result
