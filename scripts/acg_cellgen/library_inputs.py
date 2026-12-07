#!/usr/bin/env python3
"""Import explicit native AutoCellGen transistor inputs without asserting cell function."""
import argparse
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile

IDENT = re.compile(r'[A-Za-z_][A-Za-z0-9_$]*\Z')
DIMENSION = re.compile(r'([0-9]+(?:\.[0-9]+)?)([nu])\Z', re.I)
MODEL_TYPES = {'nmos': 'NMOS', 'pmos': 'PMOS'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def identifier(value):
    if not isinstance(value, str) or not IDENT.fullmatch(value):
        raise ValueError('unsupported identifier: ' + str(value))
    return value


def dimension(token):
    match = DIMENSION.fullmatch(token)
    if not match:
        raise ValueError('dimension must use explicit n or u SI suffix')
    try:
        value = Decimal(match.group(1)) * (Decimal(1) if match.group(2).lower() == 'n' else Decimal(1000))
    except InvalidOperation as exc:
        raise ValueError('invalid dimension') from exc
    if value <= 0 or not value.is_finite():
        raise ValueError('dimension must be positive')
    return str(value.normalize())


def parse_one(data, name, directions, power, ground):
    text = data.decode('ascii'); lines = text.splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines) if re.match(r'^\s*\.subckt\s+' + re.escape(name) + r'(?:\s|$)', line, re.I)]
    if len(matches) != 1:
        raise ValueError('selected subcircuit must occur exactly once')
    start = matches[0]; header = lines[start].split()
    if len(header) < 3 or header[1] != name:
        raise ValueError('unsupported subcircuit header')
    ports = header[2:]
    for port in ports: identifier(port)
    if len({x.lower() for x in ports}) != len(ports):
        raise ValueError('duplicate subcircuit ports')
    if not isinstance(directions, dict) or set(directions) != set(ports):
        raise ValueError('explicit directions must cover exactly the ports')
    if power == ground or power not in ports or ground not in ports:
        raise ValueError('distinct power and ground ports required')
    if directions[power] != 'POWER' or directions[ground] != 'GROUND':
        raise ValueError('supply directions must be explicit')
    if any(d not in ('INPUT', 'OUTPUT', 'INOUT', 'POWER', 'GROUND') for d in directions.values()):
        raise ValueError('unsupported direction')
    if sum(x == 'POWER' for x in directions.values()) != 1 or sum(x == 'GROUND' for x in directions.values()) != 1:
        raise ValueError('exactly one power and ground supply required')
    devices=[]; devlines=[]; seen=set(); nets=set(); existing_pininfo=[]; end=None
    for i in range(start+1, len(lines)):
        line=lines[i].strip()
        if not line: continue
        if re.match(r'^\*\.PININFO\b', line, re.I): existing_pininfo.append(line); continue
        if line.startswith('*'): continue
        if re.match(r'^\.ends(?:\s|$)',line,re.I):
            parts=line.split()
            if len(parts)>2 or (len(parts)==2 and parts[1].lower()!=name.lower()): raise ValueError('invalid .ends')
            end=i; break
        tokens=line.split()
        if len(tokens)!=8 or tokens[0][0].lower() not in ('m','x'):
            raise ValueError('unsupported device or directive on line ' + str(i+1))
        inst,drain,gate,source,body,model,*params=tokens
        for item in (inst,drain,gate,source,body,model): identifier(item)
        if inst.lower() in seen: raise ValueError('duplicate device instance')
        seen.add(inst.lower()); kind=MODEL_TYPES.get(model.lower())
        if kind is None: raise ValueError('unsupported or unknown transistor model ' + model)
        if body.lower() != (ground if kind=='NMOS' else power).lower(): raise ValueError('unsupported body connection')
        parsed={}
        for param in params:
            pair=param.split('=')
            if len(pair)!=2 or pair[0].lower() not in ('w','l') or pair[0].lower() in parsed: raise ValueError('unsupported transistor parameter')
            parsed[pair[0].lower()]=dimension(pair[1])
        if set(parsed)!= {'w','l'}: raise ValueError('transistor needs width and length')
        nets.update(x.lower() for x in (drain,gate,source,body))
        devices.append({'name':inst,'polarity':kind,'modelToken':model,'drain':drain,'gate':gate,'source':source,'body':body,'widthNm':parsed['w'],'lengthNm':parsed['l'],'sourceLine':i+1})
        devlines.append(lines[i].rstrip('\r\n'))
    if end is None or not devices: raise ValueError('missing .ends or devices')
    if any(p.lower() not in nets for p in ports): raise ValueError('unused external port')
    if existing_pininfo:
        expected={p: ('B' if directions[p] in ('INOUT','POWER','GROUND') else directions[p][0]) for p in ports}
        if len(existing_pininfo)!=1: raise ValueError('ambiguous source PININFO')
        pin_tokens=existing_pininfo[0].split()[1:]; pairs=[x.split(':') for x in pin_tokens]
        if any(len(x)!=2 for x in pairs) or len({x[0] for x in pairs})!=len(pairs) or dict(pairs)!=expected:
            raise ValueError('source PININFO differs from requested directions')
    pininfo='*.PININFO '+' '.join(p+':'+('B' if directions[p] in ('INOUT','POWER','GROUND') else directions[p][0]) for p in ports)
    output=' '.join(header)+'\n'+pininfo+'\n'+'\n'.join(devlines)+'\n.ends '+name+'\n'
    return {'name':name,'ports':ports,'directions':directions,'power':power,'ground':ground,'devices':devices,
            'sourceStartLine':start+1,'sourceEndLine':end+1,'sourceSubcircuitSha256':sha(''.join(lines[start:end+1]).encode('ascii')),
            'status':'syntax-validated; function, PV, timing and model binding unverified'},output.encode('ascii')


