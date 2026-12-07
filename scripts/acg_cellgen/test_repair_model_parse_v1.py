import pytest
import repair_model_parse_v1 as p
from test_common_prects_data_repair_v1 import model_fixture
import common_prects_data_repair_v1 as r


def fixture(tmp_path):
    original,d=model_fixture(tmp_path)
    selected=r.assemble_model_library(original,d,tmp_path/'selected.lib')
    path=r.checked(selected);path.write_text(path.read_text().replace('pin (Q) { function',
        'pin (D) { capacitance : 0.017; }\n pin (CLK) { capacitance : 0.0099; }\n pin (Q) { function'))
    selected=r.ref(path);e=p.expected(selected)
    rows=['ACG_MODEL_CELL\t'+n for n in e['cells']]
    rows+=['ACG_MODEL_PIN\t'+n+'\tinput\t'+str(v) for n,v in e['inputCapacitancePf'].items()]
    for n in ('research_composed_dff_reset','research_composed_dff_set'):
        rows += ['ACG_MODEL_REPORT_BEGIN\t'+n,'Timing arcs\nCLK -> Q','ACG_MODEL_REPORT_END\t'+n]
    return selected,'\n'.join(rows+['ACG_MODEL_PARSE_COMPLETE'])


def test_parse_positive(tmp_path):
    lib,text=fixture(tmp_path)
    assert p.verify(text,lib)['eligibleForPpa'] is False
    assert 'catch {' in p.render(lib) and 'read_liberty' in p.render(lib)


@pytest.mark.parametrize('mutation',['missing','duplicate','nan','wrongcap','wrongdirection','noarc','nocomplete'])
def test_bad_actual_readback_rejected(tmp_path,mutation):
    lib,text=fixture(tmp_path)
    if mutation=='missing':text='\n'.join(x for x in text.splitlines() if not x.startswith('ACG_MODEL_PIN'))
    elif mutation=='duplicate':text+='\n'+next(x for x in text.splitlines() if x.startswith('ACG_MODEL_PIN'))
    elif mutation=='nan':text=text.replace('\t0.017','\tnan')
    elif mutation=='wrongcap':text=text.replace('\t0.017','\t17')
    elif mutation=='wrongdirection':text=text.replace('\tinput\t','\toutput\t')
    elif mutation=='noarc':text=text.replace('Timing arcs','No arcs')
    elif mutation=='nocomplete':text=text.replace('ACG_MODEL_PARSE_COMPLETE','')
    with pytest.raises(ValueError):p.verify(text,lib)
