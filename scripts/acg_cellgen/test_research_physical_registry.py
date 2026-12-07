"""Host-only tests. No KLayout, DRC, LVS or simulator execution."""
import copy,json
from pathlib import Path
import pytest
import research_physical_registry as physical
import research_admission as admission
from test_research_admission import ref,write_fixture

def test_registry_not_candidate_pass_authority(tmp_path):
    cache=tmp_path/'cache.json';cache.write_text(json.dumps({'key':'a'*64,'pass':True}))
    registry=tmp_path/'registry.json';registry.write_text(json.dumps({'schemaVersion':'acg.platform-physical-registry.v1','records':[]}))
    with pytest.raises(physical.MissingPhysical,match='not registered'):physical.registered_unit(ref(registry),'a'*64)
    # A caller cannot replace the administrator-pinned inventory bytes.
    pinned=ref(registry);registry.write_text(json.dumps({'schemaVersion':'acg.platform-physical-registry.v1','records':[{'key':'a'*64,'witness':ref(cache)}]}))
    with pytest.raises(ValueError,match='changed'):physical.registered_unit(pinned,'a'*64)

def test_hash_key_binds_every_transitive_reference():
    original={'artifacts':{'gds':{'path':'/a','sha256':'0'*64}},'sources':[{'path':'/checker','sha256':'1'*64}],'tool':{'sha256':'2'*64}}
    for section in ('artifacts','sources','tool'):
        changed=copy.deepcopy(original);changed[section]={}
        assert physical.key_for(changed)!=physical.key_for(original)

def test_selected_master_coverage_is_not_latch_library_qualification():
    with pytest.raises(physical.MissingPhysical,match='not configured'):
        physical.selected_geometry({'kind':'registered-latch-physical.v1','packages':[]},{},'reference',['OTHER'],None)
    with pytest.raises(physical.MissingPhysical,match='coverage missing'):
        physical.selected_geometry({'kind':'registered-latch-physical.v1','packages':[]},{},'reference',['OTHER'],{'path':'/unused','sha256':'0'*64})

def test_capability_uses_platform_context_and_keeps_remaining_physics_missing(tmp_path):
    p,a,d=write_fixture(tmp_path)
    for branch in d['branches'].values():
        branch['capabilities']['geometryPhysical']={'kind':'registered-latch-physical.v1','packages':[]}
    Path(a['path']).write_text(json.dumps(d))
    result=admission.verify_admission(ref(Path(a['path'])),p)
    assert not result['available']
    checks=[c for c in result['checks'] if c['capability']=='geometryPhysical']
    assert all(c['status']=='missing' and 'platform physical registry' in c['reason'] for c in checks)

def test_native_binding_accepts_optional_registry_shape_but_never_bool(tmp_path):
    p,a,_=write_fixture(tmp_path);binding={'plan':p,'admission':a,'physicalRegistry':{'path':'/unused','sha256':'0'*64}}
    with pytest.raises((ValueError,KeyError)):admission.require_native(binding,{'branch':'reference','planSha256':p['sha256'],'inputs':{}})
    with pytest.raises(ValueError,match='invalid keys'):admission.require_native(dict(binding,pass_=True),{})

