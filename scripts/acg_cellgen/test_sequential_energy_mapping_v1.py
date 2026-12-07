import pytest
from sequential_energy_mapping_v1 import map_events, measured_load_mean
from sequential_bridge_contract import power_events


def test_transparent_pair_exact_state_and_identity():
    events=[e for e in power_events('negative_latch') if e['input']=='D' and e['before']['G']==0]
    groups=map_events('negative_latch',events)
    assert len(groups)==1
    (where,role,held),edges=next(iter(groups.items()))
    assert (where,role,held)==('output','D',(('G',0),))
    assert set(edges)=={'rise','fall'} and len(set(edges.values()))==2
    with pytest.raises(ValueError,match='single-edge'): map_events('negative_latch',events[:1])
    with pytest.raises(ValueError,match='duplicate'): map_events('negative_latch',events+[events[0]])
    import copy
    bad=copy.deepcopy(events);bad[0]['after']['G']=1
    with pytest.raises(ValueError,match='held state'): map_events('negative_latch',bad)


def test_full_latch_catalog_partition():
    events=power_events('negative_latch'); groups=map_events('negative_latch',events)
    assert len(events)==12 and len(groups)==6
    assert sum(len(g) for g in groups.values())==12
    assert ('output','G',()) in groups and ('output','D',(('G',0),)) in groups
    assert len([k for k in groups if k[0]=='input' and k[1]=='G'])==2
    assert len([k for k in groups if k[0]=='input' and k[1]=='D'])==2
    byid={e['id']:e for e in events}
    for edge,eid in groups['output','G',()].items():
        e=byid[eid]; assert e['before']['G']==1 and e['after']['G']==0
        assert e['after']['Q']==e['before']['D']==(edge=='rise')
        assert e['before']['Q']!=e['before']['D']


def test_input_coverage_mean_and_signed_spread():
    assert measured_load_mean([1,2],[0,0]) == 0
    assert measured_load_mean([1,2],[-100,-96]) == -98
    for loads,vals in [([1,2],[1]),([1,1],[1,1]),([1,2],[-1,1]),([1,2],[0,1]),([1,2],[1,float('nan')])]:
        with pytest.raises(ValueError): measured_load_mean(loads,vals)


def test_output_pair_emitter_opensta_load_dependence(tmp_path):
    import shutil, subprocess
    from sequential_liberty_v1 import render_output_energy_groups
    sta=shutil.which('sta')
    if not sta: pytest.skip('OpenSTA unavailable')
    events=[e for e in power_events('negative_latch') if e['input']=='D' and e['before']['G']==0]
    groups=map_events('negative_latch',events)
    values={'rise':[-1e-12,3e-12],'fall':[5e-12,7e-12]}
    ids=next(iter(groups.values()))
    def lookup(event,slew,load):
        direction=next(k for k,v in ids.items() if v==event)
        return values[direction][[1e-14,2e-14].index(load)]
    def table(name,template,rows):
        return [f'{name} ({template}) {{ values ("'+', '.join(str(x) for x in rows[0])+'"); }']
    fragment='\n'.join(render_output_energy_groups(groups,{'D':'D','G':'G','Q':'Q','VDD':'VDD'},[1e-10],[1e-14,2e-14],lookup,table))
    lib=tmp_path/'latch.lib'
    lib.write_text('''library (synthetic) {
 time_unit : "1ns"; voltage_unit : "1V"; current_unit : "1mA"; capacitive_load_unit (1,pf); leakage_power_unit : "1nW";
 voltage_map (VDD, 1); voltage_map (VSS, 0);
 power_lut_template (energy_grid) { variable_1 : input_transition_time; variable_2 : total_output_net_capacitance; index_1 ("0.1"); index_2 ("0.01, 0.02"); }
 cell (L) { area : 1; latch (IQ, IQN) { data_in : "D"; enable : "!G"; }
 pg_pin (VDD) { pg_type : primary_power; voltage_name : "VDD"; } pg_pin (VSS) { pg_type : primary_ground; voltage_name : "VSS"; }
 pin (D) { direction : input; capacitance : 0.001; } pin (G) { direction : input; capacitance : 0.001; }
 pin (Q) { direction : output; function : "IQ"; related_power_pin : "VDD"; related_ground_pin : "VSS";
 '''+fragment+'\n } } }\n')
    verilog=tmp_path/'design.v';verilog.write_text('module top(input D,G,output Q); L x(.D(D),.G(G),.Q(Q)); endmodule\n')
    for load,internal,switching in [(0.01,0.002,0.000005),(0.02,0.005,0.000010)]:
        script=f'''read_liberty {lib}
read_verilog {verilog}
link_design top
set_load {load} [get_ports Q]
set_input_transition 0.1 [all_inputs]
set_power_activity -input_ports D -density 1 -duty 0.5
set_power_activity -input_ports G -density 0 -duty 0
set_power_activity -pins x/Q -density 1 -duty 0.5
report_power -instances x -digits 9
exit
'''
        result=subprocess.run([sta,'-no_init'],input=script,text=True,capture_output=True,timeout=30,check=True)
        out=result.stdout+result.stderr
        assert 'Warning' not in out and 'Error' not in out,out
        row=next(line.split() for line in out.splitlines() if line.split() and line.split()[-1]=='x')
        assert float(row[0])==pytest.approx(internal,rel=1e-6)
        assert float(row[1])==pytest.approx(switching,rel=1e-6)

