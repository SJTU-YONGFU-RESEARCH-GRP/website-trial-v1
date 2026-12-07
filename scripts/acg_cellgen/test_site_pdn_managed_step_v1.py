import hashlib
import json
from pathlib import Path
import pytest
import site_pdn_managed_step_v1 as managed


def ref(p, value):
    p.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
    return {'path':str(p), 'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}


@pytest.fixture
def fixture_request(tmp_path):
    source=ref(tmp_path/'common_site_pdn.py', b"from pathlib import Path\ndef native_fixture(args):\n p=Path(args.output); p.mkdir(); (p/'report.json').write_text('{}')\n")
    inputs={k:ref(tmp_path/k,k.encode()) for k in ('tech','lef','liberty','catalog')}
    q={'schemaVersion':'acg.site-pdn-managed-step.v1','phase':'fixture','source':source,'closure':[source],'inputs':inputs,'output':str(tmp_path/'out')}
    def save(): return ref(tmp_path/'request.json',q)
    return q,save,tmp_path


def test_managed_fixture_calls_authenticated_source(fixture_request):
    q,save,p=fixture_request
    assert managed.execute(save()) == p/'out'/'report.json'
    assert json.loads((p/'out'/'report.json').read_text()) == {}


def test_rejects_source_and_input_tampering(fixture_request):
    q,save,p=fixture_request
    r=save(); Path(q['source']['path']).write_text('raise RuntimeError("not executed")')
    with pytest.raises(ValueError, match='hash mismatch'): managed.execute(r)
    q['source']=ref(p/'common_site_pdn.py',b'def native_fixture(args): pass')
    q['closure']=[q['source']]; r=save(); Path(q['inputs']['lef']['path']).write_text('changed')
    with pytest.raises(ValueError, match='hash mismatch'): managed.execute(r)


def test_requires_new_output_and_exact_phase(fixture_request):
    q,save,p=fixture_request
    (p/'out').mkdir()
    with pytest.raises(ValueError, match='output'): managed.execute(save())
    q['phase']='other'
    with pytest.raises(ValueError, match='phase'): managed.execute(save())


def test_measurement_step_uses_pinned_request(tmp_path):
    source=ref(tmp_path/'site_pdn_selected_measure_v1.py',b"from pathlib import Path\ndef run(request, output):\n p=Path(output); p.mkdir(); (p/'measurement.json').write_text('{}')\n")
    inputref=ref(tmp_path/'physical.json',{})
    q={'schemaVersion':'acg.site-pdn-managed-step.v1','phase':'measurement','source':source,'closure':[source],'inputs':{'request':inputref},'output':str(tmp_path/'out')}
    assert managed.execute(ref(tmp_path/'request.json',q)) == tmp_path/'out'/'measurement.json'
