import copy
import math
import pytest
import common_prects_data_repair_v1 as r


def inst(master='INV', fixed=False):
    return dict(master=master, fixed=fixed, bbox=[0,0,10,10], orient='R0',
                status='LOCKED' if fixed else 'PLACED', pg={'VDD':dict(type='POWER',net='VDD')})


def term(net, direction):
    return dict(net=net, direction=direction, type='SIGNAL')


def fixture():
    return dict(instances={'u':inst(), 'v':inst(), 'tap':inst('TAP',True)},
        terminals={'I:u/Y':term('n','OUTPUT'), 'I:v/A':term('n','INPUT'),
                   'B:a':term('p','INPUT'), 'I:u/A':term('p','INPUT'),
                   'I:v/Y':term('o','OUTPUT'), 'B:o':term('o','OUTPUT')})


def buffered():
    a=fixture(); b=copy.deepcopy(a)
    b['instances']['b']=inst('BUF')
    b['terminals']['I:v/A']['net']='nn'
    b['terminals'].update({'I:b/A':term('n','INPUT'), 'I:b/Y':term('nn','OUTPUT')})
    return a,b


def audit(a,b):
    return r.audit_topology(a,b,'BUF','Y',{'INV','BUF'})


def test_buffered_partition_positive():
    a,b=buffered(); out=audit(a,b)
    assert out['insertedBuffers']==1 and out['fixedInstances']==1
    assert out['eligibleForPpa'] is False


def test_unchanged_positive():
    a=fixture(); assert audit(a,copy.deepcopy(a))['insertedBuffers']==0


@pytest.mark.parametrize('change', ['remove','master','tapmove','tappg','tapstatus',
    'foreign','split','merge','reverse','direction','floating','extra_pin'])
def test_adversarial_topology(change):
    a,b=buffered()
    if change=='remove': b['instances'].pop('v')
    elif change=='master': b['instances']['u']['master']='BUF'
    elif change=='tapmove': b['instances']['tap']['bbox'][0]=1
    elif change=='tappg': b['instances']['tap']['pg']['VDD']['net']='VSS'
    elif change=='tapstatus': b['instances']['tap']['status']='PLACED'
    elif change=='foreign': b['instances']['b']['master']='HD_LARGE_BUF'
    elif change=='split': b['terminals']['I:v/A']['net']='disconnected'
    elif change=='merge': b['terminals']['I:u/A']['net']='nn'
    elif change=='reverse':
        b['terminals']['I:b/A']['net']='nn';b['terminals']['I:b/Y']['net']='n'
    elif change=='direction': b['terminals']['I:b/Y']['direction']='INPUT'
    elif change=='floating': b['terminals']['I:b/A']['net']=None
    elif change=='extra_pin': b['terminals']['I:b/Z']=term('n','INPUT')
    with pytest.raises(ValueError): audit(a,b)


def test_floating_original_not_silently_joined():
    a=fixture();a['terminals']['B:x']=term(None,'OUTPUT')
    b=copy.deepcopy(a);b['terminals']['B:x']['net']='n'
    with pytest.raises(ValueError): audit(a,b)


def test_unanchored_buffer_rejected():
    a,b=buffered();b['instances']['z']=inst('BUF')
    b['terminals'].update({'I:z/A':term('zz','INPUT'),'I:z/Y':term('zzz','OUTPUT')})
    with pytest.raises(ValueError):audit(a,b)


AXES=dict(inputSlewNs=[.012,.25],outputLoadF=[3e-15,100e-15])


@pytest.mark.parametrize('slew,load,fanout',[(None,4e-14,1),(.1,None,1),
    (float('nan'),4e-14,1),(.1,float('inf'),1),(0,4e-14,1),(.1,0,1),(.1,4e-14,None)])
def test_missing_not_zero_qualified(slew,load,fanout):
    assert r.coordinate_status(slew,load,fanout,AXES)['status']=='UNAVAILABLE'


