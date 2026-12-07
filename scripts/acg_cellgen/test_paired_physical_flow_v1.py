"""Synthetic metadata/Tcl DB mocks and real Make parsing, never a native flow."""
import copy
import json
import shutil
import subprocess
from pathlib import Path
import pytest
import paired_physical_flow_v1 as physical

SCRIPTS={
 'floorplan.tcl':'# pinned synthetic floorplan\n',
 'global_place.tcl':'proc do_placement { global_placement_args } {\n set density [place_density_with_lb_addon]\n}\n',
 'detail_place.tcl':'if {1} {\n  log_cmd optimize_mirroring\n}\n',
 'cts.tcl':'log_cmd detailed_placement\nlog_cmd detailed_placement\n',
 'pdn.tcl':'source $::env(PDN_TCL)\npdngen\nwrite_db 2_4_floorplan_pdn.odb\n',
}


@pytest.fixture(autouse=True)
def isolated_supervisor(tmp_path,monkeypatch):
    # Synthetic source reference only; this supervisor is never executed.
    import pdn_landing_stage_prepare_v4 as preparation
    supervisor=tmp_path/'supervisor.py';supervisor.write_text('# test-only supervisor\n')
    monkeypatch.setattr(preparation,'SUPERVISOR',supervisor)

def pdn_config(root):
    import pdn_landing_stage_prepare_v4 as preparation
    policy=root/'pdn-policy.json';policy.write_text(json.dumps(physical.PDN_POLICY))
    return {'schemaVersion':'acg.paired-pdn-input.v1','policy':physical.reference(policy),
            'helpers':[physical.reference(Path(physical.__file__).with_name(n)) for n in physical.PDN_HELPERS],
            'supervisor':physical.reference(preparation.SUPERVISOR)}

def setup_case(root,site='unithd',branch='reference'):
    source=root/'original';private=root/'private';source.mkdir(parents=True)
    (private/'scripts').mkdir(parents=True)
    refs={}
    for name,text in SCRIPTS.items():
        (source/name).write_text(text);(private/'scripts'/name).write_text(text)
        refs[name]=physical.reference(source/name)
    policy=root/'policy.json';policy.write_text(json.dumps(physical.POLICY))
    lef=root/'selected.lef';lef.write_text('MACRO cell\n SITE '+site+' ;\nEND cell\n')
    config={'schemaVersion':'acg.paired-physical-input.v1','policy':physical.reference(policy),
            'helper':physical.reference(Path(physical.__file__)),'scripts':refs,'pdn':pdn_config(root)}
    executable=root/'openroad';executable.write_text('# test-only executable, never invoked')
    technology=root/'technology.lef';technology.write_text('# synthetic technology, not a supported real PDK')
    manifest={'frozenInputs':{'OPENROAD_EXE':physical.reference(executable)},
              'supportRoleIntegration':{'technologyLef':physical.reference(technology)},'planSha256':'a'*64,'branch':branch,'physicalFlowIntegration':config,
              'commonPhysicalIntegration':copy.deepcopy(config),'selectedLefSha256':physical.reference(lef)['sha256'],
              'closureAudit':{'customLefFiles':[physical.reference(lef)]}}
    return manifest,private,{'site':site}

def prepare(root,site='unithd',branch='reference',variables=None):
    m,f,s=setup_case(root,site,branch)
    report,values=physical.prepare(m,f,variables or {},root/'work',s)
    return m,f,report,values

