import json, subprocess
from pathlib import Path
import pytest
from test_support_role_resolver import TECH,LEF,LIB,SIG,macro
from support_role_materializer_v2 import materialize, verify_consumed

POLICY={'schemaVersion':'acg.support-role-policy.v2','requiredRoles':['tie_high','tie_low','abc_driver','resize_buffer','well_tap','filler'],'gapSites':[0,1,2,5]}

def test_deterministic_and_verified_input_pin():
    a,m=materialize(TECH,LEF,LIB,POLICY);b,n=materialize(TECH,LEF,LIB,POLICY)
    assert (a,m)==(b,n) and a['makeBindings']['MIN_BUF_CELL_AND_PORTS']=='buf A Y'
    assert a['fillerCoverage']['widthSites']==[1] and not a['eligibleForFlow']
    assert len(a['unresolved'])==4 and 'CTS_BUF_LIST' not in m

def test_conditional_and_missing_ambiguous():
    reduced=LEF.replace(',cts_buffer:Y','').replace(macro('dio','antenna:A','CORE ANTENNACELL',extra=__import__('test_support_role_resolver').pin('A','INPUT','SIGNAL')),'')
    assert materialize(TECH,reduced,LIB,POLICY)[0]['roles']['antenna']==[]
    p=dict(POLICY,requiredRoles=POLICY['requiredRoles']+['antenna'])
    with pytest.raises(ValueError,match='missing roles: antenna'):materialize(TECH,reduced,LIB,p)
    with pytest.raises(ValueError,match='missing roles:.*resize_buffer'):materialize(TECH,LEF.replace(',resize_buffer:Y',''),LIB,POLICY)
    lib2=LIB+LIB[LIB.index('cell ("buf")'):LIB.index('cell ("inv")')].replace('"buf"','"buf2"',1)
    with pytest.raises(ValueError,match='ambiguous roles:.*abc_driver'):materialize(TECH,LEF+macro('buf2','abc_driver:Y',extra=SIG),lib2,POLICY)

def test_invalid_functions_gap_and_overrides():
    with pytest.raises(ValueError,match='buffer function mismatch'):materialize(TECH,LEF,LIB.replace('function : "(A)"','function : "!A"'),POLICY)
    with pytest.raises(ValueError,match='tie function mismatch'):materialize(TECH,LEF,LIB.replace('function : "1"','function : "0"'),POLICY)
    gaplef=LEF.replace(macro('fill','filler','CORE SPACER'),macro('fill','filler','CORE SPACER',width=28))
    with pytest.raises(ValueError,match='cannot cover declared gaps'):materialize(TECH,gaplef,LIB,POLICY)
    with pytest.raises(ValueError,match='overrides forbidden'):materialize(TECH,LEF,LIB,POLICY,{'TAP_CELL_NAME':'other'})
    with pytest.raises(ValueError,match='invalid gap'):materialize(TECH,LEF,LIB,dict(POLICY,gapSites=[True]))

def test_make_precedence_and_untrusted_later_override(tmp_path):
    obj,mk=materialize(TECH,LEF,LIB,POLICY);(tmp_path/'roles.mk').write_text(mk)
    (tmp_path/'Makefile').write_text('TAP_CELL_NAME = platform\ninclude roles.mk\nall:\n\t@printf "%s\\n" "$(TAP_CELL_NAME)" "$(MIN_BUF_CELL_AND_PORTS)"\n')
    out=subprocess.check_output(['make','--no-print-directory','-C',str(tmp_path),'TAP_CELL_NAME=command'],text=True,timeout=15)
    assert out.splitlines()==['tap','buf A Y']
    # A later explicit Make override can supersede this file: runtime must inspect consumed values.
    (tmp_path/'Makefile').write_text('include roles.mk\noverride TAP_CELL_NAME := hidden\nall:\n\t@printf "%s\\n" "$(TAP_CELL_NAME)"\n')
    actual=subprocess.check_output(['make','--no-print-directory','-C',str(tmp_path)],text=True,timeout=15).strip()
    actuals=dict(obj['makeBindings'],TAP_CELL_NAME=actual)
    with pytest.raises(ValueError,match='hidden or mismatched'): verify_consumed(obj['makeBindings'],actuals)
    assert verify_consumed(obj['makeBindings'],obj['makeBindings'])
    with pytest.raises(ValueError,match='incomplete'): verify_consumed(obj['makeBindings'],{'TAP_CELL_NAME':'tap'})

def test_research_fixture_fails_closed():
    root=Path('/home/duhaochen/dtco-m2-inputs/support-role-resolution-v1/research-closure-v3.json')
    if not root.exists(): pytest.skip('remote historical fixture unavailable')
    inputs=json.loads(root.read_text())['inputs']
    with pytest.raises(ValueError,match='missing roles'):materialize(*(Path(inputs[x]['path']).read_text() for x in ('tech','lef','liberty')),POLICY)


def test_official_fixture_same_policy():
    path=Path('/home/duhaochen/dtco-m2-inputs/support-role-resolution-v1/official-closure-v3.json')
    if not path.exists(): pytest.skip('remote historical fixture unavailable')
    inputs=json.loads(path.read_text())['inputs']
    result,_=materialize(*(Path(inputs[x]['path']).read_text() for x in ('tech','lef','liberty')),POLICY)
    assert result['makeBindings']['MIN_BUF_CELL_AND_PORTS']=='sky130_fd_sc_hd__buf_4 A X'
    assert result['makeBindings']['TIEHI_CELL_AND_PORT']=='sky130_fd_sc_hd__conb_1 HI'
    assert not result['eligibleForFlow']

def test_duplicate_filler_unsafe_identifier_and_absent_gap_assertion():
    with pytest.raises(ValueError,match='ambiguous filler widths'):
        materialize(TECH,LEF+macro('fill2','filler','CORE SPACER'),LIB,POLICY)
    with pytest.raises(ValueError,match='unsafe Make identifier'):
        materialize(TECH,LEF.replace('MACRO buf\n','MACRO buf$bad\n').replace('END buf\n','END buf$bad\n'),LIB.replace('cell ("buf")','cell ("buf$bad")'),POLICY)
    out,_=materialize(TECH,LEF,LIB,dict(POLICY,gapSites=None))
    assert out['fillerCoverage']['status']=='not_checked'