@pytest.mark.parametrize('failure',('spawn','timeout','signal'))
def test_prepare_cleans_exact_owned_group_and_never_publishes_failed_cache(tmp_path,monkeypatch,failure):
    import research_physical_prepare as prepare
    import subprocess
    request={'tool':{'path':'/not-run'}}
    request_ref={'path':'/request','sha256':'0'*64};owner_ref={'path':'/go','sha256':'1'*64}
    go={'schemaVersion':'acg.latch-physical-owner-go.v1','request':request_ref,'operation':'read-only-geometry-and-retained-lvsdb','wallSeconds':30,'threads':1}
    monkeypatch.setattr(prepare,'load_request',lambda ref:request)
    monkeypatch.setattr(prepare,'read_json',lambda ref:go)
    monkeypatch.setattr(prepare.signal,'signal',lambda *args:None)
    monkeypatch.setattr(prepare.signal,'pthread_sigmask',lambda *args:set())
    kills=[]
    def kill(group,sig):
        kills.append((group,sig))
        if sig==0:raise ProcessLookupError()
    monkeypatch.setattr(prepare.os,'killpg',kill)
    class Child:
        pid=7654321
        calls=0
        def wait(self,timeout):
            self.calls+=1
            if self.calls==1:
                if failure=='signal':raise prepare.Cancelled('injected signal')
                raise subprocess.TimeoutExpired('not-run',timeout)
            return -9
    def spawn(*args,**kwargs):
        if failure=='spawn':raise OSError('injected spawn failure')
        return Child()
    monkeypatch.setattr(prepare.subprocess,'Popen',spawn)
    out=tmp_path/'attempt'
    with pytest.raises(ValueError,match='preparation failed'):prepare.execute(request_ref,owner_ref,out)
    completion=json.loads((out/'completion.json').read_text())
    assert completion['error'] and completion['cleanup']['groupEmpty']
    assert not completion['published'] and not (out/'registry.json').exists()
    if failure!='spawn':assert kills==[(7654321,prepare.signal.SIGKILL),(7654321,0)]


def test_truncated_device_match_witness_rejected(monkeypatch):
    facts={'sourceMosCount':36,'namedPorts':['D0','GATE_N0','Q0','D1','GATE_N1','Q1','VDD','VSS']}
    monkeypatch.setattr(physical,'host_facts',lambda request:facts)
    request={}
    witness={'schemaVersion':'acg.latch-physical-witness.v1','requestKey':physical.key_for(request),
        'master':physical.MASTER,'facts':facts,'observed':{'rowHeightDbu':2700,'widthDbu':54630,
        'dbuUm':'0.001','sourceOriginDbu':[1890,3400],'orientations':['R0','MX'],
        'pairOriginsDbu':[[0,0],[0,5400]],'nominalHeightTracks':9},
        'geometry':{'sourceRecordHash':'0'*64,'normalizedRecordHash':'1'*64,'pairRecordHash':'2'*64,
            'mappedAreasDbu2':dict.fromkeys(('met1','met2','met3','via','via2'),1),
            'labelCoverage':['D','GATE_N','Q','VDD','VSS'],'lvsDevicePairCount':35,
            'pgInteraction':{'vddOverlapAreaDbu2':1,'vssOverlapAreaDbu2':0,'distinctPortOverlapCount':0}},
        'pinPairs':[[name,name,'Match'] for name in facts['namedPorts']],'limitations':[]}
    with pytest.raises(ValueError,match='device match count differs'):physical.validate_witness(witness,request)
    witness['geometry']['lvsDevicePairCount']=36
    assert physical.validate_witness(witness,request)==witness


def test_lvsdb_spice_case_insensitive_circuit_and_exact_device_count(monkeypatch):
    import ast,types
    source=Path(physical.__file__).with_name('research_physical_latch.py').read_text()
    tree=ast.parse(source)
    functions=ast.Module(body=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('get','pins_from_db')],type_ignores=[])
    obj=lambda **fields:types.SimpleNamespace(**fields)
    wanted=['D0','GATE_N0','Q0','D1','GATE_N1','Q1','VDD','VSS']
    circuit=obj(first=obj(name=physical.PAIR),second=obj(name=physical.PAIR.upper()),status='Match')
    devices=[obj(first=object(),second=object(),status='Match') for _ in range(36)]
    pins=[obj(first=obj(name=n),second=obj(name=n.lower()),status='Match') for n in wanted]
    xref=obj(each_circuit_pair=lambda:iter([circuit]),each_device_pair=lambda c:iter(devices),each_pin_pair=lambda c:iter(pins))
    db=obj(read=lambda path:None,xref=xref)
    namespace={'pya':obj(LayoutVsSchematic=lambda:db),'PAIR':physical.PAIR,'checked':lambda ref,*args:'/not-read'}
    exec(compile(functions,'actual-checker-functions','exec'),namespace)
    pairs,count=namespace['pins_from_db']({},wanted,36)
    assert count==36 and len(pairs)==8
    devices.pop()
    with pytest.raises(ValueError,match='closure differs'):namespace['pins_from_db']({},wanted,36)