def test_branch_sites_same_physical_algorithm(tmp_path):
    a=prepare(tmp_path/'a')
    b=prepare(tmp_path/'b','acg_sky130_research_w30_h2700','treatment')
    assert a[3]['PLACE_SITE']=='unithd'
    assert b[3]['PLACE_SITE']=='acg_sky130_research_w30_h2700'
    assert {k:v for k,v in a[3].items() if k not in ('PLACE_SITE','POST_FLOORPLAN_TCL')}=={
        k:v for k,v in b[3].items() if k not in ('PLACE_SITE','POST_FLOORPLAN_TCL')}
    for m,f,r,v in (a,b):
        assert (f/'scripts/cts.tcl').read_text().count(physical.DPL)==2
        assert 'optimize_mirroring' not in (f/'scripts/detail_place.tcl').read_text()
        assert '\nproc do_placement' in (f/'scripts/global_place.tcl').read_text()
        assert '[acg_physical_density]' in (f/'scripts/global_place.tcl').read_text()
        assert '\npdngen' not in (f/'scripts/pdn.tcl').read_text()
        assert (f/'scripts/pdn.tcl').read_text().endswith('write_db 2_4_floorplan_pdn.odb\n')
        for name,text in SCRIPTS.items():assert Path(m['physicalFlowIntegration']['scripts'][name]['path']).read_text()==text
        physical.recheck(r)
        r['pdnApplied']=True
        with pytest.raises(ValueError,match='do not run finish'):physical.require_post_cts_pdn(r)

@pytest.mark.parametrize('key,value',[
    ('PLACE_SITE','other'),('GPL_TIMING_DRIVEN','1'),('DETAIL_PLACEMENT_ARGS',''),
    ('POST_FLOORPLAN_TCL','elsewhere'),('GLOBAL_PLACEMENT_ARGS','-timing_driven'),
])
def test_conflicting_branch_settings(tmp_path,key,value):
    m,f,s=setup_case(tmp_path)
    with pytest.raises(ValueError,match='conflicting'):physical.prepare(m,f,{key:value},tmp_path/'work',s)
    assert (f/'scripts/detail_place.tcl').read_text()==SCRIPTS['detail_place.tcl']

def test_stale_private_preimage_and_source_copy_rejected(tmp_path):
    m,f,s=setup_case(tmp_path)
    (f/'scripts/cts.tcl').write_text('changed')
    with pytest.raises(ValueError,match='private flow script differs'):physical.prepare(m,f,{},tmp_path/'work',s)
    (f/'scripts/cts.tcl').write_text(SCRIPTS['cts.tcl'])
    source=tmp_path/'original'
    alias=tmp_path/'same';(alias/'scripts').mkdir(parents=True)
    for name in SCRIPTS:(alias/'scripts'/name).symlink_to(source/name)
    with pytest.raises(ValueError,match='separate private'):physical.prepare(m,alias,{},tmp_path/'work',s)

def test_common_policy_hash_and_selected_site_mismatch(tmp_path):
    m,f,s=setup_case(tmp_path)
    m['commonPhysicalIntegration']['helper']['sha256']='0'*64
    with pytest.raises(ValueError,match='common pair'):physical.prepare(m,f,{},tmp_path/'work',s)
    m['commonPhysicalIntegration']=copy.deepcopy(m['physicalFlowIntegration'])
    s['site']='research'
    with pytest.raises(ValueError,match='sites differ'):physical.prepare(m,f,{},tmp_path/'work',s)
    s['site']='unithd'
    m['physicalFlowIntegration']['policy']['sha256']='0'*64
    m['commonPhysicalIntegration']=copy.deepcopy(m['physicalFlowIntegration'])
    with pytest.raises(ValueError,match='changed'):physical.prepare(m,f,{},tmp_path/'work',s)

def test_tampered_generated_output_and_unsupported_script(tmp_path):
    m,f,r,v=prepare(tmp_path)
    Path(v['POST_FLOORPLAN_TCL']).write_text('# tamper')
    with pytest.raises(ValueError,match='changed'):physical.recheck(r)
    with pytest.raises(ValueError,match='preimage'):physical.overlay(dict(SCRIPTS,cts='wrong',**{'cts.tcl':'# changed'}),tmp_path/'x')

