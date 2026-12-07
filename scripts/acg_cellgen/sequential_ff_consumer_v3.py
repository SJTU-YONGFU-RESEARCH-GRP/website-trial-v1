"""Frozen synthetic normal-FF accounting experiment; no physics/admission authority."""
import argparse, hashlib, json, math, os, signal, subprocess, time
from pathlib import Path
from sequential_bridge_contract import power_events
from sequential_ff_energy_allocation_v2 import allocate, analytical_power

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,x): Path(p).write_text(json.dumps(x,indent=2,sort_keys=True)+"\n")

def build(kind,p,clock_duty,load_index,state_name):
    ctl="R" if kind=="rising_reset_dff" else "S"
    events=[e for e in power_events(kind,0) if e["input"] in ("D","C")
            and e["before"][ctl]==e["after"][ctl]==1]
    energies={e["id"]: ((i+1)*(-1 if i%3==0 else 1) +
        (4*load_index if e["outputToggle"] else 0))*1e-12 for i,e in enumerate(events)}
    allocation=allocate(kind,events,energies)
    probabilities={}
    for e in events:
        # Before a periodic input edge its own level has probability one half,
        # independently of pulse duty. Held C/Q/D use declared state duties.
        held={"D":p,"C":clock_duty,"Q":p}
        probabilities[e["id"]]=.5*math.prod(held[k] if v else 1-held[k]
            for k,v in e["before"].items() if k in held and k!=e["input"])
    expected=analytical_power(allocation,2e6,1e6,probabilities)
    fragment={"D":[],"C":[],"Q":[]}
    pin={"D":"D","C":"CLK",ctl:"CTL","Q":state_name}
    for (location,role,held),edges in allocation["groups"].items():
        lines=["internal_power () {",'related_pg_pin : "VDD";']
        when=" & ".join(("" if v else "!")+pin[k] for k,v in held)
        if when: lines.append('when : "'+when+'";')
        if location=="output": lines.append('related_pin : "CLK";')
        for edge,entry in sorted(edges.items()):
            lines.append(edge+'_power (scalar) { values ("'+format(entry["valueJ"]*1e12,".17g")+'"); }')
        fragment["Q" if location=="output" else role]+=lines+["}"]
    state='ff (IQ,IQN) { next_state : "D"; clocked_on : "CLK"; '+("clear" if ctl=="R" else "preset")+' : "!CTL"; }'
    lib=['library (synthetic) { time_unit : "1ns"; voltage_unit : "1V"; current_unit : "1mA";',
        'capacitive_load_unit (1,pf); leakage_power_unit : "1nW";',
        'voltage_map (VDD,1.8); voltage_map (VSS,0); cell (test_cell) { area : 1;',state,
        'pg_pin (VDD) { pg_type : primary_power; voltage_name : "VDD"; }',
        'pg_pin (VSS) { pg_type : primary_ground; voltage_name : "VSS"; }']
    for role in ("D","C"):
        lib += ['pin ('+pin[role]+') { direction : input; capacitance : .001;']+fragment[role]+["}"]
    lib += ['pin (CTL) { direction : input; capacitance : .001; }',
        'pin (Q) { direction : output; function : "IQ"; related_power_pin : "VDD"; related_ground_pin : "VSS";']+fragment["Q"]+["} } }"]
    return "\n".join(lib)+"\n",expected,dict(events=events,energiesJ=energies,
        probabilities=probabilities,allocationLedger=allocation["ledger"],
        activity=dict(dDensityPerNs=.001,cDensityPerNs=.002,dDuty=p,qDuty=p,
        cDuty=clock_duty,qDensityPerNs=.002*p*(1-p),controlDuty=1,controlDensity=0),
        assumption="independent held-state Bernoulli; stationary D/Q duty equal; periodic edges equiprobable")

