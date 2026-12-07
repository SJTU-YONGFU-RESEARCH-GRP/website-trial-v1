"""Focused host-only mapping policy/identity tests; no EDA invocation."""
import copy
import json
from pathlib import Path
import pytest
import fresh_branch_mapping_v1 as m


def cell(name, pins, area=1, extra=''):
    return '\ncell ('+name+') {\n area : '+str(area)+';\n'+extra+'\n'+''.join(
        ' pin ('+p+') { direction : '+d+'; '+('function : "'+f+'";' if f is not None else '')+' }\n'
        for p,d,f in pins)+'}\n'


def macro(name, pins):
    return '\nMACRO '+name+'\n'+''.join(
        ' PIN '+p+'\n  DIRECTION '+d.upper()+' ;\n END '+p+'\n'
        for p,d,f in pins)+'END '+name+'\n'


def library(prefix='r'):
    entries = [
        ('buf', [('A','input',None),('Y','output','A')], 2, ''),
        ('inv', [('A','input',None),('Y','output','!A')], 1, ''),
        ('tie', [('HI','output','1'),('LO','output','0')], 1, ''),
        ('latch', [('D','input',None),('G','input',None),('Q','output','IQ')], 3,
         'latch (IQ, IQN) { data_in : "D"; enable : "!G"; }')]
    return ('library (x) {\n'+''.join(cell(prefix+n,p,a,e) for n,p,a,e in entries)+'}\n',
            ''.join(macro(prefix+n,p) for n,p,a,e in entries))


