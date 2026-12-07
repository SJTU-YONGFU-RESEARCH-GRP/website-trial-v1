#!/usr/bin/env python3
"""Staged real sequential event producer. Never authorizes a flow or emits Liberty.

Default CLI prepares decks only. --run explicitly launches bounded native jobs;
operational native leases remain the caller's responsibility. Currents are native
voltage-source branch currents; into-DUT = minus branch current. VRET bias work
is deliberately excluded. Existing timing producer is imported, never modified.
"""
import argparse
import bisect
import copy
import json
import math
from pathlib import Path
import re
import time
import uuid

import sequential_bridge_contract as contract
import sequential_direct as direct
import sequential_event_metrics_v2 as metrics
import timestamp_bounds_ulp_v2 as timestamp_bounds

SCHEMA = "acg.sequential-direct-events.v2"
POLICY_FIELDS = {"quietCurrentAbsoluteToleranceAmps",
                 "quietCurrentRelativeTolerance", "maximumPoints"}


def digest(value):
    return contract.digest(value)


def need(ok, message):
    direct.need(ok, message)


def finite(value):
    return contract.finite(value)


def source_refs():
    return {name: direct.reference(module.__file__) for name, module in (
        ("eventsProducer", __import__(__name__)), ("directProducer", direct),
        ("eventMetrics", metrics), ("contract", contract), ("timestampBounds", timestamp_bounds))}


def validate_request(request):
    need(isinstance(request, dict) and set(request) == {
        "schemaVersion", "directRequest", "sources", "eventPolicy"}, "event request fields")
    need(request["schemaVersion"] == SCHEMA, "event request schema")
    actual = source_refs()
    need(request["sources"] == actual, "event source dependency identities differ")
    c, inventory, ports = direct.validate_request(request["directRequest"])
    for item in request["sources"].values():
        direct.pinned(item, inventory)
    policy = request["eventPolicy"]
    need(isinstance(policy, dict) and set(policy) == POLICY_FIELDS, "event policy fields")
    need(finite(policy["quietCurrentAbsoluteToleranceAmps"]) and
         policy["quietCurrentAbsoluteToleranceAmps"] >= 0, "invalid declared plateau absolute tolerance")
    need(finite(policy["quietCurrentRelativeTolerance"]) and
         0 <= policy["quietCurrentRelativeTolerance"] <= .05, "invalid plateau relative tolerance")
    need(type(policy["maximumPoints"]) is int and 1 <= policy["maximumPoints"] <= 100000,
         "invalid point budget")
    direct.revalidate(inventory)
    return c, inventory, ports


def event_configuration(request):
    """Shared scientific declaration; producer identities are separate bindings.

    Call after each path's independent request/closure validation. Paths and
    entrypoint source references are excluded, while actual artifact hashes,
    port/body roles, units and every declared scientific policy remain bound.
    Independent producers may reconstruct these fields without importing this
    producer. The canonical JSON bytes are the configuration artifact itself.
    """
    payload = request["directRequest"]
    c = contract._rebuild(payload["contract"])
    shared = {key: payload["bindings"][key]["sha256"] for key in (
        "source", "gds", "physicalPv", "pex", "modelClosure", "simulator")}
    shared.update(extractedNetlist=payload["extractedNetlist"]["sha256"],
                  ngspiceStartup=payload["ngspiceStartup"]["sha256"])
    if "modelRestoration" in payload:
        shared["modelRestoration"] = payload["modelRestoration"]["sha256"]
    models = payload["models"]
    return {"schemaVersion": "acg.sequential-event-configuration.v1",
        "contract": c, "domain": domain(c), "artifactsSha256": shared,
        "circuit": copy.deepcopy(payload["circuit"]),
        "models": {"entrySha256": models["entry"]["sha256"],
                   "filesSha256": sorted(item["sha256"] for item in models["files"]),
                   "sectionsByCorner": copy.deepcopy(models["sectionsByCorner"])},
        "simulation": copy.deepcopy(payload["simulation"]),
        "quietBaselinePolicy": {"estimator": "clipped-linear-trapezoid-mean",
            "baselineSplit": "input-t50",
            "absoluteCurrentToleranceAmps": request["eventPolicy"]["quietCurrentAbsoluteToleranceAmps"],
            "relativeCurrentTolerance": request["eventPolicy"]["quietCurrentRelativeTolerance"]},
        "historyPolicy": "physical-pwl-legal-state-establishment-v1",
        "transitionPolicy": "unique-20-50-80-v1",
        "timestampGapPolicy": "binary64-half-ulp-v1",
        "integrationPolicy": "before-quiet-end-to-after-quiet-start; clipped-linear-trapezoid",
        "supplyPolicy": "differential-vdd-vss; vss-referenced-inputs; exclude-vret-bias",
        "currentPolicy": "minus-voltage-source-branch-current-into-dut",
        "loadPolicy": "clean-rise-c-delta-v-squared",
        "convergencePolicy": "distinct-coarse-fine-half-maxstep; fixed-relative-0.05-exact-zero"}


