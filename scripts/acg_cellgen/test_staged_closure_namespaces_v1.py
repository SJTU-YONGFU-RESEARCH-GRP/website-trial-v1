import copy,json
from pathlib import Path
import pytest
import paired_stage_provenance_v1 as p
import staged_closure_namespaces_v1 as n
BASE=Path('/home/duhaochen/AI-Core-Workshop/evidence')
ACTUAL=BASE/'acg-selected-support-closure-v1/selected_tap_context-pv-prepared-v2/request.json'

def test_actual_context_profile_is_image_identity_and_host_refs_retained():
    value=p.read(p.reference(ACTUAL));refs,images=n.edges(p.reference(ACTUAL),value,p)
    assert refs==list(p.references(value))
    assert len(images)==1
    image=next(iter(images.values()))
    assert image['imageId']==n.pv.IMAGE
    assert image['profile']['sha256']==n.PROFILE_SHA
    assert not Path(image['assets']['feol_deck']['path']).exists()
    assert p.checked(image['profile']).is_file()
    # Container /usr/bin/klayout is not accidentally matched to host klayout.
    assert image['assets']['klayout']['sha256']!=p.reference('/usr/bin/klayout')['sha256']

@pytest.mark.parametrize('image',['sha256:'+'0'*64,None])
def test_tampered_enclosing_image_rejected(image):
    value=p.read(p.reference(ACTUAL));value['imageId']=image
    with pytest.raises(ValueError,match='image identity'):n.edges(p.reference(ACTUAL),value,p)

def test_unrelated_schema_never_reclassifies_profile():
    value=p.read(p.reference(ACTUAL));value['schema']='arbitrary.report'
    refs,images=n.edges(p.reference(ACTUAL),value,p)
    assert not images and refs==list(p.references(value))

def test_mutated_profile_and_mount_rejected(tmp_path):
    value=p.read(p.reference(ACTUAL));profile=next(r for r in value['refs'] if r['path'].endswith('/profile.json'))
    changed=tmp_path/'profile.json';changed.write_text(p.checked(profile).read_text()+'\n')
    value['refs']=[p.reference(changed) if r==profile else r for r in value['refs']]
    with pytest.raises(ValueError,match='profile bytes'):n.edges(p.reference(ACTUAL),value,p)
    value=p.read(p.reference(ACTUAL));argv=next(r for r in value['refs'] if r['path'].endswith('/pv-argv.json'))
    a=p.read(argv);a=[x if x!=n.pv.IMAGE else 'sha256:'+'0'*64 for x in a]
    f=tmp_path/'pv-argv.json';f.write_text(json.dumps(a));value['refs']=[p.reference(f) if r==argv else r for r in value['refs']]
    with pytest.raises(ValueError,match='image identity'):n.edges(p.reference(ACTUAL),value,p)

def test_host_reference_not_removed_or_waived(tmp_path):
    value=p.read(p.reference(ACTUAL));host=tmp_path/'host.dat';host.write_text('one')
    r=p.reference(host);value['refs'].append(r)
    refs,_=n.edges(p.reference(ACTUAL),value,p);assert r in refs
    host.write_text('two')
    with pytest.raises(ValueError):p.checked(refs[-1])

def test_census_relative_edge_exact_and_hash_checked(tmp_path):
    q=tmp_path/'request.json';q.write_text('{}');r=p.reference(q)
    value={'schemaVersion':'acg.official-flat-contact-census.v1','request':dict(r,path='request.json')}
    doc=tmp_path/'census.json';doc.write_text(json.dumps(value))
    refs,images=n.edges(p.reference(doc),value,p);assert refs==[r] and not images
    value['request']['path']='../request.json'
    with pytest.raises(ValueError,match='census-relative'):n.edges(p.reference(doc),value,p)
    value['request']['path']='request.json';q.write_text('changed')
    with pytest.raises(ValueError):n.edges(p.reference(doc),value,p)

