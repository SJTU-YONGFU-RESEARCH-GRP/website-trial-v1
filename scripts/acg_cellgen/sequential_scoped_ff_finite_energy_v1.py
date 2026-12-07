"""Bind the retained paired finite-window event energies, not flow admission."""
import hashlib, importlib.util, json, sys
from pathlib import Path
from sequential_scoped_ff_liberty_v3 import scoped_expected

ROOT=Path('/home/duhaochen/dtco-m2-inputs/ff-composed-architecture-v1/ff-model-readiness-audit-v1')
PINNED={'finite_window_power_adapter_v2.py':'1345cfd587d506f8b2e82c524395ac450f3e297cc57580c43fcadcde8685f153',
        'energy_baseline_audit.py':'049c77bab3942a7b44e5bd839d4ff41f8e65882ded2c97df704ee8d9ba99a68a',
        'finite-window-power-inputs-v2.json':'aea181de08ccb342e1cc882e18b94485caecc10a985caa37a362658409a3684a'}
PS=1.2e-11
PL=8.716644520785195e-15

def check(path,expected):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''): h.update(block)
    if h.hexdigest()!=expected: raise ValueError('evidence hash mismatch: '+str(path))

def map_events(contract,descriptor):
    cond=descriptor['condition']
    if cond != {'corner':'tt','temperatureC':25,'vddV':1.8,'vssV':0.0,'inputSlewSeconds':PS,'outputLoadFarads':PL}:
        raise ValueError('power coordinate or PVT differs')
    if descriptor['status']!='AUTHENTICATED_FINITE_WINDOW_INPUTS_NOT_FLOW_ADMISSION' or descriptor['eligibleForFlow'] is not False:
        raise ValueError('incorrect finite-window evidence status')
    if descriptor['windowSeconds'] != [3.299e-8,5.001e-8] or descriptor['periodicSteadyStateValidated'] is not False:
        raise ValueError('incorrect window or periodic claim')
    variant={'rising_set_dff':'set','rising_reset_dff':'reset'}.get(contract['kind'])
    if variant is None: raise ValueError('unsupported cell')
    rows=[x for x in descriptor['records'] if x['variant']==variant]
    byevent={x['event']:x for x in rows}
    if len(rows)!=16 or len(byevent)!=16: raise ValueError('duplicate or missing event')
    expected={k:m for k,m in scoped_expected(contract,PS,PL).items() if m['category']=='eventEnergy'}
    if set(byevent)!={m['identity'] for m in expected.values()}: raise ValueError('event identity mismatch')
    return {key:{'value':byevent[meta['identity']]['valueJ'],'unit':'J'} for key,meta in expected.items()}

def authenticated_events(contract):
    for name,digest in PINNED.items(): check(ROOT/name,digest)
    # Verify source before execution and force the pinned audit module, then restore
    # the prior import binding to avoid contaminating unrelated code.
    old=sys.modules.get('energy_baseline_audit')
    try:
        def module(name,path):
            spec=importlib.util.spec_from_file_location(name,path)
            obj=importlib.util.module_from_spec(spec);spec.loader.exec_module(obj);return obj
        sys.modules['energy_baseline_audit']=module('energy_baseline_audit',ROOT/'energy_baseline_audit.py')
        adapter=module('_acg_pinned_finite_adapter',ROOT/'finite_window_power_adapter_v2.py')
        derived=adapter.main()
    finally:
        if old is None: sys.modules.pop('energy_baseline_audit',None)
        else: sys.modules['energy_baseline_audit']=old
    frozen=json.loads((ROOT/'finite-window-power-inputs-v2.json').read_text())
    if derived!=frozen: raise ValueError('replayed finite-window evidence differs')
    for name,digest in PINNED.items(): check(ROOT/name,digest)
    return map_events(contract,derived)

def authenticate_json_record(ref,pointer,expected):
    """Bind a value to an exact JSON artifact; scientific admission is separate."""
    if not isinstance(ref,dict) or set(ref)!={'path','sha256'} or not Path(ref['path']).is_absolute():
        raise ValueError('absolute artifact reference required')
    if not isinstance(ref['sha256'],str) or len(ref['sha256'])!=64 or any(c not in '0123456789abcdef' for c in ref['sha256']):
        raise ValueError('invalid artifact hash')
    p=Path(ref['path']);check(p,ref['sha256']);item=json.loads(p.read_text())
    if not isinstance(pointer,list):raise ValueError('structured JSON path required')
    for key in pointer:
        if isinstance(item,list) and type(key)==int and 0<=key<len(item):item=item[key]
        elif isinstance(item,dict) and isinstance(key,str) and key in item:item=item[key]
        else:raise ValueError('missing JSON path')
    if type(item)!=type(expected) or item!=expected:raise ValueError('metric differs from bound artifact')
    check(p,ref['sha256']);return item