def test_initial_high_fanout_is_search_only():
    x=r.coordinate_status(.1,4.717e-12,392,AXES)
    assert x['status']=='MODELED_COORDINATE_OUTSIDE_DOMAIN'
    assert x['projectTargetViolations']['capacitance']
    assert x['projectTargetViolations']['fanout']
    assert not x['measuredAncestryProven']


def test_in_domain_distinct_from_project_target():
    x=r.coordinate_status(.2,80e-15,21,AXES)
    assert x['status']=='MODELED_COORDINATE_IN_DOMAIN'
    assert all(x['projectTargetViolations'].values())


def test_tcl_units_whitelist_and_action_order():
    text=r.render_action('cell (INV) {}\ncell (BUF) {}\ncell (UNSELECTED) {}\n',['INV','BUF'])
    assert 'set_dont_use' in text and '{UNSELECTED}' in text
    wanted=['ACG_REPAIR_BEFORE_RC','set_max_transition 0.1','set_max_capacitance 0.04',
            'set_max_fanout 20','estimate_parasitics -placement','repair_design -verbose',
            'detailed_placement -use_diamond_legalizer -max_displacement {516 272}','check_placement -verbose',
            'ACG_REPAIR_AFTER_RC']
    positions=[text.index(x) for x in wanted]
    assert positions==sorted(positions)
    assert '-pre_placement' not in text and 'set_propagated_clock' not in text
    assert r.POLICY['publishPpa'] is False


def test_hash_change_fails(tmp_path):
    p=tmp_path/'x';p.write_text('original');x=r.ref(p);p.write_text('changed')
    with pytest.raises(ValueError):r.checked(x)


def write_ref(path, obj):
    import json
    path.write_text(json.dumps(obj) if not isinstance(obj,str) else obj)
    return r.ref(path)


def model_fixture(tmp_path):
    header = 'library (toy) {\ntime_unit : "1ns";\ncapacitive_load_unit (1,pf);\n'
    for key,n in dict(input_threshold_pct_rise=50,input_threshold_pct_fall=50,
        output_threshold_pct_rise=50,output_threshold_pct_fall=50,
        slew_lower_threshold_pct_rise=20,slew_lower_threshold_pct_fall=20,
        slew_upper_threshold_pct_rise=80,slew_upper_threshold_pct_fall=80).items():
        header += key+' : '+str(n)+';\n'
    old = header+'cell (INV) {\n pin (Y) { function : "!A"; }\n /* preserve bytes */\n}\n'
    model = header+'lu_table_template (drive) { variable_1 : input_net_transition; }\n'
    for name in ('reset','set'):
        old += 'cell (research_composed_dff_'+name+') {\npin (Q) { function : "IQ"; }\n}\n'
        model += 'cell (research_composed_dff_'+name+') {\npin (Q) { function : "IQ"; timing () { cell_rise (drive) { values ("1"); } } }\n}\n'
    original=write_ref(tmp_path/'old.lib',old+'}\n')
    model_ref=write_ref(tmp_path/'model.lib',model+'}\n')
    replay=write_ref(tmp_path/'replay.json',dict(status='test_fixture_not_evidence'))
    qualification=write_ref(tmp_path/'qual.json',dict(status='INDEPENDENT_REFERENCE_5_PERCENT_PASS',
        referenceDenominator='absolute independent value',v3ReplaySha256=replay['sha256']))
    descriptor=write_ref(tmp_path/'descriptor.json',dict(status='STRUCTURAL_DRIVE_DIAGNOSTIC_ONLY',
        eligibleForFlow=False,model=model_ref,qualification=qualification,replay=replay,
        axes=dict(inputSlewPs=[12,250],outputLoadF=[3e-15,1e-13],
          inputSlewThresholdsPercent=[20,80],outputSlewThresholdsPercent=[20,80],delayThresholdPercent=50)))
    return original,descriptor


