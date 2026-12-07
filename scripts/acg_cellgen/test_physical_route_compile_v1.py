import pytest
import physical_route_compile_v1 as c

def test_exact_checkpoint_replaces_legacy_loader(tmp_path,monkeypatch):
 monkeypatch.setattr(c.sdc,'recheck',lambda r:None)
 monkeypatch.setattr(c.sdc.units,'units_tcl',lambda tag:'FINAL_UNITS')
 monkeypatch.setattr(c.sdc.units,'rc_tcl',lambda tag:'FINAL_RC')
 source=tmp_path/'global.tcl';source.write_text('source $::env(SCRIPTS_DIR)/load.tcl\nload_design 4_cts.odb 4_cts.sdc\npin_access\nglobal_route\n')
 checkpoint=tmp_path/'actual.odb';checkpoint.write_text('real')
 restore=tmp_path/'restore.tcl';restore.write_text('units')
 lef=tmp_path/'extra.lef';lef.write_text('lef');lib=tmp_path/'library.lib';lib.write_text('lib')
 opts={'additional_lefs':[c.ref(lef)],'liberty':c.ref(lib),'buffer':'selected_buf'}
 result=c.prepare(c.ref(checkpoint),c.ref(source),{'script':c.ref(restore)},'global',tmp_path/'action.tcl',**opts)
 out=(tmp_path/'action.tcl').read_text()
 assert 'load_design 4_cts.odb' not in out and str(checkpoint) in out and str(restore) in out
 assert out.index('read_db')<out.index('read_lef')<out.index('read_liberty')<out.index('ACG_ROUTE_BUFFER_READY')<out.index('pin_access')<out.index('global_route')<out.index('FINAL_UNITS')
 assert result['executionAuthorized'] is False

def test_unknown_loader_and_mutated_input_fail(tmp_path,monkeypatch):
 monkeypatch.setattr(c.sdc,'recheck',lambda r:None)
 src=tmp_path/'s';src.write_text('load_design unexpected')
 odb=tmp_path/'x';odb.write_text('x')
 opts={'additional_lefs':[],'liberty':c.ref(odb),'buffer':'selected_buf'}
 with pytest.raises(ValueError,match='route loader'):c.prepare(c.ref(odb),c.ref(src),{},'global',tmp_path/'out',**opts)
 stale=c.ref(odb);odb.write_text('changed')
 with pytest.raises(ValueError):c.prepare(stale,c.ref(src),{},'global',tmp_path/'out2',**opts)
