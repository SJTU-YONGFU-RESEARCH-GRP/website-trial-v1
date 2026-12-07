"""Synthetic geometry/interface fixtures only. No native/PPA qualification."""
import copy
import hashlib
import importlib.util
import json
import struct
import sys
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts/acg_cellgen'))
from physical_bringup_prepare import prepare, checked, gds_names, policy


def ref(path,data):
    if isinstance(data,str):data=data.encode()
    path.write_bytes(data)
    return {'path':str(path),'sha256':hashlib.sha256(data).hexdigest()}


@pytest.fixture
def package(tmp_path):
    pins='''PIN A
DIRECTION INPUT ;
END A
PIN Y
DIRECTION OUTPUT ;
END Y
PIN VP
USE POWER ;
END VP
PIN VG
USE GROUND ;
END VG'''
    lef='MACRO cell\nSITE site ;\nSIZE 2 BY 2.7 ;\n'+pins+'\nEND cell\n'
    lef+='MACRO tie\nSITE site ;\nSIZE 2 BY 2.7 ;\nPIN Y\nDIRECTION OUTPUT ;\nEND Y\nPIN VP\nUSE POWER ;\nEND VP\nPIN VG\nUSE GROUND ;\nEND VG\nEND tie\n'
    rec=lambda k,v:struct.pack('>HBB',len(v)+4,k,6)+v
    gds=rec(6,b'cell')+struct.pack('>HBB',4,4,0)
    cell={'type':'source_inv','parameters':{},'connections':{'A':[2],'Y':[3]},'port_directions':{'A':'input','Y':'output'}}
    mapped={'modules':{'top':{'ports':{'a':{'direction':'input','bits':[2]},'y':{'direction':'output','bits':[3]}},'cells':{'i':cell}}}}
    evidence=ref(tmp_path/'evidence.json','{"synthetic":true}')
    mapping={'source_inv':{'master':'cell','pins':{'A':'A','Y':'Y'},'pg':{'VP':'VDD','VG':'VSS'},'semanticEvidence':evidence}}
    support={r:[{'master':'cell','pin':'Y'}] for r in ('tie_high','tie_low','resize_buffer','cts_buffer','cts_inverter','well_tap','filler')}
    support['antenna']=[]
    for role in ('tie_high','tie_low'):support[role]=[{'master':'tie','pin':'Y'}]
    branch={'lefFiles':[ref(tmp_path/'cell.lef',lef)],'mapping':mapping,'support':support}
    return {'schemaVersion':'acg.physical-bringup-request.v1','mapped':ref(tmp_path/'mapped.json',json.dumps(mapped)),
            'top':'top','sdc':ref(tmp_path/'sdc','create_clock -period 100 [get_ports a]'),
            'technologyLef':ref(tmp_path/'tech.lef','VERSION 5.8 ;'), 'commonGds':ref(tmp_path/'cells.gds',gds),
            'gdsSources':{'reference':[],'treatment':[]},'policy':{'utilizationPercent':30,'aspectRatio':1,'marginUm':1,'orientations':['R0'],'cts':'not-run-at-floorplan','antenna':'not-run-at-floorplan'},
            'branches':{'reference':branch,'treatment':copy.deepcopy(branch)}}


def test_same_policy_physical_only(package,tmp_path):
    r=prepare(package,tmp_path/'out')
    assert r['ready'] and r['mappedCellCounts']=={'source_inv':1}
    assert r['eligibleForPpa'] is False and r['eligibleForFlow'] is False
    assert r['branches']['reference']==r['branches']['treatment']


@pytest.mark.parametrize('mutation,reason',[
    (lambda b:b['mapping']['source_inv']['pins'].update(A='Y'),'target pins'),
    (lambda b:b['mapping'].update(hidden=b['mapping']['source_inv']),'mapped type set'),
    (lambda b:b['mapping']['source_inv'].update(master='HD_fallback'),'missing'),
    (lambda b:b['mapping']['source_inv'].update(pg={'VP':'VDD'}),'all-PG'),
    (lambda b:b['mapping']['source_inv']['pins'].update(A='Y',Y='A'),'direction'),
    (lambda b:b['support'].update(hidden=[]),'support role set'),
    (lambda b:b['support'].update(tie_low=[]),'missing support'),
    (lambda b:b['support']['filler'][0].update(master='absent'),'support absent'),
])
def test_fail_closed_branch(package,tmp_path,mutation,reason):
    mutation(package['branches']['treatment'])
    r=prepare(package,tmp_path/'out')
    assert not r['ready'] and reason in r['missing']['treatment']
    assert 'reference' in r['branches']


