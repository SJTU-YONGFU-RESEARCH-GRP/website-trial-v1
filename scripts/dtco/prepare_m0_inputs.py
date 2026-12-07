#!/usr/bin/env python3
"""Assemble a hash-frozen scan manifest from explicitly supplied measured inputs.

The JSON spec requires sourceRef/sourcePath/sourceSha256, a measured baseline
receipt path/hash and its STA report path, asset records {source,path,role,sha256},
toolsPath, earlyConfigPath, libcharConfigPath, ibexConfigPath, conditions,
ibexTop and physical {lefPath,gdsPaths,referenceNetlistPath,driverTemplate}.
An optional modelInventory has {path,sha256,root,prefix}. S3/S4 configs must
supply empty pointPhysicalLayouts. The template is a complete native ORFS
configuration, not a source of inferred defaults. The output must not exist;
all runtime configuration probes must pass before its atomic publication.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile

ROLES={'model','teaching-cells','ibex-rtl','sdc-template','tech','lef','gds','rcx','other'}
CELLS=['sky130_fd_sc_hd__inv_1','sky130_fd_sc_hd__nand2_1','sky130_fd_sc_hd__xor3_1']

def digest(data): return hashlib.sha256(data).hexdigest()
def read(path, expected=None):
    p=Path(path)
    if not p.is_absolute() or not p.is_file(): raise ValueError('absolute regular source file required: '+str(p))
    b=p.read_bytes()
    if expected is not None and digest(b)!=expected: raise ValueError('source hash changed: '+str(p))
    return b

def relative(value):
    p=PurePosixPath(value)
    if not value or p.is_absolute() or any(x in ('..','.') for x in p.parts) or '\\' in value: raise ValueError('unsafe destination path')
    return str(p)

def js_canonical(value):
    script='let s="";process.stdin.on("data",x=>s+=x);process.stdin.on("end",()=>{const c=v=>Array.isArray(v)?"["+v.map(c).join(",")+"]":v&&typeof v==="object"?"{"+Object.keys(v).sort().map(k=>JSON.stringify(k)+":"+c(v[k])).join(",")+"}":JSON.stringify(v);process.stdout.write(c(JSON.parse(s)))})'
    return subprocess.run(['node','-e',script],input=json.dumps(value,allow_nan=False),text=True,check=True,capture_output=True).stdout

def grid(v,step):
    if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or v<=0: raise ValueError('axis must contain positive finite values')
    n=round(v/step)
    if n<=0 or abs(v/step-n)>=1e-9: raise ValueError('axis value is off grid')
    return n

def build(spec, out, widths, width_step, lengths, length_step, *, probe=True):
    if Path(out).exists(): raise ValueError('output directory already exists')
    if len(widths) not in (10,11) or len(lengths)!=5 or len(set(widths))!=len(widths) or len(set(lengths))!=5: raise ValueError('10 or 11 unique widths and five unique lengths required')
    if not math.isfinite(width_step) or width_step<=0 or not math.isfinite(length_step) or length_step<=0: raise ValueError('positive grid steps required')
    wi=[grid(v,width_step) for v in widths]; li=[grid(v,length_step) for v in lengths]
    if len(set(wi)) != len(widths) or len(set(li)) != 5: raise ValueError("duplicate grid coordinates")
    src=read(spec['sourcePath'],spec['sourceSha256'])
    evidence=json.loads(read(spec['baselineEvidencePath'],spec['baselineEvidenceSha256']))
    if evidence.get('schemaVersion') != 'dtco.scan.baseline-worst-path.v1': raise ValueError('invalid baseline evidence schema')
    report=read(spec['baselineReportPath'],evidence['staReportSha256'])
    worst=evidence['worstPathNs']; base_period=evidence['clockPeriodNs']
    if any(isinstance(n,bool) or not isinstance(n,(float,int)) or not math.isfinite(n) or n<=0 for n in (worst,base_period)): raise ValueError('measured baseline values required')
    # The report enumerates worst-slack rising-edge register setup paths per
    # endpoint. Derive the largest reported data delay after launch latency;
    # half-cycle constraints are separate and must still be checked in STA.
    lines=report.decode('utf-8').splitlines()
    indices=[i for i,line in enumerate(lines) if line.startswith('Startpoint: ')]
    if not indices or len(indices)>=10000 or evidence.get('reportPathCap')!=10000 or evidence.get('reportedPathCount')!=len(indices): raise ValueError('invalid or truncated baseline path report')
    paths=[]
    for n,index in enumerate(indices):
        block=lines[index:indices[n+1] if n+1<len(indices) else len(lines)]
        startpoint=block[0].split(': ',1)[1].strip()
        endpoints=[line.split(': ',1)[1].strip() for line in block if line.startswith('Endpoint: ')]
        groups=[i for i,line in enumerate(block) if line.startswith('Path Group:')]
        if len(endpoints)!=1 or len(groups)!=1 or '\n'.join(block[:groups[0]]).count('rising edge-triggered flip-flop clocked by core_clk')!=2 or 'Path Group: core_clk' not in block or 'Path Type: max' not in block: raise ValueError('baseline path is not a rising-edge register setup path')
        edges=[]
        for line in block:
            m=re.match(r'\s*[-+\d.eE]+\s+([-+\d.eE]+)\s+clock core_clk \(rise edge\)\s*$',line)
            if m: edges.append(float(m.group(1)))
        measurement_period=evidence.get('measurementClockPeriodNs')
        if isinstance(measurement_period,bool) or not isinstance(measurement_period,(int,float)) or not math.isfinite(measurement_period) or measurement_period<=0 or len(edges)!=2 or not math.isclose(edges[1]-edges[0],measurement_period,rel_tol=0,abs_tol=1e-6): raise ValueError('baseline path does not span a full rising-edge cycle')
        arrivals=[(i,line) for i,line in enumerate(block) if re.search(r'\bdata arrival time\s*$',line)]
        if not arrivals: raise ValueError('baseline arrival is missing')
        arrival_idx,arrival_line=arrivals[0]
        try: arrival=float(arrival_line.split()[0])
        except (ValueError,IndexError): raise ValueError('invalid baseline arrival')
        candidates=[]
        for line in block[:arrival_idx]:
            if re.search(r'\s'+re.escape(startpoint)+r'/[^\s]+\s+\(',line):
                match=re.match(r'\s*[-+\d.eE]+\s+([-+\d.eE]+)\s+[v^]\s+',line)
                if match: candidates.append((float(match.group(1)),line.strip()))
        if not candidates: raise ValueError('baseline launch offset is missing')
        launch,launch_line=candidates[0]; delay=round(arrival-launch,6)
        if not all(math.isfinite(x) for x in (launch,arrival,delay)) or delay<=0: raise ValueError('invalid baseline path timing')
        paths.append((delay,startpoint,endpoints[0],launch,arrival,launch_line,arrival_line.strip()))
    delay,startpoint,endpoint,launch,arrival,launch_line,arrival_line=max(paths,key=lambda x:x[0])
    if evidence.get('selection') != 'maximum data delay among reported worst-slack rising-edge register-to-register setup paths per endpoint in core_clk; half-cycle paths require separate timing checks' or evidence.get('startpoint')!=startpoint or evidence.get('endpoint')!=endpoint or evidence.get('launchReportLine')!=launch_line or evidence.get('arrivalReportLine')!=arrival_line or evidence.get('launchOffsetNs')!=launch or evidence.get('arrivalNs')!=arrival or worst!=delay or base_period!=worst*1.1: raise ValueError('baseline receipt differs from measured register path')
    lock={'version':1,'source':{'ref':spec['sourceRef'],'hash':digest(src)},'bounds':{'widthUm':{'min':min(widths),'max':max(widths)},'lengthUm':{'min':min(lengths),'max':max(lengths)}},'defaultAxes':{'widthsUm':widths,'lengthsUm':lengths},'normalizedClockPeriodNs':worst*1.1,'variables':[{'name':'W_nmos','parameterSource':'geometry'},{'name':'L_nmos','parameterSource':'geometry'}],'widthStepUm':width_step,'lengthStepUm':length_step}
    physical=spec['physical']; files={}
    records=list(spec['assets'])
    if spec.get('modelInventory'):
        inv=spec['modelInventory']
        inventory=json.loads(read(inv['path'],inv['sha256']))
        root=Path(inv['root'])
        if not root.is_absolute(): raise ValueError('model root must be absolute')
        prefix=relative(inv['prefix'])
        for item in inventory['files']:
            name=relative(item['path'])
            records.append({'source':str(root/name),'path':prefix+'/'+name,'role':'model','sha256':item['sha256']})
    if spec.get('flowInventory'):
        inv=spec['flowInventory']
        inventory=json.loads(read(inv['path'],inv['sha256']))
        if inventory.get('schemaVersion') != 'dtco.orfs.snapshot.v1': raise ValueError('invalid flow inventory')
        root=Path(inv['root']); prefix=relative(inv['prefix'])
        if not root.is_absolute(): raise ValueError('flow root must be absolute')
        for name,sha256 in inventory['files'].items():
            name=relative(name)
            records.append({'source':str(root/name),'path':prefix+'/'+name,'role':'other','sha256':sha256})
    for record in records:
        name=relative(record['path']); role=record['role']
        if role not in ROLES or name in files: raise ValueError('duplicate asset or invalid role')
        data=read(record['source'],record['sha256']); files[name]=(role,data)
    def lookup(name,role):
        name=relative(name)
        if name not in files or files[name][0]!=role: raise ValueError('missing required '+role+' asset: '+name)
        return digest(files[name][1])
    lef=lookup(physical['lefPath'],'lef')
    gds=[lookup(p,'gds') for p in physical['gdsPaths']]
    if not gds: raise ValueError('stock GDS missing')
    teaching=lookup(physical['referenceNetlistPath'],'teaching-cells')
    if len([1 for r,_ in files.values() if r=='teaching-cells'])!=1: raise ValueError('exactly one teaching-cell netlist required')
    for role in ('model','ibex-rtl','sdc-template','tech','lef','gds','rcx'):
        if not any(r==role for r,_ in files.values()): raise ValueError('missing asset role: '+role)
    if sum(r=='sdc-template' for r,_ in files.values())!=1: raise ValueError('one SDC template required')
    tools=json.loads(read(spec['toolsPath']))['tools']
    bindings=[]
    for tool in tools:
        if tool.get('probe',{}).get('status') != 'healthy' or tool.get('selfTest',{}).get('status') != 'healthy' or tool.get('selfTest',{}).get('passed') is not True: raise ValueError('tool probe/self-test not supplied')
        read(tool['path'],tool['sha256'])
        bindings.append({k:tool[k] for k in ('name','path','version','sha256')})
    if len({t['name'] for t in bindings})!=len(bindings): raise ValueError('duplicate tool binding')
    early=json.loads(read(spec['earlyConfigPath'])); libchar=json.loads(read(spec['libcharConfigPath'])); ibex=json.loads(read(spec['ibexConfigPath']))
    if libchar.get('pointPhysicalLayouts') or ibex.get('pointPhysicalLayouts'): raise ValueError('point maps are generated from fixed-layout provenance')
    if sorted(x['name'] for x in libchar['cells'])!=sorted(CELLS): raise ValueError('S3 cell map does not match teaching cells')
    provenance={'mode':'fixed-official-layout-recharacterization','geometryLockHash':digest(js_canonical(lock).encode()),'referenceNetlistSha256':teaching,'lefSha256':[lef],'gdsSha256':gds}
    def add_json(name,value):
        name=relative(name)
        if name in files: raise ValueError('generated asset collides')
        files[name]=('other',(json.dumps(value,indent=2,allow_nan=False)+'\n').encode())
    add_json('scan/fixed-layout-provenance.json',provenance)
    points={f'w{w}_l{l}':{'provenanceAsset':'scan/fixed-layout-provenance.json','lefPath':physical['lefPath']} for w in wi for l in li}
    libchar['pointPhysicalLayouts']=points; libchar['configAsset']='scan/libchar-config.json'
    # Calibrated scoring is enabled only with the actual independently measured
    # S3 reference manifest and its exact referenced Liberty in locked assets.
    if spec.get('referenceManifestAsset'):
        refname=relative(spec['referenceManifestAsset'])
        if refname not in files or files[refname][0]!='other': raise ValueError('reference manifest must be a locked other asset')
        reference=json.loads(files[refname][1]); identity=reference.get('characterizationIdentityCanonicalJson'); identhash=reference.get('characterizationIdentitySha256')
        delay=reference.get('worstCellDelayNs'); libhash=reference.get('libertySha256')
        if reference.get('schemaVersion')!='dtco.libchar.v1' or not isinstance(identity,str) or digest(identity.encode())!=identhash or isinstance(delay,bool) or not isinstance(delay,(int,float)) or not math.isfinite(delay) or delay<=0: raise ValueError('invalid independent characterization reference')
        if not any(digest(data)==libhash for _,data in files.values()): raise ValueError('reference Liberty is not locked')
        if base_period != worst*1.1: raise ValueError('baseline receipt clock does not match normalized period')
        add_json('scan/score-policy.json',{'schemaVersion':'dtco.scan.score-policy.v2','l1Formula':'calibrated-cell-delay-wns-v1','l1Unit':'ns','l3Formula':'wns-ns-v1','l3Unit':'ns','direction':'higher-is-better','baselineAssetSha256':spec['baselineEvidenceSha256'],'referenceAssetSha256':digest(files[refname][1]),'characterizationIdentitySha256':identhash,'baselineWorstPathNs':worst,'referenceWorstCellDelayNs':delay,'clockPeriodNs':base_period})
        ibex['scorePolicy']={'metric':'wnsNs','direction':'higher-is-better'}
    elif ibex.get('scorePolicy') is not None: raise ValueError('score policy requires measured reference')
    ibex['pointPhysicalLayouts']={k:{'provenanceAsset':v['provenanceAsset'],'driverTemplate':physical['driverTemplate']} for k,v in points.items()}; ibex['configAsset']='scan/ibex-config.json'
    add_json('scan/early-config.json',early); add_json('scan/libchar-config.json',libchar); add_json('scan/ibex-config.json',ibex)
    if 'scan/baseline-report.txt' in files or 'scan/lock-source.txt' in files: raise ValueError('generated asset collides')
    if 'scan/baseline-evidence.json' in files: raise ValueError('generated asset collides')
    files['scan/baseline-report.txt']=('other',report); files['scan/baseline-evidence.json']=('other',read(spec['baselineEvidencePath'],spec['baselineEvidenceSha256'])); files['scan/lock-source.txt']=('other',src)
    manifest={'version':1,'lock':lock,'assets':[{'role':r,'path':p,'sha256':digest(data)} for p,(r,data) in sorted(files.items())],'tools':bindings,'conditions':spec['conditions'],'design':{'nmosModel':'sky130_fd_pr__nfet_01v8','teachingCells':CELLS,'ibexTop':spec['ibexTop']}}
    target=Path(out).absolute(); target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.dtco-assemble-',dir=target.parent) as temporary:
        root=Path(temporary)/'bundle'; root.mkdir()
        for name,(_,data) in files.items():
            dest=root/name; dest.parent.mkdir(parents=True,exist_ok=True); dest.write_bytes(data)
        (root/'scan-manifest.json').write_text(json.dumps(manifest,indent=2,allow_nan=False)+'\n')
        if probe:
            repo=Path(__file__).resolve().parents[2]
            js="""import {loadScanLock} from './server/modules/dtco/scanLock.ts';
