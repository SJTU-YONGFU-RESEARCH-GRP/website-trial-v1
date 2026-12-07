#!/usr/bin/env python3
"""Isolated reset-FF clock-to-Q and setup/hold SPICE diagnostic."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess

CELL = "sky130_fd_sc_hd__dfrtp_1"
def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def transition(time, before, after):
    return f"{time-10e-12:.15g} {before} {time+10e-12:.15g} {after}"

def classify(rows, edge, baseline=None, direction="rise"):
    if direction not in ("rise", "fall"):
        raise ValueError("unknown direction")
    if direction == "fall":
        rows = [(time, 1.8-voltage) for time, voltage in rows]
    if len(rows) < 2 or rows[-1][0] < 3.99e-9:
        return {"pass": False, "reason": "incomplete trace"}
    before = [v for t, v in rows if edge-0.2e-9 <= t < edge-0.03e-9]
    tail = [v for t, v in rows if 3.7e-9 <= t <= 4e-9]
    hit = None
    for (t0, v0), (t1, v1) in zip(rows, rows[1:]):
        if t1 >= edge and v0 < 0.9 <= v1:
            hit = t0 + (t1-t0)*(0.9-v0)/(v1-v0)
            break
    if not before or max(before) > 0.54 or len(tail) < 2 or min(tail) < 1.26 or hit is None:
        return {"pass": False, "reason": "invalid initial state, output settling or crossing"}
    delay = hit-edge
    if not math.isfinite(delay) or delay < 0:
        return {"pass": False, "reason": "invalid delay"}
    return {"pass": baseline is None or delay <= baseline*1.1,
            "clockToQSeconds": delay, "limitSeconds": None if baseline is None else baseline*1.1}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("request")
    parser.add_argument("output")
    args = parser.parse_args()
    request = Path(args.request)
    cfg = json.loads(request.read_text())
    step = float(cfg.get("maxStepSeconds", 2e-12))
    if not math.isfinite(step) or not 0 < step <= 2e-12:
        raise ValueError("invalid maximum timestep")
    out = Path(args.output).resolve()
    out.mkdir(parents=True, exist_ok=False)
    evidence = json.loads(Path(cfg["priorEvidence"]).read_text())
    source = Path(cfg["priorCircuit"])
    model = Path(cfg["modelRoot"]).resolve()
    ng = Path(cfg["ngspice"]).resolve()
    init = Path(cfg["spinit"]).resolve()
    for key, path in [("priorEvidence", cfg["priorEvidence"]), ("priorCircuit", source),
                      ("ngspice", ng), ("spinit", init)]:
        if sha(path) != cfg[key + "Sha256"]:
            raise ValueError("hash mismatch: " + key)
    for name, digest in evidence["modelFiles"].items():
        item = (model/name).resolve()
        if not item.is_relative_to(model) or sha(item) != digest:
            raise ValueError("model mismatch: " + name)
        target = out/"models"/name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item, target)
    initdir = out/"startup"
    initdir.mkdir()
    shutil.copyfile(init, initdir/"spinit")
    home = out/"home"
    home.mkdir()
    match = re.search(r"(?ims)^\.subckt "+CELL+r"\b.*?^\.ends\s*$", source.read_text())
    if not match:
        raise ValueError("missing original subcircuit")
    (out/"cell.sp").write_text(match.group(0)+"\n")
    results = []


    def trial(kind, direction, offset, baseline=None):
        i = len(results)
        edge = 3e-9
        dtime = edge-offset if kind == "setup" else edge+offset
        before, after = (0, 1.8) if direction == "rise" else (1.8, 0)
        if kind == "setup":
            data = f"0 {before} {transition(dtime,before,after)} 4e-9 {after}"
        else:
            data = f"0 {before} {transition(2e-9,before,after)} {transition(dtime,after,before)} 4e-9 {before}"
        deck = f"""* diagnostic {kind} offset {offset}
