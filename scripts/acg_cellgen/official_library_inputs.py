#!/usr/bin/env python3
"""Preserve supported official MOS identity in unqualified native-generator inputs.

Source dimensions require the official micrometre scale=1u convention. Native
generator tokens use SI suffixes; never run them unchanged under scale=1u.
"""
import argparse
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
from functional_sequential import extract

MODEL_POLARITY={'sky130_fd_pr__nfet_01v8':'nmos','sky130_fd_pr__special_nfet_01v8':'nmos','sky130_fd_pr__pfet_01v8_hvt':'pmos'}
MODEL={name:name for name in MODEL_POLARITY}
DIMENSION_CONTRACT={'source':'SPICE numeric token with u suffix, then .option scale=1u; 150000u -> 0.15 um physical','generator':'native parse_wl_value_to_nm SI suffix, no global scale; 0.15u -> 150 nm','spiceReplay':'strip generator u suffix under model .option scale=1u; do not double-scale','strictPv':'generator SI-suffixed reference with --reference-scale 1; exact-model support must be checked separately'}
IDENT=re.compile(r'[A-Za-z_][A-Za-z0-9_$#]*\Z')
DIM=re.compile(r'([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)u\Z',re.I)

def sha(data):return hashlib.sha256(data).hexdigest()

def convert_dimension(token):
    match=DIM.fullmatch(token)
    if not match:raise ValueError('official dimension must use explicit u suffix')
    try:value=Decimal(match.group(1))*Decimal('0.000001')
    except InvalidOperation as exc:raise ValueError('invalid dimension') from exc
    if not value.is_finite() or value<=0:raise ValueError('invalid dimension')
    # Official W/L are numeric micrometre values encoded with the SPICE u suffix.
    return format(value.normalize(),'f')+'u'

def convert(block,name,pinmap,directions):
    lines=block.splitlines();head=lines[0].split()
    if len(head)<3 or head[0].lower()!='.subckt' or head[1]!=name:raise ValueError('invalid subcircuit')
    ports=head[2:]
    if set(pinmap)!=set(ports) or set(directions)!=set(pinmap.values()):raise ValueError('explicit pin mapping and directions required')
    if any(not IDENT.fullmatch(p) or '#' in p for p in pinmap.values()):raise ValueError('unsupported mapped port')
    if not {'POWER','GROUND'}.issubset(set(directions.values())):raise ValueError('expected explicit supplies')
    if any(v not in ('INPUT','OUTPUT','POWER','GROUND') for v in directions.values()):raise ValueError('invalid pin direction')
    by_target={}
    for source,target in pinmap.items():by_target.setdefault(target,[]).append(source)
    for target,members in by_target.items():
        if len(members)>1 and not ((target=='VDD' and set(members)=={'VPWR','VPB'}) or (target=='VSS' and set(members)=={'VGND','VNB'})):raise ValueError('unsafe port collapse')
    port_lookup={p.lower():v for p,v in pinmap.items()}
    if len(port_lookup)!=len(pinmap):raise ValueError('case-ambiguous ports')
    output_ports=list(dict.fromkeys(pinmap[p] for p in ports));used=set(p.lower() for p in output_ports);nodes={};devices=[];output=[]
    def mapnet(node):
        if not IDENT.fullmatch(node):raise ValueError('unsupported source node')
        if node.lower() in port_lookup:return port_lookup[node.lower()]
        if node not in nodes:
            new='net_'+str(len(nodes)+1)
            if new.lower() in used:raise ValueError('mapped node collision')
            nodes[node]=new;used.add(new.lower())
        return nodes[node]
    for line in lines[1:]:
        if not line.strip() or line.lstrip().startswith('*'):continue
        if line.split()[0].lower()=='.ends':
            if len(line.split())>2 or (len(line.split())==2 and line.split()[1]!=name):raise ValueError('mismatched ends')
            break
        a=line.split()
        if len(a)!=8 or not a[0].startswith('X') or a[5] not in MODEL:raise ValueError('unsupported transistor model or syntax')
        if not IDENT.fullmatch(a[0]) or any(d['sourceInstance'].lower()==a[0].lower() for d in devices):raise ValueError('ambiguous instance')
        params={}
        for p in a[6:]:
            pair=p.split('=')
            if len(pair)!=2 or pair[0].lower() not in ('w','l') or pair[0].lower() in params:raise ValueError('unsupported transistor parameter')
            params[pair[0].lower()]=convert_dimension(pair[1])
        if set(params)!={'w','l'}:raise ValueError('missing W/L')
        nets=[mapnet(n) for n in a[1:5]];model=MODEL[a[5]];polarity=MODEL_POLARITY[model]
        expected_body_role='GROUND' if polarity=='nmos' else 'POWER'
        if directions.get(nets[3])!=expected_body_role:raise ValueError('unsupported body bias')
        output.append(' '.join([a[0],*nets,model,'w='+params['w'],'l='+params['l']]))
        devices.append({'sourceInstance':a[0],'sourceModel':a[5],'generatorModel':model,'devicePolarity':polarity,'thresholdFlavor':'HVT' if '_hvt' in model else 'SVT','sourceNodes':a[1:5],'generatorNodes':nets,'sourceWidth':next(p for p in a[6:] if p.lower().startswith('w=')),'sourceLength':next(p for p in a[6:] if p.lower().startswith('l=')),'generatorWidth':params['w'],'generatorLength':params['l']})
    if not devices or not lines[-1].strip().lower().startswith('.ends'):raise ValueError('incomplete circuit')
    pininfo='*.PININFO '+' '.join(p+':'+('B' if directions[p] in ('POWER','GROUND') else directions[p][0]) for p in output_ports)
    rendered='.subckt '+name+' '+' '.join(output_ports)+'\n'+pininfo+'\n'+'\n'.join(output)+'\n.ends '+name+'\n'
    return rendered,{'sourceCell':name,'sourcePorts':ports,'generatorPorts':output_ports,'portMap':pinmap,'directions':directions,'internalNodeMap':nodes,'modelsPreserved':True,'portPolicy':'identity' if all(k==v for k,v in pinmap.items()) else 'explicit-mapping','bodyPortMap':{p:pinmap[p] for p in ('VNB','VPB') if p in pinmap},'devices':devices}