def test_real_make_parse_bound_values(tmp_path):
    _,_,_,values=prepare(tmp_path)
    make=tmp_path/'capture.mk'
    make.write_text('all:\n\t@printf "%s\\n" "$(PLACE_SITE)" "$(DETAIL_PLACEMENT_ARGS)" "$(GPL_TIMING_DRIVEN)"\n')
    proc=subprocess.run(['make','--no-print-directory','-f',str(make),*[k+'='+v for k,v in values.items()]],
                        text=True,capture_output=True,timeout=5,check=True)
    assert proc.stdout.splitlines()==['unithd','-use_diamond_legalizer -max_displacement {516 272}','0']

# Harmless Tcl DB objects: no OpenROAD or manufactured native observations.
MOCK=r'''
namespace eval ord {proc get_db_block {} {return block}}
namespace eval gpl {proc get_global_placement_uniform_density {args} {return 0.20}}
namespace eval odb {proc dbRow_destroy {row} {set ::rows [lsearch -all -inline -not -exact $::rows $row]}}
proc block {method} {switch $method {getRows {return $::rows} getInsts {return {i1 i2}}}}
proc site {method} {switch $method {getName {return unithd} getWidth {return 10} getHeight {return 10}}}
proc r0 {method} {switch $method {getOrient {return R0} getSite {return site} getBBox {return b0}}}
proc r1 {method} {switch $method {getOrient {return MX} getSite {return site} getBBox {return b1}}}
proc r2 {method} {switch $method {getOrient {return R0} getSite {return site} getBBox {return b2}}}
proc b0 {method} {switch $method {xMin {return 0} xMax {return 100} yMin {return 0} yMax {return 10}}}
proc b2 {method} {switch $method {xMin {return 0} xMax {return 100} yMin {return 20} yMax {return 30}}}
proc i1 {method} {return m1}
proc i2 {method} {return m2}
proc m1 {method} {switch $method {getSite {return site} getWidth {return 50} getHeight {return 10}}}
proc m2 {method} {switch $method {getSite {return site} getWidth {return 50} getHeight {return 10}}}
set rows {r0 r1 r2}
'''

def tcl(root,before='',after=''):
    script=root/'test.tcl'
    script.write_text(MOCK+'\n'+before+'\n'+physical.row_hook('unithd')+'\n'+after)
    return subprocess.run(['tclsh',str(script)],capture_output=True,text=True,timeout=5)

def test_tcl_filter_and_exact_retained_density(tmp_path):
    r=tcl(tmp_path,after='puts "DENSITY=[acg_physical_density]"\nputs "ROWS=$rows"')
    assert r.returncode==0,r.stderr
    assert 'DENSITY=0.56' in r.stdout and 'ROWS=r0 r2' in r.stdout

@pytest.mark.parametrize('before,message',[
 ('proc b2 {method} {switch $method {xMin {return 0} xMax {return 100} yMin {return 10} yMax {return 20}}}','alternate-row gap'),
 ('proc m2 {method} {switch $method {getSite {return site} getWidth {return 110} getHeight {return 10}}}','width fragmentation'),
 ('proc m2 {method} {switch $method {getSite {return site} getWidth {return 50} getHeight {return 20}}}','site/height differs'),
 ('proc r1 {method} {return R90}','unsupported physical row orientation'),
 ('namespace eval gpl {proc get_global_placement_uniform_density {args} {return NaN}}','invalid native density'),
])
def test_tcl_reject_actual_geometry_failure(tmp_path,before,message):
    r=tcl(tmp_path,before,after='acg_physical_density')
    assert r.returncode!=0 and message in r.stderr,r.stderr



def test_hardlinked_original_never_mutated(tmp_path):
    m,f,s=setup_case(tmp_path)
    target=f/'scripts/cts.tcl';target.unlink()
    import os
    os.link(str(tmp_path/'original/cts.tcl'),str(target))
    with pytest.raises(ValueError,match='separate private'):physical.prepare(m,f,{},tmp_path/'work',s)
    assert target.read_text()==SCRIPTS['cts.tcl']