import {createScanEarlyRuntimes} from './server/modules/dtco/scanNativeRuntime.ts';
import {probeScanLibcharConfig} from './server/modules/dtco/scanLibcharRuntime.ts';
import {probeScanIbexConfig} from './server/modules/dtco/scanIbexRuntime.ts';
import {readFile} from 'node:fs/promises';
const base=process.argv[1], r=await loadScanLock(base+'/scan-manifest.json');
if(!r.available) throw Error(r.reason);
const cfg=async n=>JSON.parse(await readFile(base+'/scan/'+n+'-config.json','utf8'));
if(!await createScanEarlyRuntimes(r.value,await cfg('early'))) throw Error('early configuration failed probe');
if(!await probeScanLibcharConfig({loaded:r.value,config:await cfg('libchar')})) throw Error('libchar configuration failed probe');
if(!await probeScanIbexConfig({loaded:r.value,config:await cfg('ibex')})) throw Error('ibex configuration failed probe');
"""
            result=subprocess.run(['node','--import','tsx','--input-type=module','-e',js,str(root)],cwd=repo,text=True,capture_output=True)
            if result.returncode: raise ValueError('runtime configuration probe failed: '+result.stderr.strip())
        os.rename(root,target)
    return manifest

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spec',required=True); parser.add_argument('--output',required=True)
    parser.add_argument('--widths',required=True,help='10 or 11 comma-separated micrometre values'); parser.add_argument('--width-step',required=True,type=float)
    parser.add_argument('--lengths',required=True,help='five comma-separated micrometre values'); parser.add_argument('--length-step',required=True,type=float)
    args=parser.parse_args()
    build(json.loads(Path(args.spec).read_text()),args.output,[float(x) for x in args.widths.split(',')],args.width_step,[float(x) for x in args.lengths.split(',')],args.length_step)
    print(str(Path(args.output).absolute()/'scan-manifest.json'))
if __name__=='__main__': main()