@pytest.mark.parametrize('relative',[
'acg-research-tie-readiness-v1/standalone-pv-plan.json',
'acg-research-tie-readiness-v1/execution-v2/request.json',
'acg-research-tie-readiness-v1/context-electrical-v1/pv/request.json',
'acg-latch-r0-mx-rowpair-flat-v1/pv-plan.json',
'acg-latch-r0-mx-rowpair-flat-v1/independent-readiness.json',
'acg-bounded-row-latch-cut-aware-independent-pv-v1/receipt.json',
'acg-latch-six-signal-route-pv-prepared-v2/request.json',
])
def test_actual_historical_parent_edges(relative):
    r=p.reference(BASE/relative);refs,images=n.edges(r,p.read(r),p)
    assert images and all(v['profile'] in refs for v in images.values())

@pytest.mark.parametrize('schema,key',[
 ('research.latch.six-signal-route.execution.v1','predecessorPreparation'),
 ('research.latch.six-signal-route.preparation.v1','predecessor')])
def test_exact_latch_sibling_edge_is_canonical_and_hash_checked(tmp_path,schema,key):
    child=tmp_path/'v3';child.mkdir();sibling=tmp_path/'v2';sibling.mkdir()
    target=sibling/'preparation-receipt.json';target.write_text('{}')
    r=p.reference(target);value={'schema':schema,key:dict(r,path=str(child/'..'/'v2'/'preparation-receipt.json'))}
    refs,_=n.edges(p.reference(ACTUAL),value,p);assert refs==[r]
    target.write_text('changed')
    with pytest.raises(ValueError):n.edges(p.reference(ACTUAL),value,p)

def test_latch_predecessor_symlink_not_silently_resolved(tmp_path):
    target=tmp_path/'target';target.write_text('{}');alias=tmp_path/'alias';alias.symlink_to(target)
    value={'schema':'research.latch.six-signal-route.execution.v1','predecessorPreparation':dict(p.reference(target),path=str(alias))}
    with pytest.raises(ValueError,match='symlink'):n.edges(p.reference(ACTUAL),value,p)


def test_first_six_support_consumption_not_archival_execution(tmp_path):
    child=tmp_path/'archive.json';child.write_text(json.dumps({'source':{'path':'/not/current/source.py','sha256':'0'*64}}))
    catalog=tmp_path/'catalog.json';catalog.write_text('{}')
    value={'schemaVersion':'acg.fresh-physical-support.v1','contactCatalog':p.reference(catalog),'export':p.reference(child),'ppa':p.reference(child)}
    expanded,leaves=n.consumed_edges(value,p,'rtl-map')
    assert expanded==[p.reference(catalog)] and leaves==[p.reference(child)]*2
    assert n.consumed_edges(value,p,'final-gds') is None
    child.write_text('tamper')
    with pytest.raises(ValueError):p.checked(leaves[0])


def test_catalog_actual_geometry_and_evidence_bytes_all_fenced(tmp_path):
    actual=tmp_path/'actual.gds';actual.write_bytes(b'actual')
    lef=tmp_path/'actual.lef';lef.write_text('macro')
    frame=tmp_path/'frame.json';frame.write_text('{}')
    prior=tmp_path/'prior.json';prior.write_text('{}')
    value={'schemaVersion':'acg.master-local-body-contact-catalog.v1','masters':{'m':{'sourceGds':p.reference(actual),'lef':p.reference(lef),'frameEvidence':p.reference(frame)}},'previousCatalog':p.reference(prior)}
    expanded,leaves=n.consumed_edges(value,p,'initial-placement')
    assert not expanded and leaves==list(p.references(value))
    for r in leaves:p.checked(r)
    actual.write_bytes(b'changed')
    with pytest.raises(ValueError):p.checked(leaves[0])
    value['masters']['m'].pop('lef')
    with pytest.raises(ValueError,match='source geometry'):n.consumed_edges(value,p,'initial-placement')