def test_site_name_cannot_inject_tcl():
    with pytest.raises(ValueError,match='sites differ'):
        physical.selected_site('MACRO cell\n SITE bad$site ;\nEND cell\n','bad$site')

@pytest.fixture
def handoff_case(tmp_path,monkeypatch):
    # Test-only producer records. The stage's real technology allowlist is
    # deliberately not claimed by this fixture; no native executable is run.
    import pdn_landing_stage_v4 as stage
    def synthetic_validate(req):
        assert req['schema']=='acg.placed-pdn-stage.v1' and req['eligibleForFlow'] is False
        for path,sha in req['bindings'].items():physical.checked({'path':path,'sha256':sha})
    monkeypatch.setattr(stage,'validate',synthetic_validate)
    m,f,r,v=prepare(tmp_path/'physical')
    cts=tmp_path/'4_cts.odb';cts.write_bytes(b'test-only actual-CTS placeholder')
    source=tmp_path/'actual-cts-closure.json'
    bindings={ref['path']:ref['sha256'] for ref in [physical.reference(cts),r['openroad'],r['technology'],r['selectedLef']]}
    source.write_text(json.dumps({'bindings':bindings}))
    handoff=physical.prepare_handoff(r,physical.reference(cts),physical.reference(source),r['openroad'],r['technology'],tmp_path/'handoff')
    return handoff,cts

def retained_synthetic_output(handoff,tmp_path):
    # Synthetic API-contract fixture, explicitly NOT native or admission proof.
    request=json.loads(physical.checked(handoff['request']).read_text())
    out=Path(handoff['outputDir']);out.mkdir()
    candidate=out/'candidate.odb';candidate.write_bytes(b'test-only PG candidate')
    ledger={'schema':'acg.pdn-landing-ledger.v1','qualification':'necessary_screen_only',
            'geometryDigest':handoff['sourceSnapshot']['sha256'],'technologyDigest':handoff['technology']['sha256'],
            'netsWithoutSelection':[],'selected':[{'net':'VDD'},{'net':'VSS'}]}
    (out/'ledger.json').write_text(json.dumps(ledger))
    pg={name:{'seedCount':2,'unconnectedSeedIndexes':[],'allSeedsReachMet5':True} for name in ('VDD','VSS')}
    result={'schema':'acg.placed-pdn-stage-result.v1','diagnosticOnly':True,'eligibleForFlow':False,
            'candidateOdbSha256':physical.reference(candidate)['sha256'],'requestSha256':handoff['request']['sha256'],
            'candidateCount':4,'selectedCount':2,'readback':{'schema':'acg.pdn-landing-readback.v1',
            'qualification':'geometry_only','union':{'exact':True,'mismatches':[]},'pgGraph':pg}}
    (out/'result.json').write_text(json.dumps(result))
    runner=tmp_path/'execution';runner.mkdir()
    invocation={'argv':[request['openroadExecutable'],'-exit','-threads','1','-python',request['stagePath']],
                'requestSha256':handoff['request']['sha256'],'threadEnvironment':{
                'ACG_PDN_REQUEST':handoff['request']['path'],'ACG_PDN_REQUEST_SHA256':handoff['request']['sha256'],
                'OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1'}}
    (runner/'invocation.json').write_text(json.dumps(invocation))
    execution=runner/'result.json'
    execution.write_text(json.dumps({'schema':'acg.placed-pdn-stage-execution.v1','status':'PASS','eligibleForFlow':False,
        'revalidationErrors':[],'process':{'status':'COMPLETED','exitCode':0,'groupAbsent':True}}))
    return physical.reference(execution)

