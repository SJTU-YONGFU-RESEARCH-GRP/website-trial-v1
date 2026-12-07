import json
from pathlib import Path
import pytest
import fresh_ibex_frontend_probe_v1 as p


def test_frontend_only_argv():
    request = dict(nativeRoot='/tmp/fresh-front',tools={'yosys':{'path':'/tmp/yosys'}},
        frontend={'includeDirectories':['/tmp/prim']},
        common={'top':'ibex_core','rtl':[{'path':'/tmp/a.sv'},{'path':'/tmp/gate.v'}]})
    actual = p.rendered(request)
    assert actual['argv'] == ['/tmp/yosys','-Q','-T','-p',
        'read_slang -D SYNTHESIS --keep-hierarchy --compat=vcs --ignore-assertions --top ibex_core -I/tmp/prim /tmp/a.sv /tmp/gate.v; hierarchy -check -top ibex_core; write_rtlil /tmp/fresh-front/elaborated.rtlil']
    assert 'synth' not in actual['argv'][-1] and 'abc' not in actual['argv'][-1]
    assert 'LD_PRELOAD' not in actual['environment']


RTLIL = r'''autoidx 1
attribute \top 1
module \ibex_core
  wire input 1 \clk_i
  wire width 32 input 2 \data_i
  wire width 8 output 3 \data_o
end
'''


def test_actual_rtlil_ports(tmp_path):
    path = tmp_path/'top.il'; path.write_text(RTLIL)
    result = p.observation(path)
    assert result['ports']['data_i'] == dict(direction='input',width=32,ordinal=2)
    assert result['ports']['clk_i']['width'] == 1
    assert result['equivalenceProved'] is False and result['clockGateMappingProved'] is False


@pytest.mark.parametrize('changed',[
    RTLIL.replace('module \\ibex_core','module \\wrong_top'),
    RTLIL.replace('wire input 1','wire width 2 input 1'),
    RTLIL.replace('wire input 1','wire output 1'),
    RTLIL.replace('attribute \\top 1','attribute \\blackbox 1'),
    RTLIL.replace('  wire input 1 \\clk_i','  wire input 1 \\clk_i\n  wire input 4 \\clk_i'),
])
def test_bad_actual_interface(tmp_path,changed):
    path = tmp_path/'top.il'; path.write_text(changed)
    with pytest.raises(ValueError):
        p.observation(path)


@pytest.mark.parametrize('key,value',[('task','synthesis'),('threads',2),('bounds',{}),('cpu',True)])
def test_wrong_lease(tmp_path,key,value):
    request_ref = {'path':'/tmp/request','sha256':'0'*64}
    request = {'nativeRoot':'/tmp/native'}
    lease = dict(schemaVersion='acg.fresh-ibex-frontend-allocation.v1',
        task='ibex-frontend-elaboration-only',request=request_ref,
        output='/tmp/native',bounds=p.BOUNDS,threads=1,cpu=18)
    lease[key] = value
    path = tmp_path/'lease.json'; path.write_text(json.dumps(lease))
    with pytest.raises(ValueError):
        p.lease_value(request_ref,request,p.mapping.ref(path))
