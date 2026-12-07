import pytest
import repair_model_parse_v3 as p
from test_repair_model_parse_v1 import fixture


def actual(tmp_path):
    lib,text=fixture(tmp_path)
    text=text.replace('Timing arcs\nCLK -> Q','Timing arcs\n CLK -> Q\n  Reg Clk to Q\n  ^ -> ^\n  ^ -> v\n')
    # Mimic source-backed fixed-six-decimal native property display.
    text=text.replace('\t0.017','\t0.017000').replace('\t0.0099','\t0.009900')
    return lib,text


def test_display_precision_and_native_arc_rows(tmp_path):
    lib,text=actual(tmp_path)
    result=p.verify(text.replace('\t0.017000','\t0.01700049'),lib)
    assert result['actualClkQRegisterArcRowsVerified']
    assert result['inputCapacitancePf']!=result['sourceCapacitancePf']


@pytest.mark.parametrize('mode',['empty','wrongpin','wrongrole','wrongedge','missingedge','outside','scaled','nan'])
def test_false_native_claim_rejected(tmp_path,mode):
    lib,text=actual(tmp_path)
    if mode=='empty':text=text.replace(' CLK -> Q\n  Reg Clk to Q\n  ^ -> ^\n  ^ -> v',' Ports CLK Q')
    elif mode=='wrongpin':text=text.replace('CLK -> Q','D -> Q')
    elif mode=='wrongrole':text=text.replace('Reg Clk to Q','combinational')
    elif mode=='wrongedge':text=text.replace('^ -> v','v -> v')
    elif mode=='missingedge':text=text.replace('  ^ -> v','')
    elif mode=='outside':text=text.replace('\t0.017000','\t0.0170006')
    elif mode=='scaled':text=text.replace('\t0.017000','\t17.000000')
    elif mode=='nan':text=text.replace('\t0.017000','\tnan')
    with pytest.raises(ValueError):p.verify(text,lib)
