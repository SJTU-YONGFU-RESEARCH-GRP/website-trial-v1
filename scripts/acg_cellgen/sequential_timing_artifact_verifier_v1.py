"""Replay frozen direct timing artifacts without simulator or publication authority."""
import copy
import json
import re
from pathlib import Path
import sequential_direct as direct
import sequential_bridge_contract as contract

SCHEMA = "acg.sequential-timing-artifact-verifier.v1"
FROZEN_DIRECT_SHA256 = "f622a7864e8b4fdb33261d391956008901f5664e618280d62238d5b38c21d5f7"


def _crossing(trace, column, level, rising, td, maximum_gap):
    times=trace["time"]; values=trace[column]
    for i in range(1,len(times)):
        a,b=values[i-1],values[i]
        if ((a < level <= b) if rising else (a > level >= b)):
            t=times[i-1]+(times[i]-times[i-1])*(level-a)/(b-a)
            if t >= td:
                direct.need(times[i]-times[i-1] <= maximum_gap,"crossing sample gap")
                return t
    raise ValueError("sampled timing crossing absent")


def _wave_timing(meta,plan,trace):
    source,center,level=plan["trigger"]
    td=center-plan["slewSeconds"]/.6
    supply=meta["condition"]["vddV"]-meta["condition"]["vssV"]
    vss=meta["condition"]["vssV"];q=plan["after"]["Q"]
    gap=meta["windowPolicy"]["maximumSampleGapSeconds"]
    trig=_crossing(trace,"v(sd_"+source.lower()+")",vss+.5*supply,bool(level),td,gap)
    half=_crossing(trace,"v(sd_q)",vss+.5*supply,bool(q),td,gap)
    low=_crossing(trace,"v(sd_q)",vss+(.2 if q else .8)*supply,bool(q),td,gap)
    high=_crossing(trace,"v(sd_q)",vss+(.8 if q else .2)*supply,bool(q),td,gap)
    return {"sd_delay":half-trig,"sd_transition":high-low}


def _validate_transition(trace, column, vss, supply, rising, start, end, maximum_gap):
    """Validate one complete bounded edge, independently of native first-crossing measures."""
    times=trace["time"]; values=trace[column]
    direct.need(start < end and times[0] <= start and times[-1] >= end, "transition interval coverage")
    left=next((i for i in range(len(times)-1) if times[i] <= start <= times[i+1]),None)
    right=next((i for i in range(left,len(times)-1) if times[i] <= end <= times[i+1]),None)
    direct.need(left is not None and right is not None,"transition interval coverage")
    direct.need(all(0 < times[i+1]-times[i] <= maximum_gap for i in range(left,right+1)),
                "transition interval sample gap")
    # Clip by linear interpolation: no neighboring transition may hide outside the interval.
    def at(t,i):
        return values[i]+(values[i+1]-values[i])*(t-times[i])/(times[i+1]-times[i])
    ts=[start]+[times[i] for i in range(left+1,right+1) if start < times[i] < end]+[end]
    vs=[at(start,left)]+[values[i] for i in range(left+1,right+1) if start < times[i] < end]+[at(end,right)]
    crossing=[]
    for fraction in ((.2,.5,.8) if rising else (.8,.5,.2)):
        threshold=vss+fraction*supply
        signs=[(v>threshold)-(v<threshold) for v in vs]
        direct.need(signs[0]==(-1 if rising else 1) and signs[-1]==(1 if rising else -1),
                    "transition threshold endpoints")
        edges=[]; i=0
        while i<len(signs)-1:
            if signs[i] == 0:
                raise ValueError("transition threshold touch")
            if signs[i+1] == 0:
                direct.need(i+2<len(signs) and signs[i+2] == -signs[i],"transition threshold touch")
                edges.append((signs[i],signs[i+2],ts[i+1])); i+=2; continue
            if signs[i+1] != signs[i]:
                t=ts[i]+(ts[i+1]-ts[i])*(threshold-vs[i])/(vs[i+1]-vs[i])
                edges.append((signs[i],signs[i+1],t))
            i+=1
        direct.need(len(edges)==1 and edges[0][:2]==((-1,1) if rising else (1,-1)),
                    "transition threshold recross")
        crossing.append(edges[0][2])
    direct.need(crossing[0] < crossing[1] < crossing[2],"transition threshold order")
    return crossing


