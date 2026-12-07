"""Synthetic installed-consumer accounting only; never measured PPA/admission."""
import argparse, hashlib, json, math, os, re, signal, subprocess, time
from pathlib import Path
from sequential_bridge_contract import make_contract, constraint_arcs, expected_metrics, power_events
from sequential_liberty_v1 import serialize, render_output_energy_groups
from sequential_energy_mapping_v1 import map_events

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,obj): Path(p).write_text(json.dumps(obj,indent=2,sort_keys=True)+'\n')
def cell_contract(kind,active=None):
    pins=dict(D='D',Q='Q',VDD='VDD',VSS='VSS')
    pins.update({'G':'G'} if kind=='negative_latch' else {'C':'CLK',('R' if kind=='rising_reset_dff' else 'S'):'CTL'})
    policy={a['id']:{'passDirection':'increasing','resolutionSeconds':1e-12,'repeats':2,
        'constraintAcceptanceCriterion':{'kind':'state_only'}} for a in constraint_arcs(kind)}
    return make_contract(kind,pins,[dict(vddV=1.8,vssV=0.,temperatureC=25.,corner='tt')],
        dict(slewsSeconds=[1e-10],loadsFarads=[1e-14,2e-14],constraintSlewsSeconds=[1e-10]),
        policy,dict(minimumDurationSeconds=1e-9,maximumSampleGapSeconds=1e-10),active)

def table(name,template,rows):
    return [name+' ('+template+') { values ('+', '.join('"'+', '.join(format(x,'.17g') for x in row)+'"' for row in rows)+'); }']

def latch_case():
    c=cell_contract('negative_latch');spec=expected_metrics(c);groups=map_events(c['kind'],c['events'])
    units=dict(timing='s',constraint='s',capacitance='F',leakage='W',eventEnergy='J')
    records={k:dict(unit=units[m['category']],value=0. if m['category']=='leakage' else 1e-12) for k,m in spec.items()}
    event_values={};means={}
    for i,(group,edges) in enumerate(sorted(groups.items())):
        # Every event is distinct, signed, and output pairs are load-dependent.
        values={'rise':-float(i+1),'fall':float(3*i+7)}
        means[group]=(values['rise']+values['fall'])/2
        for edge,eid in edges.items(): event_values[eid]=(group,values[edge])
    energy={}
    for key,m in spec.items():
        if m['category']!='eventEnergy':continue
        group,value=event_values[m['identity']]
        if group[0]=='output' and m['coordinates'][1]==2e-14:value+=4
        energy[key]=dict(unit='J',value=value*1e-12)
    lib=serialize(c,records,energy,cell_name='test_cell',area_um2=1,
        energy_policy='diagnostic-v2-edge-partition-unverified')
    # Input groups: two independent held bits at duty .5 -> probability .25.
    # Q groups: related-input density*duty normalized within shared PG -> .5 each.
    # This is OpenSTA's declared activity model, NOT enumerated waveform chronology.
    expected=[]
    for load in (1e-14,2e-14):
        input_mean=sum(v*.25 for (loc,role,held),v in means.items() if loc=='input')
        output_mean=sum((v+(4 if load==2e-14 else 0))*.5
            for (loc,role,held),v in means.items() if loc=='output')
        expected.append((input_mean+output_mean)*1e-12*1e6)
    return lib,expected

def output_only(kind,role,active=0,single=False):
    p=dict(D='D',C='CLK',R='CTL',S='CTL',Q='Q',VDD='VDD')
    if single:
        # Canonical official RESET_B Q group has scalar-zero opposite edge.
        # Here absence vs explicit zero is tested; neither authorizes measured mapping.
        edges={'rise' if kind=='rising_set_dff' else 'fall':'assert'}
        groups={('output',role,()):edges}
    else:
        events=[e for e in power_events(kind,active) if e['input']=='C' and e['outputToggle']]
        groups=map_events(kind,events,active_level=active)
    values={'rise':[-1,3],'fall':[5,7]}
    def lookup(eid,slew,load):
        edge=next(edge for edges in groups.values() for edge,e in edges.items() if e==eid)
        return values[edge][int(load==2e-14)]*1e-12
    if single:
        edge=next(iter(edges))
        fragment='\n'.join(['internal_power () {', 'related_pg_pin : "VDD";', 'related_pin : "CTL";']+
            table(edge+'_power','energy_grid',[[v for v in values[edge]]])+['}'])
    else:
        fragment='\n'.join(render_output_energy_groups(groups,p,[1e-10],[1e-14,2e-14],lookup,table))
    state=('ff (IQ,IQN) { next_state : "D"; clocked_on : "CLK"; '+
        ('clear' if kind=='rising_reset_dff' else 'preset')+' : "!CTL"; }')
    lib='''library (synthetic) {
 time_unit : "1ns"; voltage_unit : "1V"; current_unit : "1mA"; capacitive_load_unit (1,pf); leakage_power_unit : "1nW";
 voltage_map (VDD,1.8); voltage_map (VSS,0);
 power_lut_template (energy_grid) { variable_1 : input_transition_time; variable_2 : total_output_net_capacitance; index_1 ("0.1"); index_2 ("0.01,0.02"); }
 cell (test_cell) { area : 1;
 '''+state+'''
 pg_pin (VDD) { pg_type : primary_power; voltage_name : "VDD"; } pg_pin (VSS) { pg_type : primary_ground; voltage_name : "VSS"; }
 pin (D) { direction : input; capacitance : 0.001; }
 pin (CLK) { direction : input; capacitance : 0.001; }
 pin (CTL) { direction : input; capacitance : 0.001; }
 pin (Q) { direction : output; function : "IQ"; related_power_pin : "VDD"; related_ground_pin : "VSS";
 '''+fragment+'\n} } }\n'
    expected=[(sum(v[i] for edge,v in values.items() if not single or edge in edges)/2)*1e-12*1e6 for i in range(2)]
    return lib,expected

