"""Synthetic role declarations; real GNU Make parse, never a native flow."""
import hashlib
import json
import shutil
from pathlib import Path
import pytest
import support_role_integration_v1 as integration
from test_support_role_materializer_v2 import TECH, LEF, LIB, POLICY

STAGES = {'schemaVersion':'acg.support-flow-policy.v1','cts':'required','antenna':'required'}
POLICY = dict(POLICY, requiredRoles=POLICY['requiredRoles']+['cts_buffer','cts_inverter','antenna'])

def derive(lef=LEF, policy=POLICY, stages=STAGES):
    return integration.derive(TECH,lef,LIB,policy,stages)

def ref(path):
    return {'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}

def role_map(report):
    return {role:[{k:p[k] for k in ('cell','pin','inputPin')} for p in providers]
            for role,providers in report['roles'].items()}

def attach_catalog(manifest,path,report=None):
    report = report or derive()
    audit = manifest['closureAudit']
    selected = {'lef':audit['customLefFiles'][0],'liberty':audit['customLibertyFiles'][0]}
    manifest['commonGdsSha256']='b'*64
    manifest['supportBranchBindings']={k:dict(selected) for k in ('reference','treatment')}
    entry=dict(selected,roles=role_map(report))
    catalog={'schemaVersion':'acg.paired-support-master-catalog.v1',
             'commonGdsSha256':'b'*64,'branches':{k:entry for k in ('reference','treatment')}}
    target=path/'catalog.json';target.write_text(json.dumps(catalog))
    manifest['commonMasterCatalog']=ref(target)
    return catalog

def change_catalog(manifest,change):
    target=Path(manifest['commonMasterCatalog']['path'])
    obj=json.loads(target.read_text());change(obj)
    target.write_text(json.dumps(obj));manifest['commonMasterCatalog']=ref(target)

@pytest.fixture
def fixture(tmp_path):
    for name, text in [('tech',TECH),('lef',LEF),('lib',LIB),
                       ('policy',json.dumps(POLICY)),('stages',json.dumps(STAGES))]:
        (tmp_path/name).write_text(text)
    refs = {k:ref(tmp_path/v) for k,v in [('technologyLef','tech'),('rolePolicy','policy'),('flowPolicy','stages')]}
    helpers = [ref(Path(integration.__file__).with_name(n)) for n in integration.HELPERS]
    manifest = {'planSha256':'a'*64,'branch':'reference',
                'selectedLefSha256':ref(tmp_path/'lef')['sha256'],
                'selectedLibertySha256':ref(tmp_path/'lib')['sha256'],
                'closureAudit':{'customLefFiles':[ref(tmp_path/'lef')],'customLibertyFiles':[ref(tmp_path/'lib')]},
                'supportRoleIntegration':dict(schemaVersion='acg.support-integration-input.v1',helpers=helpers,**refs)}
    attach_catalog(manifest,tmp_path)
    return manifest

def test_exact_selected_inputs_and_common_policy(fixture,tmp_path):
    report, variables = integration.prepare(fixture,{},tmp_path/'report.json')
    assert variables['CTS_BUF_LIST']=='buf' and variables['CTS_ARGS']==''
    assert variables['TIEHI_CELL_AND_PORT']=='tie H'
    assert report['inputs']['lef']['sha256']==fixture['selectedLefSha256']
    assert report['planSha256']==fixture['planSha256']
    assert not report['eligibleForFlow']

def test_two_branches_derive_own_names_same_algorithm():
    a=derive()
    b=integration.derive(TECH,LEF.replace('MACRO buf','MACRO research_buf').replace('END buf','END research_buf'),LIB.replace('cell ("buf")','cell ("research_buf")'),POLICY,STAGES)
    assert a['makeBindings']['CTS_BUF_LIST']=='buf'
    assert b['makeBindings']['CTS_BUF_LIST']=='research_buf'
    assert b['makeBindings']['MIN_BUF_CELL_AND_PORTS']=='research_buf A Y'
    assert a['stagePolicy']==b['stagePolicy']

@pytest.mark.parametrize('change',[
    lambda m:m.pop('supportRoleIntegration'),
    lambda m:m['supportRoleIntegration']['helpers'].pop(),
    lambda m:m.update(selectedLefSha256='0'*64),
    lambda m:m['closureAudit']['customLibertyFiles'].append(m['closureAudit']['customLibertyFiles'][0]),
    lambda m:m['supportRoleIntegration']['rolePolicy'].update(sha256='0'*64),
])
def test_missing_stale_extra_closure(fixture,tmp_path,change):
    change(fixture)
    with pytest.raises(ValueError):
        integration.prepare(fixture,{},tmp_path/'report.json')

def test_required_roles_never_silently_disable():
    with pytest.raises(ValueError,match='missing roles'):
        derive(lef=LEF.replace(',cts_buffer:Y',''))
    with pytest.raises(ValueError,match='omits'):
        derive(policy=dict(POLICY,requiredRoles=[x for x in POLICY['requiredRoles'] if x!='antenna']))
    with pytest.raises(ValueError,match='mandatory'):
        derive(stages=dict(STAGES,cts='disabled'))
    with pytest.raises(ValueError,match='missing roles'):
        derive(lef=LEF[:LEF.index('MACRO dio')])

def test_optional_antenna_requires_frozen_off():
    report=derive(stages=dict(STAGES,antenna='disabled-by-frozen-flow'))
    with pytest.raises(ValueError,match='already be explicit'):
        integration.bind_variables({},report)
    off={k:'1' for k in report['makeBindings'] if k.startswith('SKIP_ANTENNA')}
    assert integration.bind_variables(off,report)['SKIP_ANTENNA_REPAIR']=='1'

def test_competing_cli_cts_bypass_rejected():
    with pytest.raises(ValueError,match='conflicting'):
        integration.bind_variables({'CTS_ARGS':'-buf_list stock'},derive())

def test_actual_make_final_values_and_hidden_override(fixture,tmp_path):
    report,variables=integration.prepare(fixture,{},tmp_path/'report.json')
    flow=tmp_path/'flow';flow.mkdir()
    makefile=flow/'Makefile'
    makefile.write_text('TAP_CELL_NAME = hd_tap\nCTS_BUF_LIST = hd_buf\nFILL_CELLS = hd_fill\n')
    make=Path(shutil.which('make')).resolve()
    out=integration.capture(make,flow,variables,report,tmp_path/'probe.mk')
    assert out['makeBindings']['TAP_CELL_NAME']=='tap'
    assert out['makeBindings']['CTS_BUF_LIST']=='buf'
    assert not out['eligibleForFlow'] and out['processExitCode']==0
    makefile.write_text('override CTS_BUF_LIST := hd_buf\n')
    with pytest.raises(ValueError,match='hidden/missing'):
        integration.capture(make,flow,variables,report,tmp_path/'probe.mk')

def test_mutated_source_after_preparation(fixture,tmp_path):
    report,variables=integration.prepare(fixture,{},tmp_path/'report.json')
    Path(report['inputs']['lef']['path']).write_text(LEF+'\n')
    with pytest.raises(ValueError,match='hash mismatch'):
        integration.recheck(report)

def test_no_manual_qualification_authority():
    report=derive()
    report.update(eligibleForFlow=True,qualified=True)
    with pytest.raises(ValueError,match='admission unavailable'):
        integration.require_native_qualification(report)

@pytest.mark.parametrize('bad_catalog',[False,True])
def test_paired_adapter_blocks_before_any_native_target(fixture,tmp_path,monkeypatch,bad_catalog):
    import paired_ibex
    import scan_ibex_inputs
    flow=tmp_path/'flow';flow.mkdir();(flow/'Makefile').write_text('')
    monkeypatch.setattr(paired_ibex,'configure_locked_python',lambda *a:None)
    monkeypatch.setattr(paired_ibex,'checked_snapshot',lambda *a:flow)
    audited=[]
    monkeypatch.setattr(scan_ibex_inputs,'audit',lambda m:audited.append(m))
    monkeypatch.setattr(scan_ibex_inputs,'verify',lambda ref:Path(ref['path']))
    def forbidden(*args):
        pytest.fail('native target reached with unqualified support inputs')
    monkeypatch.setattr(paired_ibex,'_run_make',forbidden)
    variables={}
    refs={}
    for key in ('DESIGN_CONFIG','RCX_RULES','SDC_FILE','OPENROAD_EXE','YOSYS_EXE'):
        variables[key]=str(tmp_path/key);Path(variables[key]).write_text('');refs[key]={'path':variables[key],'sha256':'a'*64}
    selected={'BC_LIB_FILES':fixture['closureAudit']['customLibertyFiles'][0]['path'],
              'WC_LIB_FILES':fixture['closureAudit']['customLibertyFiles'][0]['path'],
              'TC_LIB_FILES':fixture['closureAudit']['customLibertyFiles'][0]['path'],
              'LIB_FILES':fixture['closureAudit']['customLibertyFiles'][0]['path'],
              'SC_LEF':fixture['closureAudit']['customLefFiles'][0]['path'],
              'GDS_FILES':str(tmp_path/'branch.gds')}
    variables.update(selected);variables['PWR_NETS_VOLTAGES']='VDD 1.8'
    fixture['closureAudit'].update(customGdsFiles=[{'path':variables['GDS_FILES'],'sha256':'b'*64}],
                                   resolvedConfig={k:[v] for k,v in selected.items()})
    fixture.update(schemaVersion='acg.paired-ibex-native.v1',timeoutSeconds=30,
                   activity={'kind':'global','label':'synthetic test only','activity':0.1,'duty':0.5},renderedSdc=refs['SDC_FILE'],
                   flowSource=str(flow),flowInventory={},makeExecutable={'path':shutil.which('make')},
                   commonGdsSha256='b'*64,makeVariables=variables,frozenInputs=refs,seed=0)
    if bad_catalog:
        change_catalog(fixture,lambda c:c['branches']['reference']['roles'].update(hidden=[]))
    with pytest.raises(ValueError,match='catalog' if bad_catalog else 'Support native admission unavailable'):
        paired_ibex.execute_native(fixture,tmp_path/'native-output')
    if bad_catalog:
        assert audited==[]
        assert not (tmp_path/'native-output'/'support-capture.json').exists()
        return
    observed=json.loads((tmp_path/'native-output'/'support-capture.json').read_text())
    assert observed['makeBindings']['CTS_BUF_LIST']=='buf'
    assert not (tmp_path/'native-output'/'synth.log').exists()
    assert len(audited)==1
    assert audited[0]['supportMasters']==sorted(derive()['cells'])
    assert 'supportMasters' not in fixture['closureAudit']

def test_inherited_make_control_rejected(fixture,tmp_path,monkeypatch):
    report,variables=integration.prepare(fixture,{},tmp_path/'report.json')
    monkeypatch.setenv('MAKEFLAGS','TAP_CELL_NAME=stock')
    with pytest.raises(ValueError,match='inherited Make'):
        integration.capture('/usr/bin/make',tmp_path,variables,report,tmp_path/'probe.mk')

def live(pid):
    status=Path('/proc')/str(pid)/'stat'
    try:
        return status.read_text().split(') ',1)[1].split()[0]!='Z'
    except FileNotFoundError:
        return False

def test_make_timeout_kills_parse_sleeper(fixture,tmp_path):
    import time
    import subprocess
    report,variables=integration.prepare(fixture,{},tmp_path/'report.json')
    flow=tmp_path/'flow';flow.mkdir()
    pidfile=tmp_path/'sleeper.pid'
    (flow/'Makefile').write_text('$(shell echo $$$$ > '+str(pidfile)+'; sleep 30)\n')
    start=time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        integration.capture(shutil.which('make'),flow,variables,report,tmp_path/'probe.mk',timeout=0.2)
    assert time.monotonic()-start<3
    pid=int(pidfile.read_text())
    for _ in range(100):
        if not live(pid):
            break
        time.sleep(.01)
    assert not live(pid)

def test_sigterm_parent_cleans_separate_make_group(fixture,tmp_path):
    import os
    import signal
    import subprocess
    import sys
    import time
    report,variables=integration.prepare(fixture,{},tmp_path/'report.json')
    flow=tmp_path/'flow';flow.mkdir()
    pidfile=tmp_path/'sleeper.pid'
    (flow/'Makefile').write_text('$(shell echo $$$$ > '+str(pidfile)+'; sleep 30)\n')
    payload=tmp_path/'capture.json';payload.write_text(json.dumps([report,variables]))
    script=('import sys,json;sys.path.insert(0,sys.argv[1]);import support_role_integration_v1 as m;'
            'r,v=json.load(open(sys.argv[2]));m.capture(sys.argv[3],sys.argv[4],v,r,sys.argv[5])')
    proc=subprocess.Popen([sys.executable,'-c',script,str(Path(integration.__file__).parent),
                           str(payload),shutil.which('make'),str(flow),str(tmp_path/'probe.mk')],
                          start_new_session=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    pid=None
    try:
        end=time.monotonic()+3
        while not pidfile.exists() and time.monotonic()<end:
            time.sleep(.01)
        assert pidfile.exists()
        pid=int(pidfile.read_text())
        proc.send_signal(signal.SIGTERM)  # signal only Python, not its Make session
        stdout,stderr=proc.communicate(timeout=3)
        assert proc.returncode!=0 and b'cancelled' in stderr
        for _ in range(100):
            if not live(pid):
                break
            time.sleep(.01)
        assert not live(pid)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid,signal.SIGKILL);proc.wait(timeout=1)
        if pid and live(pid):
            os.killpg(os.getpgid(pid),signal.SIGKILL)


def test_catalog_real_branch_projection_distinct_names(fixture,tmp_path):
    from copy import deepcopy
    # HD-style names on synthetic geometry: this is not an official-cell PV test.
    hdlef=LEF;hdlib=LIB
    for name in sorted(derive()['cells'],key=len,reverse=True):
        hd='sky130_fd_sc_hd__'+name+'_1'
        hdlef=hdlef.replace('MACRO '+name+'\n','MACRO '+hd+'\n').replace('END '+name+'\n','END '+hd+'\n')
        hdlib=hdlib.replace('cell ("'+name+'")','cell ("'+hd+'")')
    Path(fixture['closureAudit']['customLefFiles'][0]['path']).write_text(hdlef)
    Path(fixture['closureAudit']['customLibertyFiles'][0]['path']).write_text(hdlib)
    fixture['closureAudit']['customLefFiles']=[ref(tmp_path/'lef')]
    fixture['closureAudit']['customLibertyFiles']=[ref(tmp_path/'lib')]
    fixture['selectedLefSha256']=ref(tmp_path/'lef')['sha256']
    fixture['selectedLibertySha256']=ref(tmp_path/'lib')['sha256']
    attach_catalog(fixture,tmp_path,integration.derive(TECH,hdlef,hdlib,POLICY,STAGES))
    reference, _=integration.prepare(fixture,{},tmp_path/'reference.json')
    treatment=deepcopy(fixture);treatment['branch']='treatment'
    lef=hdlef;lib=hdlib
    for name in sorted(reference['supportMasters'],key=len,reverse=True):
        lef=lef.replace('MACRO '+name+'\n','MACRO research_'+name+'\n').replace('END '+name+'\n','END research_'+name+'\n')
        lib=lib.replace('cell ("'+name+'")','cell ("research_'+name+'")')
    (tmp_path/'research.lef').write_text(lef);(tmp_path/'research.lib').write_text(lib)
    selected={'lef':ref(tmp_path/'research.lef'),'liberty':ref(tmp_path/'research.lib')}
    treatment['selectedLefSha256']=selected['lef']['sha256']
    treatment['selectedLibertySha256']=selected['liberty']['sha256']
    treatment['closureAudit']['customLefFiles']=[selected['lef']]
    treatment['closureAudit']['customLibertyFiles']=[selected['liberty']]
    treatment['supportBranchBindings']['treatment']=selected
    expected=integration.derive(TECH,lef,lib,POLICY,STAGES)
    change_catalog(treatment,lambda c:c['branches'].update(treatment=dict(selected,roles=role_map(expected))))
    report,_=integration.prepare(treatment,{},tmp_path/'research.json')
    assert report['supportMasters']==['research_'+x for x in reference['supportMasters']]
    assert not set(report['supportMasters']) & set(reference['supportMasters'])
    assert report['helperSources']==reference['helperSources']
    assert report['inputs']['rolePolicy']==reference['inputs']['rolePolicy']

@pytest.mark.parametrize('change',[
    lambda c:c.update(commonGdsSha256='0'*64),
    lambda c:c['branches']['treatment']['lef'].update(sha256='0'*64),
    lambda c:c['branches']['reference']['roles'].update(hidden=[]),
    lambda c:c['branches']['reference']['roles']['filler'].append({'cell':'hidden','pin':None,'inputPin':None}),
    lambda c:c['branches']['reference']['roles']['resize_buffer'][0].update(inputPin='WRONG'),
    lambda c:c['branches']['reference']['roles']['filler'].append(c['branches']['reference']['roles']['filler'][0]),
])
def test_catalog_semantic_mismatch_rejected(fixture,tmp_path,change):
    change_catalog(fixture,change)
    with pytest.raises(ValueError,match='catalog'):
        integration.prepare(fixture,{},tmp_path/'report.json')

def test_no_hidden_static_master_allowlist(fixture,tmp_path):
    fixture['closureAudit']['supportMasters']=sorted(derive()['cells'])+['stock_hidden']
    with pytest.raises(ValueError,match='hidden support masters'):
        integration.prepare(fixture,{},tmp_path/'report.json')

def test_catalog_rechecked_after_preparation(fixture,tmp_path):
    report,_=integration.prepare(fixture,{},tmp_path/'report.json')
    Path(fixture['commonMasterCatalog']['path']).write_text('{}')
    with pytest.raises(ValueError,match='hash mismatch'):
        integration.recheck(report)