.lib "models/sky130-tt-teaching-cells.spice" tt
.temp 25
.param fnoicor=0 sw_stat_mismatch=0
.include "cell.sp"
VDD VDD 0 1.8
VCK CK 0 PWL(0 0 {transition(1e-9,0,1.8)} {transition(1.5e-9,1.8,0)} {transition(edge,0,1.8)} 4e-9 1.8)
VD D 0 PWL({data})
VR RD 0 PWL(0 0 {transition(.3e-9,0,1.8)} 4e-9 1.8)
Xdut CK D RD 0 0 VDD VDD Q {CELL}
Cload Q 0 8.716644520785195e-15
.control
set wr_singlescale
tran {step:.15g} 4n 0 {step:.15g}
wrdata trial-{i}.trace v(Q) v(CK) v(D)
quit
.endc
.end
"""
        (out/f"trial-{i}.cir").write_text(deck)
        env = {**os.environ, "SPICE_SCRIPTS": str(initdir), "HOME": str(home),
               "OMP_NUM_THREADS": "1"}
        run = subprocess.run([str(ng), "-b", f"trial-{i}.cir"], cwd=out, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        (out/f"trial-{i}.log").write_bytes(run.stdout)
        trace = out/f"trial-{i}.trace"
        if run.returncode or not trace.exists():
            raise RuntimeError(f"simulator failed trial {i}")
        rows = []
        for line in trace.read_text().splitlines():
            parts = line.split()
            if len(parts) >= 2:
                rows.append((float(parts[0]), float(parts[1])))
        item = {"kind": kind, "outputDirection": direction, "offsetSeconds": offset, "trial": i,
                **classify(rows, edge, baseline, direction), "traceSha256": sha(trace),
                "deckSha256": sha(out/f"trial-{i}.cir"),
                "logSha256": sha(out/f"trial-{i}.log")}
        results.append(item)
        return item


    searches = {}
    for kind, direction in [(k, d) for k in ("setup", "hold") for d in ("rise", "fall")]:
        base = trial(kind, direction, 0.5e-9)
        baseline = base.get("clockToQSeconds")
        if not base["pass"] or baseline is None:
            raise RuntimeError(kind+" "+direction+" baseline failed")
        low, high = -0.15e-9, 0.5e-9
        if trial(kind, direction, low, baseline)["pass"]:
            raise RuntimeError(kind+" lower bound passes")
        for _ in range(11):
            mid = (low+high)/2
            if trial(kind, direction, mid, baseline)["pass"]:
                high = mid
            else:
                low = mid
        checks = [trial(kind, direction, low, baseline), trial(kind, direction, high, baseline)]
        directed = [trial(kind, direction, low-1e-12, baseline), trial(kind, direction, high+1e-12, baseline)]
        if checks[0]["pass"] or not checks[1]["pass"]:
            raise RuntimeError(kind+" boundary not repeatable")
        if directed[0]["pass"] or not directed[1]["pass"]:
            raise RuntimeError(kind+" surrounding directed probes inconsistent")
        searches[kind+"_"+direction] = {"baselineClockToQSeconds": baseline,
                          "failOffsetSeconds": low, "passOffsetSeconds": high,
                          "repeatTrials": [x["trial"] for x in checks],
                          "directedTrials": [x["trial"] for x in directed]}
    report = {"schemaVersion": "acg.sequential-diagnostic.v1", "eligibleForFlow": False,
              "requestSha256": sha(request), "writerSha256": sha(__file__),
              "priorEvidenceSha256": sha(cfg["priorEvidence"]), "priorCircuitSha256": sha(source),
              "modelFiles": evidence["modelFiles"], "ngspiceSha256": sha(ng),
              "privateSpinitSha256": sha(init),
              "conditions": {"vddV": 1.8, "temperatureC": 25, "fullRampSeconds": 20e-12,
                             "loadFarads": 8.716644520785195e-15, "stepSeconds": step,
                             "thresholdV": 0.9, "logicLowMaxV": 0.54,
                             "logicHighMinV": 1.26, "maxClockToQDegradation": 0.1,
                             "cpuPolicy": "one thread requested through private startup"},
              "offsetConvention": "setup=clock minus data; hold=data minus clock",
              "searches": searches, "trials": results}
    (out/"evidence.json").write_text(json.dumps(report, indent=2)+"\n")
    print(json.dumps(searches, indent=2))

# Async diagnostic entry point follows below.


def async_main():
    import sys
    sys.path.insert(0, "/home/duhaochen/LibCharX")
    from libcharx.config import CellConfig, PinConfig, PinDirection, SequentialCellConfig, SequentialCharacterizationSettings
    from libcharx.sequential_characterization import SequentialConstraintCharacterizer
    from libcharx.spice import SpiceSimulator
    direct = Path(sys.argv[2]).resolve()
    out = Path(sys.argv[3]).resolve()
    out.mkdir(parents=True, exist_ok=False)
    orig = json.loads((direct/"evidence.json").read_text())
    model = direct/"models"
    for name, expected in orig["modelFiles"].items():
        if sha(model/name) != expected:
            raise ValueError("model hash mismatch: "+name)
    os.environ.update(SPICE_SCRIPTS=str(direct/"startup"), HOME=str(direct/"home"), OMP_NUM_THREADS="1")
    entry = model/"sky130-tt-teaching-cells.spice"
    text = entry.read_text().replace(".lib tt", "* tt section").replace(".endl tt", "* end section")
    text = re.sub(r'\.include "([^"]+)"', lambda m: '.include "'+str(model/m.group(1))+'"', text)
    wrapper = out/"model-wrapper.sp"
    wrapper.write_text(".param fnoicor=0 sw_stat_mismatch=0\n"+text)
    cellpath = direct/"cell.sp"
    ports = ["CLK","D","RESET_B","VGND","VNB","VPB","VPWR","Q"]
    directions = [PinDirection.INPUT]*3+[PinDirection.GROUND]*2+[PinDirection.POWER]*2+[PinDirection.OUTPUT]
    cell = CellConfig(name=CELL, netlist_path=str(cellpath), is_sequential=True, clock_pin="CLK",
          sequential=SequentialCellConfig(data_pin="D", output_pin="Q", next_state="D",
                        async_clear_pin="RESET_B", static_inputs={"RESET_B":1.0}),
          pins=[PinConfig(name=n,direction=d) for n,d in zip(ports,directions)])
    settings = SequentialCharacterizationSettings(bisection_iterations=11, search_min_offset=-0.15e-9,
                search_max_offset=0.5e-9, cycle_time=2e-9, settle_time=1e-9, degradation_pct=10)
    class RecordingSimulator(SpiceSimulator):
        def run_simulation(self, bench, **kw):
            n = len(list(out.glob("bench-*.sp")))
            (out/f"bench-{n}.sp").write_text(bench)
            result = super().run_simulation(bench, **kw)
            (out/f"wave-{n}.json").write_text(json.dumps({"success":result.success,"error":result.error_message,
                  "time":result.time_points,"voltages":result.voltages,"settings":kw}))
            return result
    sim = RecordingSimulator(simulator_path="/usr/local/bin/ngspice", working_dir=str(out/"work"),
                             timeout=30, retries=0)
    stats = {}
    def inc(name, amount):
        stats[name] = stats.get(name,0)+amount
    char = SequentialConstraintCharacterizer(cell=cell, ports=ports, simulator=sim, includes=[str(wrapper)],
             vdd=1.8, temp_c=25, output_load_f=8.716644520785195e-15, sim_time_step_s=2e-12,
             settings=settings, inc_stat=inc, max_workers=1)


    results = {}
    scenario = char._async_release_scenario()
    def bracket(label, test, low, high):
        observations = []
        def probe(offset):
            number = len(list(out.glob("bench-*.sp")))
            value = bool(test(offset))
            observations.append({"offsetSeconds":offset,"pass":value,"bench":number})
            return value
        high_pass = probe(high)
        low_pass = probe(low)
        if not high_pass or low_pass:
            return {"status":"unbracketed", "observations":observations}
        for _ in range(11):
            middle = (low+high)/2
            if probe(middle):
                high = middle
            else:
                low = middle
        repeat = [probe(low),probe(high),probe(low-1e-12),probe(high+1e-12)]
        if repeat != [False,True,False,True]:
            return {"status":"inconsistent", "observations":observations}
        return {"status":"bracketed", "failSeconds":low,"passSeconds":high,
                "observations":observations}
    base_ok, base_delay = char._constraint_trial(scenario=scenario, kind="setup",
                          clock_slew_s=12e-12, constrained_slew_s=12e-12,
                          offset_s=.5e-9, baseline_delay_s=None)
    if base_ok and base_delay is not None:
        recovery = lambda offset: char._constraint_trial(scenario=scenario,kind="setup",
                 clock_slew_s=12e-12,constrained_slew_s=12e-12,
                 offset_s=offset,baseline_delay_s=base_delay)[0]
        results["recovery"] = bracket("recovery",recovery,-.15e-9,.5e-9)
        results["recovery"]["baselineClockToQSeconds"] = base_delay
    else:
        results["recovery"] = {"status":"baseline failed"}
    removal = lambda offset: char._removal_trial(scenario=scenario,clock_slew_s=12e-12,
                                                  clear_slew_s=12e-12,offset_s=offset)
    results["removal"] = bracket("removal",removal,-.15e-9,.5e-9)
    for kind in ("high","low"):
        base_ok, base_delay = char._pulse_trial(pulse_kind=kind,clock_slew_s=12e-12,
                                               width_s=.5e-9,baseline_delay_s=None)
        if not base_ok or base_delay is None:
            results["clock_"+kind] = {"status":"baseline failed"}
            continue
        probe = lambda width: char._pulse_trial(pulse_kind=kind,clock_slew_s=12e-12,
                                               width_s=width,baseline_delay_s=base_delay)[0]
        results["clock_"+kind] = bracket("clock_"+kind,probe,20.2e-12,.5e-9)
        results["clock_"+kind]["baselineClockToQSeconds"] = base_delay
    report = {"schemaVersion":"acg.async-api-diagnostic.v1","eligibleForFlow":False,
              "sourceEvidenceSha256":sha(direct/"evidence.json"),"writerSha256":sha(__file__),
              "sourceSha256":sha(cellpath),"modelWrapperSha256":sha(wrapper),
              "libcharCodeSha256":{n:sha("/home/duhaochen/LibCharX/libcharx/"+n)
                   for n in ("sequential_characterization.py","sequential_bench.py","spice.py","config.py")},
              "conditions":{"vddV":1.8,"temperatureC":25,"fullRampSeconds":20e-12,
                            "loadFarads":8.716644520785195e-15},
              "criterion":"recovery/clock: 10% degradation with 5ps floor; removal: final-state only",
              "results":results,"stats":stats}
    (out/"evidence.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(results,indent=2))

# Reset-pulse diagnostic follows below.


def reset_pulse_settled(rows):
    pre = [v for t,v in rows if 1.7e-9 <= t <= 1.9e-9]
    tail = [v for t,v in rows if 3.7e-9 <= t <= 4e-9]
    return bool(rows and rows[-1][0] >= 3.99e-9 and len(pre) > 1 and len(tail) > 1
                and min(pre) >= 1.26 and max(tail) <= .54)


def reset_pulse_main():
    import sys
    direct = Path(sys.argv[2]).resolve()
    out = Path(sys.argv[3]).resolve()
    out.mkdir(parents=True, exist_ok=False)
    evidence = json.loads((direct/"evidence.json").read_text())
    for name,digest in evidence["modelFiles"].items():
        if sha(direct/"models"/name) != digest:
            raise ValueError("model mismatch")
    shutil.copytree(direct/"models",out/"models")
    shutil.copyfile(direct/"cell.sp",out/"cell.sp")
    shutil.copytree(direct/"startup",out/"startup")
    (out/"home").mkdir()
    observations = []
    def probe(width):
        number = len(observations)
        deck = f"""* Reset pulse test {width}