def test_missing_branch_no_hd_fallback(package,tmp_path):
    package['branches']['treatment']=None
    r=prepare(package,tmp_path/'out')
    assert not r['ready'] and set(r['branches'])=={'reference'}


def test_hash_mismatch(package,tmp_path):
    Path(package['mapped']['path']).write_text('{}')
    with pytest.raises(ValueError,match='hash'):prepare(package,tmp_path/'out')


def test_truncated_gds():
    with pytest.raises(ValueError,match='malformed'):gds_names(b'\x00\x08\x06\x06x')


def test_unknown_primitive(package,tmp_path):
    m=json.loads(checked(package['mapped']));m['modules']['top']['cells']['i']['type']='$and'
    package['mapped']=ref(tmp_path/'mapped2.json',json.dumps(m))
    with pytest.raises(ValueError,match='primitives'):prepare(package,tmp_path/'out')


def test_bad_shared_policy(package):
    for value in (True,float('nan'),-1):
        p=copy.deepcopy(package['policy']);p['utilizationPercent']=value
        with pytest.raises(ValueError):policy(p)


def test_ref_size_and_tcl_path(tmp_path):
    r=ref(tmp_path/'large',b'12345')
    with pytest.raises(ValueError,match='size'):checked(r,4)
    r=ref(tmp_path/'bad{path}',b'a')
    with pytest.raises(ValueError,match='reference'):checked(r)


def test_physical_area_and_deferred_roles(package,tmp_path):
    package['branches']['treatment']['support']['cts_buffer']=[]
    r=prepare(package,tmp_path/'out')
    assert r['ready'] and r['branches']['treatment']['totalGeometryAreaUm2']=='5.4'
    assert 'cts_buffer' in r['branches']['treatment']['laterStageMissingRoles']


