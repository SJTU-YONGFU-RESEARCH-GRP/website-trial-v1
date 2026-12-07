#!/usr/bin/env python3
"""Create an observed-host snapshot of the previously run official Ibex inputs.

This deliberately does not assert a hermetic toolchain or a qualified ACG library.
The destination must not exist; original data and previous receipts are untouched.
"""
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time

FLOW=Path('/home/duhaochen/dtco-m0-inputs/baseline-orfs-flow')
TOOLS=Path('/home/duhaochen/OpenROAD-flow-scripts/tools/install')
DEST=Path('/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4')
FILES={
 'flow/Makefile':FLOW/'Makefile', 'flow/settings.mk':FLOW/'settings.mk',
 'inputs/source-manifest.json':Path('/home/duhaochen/dtco-m0-inputs/ibex-source-manifest.json'),
 'inputs/config-original.mk':Path('/home/duhaochen/dtco-m0-inputs/baseline-lowutil8/config.mk'),
 'inputs/config.mk':Path('/home/duhaochen/dtco-m2-inputs/paired-baseline-inputs-v4/config.mk'),
 'inputs/ibex.v':Path('/home/duhaochen/dtco-m0-inputs/ibex-baseline-converted.v'),
 'inputs/aliases.v':Path('/home/duhaochen/dtco-m0-inputs/ibex-generated/aliases.v'),
 'inputs/baseline.sdc':Path('/home/duhaochen/dtco-m0-inputs/baseline-provisional.sdc'),
 'inputs/activity.tcl':Path('/home/duhaochen/dtco-m0-inputs/baseline-activity.tcl'),
 'inputs/report.tcl':Path('/home/duhaochen/dtco-m0-inputs/baseline-report.tcl'),
 'inputs/rcx.rules':Path('/home/duhaochen/benchmarks/uart/pdk_store/sky130A/libs.tech/openlane/rules.openrcx.sky130A.nom.spef_extractor'),
 'flow/platforms/sky130hs/rcx_patterns.rules':FLOW/'platforms/sky130hs/rcx_patterns.rules',
}
TREES={
 'flow/platforms/common':FLOW/'platforms/common', 'flow/scripts':FLOW/'scripts', 'flow/util':FLOW/'util',
 'flow/designs/sky130hd/ibex':FLOW/'designs/sky130hd/ibex',
 'flow/platforms/sky130hd':FLOW/'platforms/sky130hd',
 'tools/openroad':TOOLS/'OpenROAD', 'tools/yosys':TOOLS/'yosys',
 'runtime/klayout':Path('/usr/lib64/klayout'), 'runtime/python39':Path('/usr/lib64/python3.9'), 'runtime/ruby':Path('/usr/lib64/ruby'), 'runtime/python312':Path('/usr/lib64/python3.12'), 'runtime/tcl86':Path('/usr/lib64/tcl8.6'),
}
HOST_TOOLS=['/usr/bin/make','/usr/bin/python3.12','/usr/bin/klayout','/usr/bin/bash','/usr/bin/sh','/usr/bin/env','/usr/bin/awk','/usr/bin/sed','/usr/bin/grep','/usr/bin/sort','/usr/bin/find','/usr/bin/stat','/usr/bin/tee','/usr/bin/cat','/usr/bin/cp','/usr/bin/mkdir','/usr/bin/rm','/usr/bin/head','/usr/bin/time']

