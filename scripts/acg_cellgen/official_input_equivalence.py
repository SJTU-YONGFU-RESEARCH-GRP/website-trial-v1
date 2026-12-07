#!/usr/bin/env python3
"""Compare converted topology against the official transistor controls on bounded traces."""
import argparse
import json
import itertools
from pathlib import Path
import re
import shutil
import subprocess
from functional_inputs import digest
from functional_sequential import extract, output_samples

CASES={'sky130_fd_sc_hd__dfrtp_1':('sky130_fd_sc_hd__dfrtp_1','CK D RD VSS VDD Q'), 'sky130_fd_sc_hd__dfstp_2':('sky130_fd_sc_hd__dfstp_2','CK D SD VSS VDD Q'), 'sky130_fd_sc_hd__dlxtn_1':('sky130_fd_sc_hd__dlxtn_1','D G VSS VDD Q')}

def run(cfg_path):
    cfg=json.loads(Path(cfg_path).read_text());man=Path(cfg['manifest']);prior=Path(cfg['directedEvidence']);tool=Path(cfg['ngspice']);out=Path(cfg['outputDirectory'])
    if digest(man)!=cfg['manifestSha256'] or digest(prior)!=cfg['directedEvidenceSha256'] or digest(tool)!=cfg['ngspiceSha256']:raise ValueError('hash mismatch')
    m=json.loads(man.read_text());d=json.loads(prior.read_text());root=prior.parent
    if any((root/'models'/k).is_symlink() or digest(root/'models'/k)!=v for k,v in d['modelFiles'].items()):raise ValueError('model hash mismatch')
    if out.exists() or not out.is_absolute():raise ValueError('new absolute output required')
    out.mkdir(parents=True);shutil.copytree(root/'models',out/'models');results=[]
    for name,(control,ports) in CASES.items():
        record=next(c for c in m['cells'] if c['sourceCell']==name);src=man.parent/(name+'.sp')
        if digest(src)!=record['generatorInputSha256']:raise ValueError('generator input changed')
        old=next(c for c in d['results'] if c['case']==control)
        if not old['allSamplesPass'] or digest(root/(control+'.cir'))!=old['deckSha256']:raise ValueError('positive control invalid')
        deck=(root/(control+'.cir')).read_text();block=extract(deck,name);inp=src.read_text().splitlines();converted=[]
        for line in inp:
            if line.startswith('X'):
                a=line.split();a[5]={'nmos':'sky130_fd_pr__nfet_01v8','pmos':'sky130_fd_pr__pfet_01v8_hvt'}[a[5]]
                a[6]=a[6][:-1];a[7]=a[7][:-1];line=' '.join(a)
            converted.append(line)
        deck=deck.replace(block,'\n'.join(converted)+'\n')
        deck=re.sub(r'^Xdut\s+.*$', 'Xdut '+ports+' '+name,deck,flags=re.M)
        deck=deck.replace(control+'.trace',name+'.trace')
        f=out/(name+'.cir');f.write_text(deck);log=out/(name+'.log');proc=subprocess.run([str(tool),'-b',f.name],cwd=out,text=True,capture_output=True,timeout=45);log.write_text(proc.stdout+'\n'+proc.stderr);trace=out/(name+'.trace')
        expected=[(s['timeNs'],s['expected'],s['purpose']) for s in old['samples']];samples=output_samples(trace,expected) if proc.returncode==0 and trace.exists() else []
        differences=[abs(a['observedV']-b['observedV']) for a,b in zip(samples,old['samples'])];results.append({'case':name,'pass':bool(samples) and all(s['pass'] for s in samples) and max(differences)<0.02,'maxSampleDifferenceV':max(differences) if differences else None,'samples':samples,'deckSha256':digest(f),'logSha256':digest(log),'traceSha256':digest(trace) if trace.exists() else None})
    official=Path(m['source']['path'])
    if digest(official)!=m['source']['sha256']:raise ValueError('official source changed')
    for short,expected_fn in [('inv_1',lambda b:not b[0]),('buf_1',lambda b:b[0]),('nand2_1',lambda b:not all(b)),('nor2_1',lambda b:not any(b))]:
        name='sky130_fd_sc_hd__'+short;record=next(c for c in m['cells'] if c['sourceCell']==name);src=man.parent/(name+'.sp')
        if digest(src)!=record['generatorInputSha256']:raise ValueError('generator input changed')
        source_block=extract(official.read_text(),name);converted=[]
        for line in src.read_text().splitlines():
            if line.startswith('X'):
                a=line.split();a[5]={'nmos':'sky130_fd_pr__nfet_01v8','pmos':'sky130_fd_pr__pfet_01v8_hvt'}[a[5]];a[6]=a[6][:-1];a[7]=a[7][:-1];line=' '.join(a)
            converted.append(line)
        inputs=[p for p in record['generatorPorts'] if record['directions'][p]=='INPUT'];output=next(p for p in record['generatorPorts'] if record['directions'][p]=='OUTPUT')
        for bits in itertools.product((0,1),repeat=len(inputs)):
            values=[];artifacts=[]
            for variant in ('source','derived'):
                label=name+'_'+''.join(map(str,bits))+'_'+variant;definition=source_block if variant=='source' else '\n'.join(converted)+'\n'
                pins=[record['portMap'][p] for p in record['sourcePorts']] if variant=='source' else record['generatorPorts']
                lines=f'* {label}\n.lib "models/sky130-tt-teaching-cells.spice" tt\n.temp 25\n.param fnoicor=0 sw_stat_mismatch=0\n'+definition+'VDD VDD 0 1.8\nVSS VSS 0 0\n'+''.join(f'V{pin} {pin} 0 {bit*1.8}\n' for pin,bit in zip(inputs,bits))+'Xdut '+' '.join(pins)+' '+name+f'\n.control\nop\nprint v({output})\nquit\n.endc\n.end\n'
                f=out/(label+'.cir');f.write_text(lines);proc=subprocess.run([str(tool),'-b',f.name],cwd=out,text=True,capture_output=True,timeout=45);log=out/(label+'.log');log.write_text(proc.stdout+'\n'+proc.stderr);match=re.search(r'v\('+re.escape(output)+r'\)\s*=\s*([-+0-9.eE]+)',proc.stdout,re.I)
                values.append(float(match.group(1)) if proc.returncode==0 and match else None);artifacts.append({'deckSha256':digest(f),'logSha256':digest(log)})
            expected=int(expected_fn(bits));passed=all(v is not None and (v>=1.26 if expected else v<=0.54) for v in values) and abs(values[0]-values[1])<0.02
            results.append({'case':name+'_'+''.join(map(str,bits)),'expected':expected,'sourceOutputV':values[0],'derivedOutputV':values[1],'pass':passed,'artifacts':artifacts})
    ev={'schemaVersion':'acg.official-input-equivalence.v1','requestSha256':digest(Path(cfg_path)),'writerSha256':digest(Path(__file__)),'manifestSha256':digest(man),'directedEvidenceSha256':digest(prior),'ngspiceSha256':digest(tool),'thresholdDifferenceV':0.02,'scope':'same directed finite waveforms, 1.8 V, TT, 25 C and unloaded; not general equivalence or layout validation','results':results,'eligibleForFlow':False}
    (out/'evidence.json').write_text(json.dumps(ev,indent=2)+'\n');return ev
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('request');a=p.parse_args();e=run(a.request)
    for r in e['results']:print(r['case'],r['pass'],r.get('maxSampleDifferenceV'))