def authenticate_capacitance_measurement(measurement,ref,pointer):
    """Authenticate measurement object and its raw files, without reanalysis."""
    authenticate_json_record(ref,pointer,measurement)
    raw=measurement.get('rawReferences')
    if not isinstance(raw,dict) or set(raw)!={'waveform','chargeMeasurement','beforePlateau','afterPlateau'}:
        raise ValueError('complete raw references required')
    for r in raw.values():
        if not isinstance(r,dict) or set(r)!={'path','sha256'} or not Path(r['path']).is_absolute():raise ValueError('bad raw reference')
        check(Path(r['path']),r['sha256'])
    return True

def serialize_artifact_bound(contract,metric_inputs,cap_inputs,*,use_actual_timing_3x3=False,use_actual_cap_replay=False,use_actual_op_leakage=False,**kwargs):
    """Bind supplied non-energy records to files and replay pinned event energy.

    Artifact equality alone does not confer scientific or flow admission. Callers
    must independently validate provenance and the timing/constraint domain.
    """
    from sequential_scoped_ff_liberty_v3 import serialize_scoped
    spec=scoped_expected(contract,PS,PL)
    metrics={k for k,v in spec.items() if v['category'] not in ('capacitance','eventEnergy')}
    if type(use_actual_timing_3x3) is not bool: raise ValueError('timing evidence selection must be boolean')
    if use_actual_timing_3x3:
        from sequential_scoped_ff_timing_3x3_v1 import timing_records
        metrics -= {k for k,v in spec.items() if v['category']=='timing'}
    if type(use_actual_op_leakage) is not bool:raise ValueError('leakage evidence selection must be boolean')
    if use_actual_op_leakage: metrics -= {k for k,v in spec.items() if v['category']=='leakage'}
    caps={k for k,v in spec.items() if v['category']=='capacitance'}
    if type(use_actual_cap_replay) is not bool:raise ValueError('cap evidence selection must be boolean')
    if use_actual_cap_replay: caps=set()
    if set(metric_inputs)!=metrics or set(cap_inputs)!=caps:raise ValueError('incomplete bound metric inventory')
    records={};capacitance={}
    for key,item in metric_inputs.items():
        if not isinstance(item,dict) or set(item)!={'record','ref','pointer'}:raise ValueError('bad metric binding')
        records[key]=authenticate_json_record(item['ref'],item['pointer'],item['record'])
    for key,item in cap_inputs.items():
        if not isinstance(item,dict) or set(item)!={'measurement','ref','pointer'}:raise ValueError('bad cap binding')
        authenticate_capacitance_measurement(item['measurement'],item['ref'],item['pointer'])
        capacitance[key]=item['measurement']
    if use_actual_cap_replay:
        from sequential_scoped_ff_actual_cap_v1 import cap_measurements
        capacitance=cap_measurements(contract)
    if use_actual_op_leakage:
        from sequential_scoped_ff_actual_leakage_v1 import leakage_records
        records.update(leakage_records(contract))
    if use_actual_timing_3x3: records.update(timing_records(contract))
    energy=authenticated_events(contract);records.update(energy)
    result=serialize_scoped(contract,records,energy,capacitance_measurements=capacitance,
                            power_slew=PS,power_load=PL,**kwargs)
    for item in metric_inputs.values():
        authenticate_json_record(item['ref'],item['pointer'],item['record'])
    for item in cap_inputs.values():
        authenticate_capacitance_measurement(item['measurement'],item['ref'],item['pointer'])
    result['artifactAuthentication']='metric files and raw references hashed; semantic admission remains separate'
    result['finiteEnergyEvidence']={'path':str(ROOT/'finite-window-power-inputs-v2.json'),'sha256':PINNED['finite-window-power-inputs-v2.json']}
    if use_actual_timing_3x3:
        from sequential_scoped_ff_timing_3x3_v1 import P,SHA
        check(P,SHA)
        result['timingEvidence']={'path':str(P),'sha256':SHA,'status':'measured timing tables; independent admission remains separate'}
    if use_actual_cap_replay:
        from sequential_scoped_ff_actual_cap_v1 import BASE,SHA
        check(BASE,SHA)
        result['capEvidence']={'path':str(BASE),'sha256':SHA,'status':'paired shared-analyzer raw replay; no cap step-convergence claim'}
    if use_actual_op_leakage:
        result['liberty']='/* Leakage: paired stationary OP-state VDD supply power; no transient-window or history claim. */\n'+result['liberty']
        result['leakageEvidence']={'method':'paired stationary OP-state VDD supply power','transientWindowValidated':False,'scope':'TT 1.8V 25C, inactive asynchronous control'}
    result['eligibleForFlow']=False
    return result