def test_exact_handoff_and_resume_never_reruns_wired_candidate(handoff_case,tmp_path):
    h,cts=handoff_case
    source=Path(h['sourceSnapshot']['path']).read_bytes()
    assert physical.handoff_action(h,physical.reference(cts))['action']=='run-pdn'
    execution=retained_synthetic_output(h,tmp_path)
    action=physical.handoff_action(h,physical.reference(cts),execution)
    assert action['action']=='publish-candidate'
    shutil.copyfile(action['candidate']['path'],cts)
    assert physical.handoff_action(h,physical.reference(cts),execution)['action']=='reuse-verified-candidate'
    assert Path(h['sourceSnapshot']['path']).read_bytes()==source
    with pytest.raises(ValueError,match='unverified changed'):physical.handoff_action(h,physical.reference(cts))
    cts.write_bytes(b'changed checkpoint even with same logical instance count')
    with pytest.raises(ValueError,match='neither exact source'):physical.handoff_action(h,physical.reference(cts),execution)

@pytest.mark.parametrize('change,message',[
    (lambda r:r.update(requestSha256='0'*64),'result/candidate differs'),
    (lambda r:r['readback']['union'].update(exact=False),'geometry readback failed'),
    (lambda r:r['readback']['pgGraph']['VSS'].update(unconnectedSeedIndexes=[1]),'not connected'),
    (lambda r:r['readback']['pgGraph']['VDD'].update(seedCount=True),'not connected'),
    (lambda r:r.update(selectedCount=True),'ledger differs'),
])
def test_unverified_or_partial_pg_results_cannot_publish(handoff_case,tmp_path,change,message):
    h,cts=handoff_case;execution=retained_synthetic_output(h,tmp_path)
    path=Path(h['outputDir'])/'result.json';result=json.loads(path.read_text());change(result);path.write_text(json.dumps(result))
    with pytest.raises(ValueError,match=message):physical.handoff_action(h,physical.reference(cts),execution)

def test_candidate_invocation_and_common_helper_tampering_rejected(handoff_case,tmp_path):
    h,cts=handoff_case;execution=retained_synthetic_output(h,tmp_path)
    candidate=Path(h['outputDir'])/'candidate.odb';candidate.write_bytes(b'tampered')
    with pytest.raises(ValueError,match='candidate differs'):physical.verified_handoff(h,execution)
    candidate.write_bytes(b'test-only PG candidate')
    invocation=Path(execution['path']).with_name('invocation.json')
    value=json.loads(invocation.read_text());value['argv'][3]='2';invocation.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='invocation differs'):physical.verified_handoff(h,execution)
    h['physical']['commonInput']['pdn']['helpers'][0]['sha256']='0'*64
    with pytest.raises(ValueError,match='changed'):physical.handoff_action(h,physical.reference(cts))

def test_unclean_execution_and_wrong_checkpoint_path(handoff_case,tmp_path):
    h,cts=handoff_case;execution=retained_synthetic_output(h,tmp_path)
    path=Path(execution['path']);value=json.loads(path.read_text());value['process']['groupAbsent']=False
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='clean up'):physical.verified_handoff(h,physical.reference(path))
    clone=tmp_path/'other.odb';shutil.copyfile(cts,clone)
    with pytest.raises(ValueError,match='wrong CTS checkpoint'):physical.handoff_action(h,physical.reference(clone))

def test_malformed_common_pdn_policy_cannot_be_manual_pass(tmp_path):
    m,f,s=setup_case(tmp_path)
    policy=Path(m['physicalFlowIntegration']['pdn']['policy']['path'])
    value=json.loads(policy.read_text());value['threads']=True;policy.write_text(json.dumps(value))
    m['physicalFlowIntegration']['pdn']['policy']=physical.reference(policy)
    m['commonPhysicalIntegration']=copy.deepcopy(m['physicalFlowIntegration'])
    with pytest.raises(ValueError,match='unsupported common PDN policy'):physical.prepare(m,f,{},tmp_path/'work',s)

