import hashlib,json,shutil,subprocess
from pathlib import Path
import pytest
from test_support_role_materializer_v2 import TECH,LEF,LIB,POLICY
from support_role_materializer_v2 import materialize
from support_role_make_capture_v1 import capture

def h(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
@pytest.fixture
def fixture(tmp_path):
    flow=tmp_path/'Makefile'; design=tmp_path/'design.mk'; roles=tmp_path/'roles.mk';report=tmp_path/'report.json'
    flow.write_text('include $(DESIGN_CONFIG)\nTAP_CELL_NAME = platform\n')
    design.write_text('TAP_CELL_NAME = design\n')
    r,m=materialize(TECH,LEF,LIB,POLICY);roles.write_text(m);r['makeSha256']=h(roles);report.write_text(json.dumps(r))
    make=Path(shutil.which('make')).resolve()
    def run(**kw):
        return capture(make,h(make),flow,h(flow),design,h(design),roles,h(roles),report,h(report),**kw)
    return flow,roles,report,run

def test_actual_make_include_and_cli_precedence(fixture):
    flow,roles,report,run=fixture
    out=run(extra_args=('TAP_CELL_NAME=command',))
    assert out['makeBindings']['TAP_CELL_NAME']=='tap'
    assert out['makeBindings']['MIN_BUF_CELL_AND_PORTS']=='buf A Y'
    assert not out['eligibleForFlow'] and out['processExitCode']==0
    assert out['inputs']['flow']['sha256']==h(flow) and out['inputs']['roles']['sha256']==h(roles)

def test_later_override_and_hash_mismatch(fixture,tmp_path):
    flow,roles,report,run=fixture
    # A later override inside the role file simulates a second included assignment.
    with roles.open('a') as f:f.write('override TAP_CELL_NAME := hidden\n')
    r=json.loads(report.read_text());r['makeSha256']=h(roles);report.write_text(json.dumps(r))
    with pytest.raises(ValueError,match='hidden or mismatched'):run()
    r['makeSha256']='0'*64;report.write_text(json.dumps(r))
    with pytest.raises(ValueError,match='binding hash'):run()

def test_unsafe_arguments_and_bad_expected_hash(fixture):
    flow,roles,report,run=fixture
    with pytest.raises(ValueError,match='unsafe extra argument'):run(extra_args=('X=$(shell touch /tmp/no)',))
    with pytest.raises(ValueError,match='unsafe extra argument'):run(extra_args=('DESIGN_CONFIG=elsewhere',))
    make=Path(shutil.which('make')).resolve()
    with pytest.raises(ValueError,match='hash mismatch'):capture(make,'0'*64,flow,h(flow),flow,h(flow),roles,h(roles),report,h(report))

def test_bad_report_and_bounded_timeout(fixture):
    flow,roles,report,run=fixture
    with pytest.raises(ValueError,match='timeout'):run(timeout=16)
    r=json.loads(report.read_text());r['makeBindings'].pop('TAP_CELL_NAME');report.write_text(json.dumps(r))
    with pytest.raises(ValueError,match='incomplete'):run()
