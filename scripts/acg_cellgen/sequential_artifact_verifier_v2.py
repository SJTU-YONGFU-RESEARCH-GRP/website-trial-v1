"""Artifact-level sequential event verifier; no simulator or publication authority.

Hashes and deterministic consistency do not authenticate who executed a process.
Timing, constraint and leakage artifact verification is deliberately unavailable.
"""
import json
import copy
import bisect
import re
from pathlib import Path

import sequential_bridge_contract as contract
import sequential_direct as direct
import sequential_direct_events_v2 as producer
import sequential_event_metrics_v2 as metrics

SCHEMA = "acg.sequential-artifact-verifier.v2"


def _read(ref, inventory):
    return direct.pinned(ref, inventory)


def _json(ref, inventory):
    return json.loads(_read(ref, inventory).read_text())


def _integrate_columns(trace, columns, interval, maximum_gap):
    """Reuse the producer's exact time-axis check within one immutable replay."""
    times=trace["time"]; start,end=interval
    first=producer.window_samples(times,trace[columns[0]],start,end,maximum_gap)
    left=bisect.bisect_right(times,start); right=bisect.bisect_left(times,end)
    def trapezoid(samples):
        return sum((b[0]-a[0])*(a[1]+b[1])/2 for a,b in zip(samples,samples[1:]))
    result={columns[0]:trapezoid(first)}
    for col in columns[1:]:
        values=trace[col]
        direct.need(len(times)==len(values) and all(producer.finite(v) for v in values),
                    "invalid event window samples")
        samples=[[start,direct.interpolate(times,values,start)],
                 *[[times[i],values[i]] for i in range(left,right)],
                 [end,direct.interpolate(times,values,end)]]
        result[col]=trapezoid(samples)
    return result


def verify_run(c, meta, payload, policy, fixed_refs, producer_sha,
               simulator_path, measurement_ref, inventory):
    """Check one point's retained bytes and reproduce every declared event metric."""
    simulation = payload["simulation"]
    m = _json(measurement_ref, inventory)
    direct.need(m.get("schemaVersion") == producer.SCHEMA and
                m.get("event") == meta["event"] and m.get("eligibleForFlow") is False
                and m.get("contractSatisfied") is False, "event artifact identity")
    artifacts = m.get("artifacts")
    direct.need(isinstance(artifacts, dict) and set(artifacts) == {
        "deck","waveform","quietBaselines","rawMeasurement","context"}, "artifact fields")
    direct.pin_references(m, inventory)
    step=m.get("maximumTimeStepSeconds")
    direct.need(direct.positive(step) and step <= simulation["timeStepSeconds"], "event timestep")
    plan=producer.event_plan(c,meta,simulation)
    expected_deck=producer.build_deck(payload,c,meta,plan,step)
    direct.need(_read(artifacts["deck"],inventory).read_text() == expected_deck, "deck mismatch")
    trace=producer.read_wave(_read(artifacts["waveform"],inventory),c)
    quiet=producer.quiet_baselines(trace,c,meta,plan,policy)
    quiet.update(runId=m["context"]["execution"]["runId"], waveform=artifacts["waveform"])
    direct.need(_json(artifacts["quietBaselines"],inventory)==quiet, "quiet baseline mismatch")
    context,physical=producer.helper_inputs(c,meta,plan,trace,quiet,artifacts["quietBaselines"],
        artifacts["waveform"],fixed_refs,producer_sha,m["context"]["execution"]["runId"])
    direct.need(_json(artifacts["context"],inventory)==context and m["context"]==context,
                "event context mismatch")
    recomputed=metrics.measure(meta["event"],context,physical)
    direct.need(m["metrics"]==recomputed, "event metrics mismatch")
    process=m["nativeProcess"]
    direct.need(process.get("exitCode")==0 and process.get("timedOut") is False
                and process.get("cancelled") is False and process.get("launchError") is None,
                "native process status")
    direct.need(process.get("argv")==[str(Path(simulator_path).resolve()),"-b",artifacts["deck"]["path"]],
                "native process argv mismatch")
    cwd=Path(artifacts["deck"]["path"]).parent.resolve()
    direct.need(process.get("cwd")==str(cwd) and type(process.get("processId")) is int
                and process["processId"]>0 and process.get("processGroupId")==process["processId"]
                and all(Path(process[stream]["path"]).parent.resolve()==cwd for stream in ("stdout","stderr")),
                "native process execution record mismatch")
    log=_read(process["stdout"],inventory).read_text()+ "\n"+_read(process["stderr"],inventory).read_text()
    direct.need(re.findall(r"(?m)^\s*num_threads\s+(\d+)\s*$",log)==["1"], "startup threads")
    values,raw=direct.measurement_values(log)
    direct.need(_read(artifacts["rawMeasurement"],inventory).read_text()==raw, "raw measurement mismatch")
    direct.need(m["precisionCapability"]==direct.validate_precision(values), "native precision mismatch")
    charges={}
    charge_columns=[("i(vsup)","sd_charge_vsup")]+[
            ("i(vin_"+r.lower()+")","sd_charge_vin_"+r.lower()) for r in direct.input_roles(c)]
    integrals=_integrate_columns(trace,[col for col,_ in charge_columns],plan["energyInterval"],
                                 c["stateWindowPolicy"]["maximumSampleGapSeconds"])
    for col,name in charge_columns:
        observed=integrals[col]
        direct.need(name in values and direct.relative(values[name],observed)<=.05,
                    "native and waveform charge disagree")
        charges[col]={"nativeCoulombs":values[name],"waveformCoulombs":observed}
    direct.need(m["rawCharges"]==charges, "charge evidence mismatch")
    return {"event":meta["event"],"context":context,"trace":physical,"metrics":recomputed,
            "maximumTimeStepSeconds":step,"artifact":measurement_ref}