@pytest.mark.parametrize('kind,control', [('rising_reset_dff','R'), ('rising_set_dff','S')])
@pytest.mark.parametrize('active', [0,1])
def test_typed_ff_capture_pairs_and_async_fail_closed(kind, control, active):
    events=power_events(kind,active)
    clock=[e for e in events if e['input']=='C' and e['outputToggle']]
    group=map_events(kind,clock,active_level=active)
    assert len(clock)==2 and len(group)==1
    assert set(group['output','C',((control,1-active),)])=={'rise','fall'}
    assertions=[e for e in events if e['input']==control and e['outputToggle']]
    assert len(assertions)==4
    assert {e['after']['Q'] for e in assertions}=={int(control=='S')}
    with pytest.raises(ValueError,match='unpaired asynchronous'):
        map_events(kind,assertions,active_level=active)
    with pytest.raises(ValueError):
        map_events(kind,clock,active_level=1-active)


def test_typed_invalid_state_and_kind():
    import copy
    events=power_events('negative_latch')
    with pytest.raises(ValueError,match='kind'): map_events('guessed',events)
    bad=copy.deepcopy(events[:1]);bad[0]['outputToggle']=1
    with pytest.raises(ValueError,match='typed'): map_events('negative_latch',bad)
    bad=copy.deepcopy(events[:1]);bad[0]['after']['Q']=1-bad[0]['after']['Q']
    with pytest.raises(ValueError,match='transition'): map_events('negative_latch',bad)
    with pytest.raises(ValueError,match='active level'):
        map_events('rising_reset_dff',[],active_level=True)


def test_synthetic_consumer_fixture_declared_analytical_values():
    from sequential_consumer_fixture_v2 import latch_case, output_only
    lib,values=latch_case()
    assert lib.count('internal_power ()')==6
    assert values==pytest.approx([12e-6,16e-6])
    for kind in ('rising_reset_dff','rising_set_dff'):
        text,values=output_only(kind,'C')
        assert values==pytest.approx([2e-6,5e-6])
        assert 'related_pin : "CLK"' in text
    text,values=output_only('rising_reset_dff','R',single=True)
    assert values==pytest.approx([2.5e-6,3.5e-6])
    assert 'rise_power' not in text
    text,values=output_only('rising_set_dff','S',single=True)
    assert values==pytest.approx([-.5e-6,1.5e-6])
    assert 'fall_power' not in text
