"""Freeze a small real-ORFS routing capability experiment, never flow admission."""
import hashlib,json,sys
from pathlib import Path
from physical_route_tiny_fixture_v1 import render
ROOT=Path('/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4')
SCRIPTS=ROOT/'flow/scripts'; PLATFORM=ROOT/'flow/platforms/sky130hd'
TOOL=ROOT/'tools/openroad/bin/openroad'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def quote(p):return '{'+str(p)+'}'
def create(out):
 out=Path(out)
 if not out.is_absolute() or out.exists():raise ValueError('fresh absolute output required')
 out.mkdir(parents=True);d,s=render();(out/'fixture.def').write_text(d);(out/'fixture.sdc').write_text(s)
 result=out/'native';env={'KEEP_VARS':'0','SCRIPTS_DIR':str(SCRIPTS),'PLATFORM_DIR':str(PLATFORM),'RESULTS_DIR':str(result/'results'),'REPORTS_DIR':str(result/'reports'),'DESIGN_NAME':'acg_route_tiny','TECH_LEF':str(PLATFORM/'lef/sky130_fd_sc_hd.tlef'),'SC_LEF':str(PLATFORM/'lef/sky130_fd_sc_hd_merged.lef'),'LIB_FILES':str(PLATFORM/'lib/sky130_fd_sc_hd__tt_025C_1v80.lib'),'GLOBAL_ROUTE_ARGS':'','DETAILED_ROUTE_ARGS':'','CELL_PAD_IN_SITES_DETAIL_PLACEMENT':'0','DETAILED_METRICS':'0','RECOVER_POWER':'0','SKIP_INCREMENTAL_REPAIR':'1','OPT_POST_GRT_WNS':'0','SKIP_ANTENNA_REPAIR':'1','SKIP_ANTENNA_REPAIR_POST_DRT':'1','SKIP_DETAILED_ROUTE':'0','GENERATE_ARTIFACTS_ON_FAILURE':'0','GRT_SEED':'1','OR_SEED':'1','OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1','LC_ALL':'C'}
 metadata=json.loads((SCRIPTS/'variables.json').read_text())
 defaults={k:str(v['default']) for k,v in metadata.items() if 'default' in v and isinstance(v['default'],(str,int,float)) and set(v.get('stages',[])) & {'All stages','grt','route'}}
 defaults.update(env);env=defaults
 for stage,required in [('grt',('KEEP_VARS','SCRIPTS_DIR','RESULTS_DIR','REPORTS_DIR','GLOBAL_ROUTE_ARGS','SKIP_INCREMENTAL_REPAIR','SKIP_ANTENNA_REPAIR','WRITE_ODB_AND_SDC_EACH_STAGE')),('route',('KEEP_VARS','SCRIPTS_DIR','RESULTS_DIR','REPORTS_DIR','DETAILED_ROUTE_ARGS','SKIP_ANTENNA_REPAIR_POST_DRT','WRITE_ODB_AND_SDC_EACH_STAGE'))]:
  erased={k for k,v in metadata.items() if 'stages' in v and 'All stages' not in v['stages'] and stage not in v['stages']}
  if any(k not in env or k in erased for k in required):raise ValueError('missing or erased required '+stage)
 setup='read_lef '+quote(env['TECH_LEF'])+'\nread_lef '+quote(env['SC_LEF'])+'\nread_def '+quote(out/'fixture.def')+'\nsource '+quote(PLATFORM/'make_tracks.tcl')+'\nwrite_db '+quote(result/'results/4_cts.odb')+'\n'
 (out/'setup.tcl').write_text(setup)
 restore='set_cmd_units -time ns -capacitance pF -resistance kohm -distance um -voltage V -current mA\nsta::set_cmd_unit_scale power 0.001\nread_sdc '+quote(out/'fixture.sdc')+'\nsource '+quote(PLATFORM/'setRC.tcl')+'\nset_routing_layers -signal met1-met5\nputs "ACG_TINY_FIXTURE_RESTORED"\n'
 (out/'restore.tcl').write_text(restore)
 replacement='source_env_var_if_exists PLATFORM_TCL\nread_db '+quote(result/'results/4_cts.odb')+'\nread_liberty '+quote(env['LIB_FILES'])+'\nset b [get_lib_cells sky130_fd_sc_hd__buf_1]\nif {[llength $b] != 1 || ![get_property $b is_buffer] || [get_property $b dont_use]} {error "selected buffer unavailable"}\nsource '+quote(out/'restore.tcl')
 for stage,marker in [('global','load_design 4_cts.odb 4_cts.sdc'),('detail','load_design 5_1_grt.odb 5_1_grt.sdc')]:
  src=(SCRIPTS/(stage+'_route.tcl')).read_text()
  if src.splitlines().count(marker)!=1:raise ValueError('ORFS loader preimage differs')
  action=replacement if stage=='global' else replacement.replace('4_cts.odb','5_1_grt.odb')
  (out/(stage+'.tcl')).write_text(src.replace(marker,action,1))
 bindings={str(p.resolve()):sha(p) for root in (SCRIPTS,PLATFORM) for p in root.rglob('*') if p.is_file()}
 for p in [Path('/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1/supervisor.py'),TOOL,Path(__file__),Path(__file__).with_name('physical_route_tiny_fixture_v1.py'),Path(__file__).with_name('physical_route_tiny_runner_v1.py')]+[out/x for x in ('fixture.def','fixture.sdc','setup.tcl','restore.tcl','global.tcl','detail.tcl')]:bindings[str(p.resolve())]=sha(p)
 q={'schema':'acg.tiny-orfs-route-capability.v1','tool':str(TOOL),'output':str(result),'env':env,'actions':[str(out/(x+'.tcl')) for x in ('setup','global','detail')],'bindings':dict(sorted(bindings.items())),'timeoutSeconds':180,'cleanupSeconds':4,'eligibleForFlow':False,'eligibleForPpa':False,'scope':'fixture-specific SDC, real selected reference library and pinned ORFS; no Ibex replay or qualification'}
 (out/'request.json').write_text(json.dumps(q,indent=2,sort_keys=True)+'\n');print(str(out/'request.json'),sha(out/'request.json'))
if __name__=='__main__':create(sys.argv[1])
