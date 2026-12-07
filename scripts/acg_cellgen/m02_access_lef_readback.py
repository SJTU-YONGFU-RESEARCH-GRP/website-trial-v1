"""Run under OpenROAD Python to compare selected M1 windows with published per-pin LEF metal."""
import hashlib
import json
import os
from pathlib import Path
import sys
from openroad import Tech

sys.path.insert(0,str(Path(__file__).resolve().parent))
from router_access_policy_v2 import rectangle_covered, master_geometry

def read_ref(item):
    data=Path(item['path']).read_bytes()
    if hashlib.sha256(data).hexdigest()!=item['sha256']:
        raise ValueError('Changed input '+item['path'])
    return json.loads(data)

def run(workflow, library_refs):
    receipt=json.loads(workflow.read_bytes())
    root=Path(receipt['storageRoot'])
    roles={}
    for stage in receipt['workflow']['stages']:
        if stage['kind'] in ('lef','generate','pv') and stage['status']!='succeeded':
            raise ValueError('Physical stages incomplete')
        for a in stage['artifacts']:
            if a['role'] in ('lef','lefEvidence','gds','native-access','pv'):
                p=(root/a['relativePath']).resolve(strict=True)
                if root not in p.parents or hashlib.sha256(p.read_bytes()).hexdigest()!=a['sha256'] or a['storedSha256']!=a['sha256'] or a['role'] in roles:
                    raise ValueError('Published artifact mismatch')
                roles[a['role']]=dict(path=str(p),sha256=a['sha256'])
    lef=read_ref(roles['lefEvidence'])
    access=read_ref(roles['native-access'])
    if (lef['gdsSha256']!=roles['gds']['sha256'] or lef['lefSha256']!=roles['lef']['sha256']
            or access['top']!=lef['topcell'] or not read_ref(roles['pv'])['pass']):
        raise ValueError('Inconsistent physical views')
    techref=read_ref(read_ref(json.loads(library_refs.read_bytes())['recipe'])['prototype'])['execution']['common']['technologyLef']
    tech=Tech()
    if hashlib.sha256(Path(techref['path']).read_bytes()).hexdigest()!=techref['sha256']:
        raise ValueError('Technology LEF changed')
    tech.readLef(techref['path'])
    tech.readLef(roles['lef']['path'])
    db=tech.getDB()
    dbu=db.getTech().getDbUnitsPerMicron()
    master,=[m for lib in db.getLibs() for m in lib.getMasters() if m.getName()==access['top']]
    pins=master_geometry(master)['pins']
    variables=receipt['identity']['variables']
    if (access['count'],access['phase'])!=(variables['pin_access_count'],variables['pin_offset_phase']):
        raise ValueError('Requested count or phase differs')
    checks=[]
    for window in access['windows']:
        pin=window['net']
        scaled=[c*dbu for c in window['m1LandingNm']]
        if any(v%1000 for v in scaled):
            raise ValueError('Off-grid metal window')
        box=[v//1000 for v in scaled]
        def covers(name):
            return rectangle_covered(box,[coords for port in pins[name]['ports'] for layer,coords in port if layer=='met1'])
        if not covers(pin) or any(covers(other) for other in pins if other!=pin):
            raise ValueError('Access landing does not uniquely match its LEF pin')
        checks.append(dict(pin=pin,boxDbu=box))
    for pin in ('A','Y'):
        if sum(c['pin']==pin for c in checks)!=access['count']:
            raise ValueError('Wrong inverter window count')
    return dict(workflow=receipt['workflow']['id'],point=receipt['pointId'],variables=variables,
                dbu=dbu,technology=techref,physicalArtifacts=roles,windows=checks)

receipt=Path(os.environ['M02_ACCESS_RECEIPT'])
result=run(receipt,Path(os.environ['M02_ACCESS_LIBRARY_REFS']))
(receipt.parent/'lef-windows.json').write_text(json.dumps(result,indent=2)+'\n')
