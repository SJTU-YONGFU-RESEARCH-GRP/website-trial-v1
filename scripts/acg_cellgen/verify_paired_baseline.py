#!/usr/bin/env python3
"""Verify a frozen baseline snapshot and observed-host executable closure."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

ROOT=Path('/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4')

def checksum(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for data in iter(lambda:f.read(1024*1024),b''):h.update(data)
 return h.hexdigest()

def verify(expected, root=None):
 ROOT = Path(root) if root is not None else globals()['ROOT']
 if not ROOT.is_absolute() or ROOT.resolve(strict=True)!=ROOT:raise ValueError('Noncanonical closure root')
 if len(expected)!=64 or any(c not in '0123456789abcdef' for c in expected):raise ValueError('Invalid pinned inventory hash')
 raw=(ROOT/'inventory.json').read_bytes()
 if hashlib.sha256(raw).hexdigest()!=expected:raise ValueError('Inventory hash changed')
 manifest=json.loads(raw)
 if manifest.get('schemaVersion')!='acg.paired-observed-baseline.v1' or manifest.get('status')!='observed-unqualified':raise ValueError('Invalid inventory')
 inventory=manifest['files'];found=set()
 for parent,dirs,files in os.walk(ROOT,followlinks=False):
  for name in dirs:
   if (Path(parent)/name).is_symlink():raise ValueError('Snapshot directory symlink')
  for name in files:
   p=Path(parent)/name;relative=p.relative_to(ROOT).as_posix()
   if relative in ('inventory.json','receipt.json'):continue
   found.add(relative);item=inventory.get(relative)
   if not isinstance(item,dict) or item.get('type')!='file':raise ValueError('Unexpected snapshot member '+relative)
   st=p.lstat()
   if not stat.S_ISREG(st.st_mode) or st.st_size!=item.get('size') or stat.S_IMODE(st.st_mode)!=item.get('mode') or checksum(p)!=item.get('sha256'):raise ValueError('Snapshot member changed '+relative)
 if found!=set(inventory):raise ValueError('Snapshot membership changed')
 # The tools execute host interpreters and plug-ins; verify their entire observed trees,
 # including directory-symlink membership, not only their snapshot copies.
 trees={'runtime/python312':Path('/usr/lib64/python3.12'), 'runtime/tcl86':Path('/usr/lib64/tcl8.6'),
        'runtime/python39':Path('/usr/lib64/python3.9'), 'runtime/ruby':Path('/usr/lib64/ruby'),
        'runtime/klayout':Path('/usr/lib64/klayout')}
 source=manifest['sourceFiles']
 for prefix,root in trees.items():
  actual={}
  for parent,dirs,files in os.walk(root,followlinks=True):
   for name in files:
    path=Path(parent)/name; key=prefix+'/'+path.relative_to(root).as_posix(); st=path.lstat()
    if stat.S_ISLNK(st.st_mode):actual[key]={'type':'symlink','target':os.readlink(path)}
    elif stat.S_ISREG(st.st_mode):actual[key]={'type':'file','size':st.st_size,'sha256':checksum(path),'mode':stat.S_IMODE(st.st_mode)}
    else:raise ValueError('Unexpected runtime member '+str(path))
  expected_tree={k:v for k,v in source.items() if k.startswith(prefix+'/')}
  if actual!=expected_tree:raise ValueError('Observed host runtime tree changed '+prefix)
 for path,item in manifest['host']['executables'].items():
  p=Path(path)
  if str(p.resolve(strict=True))!=item['resolved'] or checksum(p.resolve())!=item['sha256']:raise ValueError('Host executable changed '+path)
 for path,item in manifest['host']['sharedLibraries'].items():
  p=Path(path)
  if not p.is_file() or p.stat().st_size!=item['size'] or checksum(p)!=item['sha256']:raise ValueError('Host library changed '+path)
 return {'schemaVersion':'acg.paired-observed-baseline-verification.v1','status':'PASS','inventorySha256':expected,'fileCount':len(found),'scope':'Snapshot, observed host runtime trees and enumerated host executables/libraries only; not hermetic runtime qualification'}

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--inventory-sha256',required=True);parser.add_argument('--closure-root');args=parser.parse_args();print(json.dumps(verify(args.inventory_sha256,args.closure_root),sort_keys=True))
if __name__=='__main__':
 try:main()
 except Exception as error:print(str(error),file=sys.stderr);sys.exit(1)