def event_configuration_digest(request):
    return digest(event_configuration(request))


def domain(c):
    return {"kind": c["kind"], "activeLevel": c.get("control", {}).get("activeLevel"),
            "pvts": [{"vddVolts": p["vddV"], "vssVolts": p["vssV"],
                      "temperatureC": p["temperatureC"], "corner": p["corner"]}
                     for p in c["conditions"]],
            "slewsSeconds": c["grids"]["slewsSeconds"],
            "loadsFarads": c["grids"]["loadsFarads"]}


def points(c):
    d = domain(c)
    return metrics.expected_points(d["kind"], d["activeLevel"], d["pvts"],
                                   d["slewsSeconds"], d["loadsFarads"])


def point_meta(c, point):
    event, pvt, slew, load = point
    return {"category": "eventEnergy", "event": event, "coordinates": [slew, load],
            "condition": {"vddV": pvt["vddVolts"], "vssV": pvt["vssVolts"],
                          "temperatureC": pvt["temperatureC"], "corner": pvt["corner"]}}


def event_plan(c, meta, simulation):
    need(meta["category"] == "eventEnergy" and meta["event"] in
         contract.power_events(c["kind"], c.get("control", {}).get("activeLevel")),
         "event outside frozen legal state domain")
    plan = direct.make_plan(c, meta, simulation)
    # Quiet baseline windows are outside the integrated event, not a baseline
    # guessed from a different state or a prior initialization transient.
    plan["energyInterval"] = (plan["beforeInterval"][1], plan["afterInterval"][0])
    measured = [e for e in plan["events"] if
                plan["energyInterval"][0] < e[0] < plan["energyInterval"][1]]
    need(len(measured) == 1 and measured[0][1] == meta["event"]["input"],
         "event must contain exactly one measured input transition")
    plan["inputT50Seconds"] = measured[0][0]
    need(plan["beforeInterval"][0] >= 9*max(simulation["settleSeconds"],
         simulation["windowSeconds"], 2*plan["slewSeconds"]), "initialization/quiet overlap")
    return plan


def build_deck(payload, c, meta, plan, step):
    need(direct.positive(step) and step <= payload["simulation"]["timeStepSeconds"],
         "event timestep exceeds frozen bound")
    text = direct.build_deck(payload, c, meta, plan, step)
    inputs = direct.input_roles(c)
    currents = " ".join("i(VIN_"+r+")" for r in inputs)
    rows = []
    for line in text.splitlines():
        if line.startswith(".save ") or line.startswith("wrdata waveform.dat "):
            line += " "+currents
        if line == "echo SD_MEAS_END":
            lo, hi = plan["energyInterval"]
            rows.extend("meas tran sd_charge_vin_"+r.lower()+" INTEG i(VIN_"+r+
                        ") FROM=%.17g TO=%.17g" % (lo, hi) for r in inputs)
        rows.append(line)
    return "\n".join(rows)+"\n"


def read_wave(path, c):
    roles = (*direct.input_roles(c), "Q")
    names = ["time", *["v(sd_"+r.lower()+")" for r in roles],
             "i(vsup)", "i(vret)", *["i(vin_"+r.lower()+")" for r in direct.input_roles(c)]]
    result = {k: [] for k in names}
    with Path(path).open() as stream:
        need(stream.readline().lower().split() == names, "event waveform exact columns differ")
        for line in stream:
            if not line.strip():
                continue
            tokens = line.split()
            need(len(tokens) == len(names), "event waveform row width")
            values = [float(x) for x in tokens]
            need(all(finite(x) for x in values), "nonfinite event waveform")
            need(not result["time"] or values[0] > result["time"][-1],
                 "event waveform time not increasing")
            for key, value in zip(names, values):
                result[key].append(value)
    need(len(result["time"]) >= 3, "insufficient event waveform")
    return result


