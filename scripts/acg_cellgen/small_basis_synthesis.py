#!/usr/bin/env python3
"""Diagnostic Ibex synthesis with an official, deliberately reduced Liberty."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

PREFIX='sky130_fd_sc_hd__'
ALLOWED={'inv_1','nand2_1','nor2_1','buf_1','dfrtp_1','dfstp_2','dlxtn_1','conb_1'}

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def cell_spans(text):
    """Recognize top-level Liberty cell groups, honoring quoted strings/comments."""
    matches=list(re.finditer(r'(?m)^    cell\s*\(\s*"?([^"\)]+)"?\s*\)\s*\{',text));spans=[]
    for match in matches:
        depth=1;i=match.end();quoted=False;escape=False;line=False;block=False
        while i<len(text) and depth:
            c=text[i];n=text[i+1] if i+1<len(text) else ''
            if line:
                if c=='\n':line=False
            elif block:
                if c=='*' and n=='/':block=False;i+=1
            elif quoted:
                if escape:escape=False
                elif c=='\\':escape=True
                elif c=='"':quoted=False
            elif c=='"':quoted=True
            elif c=='/' and n=='*':block=True;i+=1
            elif c=='/' and n=='/':line=True;i+=1
            elif c=='{':depth+=1
            elif c=='}':depth-=1
            i+=1
        if depth:raise ValueError('unterminated liberty cell')
        spans.append((match.start(),i,match.group(1).strip()))
    if not spans or any(a[1]>b[0] for a,b in zip(spans,spans[1:])):raise ValueError('invalid liberty groups')
    return spans

def subset(text):
    spans=cell_spans(text);chosen={PREFIX+x for x in ALLOWED};found={n for _,_,n in spans if n in chosen}
    if found!=chosen or len([n for _,_,n in spans if n in chosen])!=len(chosen):raise ValueError('missing or duplicated basis cell')
    pieces=[];cursor=0
    for a,b,name in spans:
        pieces.append(text[cursor:a]);
        if name in chosen:pieces.append(text[a:b])
        cursor=b
    pieces.append(text[cursor:]);return ''.join(pieces)

def run(cfgpath):
    cfg=json.loads(Path(cfgpath).read_text());out=Path(cfg['outputDirectory']);lib=Path(cfg['liberty']);rtl=Path(cfg['rtl']);aliases=Path(cfg['aliases']);sdc=Path(cfg['sdc']);tool=Path(cfg['yosys']);abc=Path(cfg['abc'])
    for key,p in [('liberty',lib),('rtl',rtl),('aliases',aliases),('sdc',sdc),('yosys',tool),('abc',abc)]:
        if sha(p)!=cfg[key+'Sha256']:raise ValueError(key+' hash mismatch')
    if out.exists() or not out.is_absolute():raise ValueError('new absolute output required')
    out.mkdir(parents=True);selected=out/'basis.lib';selected.write_text(subset(lib.read_text()))
    def quote(p):
        s=str(p)
        if not re.fullmatch(r'[-A-Za-z0-9_./]+',s):raise ValueError('unsupported path')
        return s
    latch=out/'latch_map.v';latch.write_text('(* techmap_celltype = \"$_DLATCH_N_\" *) module map_latch(input D, E, output Q); sky130_fd_sc_hd__dlxtn_1 _TECHMAP_REPLACE_ (.D(D), .GATE_N(E), .Q(Q)); endmodule\n')
    script=out/'synth.ys';script.write_text(f'read_liberty -lib {quote(selected)}\nread_verilog {quote(rtl)} {quote(aliases)}\nhierarchy -check -top ibex_top\nsynth -top ibex_top -flatten -noabc\ndfflibmap -liberty {quote(selected)}\ntechmap -map {quote(latch)}\nabc -exe {quote(abc)} -liberty {quote(selected)}\nclean\ncheck\nstat\nwrite_json {quote(out/"mapped.json")}\nwrite_verilog {quote(out/"mapped.v")}\n')
    try:
        proc=subprocess.run([str(tool),'-s',str(script)],text=True,capture_output=True,timeout=300);code=proc.returncode;log=proc.stdout+'\n'+proc.stderr
    except subprocess.TimeoutExpired as exc:
        code=124;log=(exc.stdout or b'').decode(errors='replace')+(exc.stderr or b'').decode(errors='replace')+'\nTIMEOUT 300s\n'
    (out/'synthesis.log').write_text(log);hist={};unknown=[]
    if (out/'mapped.json').exists():
        model=json.loads((out/'mapped.json').read_text());top=model['modules']['ibex_top']
        for c in top['cells'].values():hist[c['type']]=hist.get(c['type'],0)+1
        unknown=sorted(k for k in hist if k not in {PREFIX+x for x in ALLOWED} and k!='$scopeinfo')
    evidence={'schemaVersion':'acg.small-basis-synthesis.v1','requestSha256':sha(cfgpath),'writerSha256':sha(__file__),'sourceHashes':{key:sha(p) for key,p in [('liberty',lib),('rtl',rtl),('aliases',aliases),('sdc',sdc),('yosys',tool),('abc',abc)]},'selectedCells':sorted(PREFIX+x for x in ALLOWED),'basisLibertySha256':sha(selected),'latchMapSha256':sha(latch),'scriptSha256':sha(script),'logSha256':sha(out/'synthesis.log'),'exitCode':code,'histogram':hist,'unmappedOrOtherTypes':unknown,'mappedJsonSha256':sha(out/'mapped.json') if (out/'mapped.json').exists() else None,'scope':'Diagnostic official Liberty and unchanged source RTL. SDC is recorded but not applied by this standalone Yosys flow. No placement, timing, power or research-library qualification.','eligibleForFlow':False}
    (out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n');return evidence

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('request');a=p.parse_args();e=run(a.request);print(json.dumps({'exitCode':e['exitCode'],'histogram':e['histogram'],'other':e['unmappedOrOtherTypes']}))