@pytest.mark.parametrize('reverse',[False,True])
def test_same_json_mixed_roles_always_expands_host_authority(tmp_path,monkeypatch,reverse):
    import paired_staged_flow_v1 as flow
    leaf=tmp_path/'leaf.json';missing=tmp_path/'required.dat'
    leaf.write_text(json.dumps({'actualInput':{'path':str(missing),'sha256':'0'*64}}))
    catalog=tmp_path/'catalog.json';catalog.write_text('{}')
    support=tmp_path/'support.json';support.write_text(json.dumps({'schemaVersion':'acg.fresh-physical-support.v1','contactCatalog':p.reference(catalog),'export':p.reference(leaf)}))
    roots=[p.reference(support),p.reference(leaf)]
    if reverse:roots.reverse()
    run=tmp_path/'run.json';run.write_text(json.dumps({'root':str(tmp_path),'inputs':roots}))
    monkeypatch.setattr(p,'helper_closure',lambda:[])
    monkeypatch.setattr(flow,'stage_path',lambda root,stage:tmp_path/'absent')
    with pytest.raises((ValueError,FileNotFoundError)):p.discover_closure(p.reference(run),'rtl-map')


@pytest.mark.parametrize('key',['sourceGds','lef','frameEvidence'])
def test_each_consumed_catalog_file_drift_rejected(tmp_path,monkeypatch,key):
    import paired_staged_flow_v1 as flow
    files={}
    for k in ('sourceGds','lef','frameEvidence'):
        f=tmp_path/(k+'.json');f.write_text('{}');files[k]=p.reference(f)
    catalog=tmp_path/'catalog.json';catalog.write_text(json.dumps({'schemaVersion':'acg.master-local-body-contact-catalog.v1','masters':{'m':files}}))
    run=tmp_path/'run.json';run.write_text(json.dumps({'root':str(tmp_path),'catalog':p.reference(catalog)}))
    monkeypatch.setattr(p,'helper_closure',lambda:[]);monkeypatch.setattr(flow,'stage_path',lambda root,stage:tmp_path/'absent')
    p.discover_closure(p.reference(run),'rtl-map')
    Path(files[key]['path']).write_text('changed')
    with pytest.raises(ValueError):p.discover_closure(p.reference(run),'rtl-map')


def test_archival_source_drift_not_current_code_authority(tmp_path,monkeypatch):
    import paired_staged_flow_v1 as flow
    source=tmp_path/'old.py';source.write_text('original')
    archive=tmp_path/'archive.json';archive.write_text(json.dumps({'historicalSource':p.reference(source)}))
    catalog=tmp_path/'catalog.json';catalog.write_text('{}')
    support=tmp_path/'support.json';support.write_text(json.dumps({'schemaVersion':'acg.fresh-physical-support.v1','contactCatalog':p.reference(catalog),'export':p.reference(archive)}))
    run=tmp_path/'run.json';run.write_text(json.dumps({'root':str(tmp_path),'support':p.reference(support)}))
    monkeypatch.setattr(p,'helper_closure',lambda:[]);monkeypatch.setattr(flow,'stage_path',lambda root,stage:tmp_path/'absent')
    before=p.discover_closure(p.reference(run),'rtl-map')
    source.write_text('new version')
    assert p.discover_closure(p.reference(run),'rtl-map')==before
    assert p.reference(archive) in before and not any(r['path']==str(source) for r in before)


def test_current_helper_drift_still_rejects(tmp_path,monkeypatch):
    import paired_staged_flow_v1 as flow
    source=tmp_path/'current.py';source.write_text('current');r=p.reference(source)
    run=tmp_path/'run.json';run.write_text(json.dumps({'root':str(tmp_path)}))
    monkeypatch.setattr(p,'helper_closure',lambda:[r]);monkeypatch.setattr(flow,'stage_path',lambda root,stage:tmp_path/'absent')
    p.discover_closure(p.reference(run),'rtl-map');source.write_text('changed')
    with pytest.raises(ValueError):p.discover_closure(p.reference(run),'rtl-map')


