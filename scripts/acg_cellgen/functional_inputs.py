#!/usr/bin/env python3
"""Bounded native-circuit functional diagnostic; never confers library eligibility."""
import argparse
from decimal import Decimal
import hashlib
import itertools
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def derive(cell, source):
    """Translate only importer-approved devices; widths/lengths are micrometre-valued."""
    if digest(source) != cell['inputSha256']: raise ValueError('candidate input hash mismatch')
    mappings={'nmos':'sky130_fd_pr__nfet_01v8','pmos':'sky130_fd_pr__pfet_01v8_hvt'}
    lines=['.subckt '+cell['name']+' '+' '.join(cell['ports'])]
    for d in cell['devices']:
        model=d['modelToken'].lower()
        if model not in mappings or d['polarity'] != {'nmos':'NMOS','pmos':'PMOS'}[model]: raise ValueError('unsupported model mapping')
        for term in ('name','drain','gate','source','body'):
            if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*',d[term]): raise ValueError('invalid identifier')
        width=Decimal(d['widthNm'])/Decimal(1000);length=Decimal(d['lengthNm'])/Decimal(1000)
        if not width.is_finite() or not length.is_finite() or min(width,length)<=0: raise ValueError('invalid geometry')
        lines.append('X'+d['name']+' '+' '.join(d[k] for k in ('drain','gate','source','body'))+' '+mappings[model]+f' w={width} l={length}')
    return '\n'.join(lines+['.ends '+cell['name'],''])


def observe_trace(trace, input_count):
    rows = [[float(x) for x in line.split()] for line in trace.read_text().splitlines() if line.strip()]
    if not rows or any(len(row) != 2 * (input_count + 2) for row in rows):
        raise ValueError('invalid transient trace')
    samples = []
    for ns in (1, 3.5, 6.5, 10.5, 14.5, 18.5, 22.5, 24.5, 26.5):
        row = min(rows, key=lambda values: abs(values[0] - ns * 1e-9))
        if abs(row[0] - ns * 1e-9) > 30e-12: raise ValueError('transient sample missing')
        q = row[-3]
        samples.append({'timeNs': ns, 'outputV': q, 'supplyCurrentA': row[-1],
                        'logic': 0 if q <= 0.54 else 1 if q >= 1.26 else 'indeterminate'})
    return samples