def test_real_stage_rejects_unsupported_synthetic_technology(tmp_path):
    # No bypass of the stage's real technology guard in production code.
    m,f,r,v=prepare(tmp_path/'physical')
    cts=tmp_path/'4_cts.odb';cts.write_bytes(b'synthetic')
    source=tmp_path/'source.json'
    source.write_text(json.dumps({'bindings':{x['path']:x['sha256'] for x in [physical.reference(cts),r['openroad'],r['technology']]}}))
    with pytest.raises(ValueError,match='unsupported technology'):
        physical.prepare_handoff(r,physical.reference(cts),physical.reference(source),r['openroad'],r['technology'],tmp_path/'handoff')

def test_final_inventory_derives_added_selected_support_and_rejects_hidden_hd(tmp_path):
    from types import SimpleNamespace as O
    import support_role_integration_v1 as support
    from test_support_role_integration_v1 import fixture as support_fixture
    manifest=support_fixture.__wrapped__(tmp_path)
    report,_=support.prepare(manifest,{},tmp_path/'support.json')
    def net(name,typ,special=True):
        return O(getName=lambda:name,getSigType=lambda:typ,isSpecial=lambda:special)
    vdd=net('VDD','POWER');vss=net('VSS','GROUND')
    def inst(name,master='buf',bad=False):
        def term(pin,typ,net):
            return O(getMTerm=lambda:O(getName=lambda:pin,getSigType=lambda:typ),getNet=lambda:net)
        return O(getName=lambda:name,getMaster=lambda:O(getName=lambda:master),
            getOrient=lambda:'R0',getPlacementStatus=lambda:'PLACED',
            getITerms=lambda:[term('VPWR','POWER',vss if bad else vdd),term('VGND','GROUND',vss)])
    items=[inst('mapped'),inst('new_cts_support')]
    block=O(getInsts=lambda:items)
    first=physical.final_native_inventory(block,manifest,report)
    items.append(inst('new_filler','fill'))
    # The test catalog's real fixture uses its declared filler name, not a HD default.
    filler=report['roles']['filler'][0]['cell']
    items[-1]=inst('new_filler',filler)
    final=physical.final_native_inventory(block,manifest,report)
    assert first['instanceCount']==2 and final['instanceCount']==3
    assert final['masterCounts'][filler]>=1
    items.append(inst('hidden','sky130_fd_sc_hd__unselected_1'))
    with pytest.raises(ValueError,match='unapproved final master'):physical.final_native_inventory(block,manifest,report)
    items.pop();items.append(inst('miswired',bad=True))
    with pytest.raises(ValueError,match='SpecialNet'):physical.final_native_inventory(block,manifest,report)


