"""Synthetic interface fixtures only; never qualifies physical or measured data."""
import copy
import hashlib
import json
from pathlib import Path
import pytest
import research_admission as admission
from test_support_role_integration_v1 import TECH,LEF,LIB,POLICY,STAGES,derive,role_map
from support_role_resolver import lef_blocks,lib_groups

def ref(p):
    return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}

def write_fixture(root):
    root=Path(root)
    def save(name,value):
        p=root/name;p.write_text(value if isinstance(value,str) else json.dumps(value))
        return ref(p)
    common={k:save(k,'synthetic-'+k) for k in admission.COMMON}
    selected={'liberty':save('cells.lib',LIB),'lef':save('cells.lef',LEF)}
    catalog={'schemaVersion':'acg.paired-support-master-catalog.v1','commonGdsSha256':common['gds']['sha256'],
             'branches':{b:dict(selected,roles=role_map(derive())) for b in ('reference','treatment')}}
    common['masterList']=save('catalog.json',catalog)
    plan={'schemaVersion':'acg.paired-ibex-plan.v1','common':common,'branches':{b:dict(selected) for b in ('reference','treatment')}}
    plan_ref=save('plan.json',plan)
    masters=sorted(set(lib_groups(LIB,'cell'))|{p['cell'] for v in role_map(derive()).values() for p in v})
    doc={'schemaVersion':admission.SCHEMA,'plan':plan_ref,
         'scope':{'kind':'fixed-research-vector','vector':save('vector.json',{'schemaVersion':'acg.research-architecture-vector.v1','planSha256':plan_ref['sha256'],'parameters':{'heightTracks':9,'accessCount':1,'accessPhase':0,'arrangement':'fixed-row','nfetVth0Scale':1}}),'condition':{'processCorner':'TT','temperatureC':27,'vddV':1.8,'vssV':0},
                  'placement':{'orientations':['R0','MX'],'trackPhase':'explicit-phase0'}},
         'policies':{'technologyLef':save('technology.lef',TECH),'rolePolicy':save('policy.json',POLICY),'flowPolicy':save('stages.json',STAGES)},
         'verifierSources':[ref(Path(admission.__file__).with_name(n)) for n in admission.SOURCES],
         'branches':{b:dict(selected,capabilities={'selectedInterface':{'kind':'selected-interface.v1','masters':masters}}) for b in ('reference','treatment')}}
    return plan_ref,save('admission.json',doc),doc

def test_interface_proof_does_not_invent_physics(tmp_path):
    p,a,_=write_fixture(tmp_path);r=admission.verify_admission(a,p)
    assert not r['available'] and len(r['checks'])==8
    assert [c['status'] for c in r['checks']].count('pass')==2
    assert [c['status'] for c in r['checks']].count('missing')==6

def test_no_pass_boolean_or_unknown_field_authority(tmp_path):
    p,a,d=write_fixture(tmp_path)
    for b in d['branches'].values():
        for k in admission.CAPABILITIES[1:]:b['capabilities'][k]={'qualified':True,'status':'PASS'}
    Path(a['path']).write_text(json.dumps(d));a=ref(Path(a['path']))
    r=admission.verify_admission(a,p)
    assert not r['available'] and sum(c['status']=='unsupported' for c in r['checks'])==6
    d['available']=True;Path(a['path']).write_text(json.dumps(d))
    with pytest.raises(ValueError,match='invalid keys'):admission.verify_admission(ref(Path(a['path'])),p)

@pytest.mark.parametrize('change',('plan','source','condition','selected','master','policy'))
def test_candidate_identity_and_scope_fail_closed(tmp_path,change):
    p,a,d=write_fixture(tmp_path)
    if change=='plan':d['plan']['sha256']='0'*64
    if change=='source':d['verifierSources'][0]['sha256']='0'*64
    if change=='condition':d['scope']['condition']['vddV']=float('nan')
    if change=='selected':d['branches']['treatment']['lef']['sha256']='0'*64
    if change=='master':d['branches']['treatment']['capabilities']['selectedInterface']['masters']=[]
    if change=='policy':Path(d['policies']['rolePolicy']['path']).write_text('{}')
    Path(a['path']).write_text(json.dumps(d));a=ref(Path(a['path']))
    if change=='master':
        assert any(c['status']=='mismatch' for c in admission.verify_admission(a,p)['checks'])
    else:
        with pytest.raises(ValueError):admission.verify_admission(a,p)

def test_native_requires_same_binding_not_report_boolean(tmp_path):
    p,a,_=write_fixture(tmp_path)
    report={'planSha256':p['sha256'],'branch':'reference','eligibleForFlow':True,'inputs':{}}
    doc=admission.read_json(a);plan=admission.read_json(p)
    report['inputs'].update(plan['branches']['reference']);report['inputs'].update(doc['policies'])
    with pytest.raises(ValueError,match='unavailable'):admission.require_native({'plan':p,'admission':a},report)
    report['planSha256']='0'*64
    with pytest.raises(ValueError,match='mismatch'):admission.require_native({'plan':p,'admission':a},report)

def test_mutated_asset_and_symlink_rejected(tmp_path):
    p,a,_=write_fixture(tmp_path);real=Path(p['path']);link=tmp_path/'linked';link.symlink_to(real)
    with pytest.raises(ValueError,match='noncanonical'):admission.checked(dict(p,path=str(link)))
    real.write_text('{}')
    with pytest.raises(ValueError,match='changed'):admission.verify_admission(a,p)

