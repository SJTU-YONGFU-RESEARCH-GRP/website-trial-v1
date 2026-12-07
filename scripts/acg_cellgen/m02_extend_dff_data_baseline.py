"""Retime a validated LibCharX fixture and search only after two relaxed baselines agree."""
import argparse
import fcntl
import os
from pathlib import Path
import re
import subprocess

from m02_7t_dff_catalog import read, load, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_release_data_constraints import decode_sample, replay, verify_sample


def retime(text,pin,kind,offset):
    pattern=r'^(V'+re.escape(pin)+' '+re.escape(pin)+r' 0 PWL\()([^()\n]+)(\))$'
    def replace(match):
        fields=match[2].split()
        expected=8 if kind=='setup' else 12
        if len(fields)!=expected:
            raise ValueError('Unexpected ramp points in relaxed fixture')
        sign=-1 if kind=='setup' else 1
        for index,delta in [(-6,-10),(-4,10)]:
            if abs(float(fields[index])*1e12-(8000+sign*1500+delta))>.01:
                raise ValueError('Source data ramp is not at the expected offset')
            fields[index]=f'{(8000+sign*offset+delta)*1e-12:.14g}'
        return match[1]+' '.join(fields)+match[3]
    text,count=re.subn(pattern,replace,text,flags=re.MULTILINE)
    if count!=1: raise ValueError('Expected one constrained data stimulus')
    lines=text.splitlines(keepends=True)
    lines[0]=f'* Retimed LibCharX {kind} D offset={offset} ps\n'
    return ''.join(lines)


def extend(original,out,verify_only=False):
    original=original.resolve(strict=True)
    raw=read(original)
    binding=raw['request']
    kind,direction=raw['kind'],raw['direction']
    if 'relaxedSource' in raw or replay(original.parent,binding,kind,direction)['status']!='baseline-unresolved':
        raise ValueError('An original unresolved acquisition is required')
    req=load(binding)
    base=checked(raw['trials']['1500']['deck']).read_text()
    identity=dict(relaxedSource=ref(original),request=binding,kind=kind,direction=direction)
    if verify_only and not (out/'result.json').is_file(): raise ValueError('Missing extended result')
    out.mkdir(parents=True,exist_ok=True)
    trials={}
    def sample(offset):
        folder=out/str(offset)
        deck=folder/'test.cir'
        wave=folder/'waveform.dat'
        log=folder/'ngspice.log'
        receipt=folder/'trial.json'
        body=retime(base,req['pins']['D'],kind,offset)
        if not receipt.exists():
            if verify_only: raise ValueError('Missing measurement at '+str(offset))
            folder.mkdir(exist_ok=True)
            deck.write_text(body)
            with log.open('w') as stream:
                subprocess.run([checked(req['ngspice']),'-b',deck.name],cwd=folder,check=True,timeout=210,
                               env=dict(os.environ,HOME=str(folder),SPICE_SCRIPTS=str(checked(req['spinit']).parent),
                                        OMP_NUM_THREADS='1'),stdout=stream,stderr=subprocess.STDOUT)
            delay=decode_sample(folder,req,offset,kind,direction=='rise')
            save(receipt,dict(offsetPs=offset,captured=delay is not None,clockToQSeconds=delay,
                              deck=ref(deck),waveform=ref(wave),log=ref(log)))
        if deck.read_text()!=body: raise ValueError('Unexpected retimed fixture')
        row=read(receipt)
        delay=verify_sample(row,folder,req,offset,kind,direction=='rise')
        trials[str(offset)]=row
        return delay

    with (out/'extend.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        first,second=sample(2300),sample(1800)
        bounds=None
        status='baseline-unresolved'
        if first is not None and second is not None and abs(first-second)<=5e-12:
            def passed(delay): return delay is not None and delay<=1.1*first
            high=next(k for k,d in [(1000,raw['trials']['1000']['clockToQSeconds']),(1800,second),(2300,first)] if passed(d))
            low=-1000
            if passed(sample(low)):
                status='no-failing-endpoint'
            else:
                while high-low>10:
                    mid=(low+high)//2
                    if passed(sample(mid)): high=mid
                    else: low=mid
                bounds=[low,high]
                status='bracketed'
        result=dict(**identity,status=status,failPassBracketPs=bounds,trials=trials,
                    relaxedOffsetsPs=[2300,1800],baselineSeconds=first)
        receipt=out/'result.json'
        if receipt.exists() and read(receipt)!=result: raise ValueError('Extended result differs from replay')
        if not receipt.exists(): save(receipt,result)
        return dict(result=ref(receipt),status=status,failPassBracketPs=bounds,baselineSeconds=first,
                    relaxedOffsetsPs=[2300,1800],trials=len(trials))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('unresolved',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--check-only',action='store_true')
    args=p.parse_args()
    row=extend(args.unresolved,args.out.resolve(),args.check_only)
    print(row,flush=True)
    raise SystemExit(0 if row['status']=='bracketed' else 1)