def run(request):
    p=Path(request);cfg=json.loads(p.read_text());source=Path(cfg['source']['path']);data=source.read_bytes()
    if cfg.get('schemaVersion')!='acg.official-input.request.v1' or sha(data)!=cfg['source']['sha256']:raise ValueError('source hash mismatch')
    out=Path(cfg['outputDirectory']);
    if not out.is_absolute() or out.exists():raise ValueError('new absolute output required')
    text=data.decode('ascii');result=[];renders={};names=set()
    for spec in cfg['cells']:
        name=spec['name']
        if name in names:raise ValueError('duplicate cell')
        names.add(name);block=extract(text,name);derived,record=convert(block,name,spec['pinMap'],spec['directions']);record.update({'sourceSubcircuitSha256':sha(block.encode()),'generatorInputSha256':sha(derived.encode())});renders[name+'.sp']=derived;result.append(record)
    if not result:raise ValueError('no candidates')
    out.parent.mkdir(parents=True,exist_ok=True);tmp=Path(tempfile.mkdtemp(prefix='.official-input-',dir=out.parent))
    try:
        for name,body in renders.items():(tmp/name).write_text(body)
        evidence={'schemaVersion':'acg.official-input.manifest.v2','requestSha256':sha(p.read_bytes()),'writerSha256':sha(Path(__file__).read_bytes()),'source':cfg['source'],'sourceLicense':'Apache-2.0; source includes SPDX license notices','sourceScale':'official numeric SPICE token including u suffix is evaluated before .option scale=1u','dimensionContract':DIMENSION_CONTRACT,'modelMapping':MODEL,'modelPolarity':MODEL_POLARITY,'modelsPreserved':True,'cells':result,'eligibleForFlow':False,'limitations':'topology input only; no generated layout, characterization, PV or research-site compatibility established'}
        (tmp/'manifest.json').write_text(json.dumps(evidence,indent=2)+'\n');tmp.rename(out)
    finally:
        if tmp.exists():shutil.rmtree(tmp)
    return evidence
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('request');a=p.parse_args();print(json.dumps({'cells':len(run(a.request)['cells']),'eligibleForFlow':False}))
