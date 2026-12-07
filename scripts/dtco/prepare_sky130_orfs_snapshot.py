#!/usr/bin/env python3
"""Copy a bounded SKY130HD ORFS source snapshot and hash every regular file.

The snapshot is a candidate until a native flow validates its dependency
closure. It intentionally does not copy any flow results or work directories.
"""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

PARTS=('Makefile','settings.mk','scripts','util','platforms/sky130hd','designs/sky130hd/ibex')
def snapshot(source, output, inventory):
    source=Path(source).resolve(strict=True); output=Path(output).absolute(); inventory=Path(inventory).absolute()
    if output.exists() or inventory.exists(): raise ValueError('output or inventory already exists')
    output.mkdir(parents=True)
    try:
        for rel in PARTS:
            src=source/rel; dst=output/rel
            if not src.exists(): raise ValueError('missing source component: '+rel)
            dst.parent.mkdir(parents=True,exist_ok=True)
            if src.is_dir(): shutil.copytree(src,dst,symlinks=False)
            else: shutil.copyfile(src,dst,follow_symlinks=True)
        files={p.relative_to(output).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(output.rglob('*')) if p.is_file()}
        if any(p.is_symlink() for p in output.rglob('*')): raise ValueError('snapshot contains symlink')
        inventory.write_text(json.dumps({'schemaVersion':'dtco.orfs.snapshot.v1','source':str(source),'scope':list(PARTS),'files':files},indent=2)+'\n')
        return len(files)
    except Exception:
        shutil.rmtree(output)
        raise

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',required=True);p.add_argument('--output',required=True);p.add_argument('--inventory',required=True)
    a=p.parse_args();print(snapshot(a.source,a.output,a.inventory))
if __name__=='__main__':main()