def test_real_historical_research_assets_remain_unavailable():
    # Actual old research source is not fabricated into an admission manifest.
    p=Path('/home/duhaochen/dtco-m2-inputs/support-role-resolution-v1/research-closure-v3.json')
    if not p.exists():pytest.skip('historical remote fixture absent')
    from support_role_materializer_v2 import materialize
    inputs=json.loads(p.read_text())['inputs']
    with pytest.raises(ValueError,match='missing roles'):
        materialize(*(Path(inputs[k]['path']).read_text() for k in ('tech','lef','liberty')),POLICY)

@pytest.mark.parametrize('change',('plan','height','phase','scale','missing'))
def test_architecture_vector_is_explicit_and_plan_bound(tmp_path,change):
    p,a,d=write_fixture(tmp_path);v=d['scope']['vector'];data=admission.read_json(v)
    if change=='plan':data['planSha256']='0'*64
    if change=='height':data['parameters']['heightTracks']=True
    if change=='phase':data['parameters']['accessPhase']=-1
    if change=='scale':data['parameters']['nfetVth0Scale']=float('inf')
    if change=='missing':del data['parameters']['arrangement']
    Path(v['path']).write_text(json.dumps(data));d['scope']['vector']=ref(Path(v['path']))
    Path(a['path']).write_text(json.dumps(d))
    with pytest.raises(ValueError):admission.verify_admission(ref(Path(a['path'])),p)


def test_workflow_measurement_missing_registry_dispatch(tmp_path):
    p,a,d=write_fixture(tmp_path)
    d['branches']['treatment']['capabilities']['measuredCharacterization']={'kind':'workflow-measured-characterization.v1','records':['not-self-authorized']}
    Path(a['path']).write_text(json.dumps(d));a=ref(Path(a['path']))
    checks=admission.verify_admission(a,p)['checks']
    check=next(c for c in checks if c['branch']=='treatment' and c['capability']=='measuredCharacterization')
    assert check['status']=='missing' and 'registry absent' in check['reason']


def test_workflow_geometry_missing_registry_dispatch(tmp_path):
    p,a,d=write_fixture(tmp_path)
    d['branches']['treatment']['capabilities']['geometryPhysical']={'kind':'workflow-physical.v1','records':['server-record']}
    Path(a['path']).write_text(json.dumps(d));a=ref(Path(a['path']))
    check=next(c for c in admission.verify_admission(a,p)['checks'] if c['branch']=='treatment' and c['capability']=='geometryPhysical')
    assert check['status']=='missing' and 'registry absent' in check['reason']


def test_workflow_geometry_entry_authenticates_source_before_import(tmp_path):
    from test_research_workflow_physical_v1 import Fixture
    f=Fixture(tmp_path)
    registry=f.registry()
    assert admission.workflow_geometry(f.request,'treatment',f.plan,['NAND'],{},registry)['masters']==['NAND']
    doc=admission.read_json(registry);doc['parserSources']['geometry']['sha256']='0'*64
    bad=f.save('bad-authority.json',doc)
    with pytest.raises(ValueError,match='changed'):
        admission.workflow_geometry(f.request,'treatment',f.plan,['NAND'],{},bad)


def test_workflow_site_pdn_binds_selected_inputs_and_scope(tmp_path, monkeypatch):
    import research_site_pdn_scoped_v1 as site
    p,a,d=write_fixture(tmp_path)
    plan=admission.read_json(p)
    sources={k:ref(Path(admission.__file__).with_name(n)) for k,n in {'scoped':'research_site_pdn_scoped_v1.py','geometry':'research_site_pdn_geometry_v1.py','common':'common_site_pdn.py'}.items()}
    request={'technologyLef':d['policies']['technologyLef'],'selectedLef':plan['branches']['reference']['lef'],'commonGds':plan['common']['gds'],'selectedMasters':['A']}
    cap={'kind':'workflow-site-pdn.v1','request':request}; registry={'path':'/server/owned','sha256':'a'*64}
    monkeypatch.setattr(site,'verify',lambda request,registry_ref,expected_registry_sha256: {'verified':expected_registry_sha256})
    scope={'placement':{'orientations':['R0'],'trackPhase':'fixed'}}
    assert admission.workflow_site_pdn(cap,'reference',plan,['A'],scope,d['policies'],registry,sources)=={'verified':'a'*64}
    with pytest.raises(ValueError,match='selected plan inputs'):
        admission.workflow_site_pdn(cap,'reference',plan,['B'],scope,d['policies'],registry,sources)
    with pytest.raises(ValueError,match='R0 scope'):
        admission.workflow_site_pdn(cap,'reference',plan,['A'],{'placement':{'orientations':['R0','MX']}},d['policies'],registry,sources)
    with pytest.raises(ValueError,match='authority absent'):
        admission.workflow_site_pdn(cap,'reference',plan,['A'],scope,d['policies'],None,sources)
    wrong=dict(sources);wrong['common']={'path':sources['common']['path'],'sha256':'0'*64}
    with pytest.raises(ValueError): admission.workflow_site_pdn(cap,'reference',plan,['A'],scope,d['policies'],registry,wrong)