def verify(request, result):
    """Verify every declared direct event; never certify unverified other categories."""
    outcome={"schemaVersion":SCHEMA,"eventArtifacts":"UNVERIFIED",
             "timingArtifacts":"UNSUPPORTED","constraintArtifacts":"UNSUPPORTED",
             "leakageArtifacts":"UNSUPPORTED","eligibleForFlow":False,"issues":[]}
    try:
        c,inventory,ports=producer.validate_request(request)
        payload=copy.deepcopy(request["directRequest"])
        payload["circuit"]["orderedPorts"]=ports
        direct.need(result.get("schemaVersion")==producer.SCHEMA and
                    result.get("status")=="event_domain_measured_not_qualified" and
                    result.get("eligibleForFlow") is False and result.get("contractSatisfied") is False,
                    "event producer result incomplete")
        domain=producer.domain(c)
        direct.need(result.get("domain")==domain and result.get("domainSha256")==contract.digest(domain),
                    "event domain mismatch")
        points=producer.points(c)
        rows=result.get("measurements")
        direct.need(isinstance(rows,dict) and set(rows)==set(points), "event coverage mismatch")
        bindings=request["directRequest"]["bindings"]
        fixed={k:bindings[v]["sha256"] for k,v in (
            ("source","source"),("gds","gds"),("physicalPv","physicalPv"),("pex","pex"),
            ("models","modelClosure"),("simulator","simulator"))}
        fixed["configuration"]=producer.event_configuration_digest(request)
        conf=result["eventConfiguration"]
        direct.need(conf["sha256"]==fixed["configuration"] and
                    _read(conf,inventory).read_text()==contract.canonical(producer.event_configuration(request)),
                    "semantic configuration artifact mismatch")
        used_runs=set();used_waveforms=set()
        for key,point in points.items():
            row=rows[key];meta=producer.point_meta(c,point)
            coarse=verify_run(c,meta,payload,request["eventPolicy"],
                              fixed,request["sources"]["eventsProducer"]["sha256"],
                              bindings["simulator"]["path"],row["coarse"],inventory)
            fine=verify_run(c,meta,payload,request["eventPolicy"],
                            fixed,request["sources"]["eventsProducer"]["sha256"],
                            bindings["simulator"]["path"],row["fine"],inventory)
            direct.need(coarse["maximumTimeStepSeconds"]==payload["simulation"]["timeStepSeconds"],
                        "coarse timestep differs from request")
            for r in (coarse,fine):
                ex=r["context"]["execution"]
                direct.need(ex["runId"] not in used_runs and ex["waveformSha256"] not in used_waveforms,
                            "event run/waveform reused")
                used_runs.add(ex["runId"]);used_waveforms.add(ex["waveformSha256"])
            direct.need(producer.converge_runs(coarse,fine)==row, "convergence evidence mismatch")
        direct.revalidate(inventory)
        outcome.update(eventArtifacts="VERIFIED_NUMERIC_INTEGRITY",
                       eventPointCount=len(points), authenticatedFiles=len(inventory),
                       limitation="No independent process attestation, cross-path, timing, constraint, leakage or Liberty verification")
    except (ValueError,KeyError,TypeError,OSError,OverflowError) as exc:
        outcome["issues"].append(str(exc))
    return outcome