def test_exact_model_assembly(tmp_path):
    from support_role_resolver import lib_groups
    original,d=model_fixture(tmp_path)
    selected=r.assemble_model_library(original,d,tmp_path/'selected.lib')
    result=r.validate_model(d,selected,original)
    assert result['eligibleForPpa'] is False
    old=r.checked(original).read_text();new=r.checked(selected).read_text()
    assert lib_groups(old,'cell')['INV']==lib_groups(new,'cell')['INV']
    assert '/* preserve bytes */' in new
    assert r.ref(original['path'])==original


@pytest.mark.parametrize('change',['foreign_cell','alter_nonff','wrong_time','wrong_cap',
    'wrong_slew','wrong_axis','bad_qualification','wrong_replay','changed_model','template_collision'])
def test_model_assembly_rejects_changes(tmp_path,change):
    import json
    original,d=model_fixture(tmp_path)
    obj=json.loads(r.checked(d).read_text())
    if change=='foreign_cell':
        path=r.checked(obj['model']);path.write_text(path.read_text().replace('cell (research_composed_dff_set)','cell (foreign)'))
        obj['model']=r.ref(path)
    elif change in ('wrong_time','wrong_cap','wrong_slew'):
        path=r.checked(obj['model']);text=path.read_text()
        before,after={'wrong_time':('"1ns"','"1ps"'),'wrong_cap':('(1,pf)','(1,ff)'),
            'wrong_slew':('slew_lower_threshold_pct_rise : 20','slew_lower_threshold_pct_rise : 10')}[change]
        path.write_text(text.replace(before,after));obj['model']=r.ref(path)
    elif change=='wrong_axis':obj['axes']['inputSlewPs']=[12,500]
    elif change in ('bad_qualification','wrong_replay'):
        p=r.checked(obj['qualification']);q=json.loads(p.read_text())
        q['status' if change=='bad_qualification' else 'v3ReplaySha256']='INVALID'
        p.write_text(json.dumps(q));obj['qualification']=r.ref(p)
    elif change=='changed_model':
        p=r.checked(obj['model']);p.write_text(p.read_text()+'\n')
    elif change=='template_collision':
        p=r.checked(original);p.write_text(p.read_text().replace('cell (INV)',
            'lu_table_template (drive) { variable_1 : total_output_net_capacitance; }\ncell (INV)'));original=r.ref(p)
    if change=='alter_nonff':
        selected=r.assemble_model_library(original,d,tmp_path/'selected.lib')
        p=r.checked(selected);p.write_text(p.read_text().replace('function : "!A"','function : "A"'))
        with pytest.raises(ValueError):r.validate_model(d,r.ref(p),original)
        return
    d=write_ref(tmp_path/'descriptor.json',obj)
    with pytest.raises(ValueError):r.assemble_model_library(original,d,tmp_path/'bad.lib')


def lease_fixture(tmp_path):
    item=write_ref(tmp_path/'request.json',{})
    out=tmp_path/'actual'
    lease=dict(schemaVersion='acg.scheduler.allocation.v1',task='common-prects-data-repair-v1',
        plan=item,planSha256=item['sha256'],output=str(out),threads=1,serialCalls=2,
        nativeSecondsPerCall=600,cleanupSecondsPerCall=3,wallSeconds=1210,maxSeconds=1210,
        noRetry=True,cpu=14)
    return item,out,lease


def test_lease_exact_positive(tmp_path):
    item,out,lease=lease_fixture(tmp_path)
    assert r.verify_lease(item,write_ref(tmp_path/'lease.json',lease),out,{14})==lease


@pytest.mark.parametrize('key,value',[('task','other'),('output','/tmp/other'),
    ('threads',2),('serialCalls',1),('nativeSecondsPerCall',601),('cleanupSecondsPerCall',4),
    ('wallSeconds',1300),('maxSeconds',1300),('noRetry',False),('cpu',True),('planSha256','bad')])