def window_samples(times, values, start, end, maximum_gap):
    """Clip only after checking real spanning intervals with endpoint ULP bounds."""
    need(len(times) == len(values) and len(times) >= 3 and
         all(finite(v) for v in times+values), "invalid event window samples")
    need(times[0] <= start < end <= times[-1], "clipped event waveform window")
    left, right = bisect.bisect_right(times, start), bisect.bisect_left(times, end)
    a, b = max(0, left-1), min(len(times)-1, right)
    need(all(timestamp_bounds.interval_within_limit(x,y,maximum_gap)
             for x,y in zip(times[a:b],times[a+1:b+1])), "actual event waveform sample gap")
    return [[start,direct.interpolate(times,values,start)],
            *[[times[i],values[i]] for i in range(left,right)],
            [end,direct.interpolate(times,values,end)]]


def integrate(trace, name, interval, gap):
    samples = window_samples(trace["time"],trace[name],*interval,gap)
    return sum((b[0]-a[0])*(a[1]+b[1])/2 for a,b in zip(samples,samples[1:]))


def _logic_windows(trace, c, state, interval, pvt):
    # Event-only checker: the frozen timing checker is not mutated/import-patched.
    policy = c["stateWindowPolicy"]
    start,end = interval
    gap = policy["maximumSampleGapSeconds"]
    need(timestamp_bounds.interval_at_least_minimum(start,end,policy["minimumDurationSeconds"])
         and timestamp_bounds.interval_at_least_minimum(start,end,2*gap),
         "event quiet window duration/coverage")
    span = pvt["vddV"]-pvt["vssV"]
    low,high = pvt["vssV"]+.2*span,pvt["vssV"]+.8*span
    windows = {}
    for role,level in state.items():
        need(type(level) is int and level in (0,1), "event quiet state type")
        samples = window_samples(trace["time"],trace["v(sd_"+role.lower()+")"],start,end,gap)
        need(len(samples) >= 3, "event quiet window samples")
        values = [v for _,v in samples]
        need(max(values) <= low if level == 0 else min(values) >= high,
             "quiet full-window logic failed")
        windows[role] = {"expectedLevel":level,"startSeconds":start,"endSeconds":end,
                        "maxSampleGapSeconds":gap,"samples":samples}
    return windows


def _quiet_current(trace, column, interval, gap, policy):
    samples = window_samples(trace["time"], trace[column], *interval, gap)
    duration = interval[1]-interval[0]
    mean = sum((b[0]-a[0])*(a[1]+b[1])/2 for a,b in zip(samples,samples[1:]))/duration
    deviation = max(abs(v-mean) for _,v in samples)
    limit = max(policy["quietCurrentAbsoluteToleranceAmps"],
                policy["quietCurrentRelativeTolerance"]*abs(mean))
    need(deviation <= limit, "quiet current not plateaued: "+column)
    return {"column": column, "intervalSeconds": list(interval), "samples": len(samples),
            "rawMeanAmps": mean, "maximumDeviationAmps": deviation,
            "absoluteLimitAmps": limit, "intoDutMeanAmps": -mean}


def quiet_baselines(trace, c, meta, plan, policy):
    gap = c["stateWindowPolicy"]["maximumSampleGapSeconds"]
    logic = {}
    currents = {}
    for when in ("before", "after"):
        interval = plan[when+"Interval"]
        logic[when] = _logic_windows(trace, c, plan[when], interval, meta["condition"])
        currents[when] = {col: _quiet_current(trace, col, interval, gap, policy)
                         for col in ["i(vsup)", *["i(vin_"+r.lower()+")"
                                                for r in direct.input_roles(c)]]}
    return {"schemaVersion": "acg.sequential-event-quiet-baselines.v1",
            "policy": copy.deepcopy(policy), "logicWindows": logic, "currents": currents,
            "scope": "finite declared post-history windows; not equilibrium proof"}