def ref(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return m.ref(path)


def request(tmp_path):
    lib, lef = library()
    common = dict(top='top', rtl=[ref(tmp_path/'rtl.v','module top; endmodule')],
                  sdc=ref(tmp_path/'clock.sdc','create_clock [get_ports clk] -name c -period 100'),
                  technologyLef=ref(tmp_path/'tech.lef','tech'))
    branch = dict(library=ref(tmp_path/'selected.lib',lib), lef=ref(tmp_path/'selected.lef',lef),
                  interface=m.interface(lib,lef))
    return dict(common=common, branches={b:copy.deepcopy(branch) for b in m.proof.BRANCHES},
                clock=m.clock_policy(Path(common['sdc']['path']).read_text()),
                toolchain={k:dict(path='/usr/bin/'+k,sha256='0'*64)
                           for k in ('make','yosys','abc','python','openroad')})


def test_locked_clock_port_first_and_ns_to_ps():
    v=m.clock_policy('current_design top\ncreate_clock [get_ports clk] -name c -period 100.0\nset_input_delay 0.3 [all_inputs] -clock c')
    assert v['periodPs']==100000 and v['waveformNs']==[0,50]
    assert v['source']=='clk' and v['fullSdcApplied'] is False


@pytest.mark.parametrize('text', [
    '', 'create_clock -name c -period 0 [get_ports clk]',
    'create_clock -name c -period NaN [get_ports clk]',
    'create_clock -name c -period 10 [get_ports clk]\ncreate_clock -name d -period 20 [get_ports b]',
    'set period 100\ncreate_clock -name c -period $period [get_ports clk]',
    'create_clock -name c -period 10 [get_ports clk]; exit',
    'create_generated_clock -name c [get_ports clk]',
    'create_clock -name c -period 10 -waveform {5 4} [get_ports clk]',
    'set_units -time ps\ncreate_clock -name c -period 10 [get_ports clk]',
    'source other.sdc\ncreate_clock -name c -period 10 [get_ports clk]'])
def test_reject_ambiguous_or_dynamic_clock(text):
    with pytest.raises(ValueError):m.clock_policy(text)


def test_common_semantic_driver_and_dual_output_tie():
    a=m.interface(*library('a'));b=m.interface(*library('b'))
    assert a['driver']['master']=='abuf' and b['driver']['master']=='bbuf'
    assert a['driver']['role']==b['driver']['role']
    assert a['driver']['strengthPolicy']==b['driver']['strengthPolicy']
    assert a['ties']=={'0':{'master':'atie','output':'LO'},'1':{'master':'atie','output':'HI'}}
    assert a['latches']['N']['master']=='alatch'
    assert 'sky130' not in m.latch_map(a)
    assert 'module $_DLATCH_N_' in m.latch_map(a)


def test_min_area_driver_tiebreak_and_dont_use():
    lib,lef=library()
    pins=[('A','input',None),('Y','output','(A)')]
    lib=lib[:-2]+cell('small',pins,1)+cell('ignored',pins,.1,'dont_use : true;')+'}\n'
    lef+=macro('small',pins)+macro('ignored',pins)
    v=m.interface(lib,lef)
    assert v['driver']['master']=='small'
    assert v['excluded']['ignored']=='selected Liberty dont_use'
    assert 'ignored' not in v['masters']


def test_physical_support_and_nested_test_pins_are_not_logical():
    lib,lef=library()
    lib=lib[:-2]+cell('fill',[],1)+'}\n'
    lef+=macro('fill',[])
    lib=lib.replace('area : 2;', 'area : 2; test_cell () { pin (A) { direction : input; } }')
    v=m.interface(lib,lef)
    assert 'fill' in v['excluded'] and 'fill' not in v['masters']
    assert v['masters']['rbuf']=={'A':'input','Y':'output'}


@pytest.mark.parametrize('change', ['direction','missing','extra','duplicate','no_driver','no_ties','unsupported_latch'])
def test_interface_rejections(change):
    lib,lef=library()
    if change=='direction':lef=lef.replace('DIRECTION INPUT','DIRECTION OUTPUT',1)
    if change=='missing':lef=lef.replace('MACRO rbuf','MACRO other',1).replace('END rbuf','END other',1)
    if change=='extra':lef=lef.replace('END rbuf','PIN extra\nDIRECTION INPUT ;\nEND extra\nEND rbuf')
    if change=='duplicate':lib+=cell('rbuf',[('A','input',None),('Y','output','A')])
    if change=='no_driver':lib=lib.replace('function : "A"','function : "!A"')
    if change=='no_ties':lib=lib.replace('function : "1"','function : "A"')
    if change=='unsupported_latch':lib=lib.replace('enable : "!G";','enable : "!G"; clear : "D";')
    with pytest.raises(ValueError):m.interface(lib,lef)


def model():
    return {'modules':{'top':{'ports':{'clk':{'direction':'input','bits':[2]},'q':{'direction':'output','bits':[3]}},
        'cells':{'u':{'type':'rbuf','connections':{'A':[2],'Y':[3]},
                      'port_directions':{'A':'input','Y':'output'},'parameters':{}}}}}}


def test_mapped_signature_and_clock_preserved():
    v=model();r=m.validate_mapped(v,m.interface(*library()),'top',copy.deepcopy(v),{'source':'clk'})
    assert r['histogram']=={'rbuf':1} and r['logicalEquivalenceProved'] is False


@pytest.mark.parametrize('change',['unknown','primitive','parameter','wrong_pin','direction','port','clock','unknown_bit'])
def test_actual_output_fail_closed(change):
    v=model();original=copy.deepcopy(v);c=v['modules']['top']['cells']['u'];clock={'source':'clk'}
    if change=='unknown':c['type']='undeclared_hd_fallback'
    if change=='primitive':c['type']='$and'
    if change=='parameter':c['parameters']={'X':1}
    if change=='wrong_pin':c['connections']['Z']=c['connections'].pop('Y')
    if change=='direction':c['port_directions']['Y']='input'
    if change=='port':v['modules']['top']['ports']['q']['bits']=[3,4]
    if change=='clock':clock={'source':'q'}
    if change=='unknown_bit':c['connections']['A']=['x']
    with pytest.raises(ValueError):m.validate_mapped(v,m.interface(*library()),'top',original,clock)


@pytest.mark.parametrize('output', ['HI','LO'])
def test_hilomap_uses_authenticated_one_output_subset(output):
    v=model();original=copy.deepcopy(v);c=v['modules']['top']['cells']['u']
    c.update(type='rtie',connections={output:[3]},port_directions={output:'output'})
    got=m.validate_mapped(v,m.interface(*library()),'top',original,{'source':'clk'})
    assert got['unusedDeclaredOutputs']=={'u':sorted({'HI','LO'}-{output})}


def test_general_declared_output_may_float():
    v=model();original=copy.deepcopy(v);c=v['modules']['top']['cells']['u']
    c['connections'].pop('Y');c['port_directions'].pop('Y')
    got=m.validate_mapped(v,m.interface(*library()),'top',original,{'source':'clk'})
    assert got['unusedDeclaredOutputs']=={'u':['Y']}


@pytest.mark.parametrize('change',['input','inout','unknown','empty_tie','tie_direction','extra_direction','nonconstant_tie'])
def test_partial_outputs_do_not_relax_required_pins_or_roles(change):
    v=model();original=copy.deepcopy(v);c=v['modules']['top']['cells']['u']
    spec=m.interface(*library())
    if change in ('input','inout'):
        c['connections'].pop('A');c['port_directions'].pop('A')
        if change=='inout':spec['masters']['rbuf']['A']='inout'
    if change=='unknown':c['connections']['Z']=[3];c['port_directions']['Z']='output'
    if change in ('empty_tie','tie_direction','extra_direction','nonconstant_tie'):
        c.update(type='rtie',connections={'HI':[3]},port_directions={'HI':'output'})
        if change=='empty_tie':c.update(connections={},port_directions={})
        if change=='tie_direction':c['port_directions']['HI']='input'
        if change=='extra_direction':c['port_directions']['LO']='output'
        if change=='nonconstant_tie':
            spec['masters']['rtie']['OTHER']='output'
            c.update(connections={'OTHER':[3]},port_directions={'OTHER':'output'})
    with pytest.raises(ValueError):m.validate_mapped(v,spec,'top',original,{'source':'clk'})


def test_render_locks_branch_sources_roles_period_and_no_checkpoint(tmp_path):
    r=request(tmp_path);root=tmp_path/'native/reference'
    v=m.render_config(r,'reference',root,root/'config.mk')
    assert 'ABC_CLOCK_PERIOD_IN_PS=100000' in v['argv']
    assert 'ABC_LOAD_IN_FF=5' in v['argv']
    assert 'TIEHI_CELL_AND_PORT=rtie HI' in v['argv']
    assert 'TIELO_CELL_AND_PORT=rtie LO' in v['argv']
    assert 'SYNTH_CHECKPOINT=' in v['argv'] and 'SYNTH_NETLIST_FILES=' in v['argv']
    assert 'SWAP_ARITH_OPERATORS=' in v['argv']
    assert 'SYNTH_WRAPPED_OPERATORS=' in v['argv']
    assert 'yosys scratchpad -set abc.exe /usr/bin/abc' in v['wrapper']
    preamble=v['wrapper'].split('source {',1)[0]
    assert all(line.startswith('yosys ') for line in preamble.splitlines())
    assert preamble.index('yosys proc\n') < preamble.index('yosys write_json ')
    assert preamble.index('yosys write_json ') < preamble.index('yosys design -reset')
    assert v['target'].endswith('1_2_yosys.v')
    assert 'elaborated.json' in v['wrapper'] and 'hierarchy -check' in v['wrapper']
    assert 'OpenROAD' not in ' '.join(v['argv'])


def test_exact_stage_input_rejects_historical_checkpoint_and_foreign_path(tmp_path, monkeypatch):
    stage=tmp_path/'00-rtl-map';stage.mkdir()
    value={'schemaVersion':'x','run':{'path':'/run.json','sha256':'0'*64},
           'runId':'id','recipe':{'path':'/recipe.json','sha256':'1'*64},
           'commonLockSha256':'2'*64,'stage':'rtl-map','predecessor':None}
    monkeypatch.setattr(m.flow,'context',lambda x:({'runId':'id'}, {}, tmp_path))
    monkeypatch.setattr(m.flow,'identity',lambda *a:dict(value))
    r=ref(stage/'stage-input.json',json.dumps(value))
    assert m.context(r)[3]==stage
    for key in ('checkpoint','status','predecessor'):
        bad=dict(value);bad[key]={'path':'/historical.odb','sha256':'0'*64}
        r=ref(stage/'stage-input.json',json.dumps(bad))
        with pytest.raises(ValueError):m.context(r)
    r=ref(tmp_path/'foreign.json',json.dumps(value))
    with pytest.raises(ValueError):m.context(r)


def test_prepare_no_launch_recheck_and_exclusive_ownership(tmp_path, monkeypatch):
    r=request(tmp_path);r.update(nativeRoot=str(tmp_path/'00-rtl-map/native'),intent={'path':'/stage-input.json','sha256':'a'*64})
    (tmp_path/'00-rtl-map').mkdir()
    monkeypatch.setattr(m,'derived',lambda x:copy.deepcopy(r))
    # No EDA imports or launch occurs in prepare.
    out=m.prepare(r['intent'],tmp_path/'00-rtl-map/prepared')
    assert m.recheck(out)['rendered']['reference']['target'].endswith('1_2_yosys.v')
    with pytest.raises(FileExistsError):m.prepare(r['intent'],tmp_path/'00-rtl-map/prepared')
    tampered=m.read(out);tampered['rendered']['reference']['argv'].append('SYNTH_CHECKPOINT=/old.odb')
    Path(out['path']).write_text(json.dumps(tampered))
    with pytest.raises(ValueError):m.recheck(m.ref(out['path']))


def test_toolchain_exact_manifest_and_source_contract(tmp_path):
    root=tmp_path/'flow';inventory={}
    for name in m.REQUIRED_FLOW:
        r=ref(root/name,'export ABC_LOAD_IN_FF = 5\n' if name.endswith('config.mk') else 'kernel')
        inventory[name]=r['sha256']
    binary=ref(tmp_path/'tool','binary')
    v=dict(schemaVersion='acg.fresh-mapping-toolchain.v1',flowRoot=str(root),
           flowInventory=inventory,runtimeRefs=[binary],abcLoadSource=m.ref(root/'platforms/sky130hd/config.mk'),
           **{k:binary for k in ('make','yosys','abc','python','openroad')})
    tool=ref(tmp_path/'toolchain.json',json.dumps(v))
    assert m.toolchain(tool)==v
    for change in ('extra','missing_source','path_escape','load'):
        bad=copy.deepcopy(v)
        if change=='extra':bad['checkpoint']=binary
        if change=='missing_source':bad['flowInventory'].pop('scripts/synth.tcl')
        if change=='path_escape':bad['flowInventory']['../bad']='0'*64
        if change=='load':bad['abcLoadSource']=binary
        with pytest.raises(ValueError):m.toolchain(ref(tmp_path/'bad.json',json.dumps(bad)))



def test_fixed_tiny_profile_no_caller_budget_override(tmp_path):
    p=ref(tmp_path/'tiny.v',m.TINY_RTL)
    assert m.execution_profile({'top':'fresh_mapping_tiny','rtl':[p]})==('tiny-kernel-map',m.TINY_BOUNDS)
    Path(p['path']).write_text(m.TINY_RTL+'// changed')
    with pytest.raises(ValueError):m.execution_profile({'top':'fresh_mapping_tiny','rtl':[m.ref(p['path'])]})
    assert m.execution_profile({'top':'real_top'})==('paired-rtl-map',m.BOUNDS)


def completed(tmp_path, monkeypatch, fail=False, mutate=False):
    r=request(tmp_path);native=tmp_path/'native'
    r.update(nativeRoot=str(native),bounds=m.TINY_BOUNDS,executionProfile='paired-rtl-map',
        run={'path':'/run.json','sha256':'a'*64},runId='fresh-id',
        recipe={'path':'/recipe.json','sha256':'b'*64},commonLockSha256='c'*64,
        toolchain=dict(r['toolchain'],flowRoot=str(tmp_path/'flow'),flowInventory={}))
    r['rendered']={b:m.render_config(r,b,native/b,native/b/'config.mk') for b in m.proof.BRANCHES}
    rr=ref(tmp_path/'request.json',json.dumps(r))
    lr=ref(tmp_path/'lease.json',json.dumps(dict(schemaVersion='acg.fresh-mapping-allocation.v1',
        task=r['executionProfile'],request=rr,output=str(native),bounds=r['bounds'],threads=1,cpu=18)))
    monkeypatch.setattr(m,'recheck',lambda x:m.read(x))
    monkeypatch.setattr(m.os,'sched_getaffinity',lambda pid:{18})
    calls=[]
    def launch(rendered,log,seconds,process,cpu):
        calls.append(log)
        root=Path(log).parent
        Path(log).write_text('actual mock native output\n')
        process.update(pid=123456,pgid=123456,argv=rendered['argv'],
            environment=rendered['environment'],cpu=cpu,launchAffinity=[cpu],
            exitCode=0,groupAbsent=True,liveMembers=[],elapsedSeconds=.1,cleanupSeconds=.01)
        if fail:raise RuntimeError('native failed')
        (root/'results').mkdir();(root/'objects').mkdir()
        for name in ('mapped.json','elaborated.json'):(root/'results'/name).write_text(json.dumps(model()))
        (root/'results/1_2_yosys.v').write_text('module top; endmodule\n')
        (root/'results/1_1_yosys_canonicalize.rtlil').write_text('canonical')
        (root/'objects/abc.constr').write_text('set_driving_cell rbuf\nset_load 5\n')
        if mutate:
            bad=m.read(rr);bad['clock']['periodPs']=1
            Path(rr['path']).write_text(json.dumps(bad))
    monkeypatch.setattr(m,'run_native',launch)
    receipt=m.execute(rr,lr,native)
    return rr,lr,receipt,calls


def test_mock_lifecycle_serial_seals_and_replay(tmp_path,monkeypatch):
    rr,lr,out,calls=completed(tmp_path,monkeypatch)
    effective,branches=m.verify(rr,out)
    assert len(calls)==2 and set(branches)=={'reference','treatment'}
    assert all(m.read(v['seal'])['status']=='FRESH_MAPPED_DIAGNOSTIC_ONLY' for v in branches.values())
    assert m.read(out)['inputsUnchanged'] is True
    with pytest.raises(FileExistsError):m.execute(rr,lr,effective['nativeRoot'])


@pytest.mark.parametrize('change',['argv','environment','exit','cleanup','lease','log','mapped','seal','elapsed','ports'])
def test_verifier_rejects_forged_or_changed_receipts(tmp_path,monkeypatch,change):
    rr,lr,out,_=completed(tmp_path,monkeypatch)
    value=m.read(out);entry=value['branches']['reference']
    if change=='argv':entry['process']['argv'].append('SYNTH_CHECKPOINT=old')
    if change=='environment':entry['process']['environment']['HOME']='/uncontrolled'
    if change=='exit':entry['process']['exitCode']=1
    if change=='cleanup':entry['process']['liveMembers']=[123]
    if change=='lease':
        v=m.read(lr);v['cpu']=19;Path(lr['path']).write_text(json.dumps(v))
    if change=='log':Path(entry['log']['path']).write_text('rewritten log')
    if change=='mapped':Path(entry['mappedJson']['path']).write_text('{}')
    if change=='seal':Path(entry['seal']['path']).write_text('{}')
    if change=='elapsed':entry['process']['elapsedSeconds']=None
    if change=='ports':entry['validation']['portSignature']['q']['width']=99
    Path(out['path']).write_text(json.dumps(value))
    with pytest.raises(ValueError):m.verify(rr,m.ref(out['path']))


def test_failure_stop_and_changed_inputs_never_paired_pass(tmp_path,monkeypatch):
    rr,lr,out,calls=completed(tmp_path,monkeypatch,fail=True)
    assert len(calls)==1 and m.read(out)['status']=='FAILED'
    with pytest.raises(ValueError):m.verify(rr,out)


def test_final_input_rehash_failure_changes_status(tmp_path,monkeypatch):
    _,_,out,calls=completed(tmp_path,monkeypatch,mutate=True)
    assert len(calls)==1 and m.read(out)['status']=='FAILED'
    assert m.read(out)['inputsUnchanged'] is False


def test_lease_exact_task_bounds_and_actual_cpu(tmp_path,monkeypatch):
    r=request(tmp_path);r.update(executionProfile='tiny-kernel-map',bounds=m.TINY_BOUNDS)
    rr=ref(tmp_path/'req.json',json.dumps(r))
    v=dict(schemaVersion='acg.fresh-mapping-allocation.v1',task='tiny-kernel-map',
           request=rr,output=str(tmp_path/'native'),bounds=m.TINY_BOUNDS,threads=1,cpu=18)
    lr=ref(tmp_path/'lease.json',json.dumps(v))
    monkeypatch.setattr(m.os,'sched_getaffinity',lambda pid:{18,19})
    with pytest.raises(ValueError):m.validate_lease(rr,r,lr,tmp_path/'native',live=True)
    for key,new in (('task','old-task'),('output','/historical'),('threads',2),('bounds',m.BOUNDS)):
        bad=copy.deepcopy(v);bad[key]=new
        with pytest.raises(ValueError):m.validate_lease(rr,r,ref(tmp_path/'bad.json',json.dumps(bad)),tmp_path/'native')



@pytest.mark.parametrize('window',['spawn','cleanup'])
def test_deadline_delivery_waits_for_child_registration_and_cleanup(tmp_path,monkeypatch,window):
    import os, signal, subprocess, sys
    rendered=dict(argv=[sys.executable,'-c','import time; time.sleep(.1)'],
                  environment={'PATH':'/usr/bin:/bin','LC_ALL':'C'})
    original_popen=subprocess.Popen;original_killpg=os.killpg
    monkeypatch.setattr(m.os,'sched_getaffinity',lambda pid:{18})
    fired=[]
    def expire(sig,frame):
        fired.append(True)
        raise TimeoutError('test inclusive deadline')
    previous=signal.signal(signal.SIGALRM,expire)
    def spawn(*a,**k):
        child=original_popen(*a,**k)
        if window=='spawn':os.kill(os.getpid(),signal.SIGALRM)
        return child
    def killpg(pid,sig):
        if window=='cleanup' and not fired:
            os.kill(os.getpid(),signal.SIGALRM)
        return original_killpg(pid,sig)
    monkeypatch.setattr(m.subprocess,'Popen',spawn)
    monkeypatch.setattr(m.os,'killpg',killpg)
    process={}
    try:
        with pytest.raises(TimeoutError):
            m.run_native(rendered,tmp_path/'child.log',2,process,18)
        assert process['pid']>0 and process['groupAbsent'] and not process['liveMembers']
        assert m.group_members(process['pgid'])==[]
        assert fired and signal.getsignal(signal.SIGALRM) is expire
    finally:
        signal.signal(signal.SIGALRM,previous)



def frontend_fixture(tmp_path):
    root=tmp_path/'flow'; source=tmp_path/'ibex_sv'
    rtl=[ref(source/('ibex_%02d.sv'%i),'module m%d; endmodule'%i) for i in range(20)]
    rtl+=[ref(source/'syn/rtl/prim_clock_gating.v','module prim_clock_gating; endmodule')]
    include=source/'vendor/lowrisc_ip/prim/rtl'
    inc=[ref(include/'prim_assert.sv','`ifdef SYNTHESIS\n`include "prim_assert_dummy_macros.svh"\n`endif'),
         ref(include/'prim_assert_dummy_macros.svh','// dummy')]
    config=ref(root/'designs/sky130hd/ibex/config.mk',
        'export SYNTH_HDL_FRONTEND = slang\nexport DESIGN_NAME = ibex_core\n'
        'export VERILOG_FILES = $(sort $(wildcard $(DESIGN_HOME)/src/ibex_sv/*.sv)) \\\n'
        ' $(DESIGN_HOME)/src/ibex_sv/syn/rtl/prim_clock_gating.v\n'
        'export VERILOG_INCLUDE_DIRS = $(DESIGN_HOME)/src/ibex_sv/vendor/lowrisc_ip/prim/rtl/\n')
    preamble=ref(root/'scripts/synth_preamble.tcl',
        '-D SYNTHESIS --keep-hierarchy --compat=vcs --ignore-assertions --top\nyosys read_slang {*}$slang_args\n')
    manifest=ref(tmp_path/'sources.json',json.dumps(dict(schemaVersion='acg.ibex-source-candidate.v1',
        sourceConfigFrontend='slang',top='ibex_core',rtl=rtl,includeDirectory=str(include),
        includeFiles=inc,sourceConfig=config)))
    descriptor=ref(tmp_path/'frontend.json',json.dumps(dict(schemaVersion='acg.fresh-synthesis-frontend.v1',
        frontend='slang',sourceManifest=manifest,preambleSource=preamble,defines=['SYNTHESIS'])))
    return dict(top='ibex_core',rtl=rtl),dict(frontend=descriptor,flowRoot=str(root),
        flowInventory={'scripts/synth_preamble.tcl':preamble['sha256']})


def test_source_bound_slang_policy_and_branch_common_render(tmp_path):
    common,tools=frontend_fixture(tmp_path)
    policy=m.frontend_policy(common,tools)
    assert policy['frontend']=='slang' and policy['defines']==['SYNTHESIS']
    assert policy['includeDirectories']==[str(tmp_path/'ibex_sv/vendor/lowrisc_ip/prim/rtl')]
    r=request(tmp_path/'render');r['frontend']=policy
    for branch in m.proof.BRANCHES:
        rendered=m.render_config(r,branch,tmp_path/branch,tmp_path/branch/'config.mk')
        assert 'SYNTH_HDL_FRONTEND := slang' in rendered['config']
        assert 'VERILOG_INCLUDE_DIRS := '+policy['includeDirectories'][0] in rendered['config']
        assert 'CLKGATE_MAP_FILE := \n' in rendered['config']
        assert 'SYNTH_SLANG_ARGS := \n' in rendered['config']


@pytest.mark.parametrize('change',['order','top','include_extra','include_changed','rtl_extra','define','frontend','preamble','config'])
def test_slang_frontend_rejects_source_or_option_drift(tmp_path,change):
    common,tools=frontend_fixture(tmp_path)
    desc=json.loads(Path(tools['frontend']['path']).read_text())
    if change=='order':common['rtl']=list(reversed(common['rtl']))
    elif change=='top':common['top']='foreign'
    elif change=='include_extra':(tmp_path/'ibex_sv/vendor/lowrisc_ip/prim/rtl/foreign.svh').write_text('x')
    elif change=='include_changed':(tmp_path/'ibex_sv/vendor/lowrisc_ip/prim/rtl/prim_assert.sv').write_text('x')
    elif change=='rtl_extra':(tmp_path/'ibex_sv/extra.sv').write_text('x')
    elif change in ('define','frontend'):
        desc['defines' if change=='define' else 'frontend']=['UVM'] if change=='define' else 'verific'
        Path(tools['frontend']['path']).write_text(json.dumps(desc));tools['frontend']=m.ref(tools['frontend']['path'])
    elif change=='preamble':(tmp_path/'flow/scripts/synth_preamble.tcl').write_text('x')
    elif change=='config':(tmp_path/'flow/designs/sky130hd/ibex/config.mk').write_text('x')
    with pytest.raises((ValueError,FileNotFoundError)):m.frontend_policy(common,tools)


def test_ibex_never_falls_back_to_empty_frontend():
    with pytest.raises(ValueError,match='explicit source-bound slang'):
        m.frontend_policy({'top':'ibex_core'}, {})
    assert m.frontend_policy({'top':'fresh_mapping_tiny'}, {})['frontend']==''


def test_render_disables_bytecode_in_sanitized_environment(tmp_path, monkeypatch):
    monkeypatch.setenv('PYTHONDONTWRITEBYTECODE','0')
    r=request(tmp_path)
    for branch in m.proof.BRANCHES:
        root=tmp_path/'native'/branch
        rendered=m.render_config(r,branch,root,root/'config.mk')
        assert rendered['environment']['PYTHONDONTWRITEBYTECODE']=='1'
        assert rendered['environment']['PYTHONNOUSERSITE']=='1'
        assert rendered['environment']['OMP_NUM_THREADS']=='1'
