import copy
import pytest
from sequential_liberty_v1 import state_group, validate_inventory, serialize
from sequential_bridge_contract import make_contract, constraint_arcs, expected_metrics

def contract(kind, active=None):
    pins = dict(D='D', Q='Q', VDD='VDD', VSS='VSS')
    pins.update({'G':'G'} if kind == 'negative_latch' else {'C':'CLK', ('R' if kind == 'rising_reset_dff' else 'S'):'CTL'})
    policies = {a['id']:{'passDirection':'increasing','resolutionSeconds':1e-12,'repeats':2,'constraintAcceptanceCriterion':{'kind':'state_only'}} for a in constraint_arcs(kind)}
    return make_contract(kind,pins,[{'vddV':1.8,'vssV':0.,'temperatureC':25.,'corner':'tt'}],{'slewsSeconds':[1e-10],'loadsFarads':[1e-14],'constraintSlewsSeconds':[1e-10]},policies,{'minimumDurationSeconds':1e-9,'maximumSampleGapSeconds':1e-10},active)

def metrics(c):
    units = {'timing':'s','constraint':'s','capacitance':'F','leakage':'W','eventEnergy':'J'}
    return {k:{'unit':units[v['category']],'value':1e-12} for k,v in expected_metrics(c).items()}

@pytest.mark.parametrize('kind,active,fragment', [('negative_latch',None,'enable : "!G"'),('rising_reset_dff',0,'clear : "!CTL"'),('rising_set_dff',1,'preset : "CTL"')])
def test_state_semantics(kind, active, fragment):
    assert fragment in state_group(contract(kind,active))

def test_state_rejects_changed_contract():
    c=contract('negative_latch');c['control']['transparentLevel']=1
    with pytest.raises(ValueError):state_group(c)

def test_inventory_missing_units_and_valid_signed_delay():
    c=contract('rising_reset_dff',0); m=metrics(c); spec=expected_metrics(c)
    delay=next(k for k,v in spec.items() if v['category']=='timing' and v['identity'].endswith('/delaySeconds'))
    transition=next(k for k,v in spec.items() if v['category']=='timing' and v['identity'].endswith('/transitionSeconds'))
    for value in (0.0,-1e-12):
        m[delay]['value']=value;validate_inventory(c,m)
    broken=copy.deepcopy(m);del broken[delay]
    with pytest.raises(ValueError,match='missing'):validate_inventory(c,broken)
    broken=copy.deepcopy(m);broken[transition]['value']=0
    with pytest.raises(ValueError,match='zero'):validate_inventory(c,broken)
    broken=copy.deepcopy(m);broken[transition]['unit']='ns'
    with pytest.raises(ValueError,match='unit'):validate_inventory(c,broken)

@pytest.mark.parametrize('kind,active',[('rising_reset_dff',0),('rising_set_dff',1)])
def test_complete_inventory_rejects_unproven_energy_mapping(kind,active):
    c=contract(kind,active);m=metrics(c)
    energy={k:{'value':-1e-15,'unit':'J'} for k,v in expected_metrics(c).items() if v['category']=='eventEnergy'}
    with pytest.raises(ValueError,match='unsupported'):
        serialize(c,m,energy,cell_name='test_cell',area_um2=1,energy_policy='diagnostic-v2-edge-partition-unverified')
    energy.pop(next(iter(energy)))
    with pytest.raises(ValueError,match='missing'):
        serialize(c,m,energy,cell_name='test_cell',area_um2=1,energy_policy='diagnostic-v2-edge-partition-unverified')

def test_full_latch_synthetic_activity_catalog(tmp_path):
    import shutil,subprocess
    c=contract('negative_latch');m=metrics(c);spec=expected_metrics(c)
    events={ev['id']:ev for ev in c['events']}
    energies={}
    for key,meta in spec.items():
        if meta['category']!='eventEnergy':continue
        event=events[meta['identity']]
        if event['outputToggle']:
            rise=event['after']['Q']==1
            value=({True:2,False:6} if event['input']=='D' else {True:10,False:14})[rise]
        else:value=4
        energies[key]={'value':value*1e-12,'unit':'J'}
    text=serialize(c,m,energies,cell_name='test_cell',area_um2=1,energy_policy='diagnostic-v2-edge-partition-unverified')
    assert text.count('internal_power ()')==6
    sta=shutil.which('sta')
    if not sta: pytest.skip('OpenSTA unavailable')
    lib=tmp_path/'cell.lib';lib.write_text(text)
    v=tmp_path/'cell.v';v.write_text('module top(input D,G,output Q); test_cell x(.D(D),.G(G),.Q(Q)); endmodule\n')
    script=f'''read_liberty {lib}
read_verilog {v}
link_design top
set_load 0.01 [get_ports Q]
set_input_transition 0.1 [all_inputs]
set_power_activity -input_ports D -density 2 -duty 0.5
set_power_activity -input_ports G -density 2 -duty 0.5
set_power_activity -pins x/Q -density 2 -duty 0.5
report_power -instances x -digits 9
exit
'''
    r=subprocess.run([sta,'-no_init'],input=script,text=True,capture_output=True,timeout=30,check=True)
    out=r.stdout+r.stderr
    assert 'Error' not in out and 'Warning' not in out,out
    row=next(line.split() for line in out.splitlines() if line.split() and line.split()[-1]=='x')
    assert float(row[0])==pytest.approx(0.024,rel=1e-6)
    assert float(row[1])==pytest.approx(0.5*10e-15*1.8**2*2e9,rel=1e-6)


def test_serializer_passes_declared_async_polarity(monkeypatch):
    import sequential_liberty_v1 as module
    c=contract('rising_set_dff',1);m=metrics(c);seen=[]
    energy={k:{'value':1e-15,'unit':'J'} for k,v in expected_metrics(c).items() if v['category']=='eventEnergy'}
    original=module.map_events
    def capture(kind,events,*,active_level):
        seen.append(active_level)
        return original(kind,events,active_level=active_level)
    monkeypatch.setattr(module,'map_events',capture)
    with pytest.raises(ValueError,match='unsupported unpaired asynchronous'):
        serialize(c,m,energy,cell_name='test_cell',area_um2=1,energy_policy='diagnostic-v2-edge-partition-unverified')
    assert seen==[1]


def test_latch_power_uses_observable_output_without_changing_state_function():
    import re
    c=contract('negative_latch')
    records=metrics(c)
    energies={key:records[key] for key,metric in expected_metrics(c).items() if metric['category']=='eventEnergy'}
    options=dict(cell_name='test_cell',area_um2=1,energy_policy='diagnostic-v2-edge-partition-unverified')
    legacy=serialize(c,records,energies,**options)
    observed=serialize(c,records,energies,power_state_reference='output-pin',**options)
    lines,count=re.subn(r'(when\s*:\s*"[^"\n]*)\bIQ\b',r'\g<1>Q',legacy)
    assert count==10 and observed==lines
    assert 'function : "IQ"' in observed