def helper_inputs(c, meta, plan, trace, quiet, quiet_ref, waveform_ref,
                  refs, producer_sha, run_id):
    event = meta["event"]
    pvt = meta["condition"]
    start, end = plan["energyInterval"]
    delta = pvt["vddV"]-pvt["vssV"]
    pin_column = "i(vin_"+event["input"].lower()+")"
    before, after = quiet["currents"]["before"], quiet["currents"]["after"]
    context = {"schemaVersion": metrics.SCHEMA, "kind": c["kind"],
        "activeLevel": c.get("control", {}).get("activeLevel"),
        "origin": "measured", "currentDirection": "into-dut",
        "transitionPolicy": "unique-20-50-80-v1",
        "timestampGapPolicy": "binary64-half-ulp-v1",
        "sourceCurrentCalibration": {"input": -1, "supply": -1},
        "startSeconds": start, "inputT50Seconds": plan["inputT50Seconds"], "endSeconds": end,
        "vddVolts": pvt["vddV"], "vssVolts": pvt["vssV"],
        "pvt": {"vddVolts": pvt["vddV"], "vssVolts": pvt["vssV"],
                "temperatureC": pvt["temperatureC"], "corner": pvt["corner"]},
        "loadFarads": meta["coordinates"][1], "slewSeconds": meta["coordinates"][0],
        "plateauVerified": True, "initializationOutsideWindow": True,
        "maxSampleGapSeconds": c["stateWindowPolicy"]["maximumSampleGapSeconds"],
        "inputQuietBeforeAmps": before[pin_column]["intoDutMeanAmps"],
        "inputQuietAfterAmps": after[pin_column]["intoDutMeanAmps"],
        "supplyQuietBeforeWatts": delta*before["i(vsup)"]["intoDutMeanAmps"],
        "supplyQuietAfterWatts": delta*after["i(vsup)"]["intoDutMeanAmps"],
        "quietBaselinePolicy": {
            "schemaVersion": "acg.sequential-event-baseline-policy.v1",
            "estimator": "clipped-linear-trapezoid-mean", "baselineSplit": "input-t50",
            "beforeWindowSeconds": list(plan["beforeInterval"]),
            "afterWindowSeconds": list(plan["afterInterval"]),
            "maximumSampleGapSeconds": c["stateWindowPolicy"]["maximumSampleGapSeconds"],
            "minimumDurationSeconds": c["stateWindowPolicy"]["minimumDurationSeconds"],
            "absoluteCurrentToleranceAmps": quiet["policy"]["quietCurrentAbsoluteToleranceAmps"],
            "relativeCurrentTolerance": quiet["policy"]["quietCurrentRelativeTolerance"]},
        "references": dict(refs, producer=producer_sha, waveform=waveform_ref["sha256"],
                           quietBaselines=quiet_ref["sha256"])}
    record = {"runId": run_id, "producerSha256": producer_sha,
              "waveformSha256": waveform_ref["sha256"],
              "contextSha256": digest({"event": event, "context": context})}
    record["recordSha256"] = digest(record)
    context["execution"] = record
    physical = {"timeSeconds": trace["time"],
        "signalsVolts": {r: trace["v(sd_"+r.lower()+")"] for r in event["before"]},
        "inputSourceAmps": trace[pin_column], "supplySourceAmps": trace["i(vsup)"]}
    return context, physical


def converge_runs(coarse, fine):
    """Use the shared helper's one convergence policy on distinct real baselines."""
    need(coarse["event"] == fine["event"] and
         fine["maximumTimeStepSeconds"] == coarse["maximumTimeStepSeconds"]/2,
         "convergence requires same event and halved maximum timestep")
    value = metrics.measure_converged(coarse["event"],coarse["context"],coarse["trace"],
        fine["context"],fine["trace"],.05)
    differences = {key: direct.relative(coarse["metrics"][key],fine["metrics"][key])
                   for key in ("capacitanceFarads","eventEnergyJoules")}
    return {"schemaVersion": "acg.sequential-direct-event-convergence.v1",
        "metrics": value, "relativeDifferences": differences, "limit": .05,
        "coarse": coarse["artifact"], "fine": fine["artifact"],
        "coarseExecution": coarse["context"]["execution"],
        "fineExecution": fine["context"]["execution"],
        "quietBaselineReferences": [coarse["context"]["references"]["quietBaselines"],
                                    fine["context"]["references"]["quietBaselines"]],
        "status": "measured_timestep_convergence_only",
        "contractSatisfied": False, "eligibleForFlow": False}


