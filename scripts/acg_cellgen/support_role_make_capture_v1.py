#!/usr/bin/env python3
"""Run a bounded GNU Make parse-only binding probe on explicitly trusted inputs.

Makefiles are executable code, even with -n. Only administrator-trusted, pinned
files may be provided. This is not a sandbox or a native-flow consumption proof.
"""
import argparse, hashlib, json, os, re, signal, subprocess, tempfile
from pathlib import Path
from support_role_materializer_v2 import BINDINGS, verify_consumed

MARK='ACG_BINDING_CAPTURE_V1_'
SHA=re.compile(r'^[a-f0-9]{64}$')

def reference(path, expected):
    path=Path(path)
    if not path.is_absolute() or not SHA.fullmatch(expected) or not re.fullmatch(r'/[A-Za-z0-9_./-]+',str(path)): raise ValueError('safe absolute path and SHA-256 required')
    resolved=path.resolve(strict=True); data=resolved.read_bytes(); digest=hashlib.sha256(data).hexdigest()
    if digest!=expected: raise ValueError('input hash mismatch: '+str(path))
    return {'path':str(path),'resolved':str(resolved),'sha256':digest}

def capture(make,make_sha,flow,flow_sha,design,design_sha,roles,roles_sha,report,report_sha,extra_args=(),timeout=15):
    refs={k:reference(p,h) for k,p,h in [('make',make,make_sha),('flow',flow,flow_sha),('design',design,design_sha),('roles',roles,roles_sha),('report',report,report_sha)]}
    if type(timeout) not in (int,float) or isinstance(timeout,bool) or not 0<timeout<=15: raise ValueError('timeout must be at most 15 seconds')
    report_data=json.loads(Path(report).read_text())
    if report_data.get('schemaVersion')!='acg.support-role-materialization.v2' or report_data.get('makeSha256')!=roles_sha or report_data.get('eligibleForFlow') is not False: raise ValueError('invalid role report or Make binding hash')
    expected=report_data['makeBindings']
    # Arguments are explicitly limited to benign variable assignments; values cannot
    # contain Make syntax or shell metacharacters. The design file itself is pinned.
    if any(not isinstance(a,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*=[A-Za-z0-9_./-]*',a) or a.startswith('DESIGN_CONFIG=') for a in extra_args): raise ValueError('unsafe extra argument')
    # Generated info statements observe GNU Make's final values after all supplied
    # makefiles are parsed, with no build recipe and no value passed through a shell.
    with tempfile.TemporaryDirectory(prefix='acg-make-capture-') as td:
        probe=Path(td)/'probe.mk'
        lines=['$(info '+MARK+k+'=$(strip $('+k+')))\n' for k in sorted(BINDINGS)]
        probe.write_text(''.join(lines)+'\n.PHONY: acg_capture_only\nacg_capture_only: ;\n')
        argv=[str(Path(make).resolve()),'--no-print-directory','-rR','-n','-f',str(flow),'-f',str(roles),'-f',str(probe),'DESIGN_CONFIG='+str(design),*extra_args,'acg_capture_only']
        env={'PATH':'/usr/bin:/bin','LC_ALL':'C','HOME':td}
        proc=subprocess.Popen(argv,cwd=str(Path(flow).parent),env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,start_new_session=True)
        try:
            stdout,stderr=proc.communicate(timeout=timeout)
        finally:
            try: os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError: pass
            if proc.poll() is None: proc.wait()
        if proc.returncode: raise ValueError('Make probe failed: '+stderr[-1000:])
        values={}
        for line in stdout.splitlines():
            if not line.startswith(MARK): continue
            key,sep,value=line[len(MARK):].partition('=')
            if not sep or key not in BINDINGS or key in values: raise ValueError('duplicate or unexpected capture line')
            values[key]=value
        verify_consumed(expected,values)
        # Verify the specifically pinned files did not change during subprocess.
        for key,ref in refs.items():
            if reference(ref['path'],ref['sha256'])['resolved']!=ref['resolved']: raise ValueError('input changed during capture: '+key)
        return {'schemaVersion':'acg.support-role-make-capture.v1','diagnosticOnly':True,'eligibleForFlow':False,'argv':argv,'environment':env,'probeText':probe.read_text(),'cwd':str(Path(flow).parent),'inputs':refs,'makeBindings':values,'processExitCode':proc.returncode,'limitations':['Make parse only; included files and Make runtime require an independent full closure','no native tool consumption, CTS/antenna selection, GDS or library qualification'],'probeSha256':hashlib.sha256(probe.read_bytes()).hexdigest()}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('make','flow','design','roles','report'):
        p.add_argument('--'+name,required=True,type=Path);p.add_argument('--'+name+'-sha256',required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--variable',action='append',default=[])
    a=p.parse_args()
    if not a.output.is_absolute() or a.output.exists(): p.error('output must be a new absolute path')
    try:
        result=capture(*(v for key in ('make','flow','design','roles','report') for v in (getattr(a,key),getattr(a,key+'_sha256'))),extra_args=a.variable)
        with a.output.open('x') as f: json.dump(result,f,indent=2,sort_keys=True);f.write('\n')
    except (ValueError,OSError,KeyError,subprocess.TimeoutExpired) as e: p.exit(2,'capture failed: '+str(e)+'\n')
if __name__=='__main__': main()