def test_actual_full_catalog_archival_inputs_are_not_current_execution_edges():
    import json
    from pathlib import Path
    path=Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-fresh-contact-catalog-v1/attempt-1/master-local-contact-catalog.json')
    value=json.loads(path.read_text())
    expanded,leaves=n.consumed_edges(value,p,'rtl-map')
    assert expanded==[] and len(value['masters'])==407
    actual=[entry[key] for entry in value['masters'].values() for key in ('sourceGds','lef','frameEvidence') if key in entry]
    assert all(ref in leaves for ref in actual)
    assert value['previousCatalog'] in leaves and value['officialCensus'] in leaves
    stale=[r for r in value['inputs'] if r['path'].endswith('/paired_staged_flow_v1.py')]
    assert len(stale)==1 and stale[0] not in leaves


def test_catalog_embedded_archival_source_drift_does_not_waive_consumed_sources(tmp_path,monkeypatch):
    import json
    source=tmp_path/'archival-helper.py';source.write_text('old')
    geometry=tmp_path/'actual.gds';geometry.write_text('actual')
    lef=tmp_path/'actual.lef';lef.write_text('lef')
    value={'schemaVersion':'acg.master-local-body-contact-catalog.v1',
      'masters':{'m':{'sourceGds':p.reference(geometry),'lef':p.reference(lef)}},
      'inputs':[p.reference(source)]}
    catalog=tmp_path/'catalog.json';catalog.write_text(json.dumps(value))
    run=tmp_path/'run.json';run.write_text(json.dumps({'root':str(tmp_path),'catalog':p.reference(catalog)}))
    monkeypatch.setattr(p,'helper_closure',lambda:[])
    source.write_text('upgraded historical producer')
    assert p.reference(geometry) in p.discover_closure(p.reference(run),'rtl-map')
    geometry.write_text('tampered')
    with pytest.raises(ValueError):p.discover_closure(p.reference(run),'rtl-map')


def test_duplicate_edges_hash_unique_payload_once(tmp_path,monkeypatch):
    import paired_staged_flow_v1 as flow
    payload=tmp_path/'geometry.gds';payload.write_bytes(b'actual geometry')
    r=p.reference(payload)
    run=tmp_path/'run.json';run.write_text(json.dumps({'root':str(tmp_path),'inputs':[r]*399}))
    runref=p.reference(run);original=p.reference;reads=[]
    def counted(path):
        if str(path)==str(payload):reads.append(str(path))
        return original(path)
    monkeypatch.setattr(p,'reference',counted)
    monkeypatch.setattr(p,'helper_closure',lambda:[])
    monkeypatch.setattr(flow,'stage_path',lambda root,stage:tmp_path/'absent')
    assert r in p.discover_closure(runref,'rtl-map')
    assert len(reads)==1


def test_duplicate_path_conflicting_hash_rejected_before_reuse(tmp_path,monkeypatch):
    import paired_staged_flow_v1 as flow
    payload=tmp_path/'geometry.gds';payload.write_bytes(b'actual')
    good=p.reference(payload);bad=dict(good,sha256='0'*64)
    run=tmp_path/'run.json';run.write_text(json.dumps({'root':str(tmp_path),'inputs':[bad,good]}))
    monkeypatch.setattr(p,'helper_closure',lambda:[])
    monkeypatch.setattr(flow,'stage_path',lambda root,stage:tmp_path/'absent')
    with pytest.raises(ValueError,match='conflicting closure reference'):
        p.discover_closure(p.reference(run),'rtl-map')


def test_deduplicated_payload_still_fenced_against_late_mutation(tmp_path,monkeypatch):
    import paired_staged_flow_v1 as flow
    payload=tmp_path/'geometry.gds';payload.write_bytes(b'actual')
    r=p.reference(payload)
    recipe=tmp_path/'recipe.json';recipe.write_text(json.dumps({'commonLockSha256':'a'*64}))
    run=tmp_path/'run.json';run.write_text(json.dumps({'root':str(tmp_path),'recipe':p.reference(recipe),'inputs':[r]*399}))
    monkeypatch.setattr(p,'helper_closure',lambda:[])
    monkeypatch.setattr(flow,'stage_path',lambda root,stage:tmp_path/'absent')
    def mutate():payload.write_bytes(b'tamper');return 'not published'
    with pytest.raises(ValueError):p.fenced_evaluate(p.reference(run),'rtl-map',mutate)