class EventProducer(direct.DirectProducer):
    def __init__(self, request, output, cancel=None):
        c, inventory, _ = validate_request(request)
        self.request = copy.deepcopy(request)
        super().__init__(request["directRequest"], output, cancel)
        self.inventory.update(inventory)
        self.c = c
        self.event_points = points(c)
        need(len(self.event_points) <= request["eventPolicy"]["maximumPoints"],
             "complete event domain exceeds declared point budget")
        self.source_snapshot = self.output/"sources"
        self.source_snapshot.mkdir()
        for name, ref in request["sources"].items():
            target = self.source_snapshot/(name+".py")
            target.write_bytes(direct.pinned(ref,self.inventory).read_bytes())
            need(direct.sha(target) == ref["sha256"], "source snapshot copy mismatch")
            direct.pinned(direct.reference(target),self.inventory)
        direct.dump(self.output/"event-request.json", request)
        direct.pinned(direct.reference(self.output/"event-request.json"),self.inventory)
        self.fixed_refs = {k: self.payload["bindings"][v]["sha256"] for k,v in (
            ("source","source"),("gds","gds"),("physicalPv","physicalPv"),("pex","pex"),
            ("models","modelClosure"),("simulator","simulator"))}
        # This canonical artifact is common to both independently built paths;
        # entrypoint/module closure identities remain separate source bindings.
        configuration = self.output/"event-configuration.json"
        configuration.write_text(contract.canonical(event_configuration(request)))
        need(direct.sha(configuration) == event_configuration_digest(request),
             "semantic event configuration artifact mismatch")
        direct.pinned(direct.reference(configuration),self.inventory)
        self.configuration_ref = direct.reference(configuration)
        self.fixed_refs["configuration"] = self.configuration_ref["sha256"]
        direct.revalidate(self.inventory)

    def prepare(self):
        prepared = []
        folder = self.output/"prepared"
        folder.mkdir()
        for i,(key,point) in enumerate(self.event_points.items()):
            meta = point_meta(self.c,point)
            plan = event_plan(self.c,meta,self.payload["simulation"])
            item = folder/("%04d.cir" % i)
            item.write_text(build_deck(self.payload,self.c,meta,plan,
                                      self.payload["simulation"]["timeStepSeconds"]))
            prepared.append({"identity":key,"event":meta["event"],"plan":plan,
                             "deck":direct.reference(item)})
        direct.revalidate(self.inventory)
        result = {"schemaVersion":SCHEMA,"status":"prepared_no_native_execution",
                  "domain":domain(self.c),"domainSha256":digest(domain(self.c)),
                  "eventConfiguration":self.configuration_ref,
                  "points":prepared,"nativeInvocationCount":0,
                  "contractSatisfied":False,"eligibleForFlow":False}
        direct.dump(self.output/"preparation.json",result)
        return result

    def once_event(self, meta, step):
        need(self.cancel is None or not self.cancel(), "cancelled before event launch")
        direct.revalidate(self.inventory)
        remaining = self.deadline-time.monotonic()
        need(remaining > 0, "overall event deadline exhausted")
        plan = event_plan(self.c,meta,self.payload["simulation"])
        run_id = str(uuid.uuid4())
        folder = self.output/("event-%04d" % len(self.runs))
        folder.mkdir()
        deck = folder/"bench.cir"
        deck.write_text(build_deck(self.payload,self.c,meta,plan,step))
        direct.dump(folder/"plan.json",{"meta":meta,"plan":plan,"maximumTimeStepSeconds":step})
        process = direct.run_child(
            [str(Path(self.payload["bindings"]["simulator"]["path"]).resolve()),"-b",str(deck)],
            folder,self.environment,min(remaining,self.payload["simulation"]["perRunTimeoutSeconds"]),
            self.cancel)
        run = {"runId":run_id,"process":process,"deck":direct.reference(deck),
               "plan":direct.reference(folder/"plan.json")}
        self.runs.append(run)
        direct.dump(self.output/"runs.json",self.runs)
        direct.revalidate(self.inventory)
        need(process["exitCode"] == 0 and not process["timedOut"] and not process["cancelled"],
             "event native process failed/timed out/cancelled; no fabricated metrics")
        log = Path(process["stdout"]["path"]).read_text()+"\n"+Path(process["stderr"]["path"]).read_text()
        need(re.findall(r"(?m)^\s*num_threads\s+(\d+)\s*$",log) == ["1"],
             "actual one-thread startup not observed")
        values,raw = direct.measurement_values(log)
        precision = direct.validate_precision(values)
        (folder/"raw-measurement.txt").write_text(raw)
        waveform = direct.reference(folder/"waveform.dat")
        trace = read_wave(waveform["path"],self.c)
        gap = self.c["stateWindowPolicy"]["maximumSampleGapSeconds"]
        # Native integral and independently integrated saved waveform must agree
        # under the existing exact-zero / relative5% semantics.
        charges = {}
        for col,name in [("i(vsup)","sd_charge_vsup")]+[
                ("i(vin_"+r.lower()+")","sd_charge_vin_"+r.lower())
                for r in direct.input_roles(self.c)]:
            observed = integrate(trace,col,plan["energyInterval"],gap)
            need(name in values and direct.relative(values[name],observed) <= .05,
                 "raw native/waveform current integral disagreement: "+col)
            charges[col] = {"nativeCoulombs":values[name],"waveformCoulombs":observed}
        quiet = quiet_baselines(trace,self.c,meta,plan,self.request["eventPolicy"])
        quiet.update(runId=run_id,waveform=waveform)
        direct.dump(folder/"quiet-baselines.json",quiet)
        context,physical = helper_inputs(self.c,meta,plan,trace,quiet,
            direct.reference(folder/"quiet-baselines.json"),waveform,self.fixed_refs,
            self.request["sources"]["eventsProducer"]["sha256"],run_id)
        measurement = metrics.measure(meta["event"],context,physical)
        direct.dump(folder/"context.json",context)
        result = {"schemaVersion":SCHEMA,"event":meta["event"],"context":context,
            "metrics":measurement,"precisionCapability":precision,"rawCharges":charges,
            "maximumTimeStepSeconds":step,"nativeProcess":process,
            "artifacts":{"deck":direct.reference(deck),"waveform":waveform,
                "quietBaselines":direct.reference(folder/"quiet-baselines.json"),
                "rawMeasurement":direct.reference(folder/"raw-measurement.txt"),
                "context":direct.reference(folder/"context.json")},
            "contractSatisfied":False,"eligibleForFlow":False,
            "scope":"one event; finite quiet windows; no dual-path or Liberty authority"}
        direct.revalidate(self.inventory)
        direct.dump(folder/"measurement.json",result)
        ref = direct.reference(folder/"measurement.json")
        run["measurement"] = ref
        direct.dump(self.output/"runs.json",self.runs)
        return {"event":meta["event"],"context":context,"trace":physical,
                "metrics":measurement,"maximumTimeStepSeconds":step,"artifact":ref}

    def run_events(self):
        result = {"schemaVersion":SCHEMA,"status":"running","domain":domain(self.c),
            "domainSha256":digest(domain(self.c)),"eventConfiguration":self.configuration_ref,"measurements":{},
            "contractSatisfied":False,"eligibleForFlow":False,
            "unavailable":["independent crosspath5% validation","longer-initialization convergence",
                           "complete sequential timing/constraints","Liberty publication"]}
        direct.dump(self.output/"result.json",result)
        try:
            for key,point in self.event_points.items():
                meta = point_meta(self.c,point)
                step = self.payload["simulation"]["timeStepSeconds"]
                coarse = self.once_event(meta,step)
                fine = self.once_event(meta,step/2)
                result["measurements"][key] = converge_runs(coarse,fine)
                direct.dump(self.output/"result.json",result)
            direct.revalidate(self.inventory)
            result["status"] = "event_domain_measured_not_qualified"
        except Exception as exc:
            result["status"] = "failed"
            result["error"] = str(exc)
            raise
        finally:
            result["nativeInvocationCount"] = len(self.runs)
            result["inputInventory"] = self.inventory
            direct.dump(self.output/"result.json",result)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request",required=True)
    parser.add_argument("--output",required=True)
    parser.add_argument("--run",action="store_true",help="actually execute bounded native event domain")
    args = parser.parse_args()
    producer = EventProducer(json.loads(Path(args.request).read_text()),args.output)
    result = producer.run_events() if args.run else producer.prepare()
    print(json.dumps({"status":result["status"],"eligibleForFlow":False}))


if __name__ == "__main__":
    main()
