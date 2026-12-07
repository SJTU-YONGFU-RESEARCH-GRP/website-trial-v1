"""Explicit paired diagnostic routing policy; not a qualification gate."""
from pathlib import Path
import json
from physical_continuation_sdc_v1 import checked

FIXED={'RECOVER_POWER':'0','SKIP_INCREMENTAL_REPAIR':'1','OPT_POST_GRT_WNS':'0',
       'SKIP_ANTENNA_REPAIR':'1','SKIP_ANTENNA_REPAIR_POST_DRT':'1',
       'SKIP_DETAILED_ROUTE':'0','GENERATE_ARTIFACTS_ON_FAILURE':'0',
       'GRT_SEED':'1','OR_SEED':'1','OMP_NUM_THREADS':'1',
       'OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1'}
BRANCH_PATHS={'RESULTS_DIR','REPORTS_DIR','LIBERTY_FILE','LEF_FILE','LIB_FILES','SC_LEF'}

def validate(lock):
 if lock.get('schema')!='acg.physical-route-env-lock.v1' or lock.get('eligibleForFlow') is not False:raise ValueError('invalid route lock')
 env=lock.get('environment')
 if not isinstance(env,dict) or any(not isinstance(k,str) or not isinstance(v,str) for k,v in env.items()):raise ValueError('invalid environment')
 if any(env.get(k)!=v for k,v in FIXED.items()):raise ValueError('unsafe diagnostic route policy')
 if not Path(env.get('SCRIPTS_DIR','')).is_absolute():raise ValueError('missing source directory')
 refs=lock.get('sourceFiles')
 if not isinstance(refs,list) or not refs:raise ValueError('missing source closure')
 paths=[str(checked(r)) for r in refs]
 if len(paths)!=len(set(paths)):raise ValueError('duplicate source')
 root=Path(env['SCRIPTS_DIR'])
 if not root.is_dir() or any(p.is_symlink() for p in root.rglob('*')):raise ValueError('unsupported route source tree')
 actual={str(p.resolve()) for p in root.rglob('*') if p.is_file()}
 if set(paths)!=actual:raise ValueError('incomplete route source tree closure')
 for name in ('global_route.tcl','detail_route.tcl','load.tcl'):
  if str(Path(env['SCRIPTS_DIR'])/name) not in paths:raise ValueError('missing required route source '+name)
 metadata=json.loads((root/'variables.json').read_text())
 for stage,required in [('grt',('KEEP_VARS','SCRIPTS_DIR','RESULTS_DIR','REPORTS_DIR','GLOBAL_ROUTE_ARGS','SKIP_INCREMENTAL_REPAIR','SKIP_ANTENNA_REPAIR','WRITE_ODB_AND_SDC_EACH_STAGE')),('route',('KEEP_VARS','SCRIPTS_DIR','RESULTS_DIR','REPORTS_DIR','DETAILED_ROUTE_ARGS','SKIP_ANTENNA_REPAIR_POST_DRT','WRITE_ODB_AND_SDC_EACH_STAGE'))]:
  erased={k for k,v in metadata.items() if 'stages' in v and 'All stages' not in v['stages'] and stage not in v['stages']}
  if any(k not in env or (env.get('KEEP_VARS')=='0' and k in erased) for k in required):raise ValueError('missing or erased route environment '+stage)
 if env.get('KEEP_VARS')!='0':raise ValueError('unsupported ORFS stage eraser policy')
 if lock.get('threads')!=1 or lock.get('antennaRepair')!='disabled-report-only':raise ValueError('invalid threads or antenna policy')
 return env

def compare(reference,treatment):
 a=validate(reference);b=validate(treatment)
 if {k:v for k,v in a.items() if k not in BRANCH_PATHS}!={k:v for k,v in b.items() if k not in BRANCH_PATHS}:raise ValueError('unequal paired route settings')
 if reference['sourceFiles']!=treatment['sourceFiles']:raise ValueError('different route source closure')