def test_final_regular_route_decoder_keeps_segments_vias_and_rectangles(monkeypatch):
    from types import SimpleNamespace as O
    import pdn_landing_odb_v1 as collector
    def box(layer,coords):
        return O(getTechLayer=lambda:O(getName=lambda:layer),xMin=lambda:coords[0],yMin=lambda:coords[1],xMax=lambda:coords[2],yMax=lambda:coords[3])
    via=O(getBoxes=lambda:[box('met1',[-2,-2,2,2]),box('via',[-1,-1,1,1]),box('met2',[-2,-2,2,2])])
    class Shape:
        value=None
        def isVia(self):return self.value=='via'
        def getTechVia(self):return None
        def getVia(self):return via
        def getViaXY(self):return [10,20]
        def __getattr__(self,name):return getattr(self.value,name)
    shapes={2:box('met2',[1,1,5,2]),3:'via',4:box('met3',[5,1,8,4])}
    class Decoder:
        END_DECODE=0;PATH=1;JUNCTION=2;SHORT=3;VWIRE=4;POINT=5;POINT_EXT=6;TECH_VIA=7;VIA=8;RECT=9;ITERM=10;BTERM=11;RULE=12
        def begin(self,wire):self.index=-1
        def next(self):
            self.index+=1
            return [self.PATH,self.POINT,self.POINT,self.VIA,self.RECT,self.END_DECODE][self.index]
        def getJunctionId(self):return self.index
    wire=O(getShape=lambda index,shape:setattr(shape,'value',shapes[index]))
    net=O(getName=lambda:'signal',getWire=lambda:wire)
    block=O(getNets=lambda:[net])
    def initial(view,*args):
        assert view.getNets()[0].getWire() is None
        return {'wires':[],'seeds':[],'obstacles':[]}
    monkeypatch.setattr(collector,'collect',initial)
    odb=O(dbWireDecoder=Decoder,dbShape=Shape)
    actual=physical._collect_final(block,odb)
    assert actual['regularWireNetCount']==1 and len(actual['regularWires'])==5
    assert {'net':None,'layer':'via','box':[9,19,11,21]} in actual['regularWires']
    assert {'net':None,'layer':'met3','box':[5,1,8,4]} in actual['regularWires']
    original_next=Decoder.next
    def unknown(self):
        op=original_next(self)
        return 999 if op==self.RECT else op
    monkeypatch.setattr(Decoder,'next',unknown)
    with pytest.raises(ValueError,match='unsupported final wire opcode'):physical._collect_final(block,odb)
    monkeypatch.setattr(Decoder,'next',original_next)
    shapes[4]=box('unmapped',[5,1,8,4])
    with pytest.raises(ValueError,match='unsupported geometry layer'):physical._collect_final(block,odb)

def test_final_audit_loads_exact_final_odb_and_detects_read_mutation(tmp_path,monkeypatch):
    from types import SimpleNamespace as O
    import sys
    path=tmp_path/'final.odb';path.write_bytes(b'synthetic-final')
    ref=physical.reference(path);loaded=[]
    class Design:
        def __init__(self,tech):pass
        def readDb(self,p):loaded.append(p)
        def getBlock(self):return 'fresh final block'
    monkeypatch.setitem(sys.modules,'openroad',O(Tech=lambda:None,Design=Design))
    monkeypatch.setitem(sys.modules,'odb',O())
    monkeypatch.setattr(physical,'_audit_final_block',lambda block,*args: {'block':block})
    result=physical.audit_final_native(ref,{},None,None,None)
    assert result=={'block':'fresh final block'} and loaded==[str(path)]
    class Changed(Design):
        def readDb(self,p):Path(p).write_bytes(b'mutated during native read')
    monkeypatch.setitem(sys.modules,'openroad',O(Tech=lambda:None,Design=Changed))
    with pytest.raises(ValueError,match='changed'):physical.audit_final_native(ref,{},None,None,None)



def test_pdn_new_dependency_cannot_escape_common_closure(tmp_path,monkeypatch):
    import pdn_landing_stage_prepare_v4 as prep
    manifest,flow,support=setup_case(tmp_path)
    monkeypatch.setattr(prep,'MODULES',list(prep.MODULES)+['unexpected_helper.py'])
    with pytest.raises(ValueError,match='dependency list changed'):
        physical.validate_pdn(manifest['physicalFlowIntegration']['pdn'])


def test_common_v4_handoff_forwards_1200s_and_rejects_legacy_timeout(handoff_case):
    handoff,cts=handoff_case
    path=Path(handoff['request']['path']);request=json.loads(path.read_text())
    assert request['timeoutSeconds']==1200 and request['cleanupSeconds']==4
    assert request['stagePath'].endswith('/pdn_landing_stage_v4.py')
    assert request['runnerPath'].endswith('/pdn_landing_stage_runner_v4.py')
    request['timeoutSeconds']=180;path.write_text(json.dumps(request))
    handoff['request']=physical.reference(path)
    with pytest.raises(ValueError,match='request policy differs'):
        physical.handoff_action(handoff,physical.reference(cts))
