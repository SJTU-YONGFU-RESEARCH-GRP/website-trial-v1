import pytest
import repair_model_parse_v2 as p
from test_repair_model_parse_v1 import fixture


def actual(tmp_path):
    lib,text=fixture(tmp_path)
    return lib,text.replace('Timing arcs\nCLK -> Q','Timing arcs\n CLK -> Q\n  Reg Clk to Q\n  rise -> rise\n  rise -> fall\n')


def test_real_report_rows(tmp_path):
    lib,text=actual(tmp_path)
    assert p.verify(text,lib)['actualClkQRegisterArcRowsVerified'] is True


@pytest.mark.parametrize('mode',['empty','wrongpin','wrongrole','wrongedge','missingedge'])
def test_false_arc_observation_rejected(tmp_path,mode):
    lib,text=actual(tmp_path)
    if mode=='empty':text=text.replace(' CLK -> Q\n  Reg Clk to Q\n  rise -> rise\n  rise -> fall',' Ports CLK Q')
    elif mode=='wrongpin':text=text.replace('CLK -> Q','D -> Q')
    elif mode=='wrongrole':text=text.replace('Reg Clk to Q','combinational')
    elif mode=='wrongedge':text=text.replace('rise -> fall','fall -> fall')
    elif mode=='missingedge':text=text.replace('  rise -> fall','')
    with pytest.raises(ValueError):p.verify(text,lib)