.lib "models/sky130-tt-teaching-cells.spice" tt
.temp 25
.param fnoicor=0 sw_stat_mismatch=0
.include "cell.sp"
VDD VDD 0 1.8
VCK CK 0 PWL(0 0 {transition(1e-9,0,1.8)} {transition(1.5e-9,1.8,0)} 4e-9 0)
VD D 0 1.8
VR RD 0 PWL(0 1.8 {transition(2e-9,1.8,0)} {transition(2e-9+width,0,1.8)} 4e-9 1.8)
Xdut CK D RD 0 0 VDD VDD Q {CELL}
Cload Q 0 8.716644520785195e-15
.control
set wr_singlescale
tran 2p 4n 0 2p
wrdata trial-{number}.trace v(Q) v(RD) v(CK)
quit
.endc
.end
"""
        path = out/f"trial-{number}.cir"
        path.write_text(deck)
        env = {**os.environ,"SPICE_SCRIPTS":str(out/"startup"),"HOME":str(out/"home"),"OMP_NUM_THREADS":"1"}
        run = subprocess.run(["/usr/local/bin/ngspice","-b",path.name],cwd=out,env=env,
                             stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=30)
        log = out/f"trial-{number}.log"
        log.write_bytes(run.stdout)
        trace = out/f"trial-{number}.trace"
        if run.returncode or not trace.exists():
            raise RuntimeError("reset pulse simulation failed")
        rows = [(float(a[0]),float(a[1])) for line in trace.read_text().splitlines()
                 if len(a:=line.split())>=2]
        passed = reset_pulse_settled(rows)
        observations.append({"widthSeconds":width,"pass":passed,"deckSha256":sha(path),
                             "logSha256":sha(log),"traceSha256":sha(trace)})
        return passed
    low,high=20.2e-12,.5e-9
    high_pass,low_pass=probe(high),probe(low)
    result={"status":"unbracketed"}
    if high_pass and not low_pass:
        for _ in range(11):
            mid=(low+high)/2
            if probe(mid):
                high=mid
            else:
                low=mid
        check=[probe(low),probe(high),probe(low-1e-12),probe(high+1e-12)]
        result={"status":"bracketed" if check==[False,True,False,True] else "inconsistent",
                "failSeconds":low,"passSeconds":high}
    report={"schemaVersion":"acg.reset-pulse-diagnostic.v1","eligibleForFlow":False,
            "writerSha256":sha(__file__),"sourceEvidenceSha256":sha(direct/"evidence.json"),
            "widthDefinition":"reset falling 50% to rising 50%; clock low; D=1; initialized Q=1",
            "criterion":"Q above 70% VDD before pulse and below 30% throughout final 300ps",
            "results":result,"observations":observations}
    (out/"evidence.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(result,indent=2))

if __name__ == "__main__":
    import sys
    if len(sys.argv)>1 and sys.argv[1]=="--async-api":
        async_main()
    elif len(sys.argv)>1 and sys.argv[1]=="--reset-pulse":
        reset_pulse_main()
    else:
        main()