def digest(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for data in iter(lambda:f.read(1024*1024),b''):h.update(data)
 return h.hexdigest()

def record(path):
 st=path.lstat()
 if stat.S_ISLNK(st.st_mode):return {'type':'symlink','target':os.readlink(path)}
 if not stat.S_ISREG(st.st_mode):raise ValueError('Not a regular file: '+str(path))
 return {'type':'file','size':st.st_size,'sha256':digest(path),'mode':stat.S_IMODE(st.st_mode)}

def entries():
 result=dict(FILES)
 for target,source in TREES.items():
  if not source.is_dir():raise ValueError('Missing tree '+str(source))
  for current,dirs,files in os.walk(source,followlinks=True):
   dirs.sort();files.sort()
   for name in files:
    p=Path(current)/name;result[str(Path(target)/p.relative_to(source))]=p
 return dict(sorted(result.items()))

def native_inventory():
 executables=HOST_TOOLS+[str(TOOLS/'OpenROAD/bin/openroad'),str(TOOLS/'OpenROAD/bin/sta'),str(TOOLS/'yosys/bin/yosys'),str(TOOLS/'yosys/bin/yosys-abc')]
 unique={};links={};ldd={}
 for name in executables:
  p=Path(name)
  if not p.exists():raise ValueError('Missing native executable '+name)
  links[name]={'resolved':str(p.resolve()),'sha256':digest(p.resolve())}
  proc=subprocess.run(['/usr/bin/ldd',str(p.resolve())],capture_output=True,text=True,timeout=30)
  if proc.returncode not in (0,1):raise RuntimeError('ldd failed: '+name)
  if 'not found' in proc.stdout+proc.stderr:raise RuntimeError('Missing native shared library: '+name)
  ldd[name]={'exitCode':proc.returncode,'stdout':re.sub(r'0x[0-9a-fA-F]+','<address>',proc.stdout),'stderr':proc.stderr}
  for token in proc.stdout.replace('=>',' ').split():
   if token.startswith('/'):
    dep=Path(token);resolved=dep.resolve(strict=True);unique[str(resolved)]={'sha256':digest(resolved),'size':resolved.stat().st_size}
 return {'executables':links,'sharedLibraries':dict(sorted(unique.items())),'ldd':ldd,'environment':{'PATH':'/usr/bin:/bin','LC_ALL':'C','PYTHONNOUSERSITE':'1'},'limitations':['Observed host tools and libraries are not a hermetic container','Python stdlib and runtime-loaded Tcl, plugins, locale and NSS assets require independent closure verification','Original baseline absolute paths must be rewritten to snapshot paths and checked by make before native execution']}

def main():
 os.umask(0o077);DEST.mkdir(mode=0o700,parents=False,exist_ok=False)
 start=time.time(); items=entries();before={key:record(p) for key,p in items.items()}
 native_before=native_inventory()
 for key,source in items.items():
  target=DEST/key;target.parent.mkdir(parents=True,exist_ok=True)
  if source.is_symlink():shutil.copy2(source.resolve(strict=True),target,follow_symlinks=False)
  else:shutil.copy2(source,target,follow_symlinks=False)
 after={key:record(p) for key,p in entries().items()}
 copied={key:record(DEST/key) for key in items}
 expected_copy={key:record(source.resolve(strict=True)) if source.is_symlink() else before[key] for key,source in items.items()}
 native_after=native_inventory()
 if before!=after:raise RuntimeError('Source files changed during capture')
 if expected_copy!=copied:raise RuntimeError('Snapshot copy differs from source')
 if native_before!=native_after:raise RuntimeError('Observed host tools changed during capture')
 manifest={'schemaVersion':'acg.paired-observed-baseline.v1','status':'observed-unqualified','sourceFlow':str(FLOW),'createdUnixSeconds':int(start),'sourceFiles':before,'files':copied,'host':native_before,'fileCount':len(before)}
 data=(json.dumps(manifest,sort_keys=True,separators=(',',':'))+'\n').encode();(DEST/'inventory.json').write_bytes(data)
 receipt={'schemaVersion':'acg.paired-observed-baseline-receipt.v1','inventorySha256':hashlib.sha256(data).hexdigest(),'fileCount':len(before),'status':'observed-unqualified','elapsedSeconds':round(time.time()-start,3)}
 (DEST/'receipt.json').write_text(json.dumps(receipt,indent=2)+'\n');print(json.dumps(receipt))
if __name__=='__main__':
 try:main()
 except Exception as error:print('Snapshot failed: '+str(error),file=sys.stderr);raise