def test_lease_scope_mutations(tmp_path,key,value):
    item,out,lease=lease_fixture(tmp_path);lease[key]=value
    with pytest.raises(ValueError):r.verify_lease(item,write_ref(tmp_path/'lease.json',lease),out,{14})


def test_lease_affinity_must_be_actual_singleton(tmp_path):
    item,out,lease=lease_fixture(tmp_path);bound=write_ref(tmp_path/'lease.json',lease)
    for affinity in ({14,15},{15},set()):
        with pytest.raises(ValueError):r.verify_lease(item,bound,out,affinity)



def test_restore_normalizes_before_sdc_rc(tmp_path):
    sdc=write_ref(tmp_path/'shared.sdc','create_clock -period 100 [get_ports clk_i]\n')
    rc=write_ref(tmp_path/'setRC.tcl','# exact common RC\n')
    req=dict(branches={'reference':dict(manifest=dict(renderedSdc=sdc))},setRC=rc)
    text=r.render_restore(req,'reference')
    assert text.index('set_cmd_units') < text.index('read_sdc') < text.index('source')
    assert text.index('source') < text.index('ACG_COMMON_AFTER_SOURCE_RC')
    assert 'unset_propagated_clock [all_clocks]' in text
    assert not any(line.startswith('set_propagated_clock ') for line in text.splitlines())
    assert 'set_clock_transition 0.1 [all_clocks]' in text


@pytest.mark.parametrize('key,value',[('threads',True),('serialCalls',2.0),('noRetry',1)])
def test_lease_numeric_boolean_aliases_rejected(tmp_path,key,value):
    item,out,lease=lease_fixture(tmp_path);lease[key]=value
    with pytest.raises(ValueError):r.verify_lease(item,write_ref(tmp_path/'lease.json',lease),out,{14})


def manifest_fixture(tmp_path):
    import scoped_async_runtime_v1 as scoped
    from pathlib import Path
    helpers=[r.ref(Path(scoped.__file__).resolve().parent/name) for name in scoped.HELPERS]
    policy=dict(helpers=helpers,sourceMapping=dict(path='/not-an-authority',sha256='test-only'),
        policy=dict(mode='scoped-normal-test'))
    original_ref=write_ref(tmp_path/'original-policy.json',policy)
    prior=dict(manifest=dict(activity=dict(kind='scoped-async-inactive-v1',policy=original_ref),
        closureAudit=dict(customLibertyFiles=[dict(path='/old.lib',sha256='old')]),
        selectedLibertySha256='old',renderedSdc=dict(path='/base.sdc',sha256='base'),branch='treatment'))
    execution_ref=write_ref(tmp_path/'execution-policy.json',policy)
    branch=copy.deepcopy(prior)
    branch['library']=dict(path='/new.lib',sha256='new')
    branch['manifest']['closureAudit']['customLibertyFiles']=[branch['library']]
    branch['manifest']['selectedLibertySha256']='new'
    branch['manifest']['activity']['policy']=execution_ref
    semantic=copy.deepcopy(policy);semantic.pop('helpers')
    branch['snapshotRebind']=dict(schemaVersion='acg.scoped-helper-snapshot-rebind.v1',
        originalPolicy=original_ref,executionPolicy=execution_ref,semanticDigest=scoped.digest(semantic),
        sourceHelpers=helpers,executionHelpers=helpers,byteIdenticalHelpers=True,scientificPolicyUnchanged=True)
    return prior,branch


def test_manifest_only_declared_rebind(tmp_path):
    prior,branch=manifest_fixture(tmp_path)
    r.verify_manifest_binding(prior,branch)


