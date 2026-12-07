import copy, hashlib, json
from pathlib import Path
from unittest.mock import patch
import pytest
import research_site_pdn_scoped_v1 as subject
from common_site_pdn import derive_geometry
from test_common_site_pdn import inputs


def ref(path, content):
    data=content if isinstance(content,bytes) else json.dumps(content,sort_keys=True).encode()
    path.write_bytes(data)
    return {'path':str(path),'sha256':hashlib.sha256(data).hexdigest()}


@pytest.fixture
def fixture(tmp_path):
    m,l=inputs(); geo=derive_geometry(m,l)
    tech=ref(tmp_path/'tech',b'tech'); lef=ref(tmp_path/'lef',b'lef'); gds=ref(tmp_path/'gds',b'gds')
    policy={'orientations':['R0'],'rowPitchHeights':2,'railPolicy':'continuous-followpin-bridges-gaps-v1'}
    instance={'name':'i','master':'cell','orientation':'R0','originDbu':[0,0]}
    stripes=[{'net':'POWER','layer':'m1','rectDbu':[0,2630,900,2770]}, {'net':'GROUND','layer':'m1','rectDbu':[0,-70,900,70]}]
    q={'schemaVersion':'acg.scoped-site-pdn-observation-request.v1','technologyLef':tech,'selectedLef':lef,'commonGds':gds,'policy':policy,'selectedMasters':['cell'],'observations':{'instances':[instance],'stripes':stripes}}
    with patch.object(subject,'derive',return_value=geo): yield q,tmp_path


def test_recomputes_contact_and_remains_unavailable_without_authority(fixture):
    q,_=fixture
    assert subject.inspect(q)['status']=='UNAVAILABLE'
    for mutation in ('missing','mx','contact','duplicate'):
        bad=copy.deepcopy(q)
        if mutation=='missing': bad['selectedMasters'].append('absent')
        if mutation=='mx': bad['observations']['instances'][0]['orientation']='MX'
        if mutation=='contact': bad['observations']['stripes'][0]['rectDbu']=[0,3000,900,3100]
        if mutation=='duplicate': bad['observations']['instances'].append(copy.deepcopy(bad['observations']['instances'][0]))
        with pytest.raises(ValueError): subject.inspect(bad)


def test_trusted_registry_binds_reports_process_and_exact_inputs(fixture):
    q,p=fixture; source=ref(p/'source',b'producer')
    report=ref(p/'report',{'schemaVersion':'acg.common-site-pdn.v1','inputSha256':{'tech':q['technologyLef']['sha256'],'lef':q['selectedLef']['sha256']},'observedInstances':q['observations']['instances'],'nativePdnShapes':q['observations']['stripes']})
    preq=ref(p/'preq',{**{k:q[k] for k in ('technologyLef','selectedLef','commonGds')},'placement':q['policy']})
    measurement=ref(p/'measurement',{'schemaVersion':'acg.research-site-pdn-measurement.v1','status':'PRE_RUN_RAIL_SITE_GEOMETRY_MEASURED','request':preq,'masters':{'cell':{'physicalUnionExact':True,'labelsExact':True,'typedSupplies':{'VDD':{},'VSS':{}}}}})
    def receipt(name,out): return ref(p/name,{'schemaVersion':'acg.site-pdn-platform-result-receipt.v1','output':out,'ownerId':'owner','jobId':'job','resultId':'result','exitCode':0,'sourceClosure':[source]})
    fr=receipt('fr',report); pr=receipt('pr',measurement)
    canonical=lambda x:json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
    record={'requestSha256':hashlib.sha256(canonical(q)).hexdigest(),'fixtureReport':report,'fixtureReceipt':fr,'physicalMeasurement':measurement,'physicalReceipt':pr}
    registry=ref(p/'registry',{'schemaVersion':'acg.site-pdn-producer-registry.v1','records':[record]})
    assert subject.verify(q,registry,expected_registry_sha256=registry['sha256'])['status']=='SCOPED_R0_SITE_PDN_PASS'
    with pytest.raises(ValueError): subject.verify(q,registry,expected_registry_sha256='0'*64)
    (p/'report').write_text('{}')
    with pytest.raises(ValueError): subject.verify(q,registry,expected_registry_sha256=registry['sha256'])


def test_native_master_selection_does_not_drop_missing_names():
    from common_site_pdn import selected_master_names
    assert selected_master_names({'a','b','extra'}, ['b','a'])==['a','b']
    with pytest.raises(ValueError,match='missing'): selected_master_names({'a'}, ['a','b'])
    with pytest.raises(ValueError): selected_master_names({'a'}, ['a','a'])


def test_selected_measurement_is_bound_to_actual_fixture_and_inventory(fixture):
    q,p=fixture; source=ref(p/'source',b'producer')
    report=ref(p/'report',{'schemaVersion':'acg.common-site-pdn.v1','inputSha256':{'tech':q['technologyLef']['sha256'],'lef':q['selectedLef']['sha256']},'observedInstances':q['observations']['instances'],'nativePdnShapes':q['observations']['stripes']})
    physical_request={**{k:q[k] for k in ('technologyLef','selectedLef','commonGds','selectedMasters')},'placement':q['policy'],'fixture':report}
    preq=ref(p/'preq',physical_request)
    def make_measure():
        return ref(p/'measurement',{'schemaVersion':'acg.site-pdn-selected-measurement.v1','status':'PRE_RUN_RAIL_SITE_GEOMETRY_MEASURED','request':preq,'masters':{'cell':{'pgGeometryVerified':True,'typedSupplies':{'VDD':{},'VSS':{}}}}})
    measure=make_measure()
    def receipt(name,out): return ref(p/name,{'schemaVersion':'acg.site-pdn-platform-result-receipt.v1','output':out,'ownerId':'owner','jobId':'job','resultId':'result','exitCode':0,'sourceClosure':[source]})
    def registry(out):
        canonical=lambda x:json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
        return ref(p/'registry',{'schemaVersion':'acg.site-pdn-producer-registry.v1','records':[{'requestSha256':hashlib.sha256(canonical(q)).hexdigest(),'fixtureReport':report,'fixtureReceipt':receipt('fr',report),'physicalMeasurement':out,'physicalReceipt':receipt('pr',out)}]})
    r=registry(measure)
    assert subject.verify(q,r,expected_registry_sha256=r['sha256'])['status']=='SCOPED_R0_SITE_PDN_PASS'
    physical_request['selectedMasters']=['other']; preq=ref(p/'preq',physical_request); measure=make_measure(); r=registry(measure)
    with pytest.raises(ValueError,match='inventory mismatch'): subject.verify(q,r,expected_registry_sha256=r['sha256'])