@pytest.mark.parametrize('stage',['rtl-map','initial-placement'])
def test_owned_lifecycle_flat_inputs_never_promote_archival_edges(tmp_path,monkeypatch,stage):
    import paired_staged_flow_v1 as flow
    folder=tmp_path/'00-rtl-map';folder.mkdir()
    source=tmp_path/'old.py';source.write_text('old')
    archive=tmp_path/'archive.json';archive.write_text(json.dumps({'historicalSource':p.reference(source)}))
    actual=tmp_path/'actual.dat';actual.write_text('consumed')
    request=tmp_path/'request.json';request.write_text(json.dumps({'actual':p.reference(actual)}))
    (folder/'intent.json').write_text(json.dumps({'producerRequest':p.reference(request)}))
    # Exact lifecycle shape: flat input list intentionally has byte-only archive.
    (folder/'supervisor-spec.json').write_text(json.dumps({'schemaVersion':'acg.fresh-invocation-supervisor.v1','inputs':[p.reference(archive)],'request':p.reference(request)}))
    logs=folder/'supervisor';logs.mkdir();(logs/'controller.log').write_text('active')
    native=folder/'native';native.mkdir();(native/'unsealed.json').write_text('{')
    run=tmp_path/'run.json';run.write_text(json.dumps({'root':str(tmp_path)}))
    monkeypatch.setattr(p,'helper_closure',lambda:[])
    monkeypatch.setattr(flow,'stage_path',lambda root,current:folder if current=='rtl-map' else tmp_path/'missing')
    before=p.discover_closure(p.reference(run),stage)
    source.write_text('historical source upgraded');(logs/'controller.log').write_text('more output')
    assert p.discover_closure(p.reference(run),stage)==before
    assert p.reference(request) in before and p.reference(actual) in before
    assert p.reference(folder/'supervisor-spec.json') in before
    assert not any(r['path']==str(logs/'controller.log') for r in before)
    actual.write_text('tampered')
    with pytest.raises(ValueError):p.discover_closure(p.reference(run),stage)


def test_completed_producer_output_remains_fenced(tmp_path,monkeypatch):
    import paired_staged_flow_v1 as flow
    folder=tmp_path/'00-rtl-map';folder.mkdir()
    output=tmp_path/'mapped.v';output.write_text('module mapped; endmodule')
    receipt=tmp_path/'receipt.json';receipt.write_text(json.dumps({'mapped':p.reference(output)}))
    (folder/'terminal.json').write_text(json.dumps({'producerReceipt':p.reference(receipt)}))
    run=tmp_path/'run.json';run.write_text(json.dumps({'root':str(tmp_path)}))
    monkeypatch.setattr(p,'helper_closure',lambda:[]);monkeypatch.setattr(flow,'stage_path',lambda root,current:folder)
    refs=p.discover_closure(p.reference(run),'rtl-map');assert p.reference(output) in refs
    output.write_text('tampered')
    with pytest.raises(ValueError):p.discover_closure(p.reference(run),'rtl-map')


def test_sealed_prepared_request_is_fenced_before_intent_exists(tmp_path,monkeypatch):
    import paired_staged_flow_v1 as flow
    folder=tmp_path/'00-rtl-map';(folder/'prepared').mkdir(parents=True)
    source=tmp_path/'rendered.tcl';source.write_text('exact rendered source')
    request=folder/'prepared/request.json';request.write_text(json.dumps({'rendered':p.reference(source)}))
    run=tmp_path/'run.json';run.write_text(json.dumps({'root':str(tmp_path)}))
    monkeypatch.setattr(p,'helper_closure',lambda:[])
    refs=p.discover_closure(p.reference(run),'rtl-map')
    assert p.reference(request) in refs and p.reference(source) in refs
    assert not (folder/'intent.json').exists()
    source.write_text('changed')
    with pytest.raises(ValueError):p.discover_closure(p.reference(run),'rtl-map')