@pytest.mark.parametrize('mutation',['sdc','policy','library','semantic_digest','helper','claim'])
def test_manifest_changes_fail_closed(tmp_path,mutation):
    prior,b=manifest_fixture(tmp_path)
    if mutation=='sdc':b['manifest']['renderedSdc']['sha256']='changed'
    elif mutation=='policy':b['manifest']['activity']['kind']='global'
    elif mutation=='library':b['manifest']['closureAudit']['customLibertyFiles'][0]['sha256']='other'
    elif mutation=='semantic_digest':b['snapshotRebind']['semanticDigest']='changed'
    elif mutation=='helper':b['snapshotRebind']['executionHelpers']=list(reversed(b['snapshotRebind']['executionHelpers']))
    elif mutation=='claim':b['snapshotRebind']['scientificPolicyUnchanged']=False
    with pytest.raises(ValueError):r.verify_manifest_binding(prior,b)


def test_native_failure_stops_second_branch_and_retains_process(tmp_path,monkeypatch):
    import json
    import cts_checkpoint_v2 as cts
    request=write_ref(tmp_path/'request.json',dict(openroad=dict(path='/not-launched'),
        source=dict(path=r.__file__)))
    lease=write_ref(tmp_path/'lease.json',{})
    monkeypatch.setattr(r,'verify_lease',lambda *args:None)
    monkeypatch.setattr(r,'recheck_execution',lambda *args:None)
    calls=[]
    def fail(argv,log,timeout,process):
        calls.append(argv);process.update(groupAbsent=True,exitCode=1)
        log.write_text('retained synthetic failure\n')
        raise RuntimeError('synthetic native failure, no child launched')
    monkeypatch.setattr(cts,'run_native',fail)
    with pytest.raises(RuntimeError):r.execute(request,lease,tmp_path/'actual')
    receipt=json.loads((tmp_path/'actual/receipt.json').read_text())
    assert len(calls)==1 and set(receipt['branches'])=={'reference'}
    assert receipt['status']=='FAILED' and receipt['inputsUnchanged'] is True
    assert receipt['branches']['reference']['process']['groupAbsent'] is True
    assert receipt['eligibleForPpa'] is False


def test_final_input_rehash_failure_cannot_exit_success(tmp_path,monkeypatch):
    import json
    import cts_checkpoint_v2 as cts, common_eda_units_v1 as units
    import scoped_async_runtime_v1 as scoped, tap_scoped_activity_v1 as activity
    reserved=write_ref(tmp_path/'reservation.json',{})
    data=dict(openroad=dict(path='/not-launched'),source=dict(path=r.__file__),policyDigest='test',
        branches={b:dict(reservation=reserved,scopedReport={}) for b in ('reference','treatment')})
    request=write_ref(tmp_path/'request.json',data);lease=write_ref(tmp_path/'lease.json',{})
    monkeypatch.setattr(r,'verify_lease',lambda *a:None)
    checks=[]
    def recheck(*a):
        checks.append(1)
        if len(checks)==4:raise ValueError('synthetic source changed after both children')
    monkeypatch.setattr(r,'recheck_execution',recheck)
    monkeypatch.setattr(units,'verify',lambda *a:dict(finalWireRcSi=[]))
    monkeypatch.setattr(units,'compare',lambda *a:None)
    monkeypatch.setattr(scoped,'readback',lambda *a:{})
    monkeypatch.setattr(activity,'verify',lambda *a:{})
    def success(argv,log,timeout,process):
        work=__import__('pathlib').Path(argv[-1]);work.mkdir()
        write_ref(work/'result.json',dict(status='SCOPED_STRUCTURAL_REPAIR',branch=argv[-2],
            request=request,policyDigest='test',checkpoint={}))
        log.write_text('ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED\n');process['groupAbsent']=True
    monkeypatch.setattr(cts,'run_native',success)
    with pytest.raises(RuntimeError,match='final integrity'):r.execute(request,lease,tmp_path/'actual')
    receipt=json.loads((tmp_path/'actual/receipt.json').read_text())
    assert receipt['status']=='FAILED' and receipt['inputsUnchanged'] is False
