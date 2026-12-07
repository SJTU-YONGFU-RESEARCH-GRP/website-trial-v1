import copy,json
from pathlib import Path
import pytest
import repair_timing_model_binding_v1 as m


def test_raw_source_group_comments_and_braces_preserved():
    text='library (L) {\ncell (X) {\n/* ceiling { } */\n pin (Y) { function : "A"; }\n}\n}'
    body=m.exact_groups(text,'cell')['X']
    assert '/* ceiling { } */' in body
    assert m.exact_groups(m.replace_groups(text,'cell',{'X':body}),'cell')['X']==body


def test_duplicate_and_unterminated_groups_reject():
    for text in ['cell (X) {\n}\ncell (X) {\n}', 'cell (X) {']:
        with pytest.raises(ValueError):m.exact_groups(text,'cell')


@pytest.mark.parametrize('field',['placedCheckpoint','lefs','roles','allowedMasters','reservation'])
def test_model_delta_cannot_change_geometry_roles_or_limits(tmp_path,monkeypatch,field):
    old={'branches':{'treatment':dict(library={'old':1},manifest={},snapshotRebind={},
        scopedReport={},masterSpec={},placedCheckpoint={'odb':1},lefs=[1],
        roles={'buffer':'BUF'},allowedMasters=['BUF'],reservation={'tap':1})}}
    prior=old['branches']['treatment'];branch=copy.deepcopy(prior)
    branch['library']={'new':1};branch[field]={'altered':True}
    oldpath=tmp_path/'old.json';oldpath.write_text(json.dumps(old))
    value=dict(schemaVersion='acg.repair-timing-only-model-binding.v1',
        originalRequest=m.ref(oldpath),originalLibrary={},ffDescriptor={},combDescriptor={},
        library={'new':1},treatment=branch,source=m.ref(m.__file__),eligibleForPpa=False)
    path=tmp_path/'binding.json';path.write_text(json.dumps(value))
    monkeypatch.setattr(m.base,'recheck_execution',lambda old:None)
    monkeypatch.setattr(m,'validate_library',lambda *a:({'axes':{}},{}))
    with pytest.raises(ValueError,match='model-only delta'):m.verify(m.ref(path))


def test_unrelated_template_collision_rejected(tmp_path):
    original='library (L) {\nlu_table_template (T) { variable_1 : input_net_transition; }\n'
    original+='cell (X) {}\n}'
    ff=tmp_path/'ff.lib';ff.write_text('library(L){}')
    # Exact merger requires all declared measured cell identities before templates.
    with pytest.raises(ValueError,match='two FF'):m.merge_text(original,{'model':m.ref(ff)}, {})