def _point(request,c,payload,run,expected,inventory):
    need=direct.need
    plan_ref=run["plan"]; deck_ref=run["deck"]; measurement_ref=run["measurement"]
    for ref in (plan_ref,deck_ref,measurement_ref): direct.pinned(ref,inventory)
    meta=json.loads(Path(plan_ref["path"]).read_text())["meta"]
    need(meta["category"]=="timing","non-timing run")
    matches=[k for k,v in expected.items() if v==meta]
    need(len(matches)==1,"timing point not in frozen domain")
    key=matches[0]; detail=json.loads(Path(plan_ref["path"]).read_text())
    step=detail["maximumTimeStepSeconds"]; base=payload["simulation"]["timeStepSeconds"]
    need(step in (base,base/2),"unexpected timing timestep")
    plan=direct.make_plan(c,meta,payload["simulation"])
    need(contract.canonical(detail)==contract.canonical({"meta":meta,"plan":plan,
        "maximumTimeStepSeconds":step,"measurementExport":direct.MEASUREMENT_EXPORT}),"plan mismatch")
    need(Path(deck_ref["path"]).read_text()==direct.build_deck(payload,c,meta,plan,step),"deck mismatch")
    measurement=json.loads(Path(measurement_ref["path"]).read_text())
    direct.pin_references(measurement,inventory)
    artifacts={k:measurement[k] for k in ("deck","waveform","rawMeasurement")}
    need(artifacts["deck"]==deck_ref,"deck reference mismatch")
    process=run["process"]
    need(measurement["nativeProcess"]==process,"process record mismatch")
    folder=Path(deck_ref["path"]).parent.resolve()
    need(process.get("argv")==[str(Path(request["bindings"]["simulator"]["path"]).resolve()),"-b",deck_ref["path"]]
         and process.get("cwd")==str(folder) and type(process.get("processId")) is int
         and process["processId"]>0 and process.get("processGroupId")==process["processId"]
         and process.get("exitCode")==0 and process.get("timedOut") is False
         and process.get("cancelled") is False and process.get("launchError") is None,
         "process status/identity mismatch")
    need(all(Path(process[n]["path"]).parent.resolve()==folder for n in ("stdout","stderr")),"process output location")
    stdout=direct.pinned(process["stdout"],inventory).read_text()
    stderr=direct.pinned(process["stderr"],inventory).read_text()
    log=stdout+"\n"+stderr
    need(re.findall(r"(?m)^\s*num_threads\s+(\d+)\s*$",log)==["1"],"startup thread evidence")
    values,raw=direct.measurement_values(log)
    need(direct.pinned(artifacts["rawMeasurement"],inventory).read_text()==raw,"native measurement mismatch")
    trace=direct.read_wave(direct.pinned(artifacts["waveform"],inventory),(*direct.input_roles(c),"Q"))
    actual=direct.measured_record(meta,plan,trace,values,artifacts,run["runId"])
    actual["nativeProcess"]=process;actual["precisionCapability"]=direct.validate_precision(values)
    need(actual==measurement,"measurement/window mismatch")
    start=plan["beforeInterval"][1]; end=plan["afterInterval"][0]
    source,_,level=plan["trigger"]
    vss=meta["condition"]["vssV"]; supply=meta["condition"]["vddV"]-vss
    gap=meta["windowPolicy"]["maximumSampleGapSeconds"]
    _validate_transition(trace,"v(sd_"+source.lower()+")",vss,supply,bool(level),start,end,gap)
    _validate_transition(trace,"v(sd_q)",vss,supply,bool(plan["after"]["Q"]),start,end,gap)
    observed=_wave_timing(meta,plan,trace)
    for name,value in observed.items():
        need(name in values and contract.finite(value) and direct.relative(value,values[name])<=.05,
             "sampled/native timing disagreement: "+name)
    return key,step,{"runId":run["runId"],"value":actual["value"],"waveformTiming":observed}


def verify(request,runs_ref):
    """Replay any retained timing points; full coverage requires both timesteps for every point."""
    result={"schemaVersion":SCHEMA,"timingArtifacts":"UNVERIFIED","timingDomainComplete":False,
            "constraintArtifacts":"UNSUPPORTED","leakageArtifacts":"UNSUPPORTED", "transitionValidity":"UNVERIFIED", "eligibleForFlow":False,
            "points":{},"issues":[],"limitation":"Hash consistency is not independent process attestation; no cross-path or library qualification."}
    try:
        direct.need(direct.sha(direct.__file__)==FROZEN_DIRECT_SHA256,"timing producer is not frozen f622")
        c,inventory,ports=direct.validate_request(request)
        payload=copy.deepcopy(request);payload["circuit"]["orderedPorts"]=ports
        expected={k:v for k,v in contract.expected_metrics(c).items() if v["category"]=="timing"}
        runs=json.loads(direct.pinned(runs_ref,inventory).read_text())
        direct.need(isinstance(runs,list),"run inventory must be a list")
        seen=set();points={};waveforms=set()
        for run in runs:
            if "measurement" not in run: continue
            direct.need(isinstance(run.get("runId"),str) and run["runId"] not in seen,"run ID reused")
            seen.add(run["runId"])
            plan=json.loads(direct.pinned(run["plan"],inventory).read_text())
            if plan["meta"]["category"]!="timing": continue
            key,step,record=_point(request,c,payload,run,expected,inventory)
            m=json.loads(direct.pinned(run["measurement"],inventory).read_text())
            wave=m["waveform"]["sha256"]
            direct.need(wave not in waveforms,"timing waveform reused");waveforms.add(wave)
            per=points.setdefault(key,{})
            label="coarse" if step==payload["simulation"]["timeStepSeconds"] else "fine"
            direct.need(label not in per,"timing point/timestep reused");per[label]=record
        direct.need(points,"no retained timing measurements")
        converged=0
        for record in points.values():
            if set(record)=={"coarse","fine"}:
                rel=direct.relative(record["coarse"]["value"],record["fine"]["value"])
                direct.need(rel<=.05,"timing timestep convergence exceeds fixed5%")
                record["convergenceRelativeDifference"]=rel;converged+=1
        direct.revalidate(inventory)
        complete=set(points)==set(expected) and converged==len(expected)
        result.update(transitionValidity="BOUNDED_UNIQUE_20_50_80", timingArtifacts="VERIFIED_COMPLETE" if complete else "VERIFIED_PARTIAL",
                      timingDomainComplete=complete,expectedTimingPointCount=len(expected),
                      verifiedTimingPointCount=len(points),convergedTimingPointCount=converged,
                      points=points,authenticatedFiles=len(inventory))
    except (ValueError,KeyError,TypeError,OSError,OverflowError,ZeroDivisionError) as exc:
        result["issues"].append(str(exc))
    return result