def prepare(out):
    out.mkdir(exist_ok=False); cases=[]; inputs={}
    for kind in ("rising_reset_dff","rising_set_dff"):
        for p,cd in ((.5,.5),(.3,.7)):
            for state in ("Q","IQ"):
                for li in (0,1):
                    name=f"{kind}-p{p}-{state}-load{li}";lib,expected,proof=build(kind,p,cd,li,state)
                    (out/(name+".lib")).write_text(lib)
                    (out/(name+".v")).write_text("module top(input D,CLK,CTL,output Q); test_cell x(.D(D),.CLK(CLK),.CTL(CTL),.Q(Q)); endmodule\n")
                    save(out/(name+".expectation.json"),proof)
                    a=proof["activity"];load=(.01,.02)[li];qden=a["qDensityPerNs"]
                    commands=[f"read_liberty {out/(name+'.lib')}",f"read_verilog {out/(name+'.v')}",
                        "link_design top",f"set_load {load} [get_ports Q]","set_input_transition .1 [all_inputs]",
                        f"set_power_activity -input_ports D -density .001 -duty {p}",
                        f"set_power_activity -input_ports CLK -density .002 -duty {cd}",
                        "set_power_activity -input_ports CTL -density 0 -duty 1",
                        f"set_power_activity -pins x/Q -density {qden:.17g} -duty {p}",
                        "report_power -instances x -digits 12","exit"]
                    tcl=out/(name+".tcl");tcl.write_text("\n".join(commands)+"\n")
                    cases.append(dict(name=name,tcl=str(tcl),internalW=expected,
                        switchingW=.5*load*1e-12*1.8**2*qden*1e9,
                        expectation="must-match" if state=="Q" else "legacy-IQ-observation"))
    source=Path(__file__).parent
    paths=[Path(__file__),source/"sequential_ff_energy_allocation_v2.py",source/"sequential_bridge_contract.py",
        Path("/usr/local/bin/sta"),Path("/home/duhaochen/OpenROAD/src/sta/power/Power.cc")]
    for f in paths+list(out.iterdir()): inputs[str(f.resolve())]=sha(f)
    save(out/"plan.json",dict(schema="acg.ff-consumer.v3",cases=cases,inputs=inputs,
        maximumNativeSeconds=30,maximumChildSeconds=3,threads=1,eligibleForFlow=False,
        scope="synthetic stationary normal-FF accounting; legacy IQ is observational control"))

def run(out):
    import re
    if (out/"receipt.json").exists() or (out/"running.json").exists():
        raise ValueError("refusing duplicate execution")
    plan=json.loads((out/"plan.json").read_text()); results=[];started=time.monotonic()
    def check():
        for f,h in plan["inputs"].items():
            if sha(f)!=h: raise ValueError("changed input: "+f)
    def stop(signum,frame): raise KeyboardInterrupt("signal "+str(signum))
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    try:
        check()
        for case in plan["cases"]:
            remaining=30-(time.monotonic()-started)
            if remaining<=0: raise TimeoutError("30s cumulative bound")
            child=None;t=time.monotonic()
            try:
                env=dict(os.environ,OMP_NUM_THREADS="1",OPENBLAS_NUM_THREADS="1",MKL_NUM_THREADS="1")
                mask=signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGTERM,signal.SIGINT})
                try:
                    child=subprocess.Popen(["/usr/local/bin/sta","-threads","1","-no_init",case["tcl"]],
                        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,start_new_session=True,env=env)
                finally: signal.pthread_sigmask(signal.SIG_SETMASK,mask)
                save(out/"running.json",dict(pid=child.pid,pgid=child.pid,case=case["name"]))
                log,_=child.communicate(timeout=min(3,remaining));(out/(case["name"]+".log")).write_text(log)
                row=next(line.split() for line in log.splitlines() if line.split() and line.split()[-1]=="x")
                actual=list(map(float,row[:2]));expected=[case["internalW"],case["switchingW"]]
                matched=all(math.isclose(a,b,rel_tol=2e-6,abs_tol=1e-18) for a,b in zip(actual,expected))
                native_ok=child.returncode==0 and not re.search(r"\b(?:Error|Warning):",log)
                results.append(dict(name=case["name"],pid=child.pid,pgid=child.pid,exitCode=child.returncode,
                    expectedW=expected,actualW=actual,matched=matched,nativeOK=native_ok,
                    required=case["expectation"]=="must-match",seconds=time.monotonic()-t))
                if not native_ok or (case["expectation"]=="must-match" and not matched):
                    raise ValueError("required consumer accounting mismatch: "+case["name"])
            finally:
                if child is not None:
                    try: os.killpg(child.pid,signal.SIGKILL)
                    except ProcessLookupError: pass
                    child.wait(timeout=2)
        check()
    finally:
        save(out/"receipt.json",dict(planSha256=sha(out/"plan.json"),results=results,
            complete=len(results)==len(plan["cases"]),eligibleForFlow=False,
            scope=plan["scope"],seconds=time.monotonic()-started,
            artifacts={f.name:sha(f) for f in out.iterdir() if f.is_file() and f.name!="receipt.json"}))

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("mode",choices=("prepare","run"));p.add_argument("output")
    a=p.parse_args();globals()[a.mode](Path(a.output))
