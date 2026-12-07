"""Host publication/registration boundary tests, no producer/native substitution evidence."""
import base64
import json
from pathlib import Path
import pytest
import paired_staged_flow_v1 as flow
import paired_stage_provenance_v1 as proof


def context(tmp_path,monkeypatch):
    run={'path':str(tmp_path/'run.json'),'sha256':'a'*64}
    monkeypatch.setattr(flow,'context',lambda ref:({}, {},tmp_path))
    monkeypatch.setattr(flow,'cancelled',lambda *a:False)
    monkeypatch.setattr(proof,'fenced_evaluate',lambda r,s,compute:compute())
    monkeypatch.setattr(flow,'verify_cleanup',lambda *a:None)
    monkeypatch.setattr(flow,'supervisor_cleanup',lambda *a:None)
    result={'status':'VERIFIED_PAIR_STAGE','run':run,'stage':'rtl-map'}
    monkeypatch.setattr(flow,'evaluate_stage',lambda *a:result)
    return run,result


def test_verify_and_check_are_readonly_before_journal_publication(tmp_path,monkeypatch):
    run,result=context(tmp_path,monkeypatch)
    assert flow.verify_stage(run,'rtl-map')==result
    candidate=flow.check_stage(run,'rtl-map')
    assert json.loads(base64.b64decode(candidate['bytesBase64']))==result
    assert not Path(candidate['path']).exists()
    # A worker takeover discards this candidate: no reusable disk seal exists.
    assert not list(tmp_path.rglob('verified.json'))


def test_predecessor_requires_existing_matching_journal_seal(tmp_path,monkeypatch):
    run,result=context(tmp_path,monkeypatch)
    with pytest.raises((ValueError,FileNotFoundError)):
        flow.predecessor(run,'initial-placement')
    path=flow.stage_path(tmp_path,'rtl-map')/'verified.json';path.parent.mkdir()
    path.write_text(json.dumps(dict(result,run={'path':'other','sha256':'b'*64})))
    with pytest.raises(ValueError,match='reproduce'):
        flow.predecessor(run,'initial-placement')
    path.write_text(json.dumps(result))
    assert flow.predecessor(run,'initial-placement')==proof.reference(path)


def test_toolchain_v2_frontend_is_shared_and_recursively_authenticated(tmp_path):
    def ref(name,value):
        p=tmp_path/name;p.write_text(json.dumps(value));return proof.reference(p)
    tool=ref('tool.json',{})
    manifest=ref('manifest.json',{'schemaVersion':'acg.ibex-source-candidate.v1'})
    frontend=ref('frontend.json',dict(schemaVersion='acg.fresh-synthesis-frontend.v1',frontend='slang',
        sourceManifest=manifest,preambleSource=tool,defines=['SYNTHESIS']))
    tools=dict(schemaVersion='acg.fresh-mapping-toolchain.v2',flowRoot=str(tmp_path),flowInventory={},
        make=tool,yosys=tool,abc=tool,python=tool,openroad=tool,runtimeRefs=[],abcLoadSource=tool,frontend=frontend)
    common={'toolchain':ref('tools.json',tools)}
    assert proof.toolchain_openroad(common)==tool
    (tmp_path/'manifest.json').write_text('{}')
    with pytest.raises(ValueError):proof.toolchain_openroad(common)
