#!/usr/bin/env python3.12
"""Add source-observed research SITE blocks without modifying official LEF rules."""
import argparse
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re

SITE = re.compile(r'(?m)^SITE ([A-Za-z_][A-Za-z0-9_]*)\s*\n  CLASS CORE ;\s*\n  SIZE ([0-9.]+) BY ([0-9.]+) ;\s*\n  SYMMETRY (Y) ;\s*\nEND \1\s*\n')
END = re.compile(rb'(?m)^END LIBRARY\s*$')

def hashed(path):
    path = Path(path).resolve(strict=True)
    data = path.read_bytes()
    return data, {'path': str(path), 'sha256': hashlib.sha256(data).hexdigest()}

def checked(ref):
    data, actual = hashed(ref['path'])
    if actual != ref:
        raise ValueError('reference differs: ' + ref['path'])
    return data

def derive(official, sources):
    ends = list(END.finditer(official))
    if len(ends) != 1 or official[ends[0].end():].strip():
        raise ValueError('technology LEF requires exactly one terminal END LIBRARY')
    prefix, tail = official[:ends[0].start()], official[ends[0].start():]
    names = set(re.findall(rb'(?m)^SITE\s+(\S+)\s*$', prefix))
    additions = []
    for profile, lef in sources:
        matches = list(SITE.finditer(lef.decode('ascii')))
        if len(matches) != 1:
            raise ValueError('expected exactly one supported research SITE declaration')
        m = matches[0]; name = m.group(1)
        if (Decimal(m.group(2))*1000 != profile['siteWidthNm'] or
            Decimal(m.group(3))*1000 != profile['siteHeightNm'] or
            profile['rowCount'] != 1):
            raise ValueError('SITE dimensions differ from bound profile')
        if not re.search(r'(?m)^  SITE '+re.escape(name)+r' ;\s*$', lef.decode('ascii')):
            raise ValueError('macro does not reference declared SITE')
        if name.encode() in names:
            raise ValueError('duplicate SITE name: '+name)
        names.add(name.encode()); additions.append(m.group(0).encode('ascii'))
    return prefix+b'\n'+b'\n'.join(additions)+b'\n'+tail

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for n in ('catalog','technology','lef7','lef9','tracks','output-dir'):
        ap.add_argument('--'+n,required=True)
    for n in ('catalog','technology','lef7','lef9','tracks'):
        ap.add_argument('--'+n+'-sha256',required=True)
    a=ap.parse_args(); refs={}
    for n in ('catalog','technology','lef7','lef9','tracks'):
        _,refs[n]=hashed(getattr(a,n))
        if refs[n]['sha256'] != getattr(a,n+'_sha256'):
            raise ValueError(n+' hash differs')
    catalog=json.loads(checked(refs['catalog']))
    if catalog.get('schemaVersion')!='acg.experimental-catalog.v1':raise ValueError('catalog schema')
    entries=catalog['entries']
    if sorted(x['tracks'] for x in entries)!=[7,9]:raise ValueError('catalog must have one 7T and one 9T')
    source=[]
    for tracks in (7,9):
        entry=next(x for x in entries if x['tracks']==tracks)
        cfg=json.loads(checked(entry['config'])); p=cfg['assets']['lefProfile'] if 'lefProfile' in cfg.get('assets',{}) else None
        if p is None: raise ValueError('missing authenticated assets.lefProfile')
        profile=json.loads(checked(p)); writer=cfg['assets']['lefWriter'];checked(writer)
        if profile.get('schemaVersion')!='acg.lef.diagnostic-profile.v1':raise ValueError('profile schema')
        refs['profile'+str(tracks)]=p;refs['config'+str(tracks)]=entry['config'];refs['writer'+str(tracks)]=writer
        source.append((profile,checked(refs['lef'+str(tracks)])))
    official=checked(refs['technology']); result=derive(official,source)
    out=Path(a.output_dir).resolve(strict=True)
    if out.stat().st_uid!=os.getuid() or out.stat().st_mode & 0o077 or any(out.iterdir()):raise ValueError('output directory must be private and empty')
    for v in refs.values():checked(v)
    lef=out/'technology-with-research-sites.lef';lef.write_bytes(result);os.chmod(lef,0o600)
    manifest={'schemaVersion':'acg.derived-technology-lef.v1','sources':refs,'output':{'path':str(lef),'sha256':hashlib.sha256(result).hexdigest()},'scope':'research SITE declarations only; no qualification','trackPhase':'UNRESOLVED: fixed tracks recorded; research alignment not established'}
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n');os.chmod(out/'manifest.json',0o600)
    print(json.dumps(manifest,sort_keys=True))
if __name__=='__main__':main()