def prepare(out):
    out.mkdir(exist_ok=False)
    cases=[('latch-all6','negative_latch',*latch_case())]
    for kind in ('rising_reset_dff','rising_set_dff'):
        cases += [(kind+'-clock',kind,*output_only(kind,'C')),
                  (kind+'-async-single',kind,*output_only(kind,'R' if kind=='rising_reset_dff' else 'S',single=True))]
    inputs={}
    for f in [Path(__file__),Path(__file__).with_name('sequential_energy_mapping_v1.py'),Path(__file__).with_name('sequential_liberty_v1.py'),Path(__file__).with_name('sequential_bridge_contract.py'),Path('/usr/local/bin/sta'),Path('/home/duhaochen/OpenROAD/src/sta/power/Power.cc'),Path('/home/duhaochen/OpenROAD/src/sta/liberty/InternalPower.cc'),Path('/home/duhaochen/OpenROAD-flow-scripts/flow/platforms/sky130hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib')]:
        inputs[str(f.resolve())]=sha(f)
    manifest=[]
    for name,kind,lib,expected in cases:
        if 'async-single' in name:
            zero='fall' if kind=='rising_set_dff' else 'rise'
            cases.append((name.replace('single','explicit-zero'),kind,
                lib.replace('related_pin : "CTL";','related_pin : "CTL"; '+zero+'_power (scalar) { values ("0"); }'),expected))
            # Append once, explicit-zero does not contain async-single.
        (out/(name+'.lib')).write_text(lib)
        ports='D,G' if kind=='negative_latch' else 'D,CLK,CTL'
        v=out/(name+'.v')
        v.write_text('module top(input '+ports+',output Q); test_cell x('+','.join('.'+p+'('+p+')' for p in ports.split(',')+['Q'])+'); endmodule\n')
        for i,load in enumerate((.01,.02)):
            stem=name+'-'+str(i);tcl=out/(stem+'.tcl')
            commands=[f'read_liberty {out/(name+".lib")}',f'read_verilog {v}','link_design top',
                f'set_load {load} [get_ports Q]','set_input_transition 0.1 [all_inputs]']
            commands += ['set_power_activity -input_ports '+p+' -density 0.001 -duty 0.5' for p in ports.split(',')]
            commands += ['set_power_activity -pins x/Q -density 0.001 -duty 0.5','report_power -instances x -digits 12','exit']
            tcl.write_text('\n'.join(commands)+'\n')
            manifest.append(dict(name=stem,tcl=str(tcl),internalW=expected[i],switchingW=.5*load*1e-12*1.8**2*1e6))
    for f in out.iterdir():
        if f.is_file():inputs[str(f)]=sha(f)
    save(out/'plan.json',dict(scope='synthetic consumer accounting, not measured PPA',eligibleForFlow=False,
        maximumNativeSeconds=60,threadCount=1,activityModel='0.1 toggles/100ns; independent duty0.5; Q density explicitly annotated; normalized output-group weighting',inputs=inputs,cases=manifest))
    print(out/'plan.json')

def run(out):
    plan=json.loads((out/'plan.json').read_text());started=time.monotonic();results=[]
    def check():
        for f,h in plan['inputs'].items():
            if sha(f)!=h:raise ValueError('input changed: '+f)
    def stop(signum,frame): raise KeyboardInterrupt('signal '+str(signum))
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    try:
        check()
        for case in plan['cases']:
            remaining=60-(time.monotonic()-started)
            if remaining<=0:raise TimeoutError('total60s diagnostic limit')
            env=dict(os.environ,OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1')
            child=None;child_started=time.monotonic()
            try:
                mask=signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGTERM,signal.SIGINT})
                try:
                    child=subprocess.Popen(['/usr/local/bin/sta','-threads','1','-no_init',case['tcl']],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,start_new_session=True,env=env)
                finally:signal.pthread_sigmask(signal.SIG_SETMASK,mask)
                save(out/'running.json',dict(case=case['name'],pid=child.pid,pgid=child.pid))
                log,_=child.communicate(timeout=min(10,remaining))
                (out/(case['name']+'.log')).write_text(log)
                row=next(line.split() for line in log.splitlines() if line.split() and line.split()[-1]=='x')
                actual=[float(row[0]),float(row[1])];expected=[case['internalW'],case['switchingW']]
                ok=child.returncode==0 and not re.search(r'\b(?:Error|Warning):',log)
                ok=ok and all(math.isclose(a,e,rel_tol=2e-6,abs_tol=1e-18) for a,e in zip(actual,expected))
                results.append(dict(name=case['name'],pid=child.pid,pgid=child.pid,actualW=actual,expectedW=expected,passed=ok,exitCode=child.returncode,seconds=time.monotonic()-child_started))
            finally:
                if child is not None:
                    try:os.killpg(child.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                    child.wait(timeout=3)
        check()
    finally:
        save(out/'receipt.json',dict(scope=plan['scope'],eligibleForFlow=False,results=results,
            passed=len(results)==len(plan['cases']) and all(r['passed'] for r in results),
            planSha256=sha(out/'plan.json'),seconds=time.monotonic()-started,
            artifacts={f.name:sha(f) for f in out.iterdir() if f.is_file() and f.name!='receipt.json'}))
    print(json.dumps(results))
    if not all(r['passed'] for r in results):raise SystemExit(1)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('mode',choices=['prepare','run']);parser.add_argument('output')
    args=parser.parse_args();globals()[args.mode](Path(args.output))
