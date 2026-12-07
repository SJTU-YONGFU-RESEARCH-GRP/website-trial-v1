#!/usr/bin/env python3
"""Explicit directed sequential protocols against native examples and stock controls."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
from functional_inputs import derive, digest


def pwl(initial, transitions):
    parts=['0n',str(initial*1.8)]
    for t,v in transitions: parts += [f'{t}n',str((1-v)*1.8),f'{t+0.02}n',str(v*1.8)]
    return 'PWL('+' '.join(parts)+')'


def output_samples(trace, expected):
    rows=[[float(x) for x in line.split()] for line in trace.read_text().splitlines() if line.strip()]
    ans=[]
    for t,bit,why in expected:
        row=min(rows,key=lambda r:abs(r[0]-t*1e-9))
        if abs(row[0]-t*1e-9)>30e-12:raise ValueError('missing sample')
        v=row[1];valid=v<=0.54 if bit==0 else v>=1.26
        ans.append({'timeNs':t,'expected':bit,'observedV':v,'supplyCurrentA':row[3],'pass':valid,'purpose':why})
    return ans


def extract(text,name):
    pattern=r'(?im)^\.subckt\s+'+re.escape(name)+r'\s+[^\n]*\n.*?^\.ends(?:[ \t]+[^\n]*)?[ \t]*$'
    found=list(re.finditer(pattern,text,re.S|re.M|re.I))
    if len(found)!=1:raise ValueError('official subcircuit missing or ambiguous')
    return found[0].group()+'\n'


def run(request):
    cfg=json.loads(Path(request).read_text()); old=json.loads(Path(cfg['functionalRequest']).read_text());man=Path(old['manifest']);official=Path(cfg['officialSource']);root=Path(old['modelRoot']);tool=Path(old['ngspice']);dest=Path(cfg['outputDirectory'])
    if digest(man)!=old['manifestSha256'] or digest(official)!=cfg['officialSha256'] or digest(tool)!=old['ngspiceSha256']:raise ValueError('input hash mismatch')
    if any(p.is_symlink() for p in root.rglob('*')) or {str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()}!=set(old['modelFiles']): raise ValueError('model inventory mismatch')
    if any(digest(root/k)!=v for k,v in old['modelFiles'].items()):raise ValueError('model hash mismatch')
    if dest.exists() or not dest.is_absolute():raise ValueError('output must be new absolute directory')
    dest.mkdir(parents=True);shutil.copytree(root,dest/'models');cells={c['name']:c for c in json.loads(man.read_text())['cells']};officialtext=official.read_text()
    ck=[(t,1 if t%20==10 else 0) for t in range(10,161,10)]
    data=[(t,1 if ((t-25)//20)%2==0 else 0) for t in range(25,146,20)]
    control=[(5,1),(35,0),(45,1),(55,0),(65,1)]
    ff_expected=lambda forced:[(2,forced,'initial control'),(12,0,'capture zero on rising edge'),(22,0,'falling edge retains zero'),(27,0,'data change while clock low retains'),(32,1,'capture one on rising edge'),(38,forced,'control asserted after stored one'),(52,0,'capture zero on rising edge'),(58,forced,'control asserted after stored zero'),(72,1,'release and capture one'),(82,1,'falling edge retains one'),(88,1,'data change while clock low retains')]
    gate=[(10,1),(30,0),(50,1),(70,0)]
    lddata=[(5,1),(15,0),(25,1),(35,0),(45,1),(55,0),(65,1)]
    neg=[(7,1,'transparent low'),(12,1,'opaque high'),(17,1,'hold high while data falls'),(32,1,'transparent low'),(37,0,'transparent low, data zero'),(47,1,'transparent low, data one'),(57,1,'hold high while data zero'),(72,1,'transparent low')]
    pos=[(17,0,'transparent high data zero'),(27,1,'transparent high data one'),(37,1,'hold low while data falls'),(47,1,'hold low while data rises'),(57,0,'transparent high data zero'),(72,1,'hold low after high phase')]
    cases=[]
    def add(name,kind,definition,ports,waves,expect):cases.append((name,kind,definition,ports,waves,expect))
    for short,controlpin,force,stock in [('fdprbq_x1','RD',0,'sky130_fd_sc_hd__dfrtp_1'),('fdpsbq_x1','SD',1,'sky130_fd_sc_hd__dfstp_2')]:
        c=cells[short];definition=derive(c,man.parent/(short+'.sp'));waves={'CK':pwl(0,ck),'D':pwl(0,data),controlpin:pwl(0,control)}
        add(short,'research',definition,' '.join(c['ports'])+' '+short,waves,ff_expected(force))
        # CLK D RESET_B/SET_B VGND VNB VPB VPWR Q
        add(stock,'official positive control',extract(officialtext,stock),'CK D '+controlpin+' 0 0 VDD VDD Q '+stock,waves,ff_expected(force))
    mux_expected=[(12,0,'capture D0 on rising edge'),(22,0,'falling edge retains zero'),(27,0,'select change while clock low retains'),(32,1,'capture D1 on rising edge'),(42,1,'falling edge retains one'),(47,1,'select change while clock low retains'),(52,0,'capture D0 on rising edge'),(62,0,'falling edge retains zero'),(72,1,'capture D1 on rising edge')]
    c=cells['fdpmq_x1'];waves={'CK':pwl(0,ck),'D0':'0','D1':'1.8','S':pwl(0,data)}
    add('fdpmq_x1','research mux positive-edge hypothesis',derive(c,man.parent/'fdpmq_x1.sp'),' '.join(c['ports'])+' fdpmq_x1',waves,mux_expected)
    # D=S with constant inactive reset is the same Boolean stimulus as D0=0,D1=1,mux select S.
    stock='sky130_fd_sc_hd__dfrtp_1';add('official_mux_equivalent','official mux protocol control',extract(officialtext,stock),'CK S VDD 0 0 VDD VDD Q '+stock,{'CK':pwl(0,ck),'S':pwl(0,data)},mux_expected)
    for name in ('ldnq_x1','ldpq_x1'):
        c=cells[name];definition=derive(c,man.parent/(name+'.sp'));waves={'G':pwl(0,gate),'D':pwl(0,lddata)}
        add(name+'_negative','research negative-transparent hypothesis',definition,' '.join(c['ports'])+' '+name,waves,neg)
        add(name+'_positive','research positive-transparent hypothesis',definition,' '.join(c['ports'])+' '+name,waves,pos)
    stock='sky130_fd_sc_hd__dlxtn_1';add(stock,'official negative-transparent control',extract(officialtext,stock),'D G 0 0 VDD VDD Q '+stock,{'G':pwl(0,gate),'D':pwl(0,lddata)},neg)
    results=[]
    for label,kind,definition,ports,waves,expected in cases:
        sources=''.join(f'V{k} {k} 0 {v}\n' for k,v in waves.items());deck=dest/(label+'.cir');trace=dest/(label+'.trace');log=dest/(label+'.log')
        deck.write_text(f'* directed {label}\n.lib "models/{old["modelEntry"]}" tt\n.temp 25\n.param fnoicor=0 sw_stat_mismatch=0\n'+definition+'VDD VDD 0 1.8\nVSS VSS 0 0\n'+sources+'Xdut '+ports+f'\n.control\ntran 20p 170n\nwrdata {trace.name} v(Q) i(VDD)\nquit\n.endc\n.end\n')
        proc=subprocess.run([str(tool),'-b',deck.name],cwd=dest,text=True,capture_output=True,timeout=45);log.write_text(proc.stdout+'\n'+proc.stderr)
        samples=output_samples(trace,expected) if proc.returncode==0 and trace.exists() else []
        results.append({'case':label,'kind':kind,'exitCode':proc.returncode,'samples':samples,'allSamplesPass':bool(samples) and all(x['pass'] for x in samples),'deckSha256':digest(deck),'traceSha256':digest(trace) if trace.exists() else None,'logSha256':digest(log)})
    evidence={'schemaVersion':'acg.directed-sequential.evidence.v1','requestSha256':digest(Path(request)),'writerSha256':digest(Path(__file__)),'functionalWriterSha256':digest(Path(__file__).with_name('functional_inputs.py')),'functionalRequestSha256':digest(Path(cfg['functionalRequest'])),'importManifestSha256':digest(man),'officialSourceSha256':digest(official),'modelFiles':old['modelFiles'],'ngspiceSha256':digest(tool),'temperatureC':25,'voltageV':1.8,'logicThresholdsV':[0.54,1.26],'samplingNote':'unloaded output; supply current is screening, not a contention measurement','results':results,'eligibleForFlow':False}
    (dest/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n');return evidence

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('request');a=p.parse_args();e=run(a.request)
    for r in e['results']:print(r['case'],r['allSamplesPass'],sum(not s['pass'] for s in r['samples']))