def create(request_path):
    request_path=Path(request_path); req=json.loads(request_path.read_text())
    if req.get('schemaVersion')!='acg.library-input.request.v1': raise ValueError('unsupported request schema')
    source=Path(req['source']['path'])
    if not source.is_absolute() or source.is_symlink() or not source.is_file(): raise ValueError('source must be an absolute regular file')
    data=source.read_bytes()
    if not re.fullmatch(r'[0-9a-f]{64}',str(req['source']['sha256'])) or sha(data)!=req['source']['sha256']: raise ValueError('source hash mismatch')
    specs=req.get('cells')
    if not isinstance(specs,list) or not specs: raise ValueError('selected cells required')
    names=set(); results=[]; outputs={}
    for spec in specs:
        if set(spec)!= {'name','directions','power','ground'}: raise ValueError('invalid selected cell specification')
        name=identifier(spec['name'])
        if name.lower() in names: raise ValueError('duplicate selected cell')
        names.add(name.lower())
        record, output=parse_one(data,name,spec['directions'],spec['power'],spec['ground'])
        record['inputSha256']=sha(output); results.append(record);outputs[name+'.sp']=output
    destination=Path(req['outputDirectory'])
    if not destination.is_absolute() or destination.exists() or destination.is_symlink(): raise ValueError('new absolute output directory required')
    destination.parent.mkdir(parents=True,exist_ok=True)
    tmp=Path(tempfile.mkdtemp(prefix='.acg-library-input-',dir=destination.parent))
    try:
        for name,content in outputs.items(): (tmp/name).write_bytes(content)
        manifest={'schemaVersion':'acg.library-input.manifest.v1','source':req['source'],'requestSha256':sha(request_path.read_bytes()),
                  'writerSha256':sha(Path(__file__).read_bytes()),'modelTokens':MODEL_TYPES,'cells':results,
                  'eligibleForFlow':False,'limitations':'syntax validation only; cell function, model binding, PV, timing, power and support-cell compatibility remain unverified'}
        (tmp/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
        tmp.rename(destination)
    finally:
        if tmp.exists(): shutil.rmtree(tmp)
    return manifest


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('request');args=p.parse_args();result=create(args.request)
    print(json.dumps({'cells':len(result['cells']),'eligibleForFlow':False}))


if __name__=='__main__': main()