def test_runner_timeout_is_bounded_and_group_clean(package,tmp_path):
    from physical_bringup_run import execute
    prepare(package,tmp_path/'prep')
    prepared=ref(tmp_path/'pinned-prep.json',(tmp_path/'prep'/'preparation.json').read_bytes())
    executable=ref(tmp_path/'harmless-sleeper',b'#!/bin/sh\nexec sleep 10\n')
    Path(executable['path']).chmod(0o755)
    path=ROOT/'scripts/acg_cellgen/physical_bringup_native.py'
    native={'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
    with pytest.raises(RuntimeError,match='failed'):execute(prepared,executable,native,'reference',tmp_path/'run',timeout=1)
    r=json.loads((tmp_path/'run'/'execution.json').read_text())
    assert r['status']=='timeout' and r['groupEmpty'] and r['elapsedSeconds']<5


def test_runner_missing_package_no_process(package,tmp_path,monkeypatch):
    from physical_bringup_run import execute
    package['branches']['treatment']=None
    prepare(package,tmp_path/'prep')
    prepared=ref(tmp_path/'pinned-prep.json',(tmp_path/'prep'/'preparation.json').read_bytes())
    executable=ref(tmp_path/'never-run',b'not an executable')
    path=ROOT/'scripts/acg_cellgen/physical_bringup_native.py'
    native={'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
    import subprocess
    monkeypatch.setattr(subprocess,'Popen',lambda *a,**k:pytest.fail('must not enqueue native'))
    with pytest.raises(ValueError,match='not ready'):execute(prepared,executable,native,'reference',tmp_path/'run')


def test_no_common_gds_does_not_block_database_stage(package,tmp_path):
    package['commonGds']=None
    r=prepare(package,tmp_path/'out')
    assert r['ready'] and not r['commonGdsAssembled']
    assert r['branches']['treatment']['gdsMembershipMissing']==['cell']


def test_tie_with_undriven_input_rejected(package,tmp_path):
    package['branches']['treatment']['support']['tie_high']=[{'master':'cell','pin':'Y'}]
    r=prepare(package,tmp_path/'out')
    assert not r['ready'] and 'undriven signal input' in r['missing']['treatment']


def test_runner_cancellation_cleans_separate_group(package,tmp_path):
    import os,signal,threading
    from physical_bringup_run import execute
    prepare(package,tmp_path/'prep')
    prepared=ref(tmp_path/'pinned-prep.json',(tmp_path/'prep/preparation.json').read_bytes())
    executable=ref(tmp_path/'harmless-sleeper',b'#!/bin/sh\nexec sleep 10\n')
    Path(executable['path']).chmod(0o755)
    path=ROOT/'scripts/acg_cellgen/physical_bringup_native.py'
    native={'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
    before=signal.getsignal(signal.SIGTERM)
    timer=threading.Timer(.2,lambda:os.kill(os.getpid(),signal.SIGTERM));timer.start()
    try:
        with pytest.raises(KeyboardInterrupt,match='cancelled'):
            execute(prepared,executable,native,'reference',tmp_path/'run')
    finally:timer.cancel();timer.join()
    report=json.loads((tmp_path/'run/execution.json').read_text())
    assert report['groupEmpty'] and report['elapsedSeconds']<5
    assert signal.getsignal(signal.SIGTERM)==before


def test_cancel_during_spawn_owned_before_delivery_and_clean_loader(package,tmp_path,monkeypatch):
    import os,signal,subprocess
    from physical_bringup_run import execute
    prepare(package,tmp_path/'prep')
    prepared=ref(tmp_path/'pinned-prep.json',(tmp_path/'prep/preparation.json').read_bytes())
    executable=ref(tmp_path/'harmless-sleeper',b'#!/bin/sh\nexec sleep 10\n')
    Path(executable['path']).chmod(0o755)
    path=ROOT/'scripts/acg_cellgen/physical_bringup_native.py'
    native={'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
    popen=subprocess.Popen;killpg=os.killpg
    monkeypatch.setenv('LD_LIBRARY_PATH','/untrusted')
    monkeypatch.setenv('LD_PRELOAD','/untrusted.so')
    def spawn(*a,**k):
        assert 'LD_LIBRARY_PATH' not in k['env'] and 'LD_PRELOAD' not in k['env']
        assert {signal.SIGTERM,signal.SIGINT} <= signal.pthread_sigmask(signal.SIG_BLOCK,set())
        p=popen(*a,**k)
        os.kill(os.getpid(),signal.SIGTERM)  # deferred until ownership registration
        return p
    def cleanup(pgid,sig):
        if sig==signal.SIGTERM:os.kill(os.getpid(),signal.SIGTERM)  # cleanup must survive
        return killpg(pgid,sig)
    monkeypatch.setattr(subprocess,'Popen',spawn);monkeypatch.setattr(os,'killpg',cleanup)
    with pytest.raises(KeyboardInterrupt,match='cancelled'):
        execute(prepared,executable,native,'reference',tmp_path/'run')
    proc=json.loads((tmp_path/'run/process.json').read_text())
    report=json.loads((tmp_path/'run/execution.json').read_text())
    assert proc['pid']==proc['pgid'] and report['status']=='cancelled' and report['groupEmpty']


def test_collision_staging_keeps_all_bytes_and_masters(package,tmp_path):
    from physical_bringup_native import stage_lefs
    from support_role_resolver import lef_blocks
    a=tmp_path/'a';b=tmp_path/'b';a.mkdir();b.mkdir()
    first=ref(a/'candidate.lef','MACRO alpha\nEND alpha\n')
    second=ref(b/'candidate.lef','MACRO beta\nEND beta\n')
    output=tmp_path/'stage';output.mkdir()
    staged=stage_lefs([first,second,first],output)
    assert len({Path(s['staged']['path']).name for s in staged})==3
    for original,s in zip([first,second,first],staged):assert checked(original)==checked(s['staged'])
    combined='\n'.join(checked(s['staged']).decode() for s in staged[:2])
    assert set(lef_blocks(combined,'MACRO'))=={'alpha','beta'}
    # Original duplicate macro rejection remains authoritative; staging never renames masters.
    with pytest.raises(ValueError):lef_blocks(combined+'\n'+checked(first).decode(),'MACRO')
    assert Path(first['path']).name==Path(second['path']).name=='candidate.lef'


def test_collision_staging_rejects_tampered_source(package,tmp_path):
    from physical_bringup_native import stage_lefs
    source=ref(tmp_path/'candidate.lef','original')
    Path(source['path']).write_text('changed')
    output=tmp_path/'stage';output.mkdir()
    with pytest.raises(ValueError,match='hash'):stage_lefs([source],output)