def run(config_path):
    cfg=json.loads(Path(config_path).read_text());out=Path(cfg['outputDirectory']);manifest=Path(cfg['manifest'])
    if cfg.get('schemaVersion')!='acg.functional-input.request.v1' or digest(manifest)!=cfg['manifestSha256']: raise ValueError('manifest hash mismatch')
    candidate=json.loads(manifest.read_text());root=Path(cfg['modelRoot']);entry=cfg['modelEntry'];files=cfg['modelFiles']
    if any(p.is_symlink() for p in root.rglob('*')): raise ValueError('symlinks are not allowed in model closure')
    if set(files)!=set(str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()) or entry not in files: raise ValueError('model closure inventory mismatch')
    for path,expected in files.items():
        p=root/path
        if p.is_symlink() or not p.resolve().is_relative_to(root.resolve()) or digest(p)!=expected: raise ValueError('model hash mismatch')
        for line in p.read_text().splitlines():
            match=re.match(r'^\s*\.include\s+["\']([^"\']+)["\']',line,re.I)
            if match and (Path(match.group(1)).is_absolute() or match.group(1) not in files): raise ValueError('unsupported include closure')
    tool=Path(cfg['ngspice']);
    if not tool.is_file() or digest(tool)!=cfg['ngspiceSha256']: raise ValueError('ngspice hash mismatch')
    if out.exists() or not out.is_absolute(): raise ValueError('output must be a new absolute directory')
    out.mkdir(parents=True);shutil.copytree(root,out/'models')
    results=[]
    for cell in candidate['cells']:
        name=cell['name'];derived=derive(cell,manifest.parent/(name+'.sp'));(out/(name+'.sp')).write_text(derived)
        directions=cell['directions'];inputs=[p for p in cell['ports'] if directions[p]=='INPUT'];outputs=[p for p in cell['ports'] if directions[p]=='OUTPUT']
        if len(outputs)!=1: raise ValueError('one declared output required')
        output=outputs[0]
        if name in ('inv_x1','buf_x1','nand2_x1','nor2_x1'):
            for bits in itertools.product((0,1),repeat=len(inputs)):
                label=name+'_'+''.join(map(str,bits)); expected={'inv_x1':lambda b:not b[0], 'buf_x1':lambda b:b[0], 'nand2_x1':lambda b:not all(b), 'nor2_x1':lambda b:not any(b)}[name](bits)
                sources=''.join(f'V{pin} {pin} 0 {bit*1.8}\n' for pin,bit in zip(inputs,bits))
                header=f'* {label}\n.lib "models/{entry}" tt\n'+derived+'.temp 25\n.param fnoicor=0 sw_stat_mismatch=0\nVDD VDD 0 1.8\nVSS VSS 0 0\n'+sources+f'Xdut '+' '.join(cell['ports'])+f' {name}\n.control\nop\nprint v({output})\nquit\n.endc\n.end\n'
                deck=out/(label+'.cir');deck.write_text(header)
                proc=subprocess.run([str(tool),'-b',deck.name],cwd=out,text=True,capture_output=True,timeout=45);log=proc.stdout+'\n'+proc.stderr;(out/(label+'.log')).write_text(log)
                match=re.search(r'v\('+re.escape(output)+r'\)\s*=\s*([-+0-9.eE]+)',log,re.I); value=float(match.group(1)) if match else None
                passed=proc.returncode==0 and value is not None and (value>=1.26 if expected else value<=0.54)
                results.append({'case':label,'expected':int(expected),'outputV':value,'pass':passed,'deckSha256':digest(deck),'logSha256':digest(out/(label+'.log'))})
        else:
            # Deliberately exploratory: independent clock/data/control toggles; no unproven semantic claim.
            pulses={'CK':'PULSE(0 1.8 2n 20p 20p 2n 4n)','G':'PULSE(0 1.8 2n 20p 20p 4n 8n)','D':'PULSE(0 1.8 1n 20p 20p 6n 12n)','D0':'0','D1':'1.8','S':'PULSE(0 1.8 8n 20p 20p 8n 16n)','RD':'PULSE(0 1.8 3n 20p 20p 20n 40n)','SD':'PULSE(0 1.8 3n 20p 20p 20n 40n)'}
            sources=''.join(f'V{pin} {pin} 0 {pulses[pin]}\n' for pin in inputs)
            header=f'* exploratory sequential diagnostic {name}\n.lib "models/{entry}" tt\n'+derived+'.temp 25\n.param fnoicor=0 sw_stat_mismatch=0\nVDD VDD 0 1.8\nVSS VSS 0 0\n'+sources+f'Xdut '+' '.join(cell['ports'])+f' {name}\n.control\ntran 20p 30n\nwrdata {name}.trace '+' '.join('v('+x+')' for x in inputs+[output])+' i(VDD)\nquit\n.endc\n.end\n'
            deck=out/(name+'.cir');deck.write_text(header);proc=subprocess.run([str(tool),'-b',deck.name],cwd=out,text=True,capture_output=True,timeout=45);log=out/(name+'.log');log.write_text(proc.stdout+'\n'+proc.stderr);trace=out/(name+'.trace')
            results.append({'case':name,'status':'exploratory, not a semantic or contention pass','exitCode':proc.returncode,'deckSha256':digest(deck),'logSha256':digest(log),'traceSha256':digest(trace) if trace.exists() else None, 'samples':observe_trace(trace,len(inputs)) if proc.returncode == 0 and trace.exists() else [], 'measurementScope':'unloaded output; sampled supply current includes all internal conduction, not a per-device contention measurement'})
    if any(digest(root/path)!=expected for path,expected in files.items()) or digest(tool)!=cfg['ngspiceSha256']: raise ValueError('runtime input changed')
    evidence={'writerSha256':digest(Path(__file__)),'schemaVersion':'acg.functional-input.evidence.v1','requestSha256':digest(Path(config_path)),'importManifestSha256':digest(manifest),'ngspiceSha256':digest(tool),'modelFiles':files,'modelMapping':{'nmos':'sky130_fd_pr__nfet_01v8','pmos':'sky130_fd_pr__pfet_01v8_hvt'},'geometry':'input nanometres converted to micrometre-valued W/L under model .option scale=1u','conditions':{'supplyV':1.8,'section':'tt','temperatureC':25},'results':results,'eligibleForFlow':False}
    (out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n');return evidence

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('request');a=p.parse_args();r=run(a.request);print(json.dumps({'cases':len(r['results']),'combinationalFailures':sum(x.get('pass') is False for x in r['results'])}))
