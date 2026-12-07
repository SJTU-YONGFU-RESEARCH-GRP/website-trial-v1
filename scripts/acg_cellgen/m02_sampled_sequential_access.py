"""Generate contact windows for sampled DFFs and exercise them with native routing."""
import fcntl
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from tempfile import mkdtemp

from m02_buffer_placement import checked, load, read, ref, save
from m02_sampled_sequential_pad_pv import build
from m02_buffer_route_pv import verify_result
from pin_access_policy import box_at

TOOLS = Path(__file__).resolve().parent


def physical(base, plan):
    req = read(base)
    def replay():
        for candidate in sorted(base.parent.glob('pad-pv-*/physical.json')):
            record = read(candidate)
            if record['route']['sha256'] != ref(plan)['sha256'] or record['source'] != req['netlist']:
                continue
            for key in ('route','command','log','summary','source','gds','reference'):
                checked(record[key])
            status = verify_result(checked(record['route']),candidate.parent,req['master'],checked(record['gds']),
                                   checked(record['source']),checked(record['reference']),record['returnCode'],
                                   ports=set(req['pins'].values()))
            yield status,candidate
    prior = list(replay())
    if not prior:
        build(base,plan)
        prior = list(replay())
    success = next((p for rc,p in prior if not rc),None)
    if not success and len(prior)==1:
        build(base,plan,prior[0][1])
        success = next((p for rc,p in replay() if not rc),None)
    if not success:
        raise ValueError('Contact layout failed independent physical verification')
    return success


def access(campaign, base):
    req = read(base)
    work = base.parent
    with (work/'access.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        grid = work/'pin-grid.json'
        plan_file = work/'pad-plan.json'
        for script,params in [('pin_grid',dict(request_path=base,output_path=grid)),
                              ('pad_plan',dict(request_path=base,grid_path=grid,output_path=plan_file))]:
            args = [arg for key,value in params.items() for arg in ('-rd',key+'='+str(value))]
            subprocess.run(['klayout','-b','-r',TOOLS/('m02_sampled_sequential_'+script+'.py'),*args],check=True)
        plan = read(plan_file)
        if not plan['selected']:
            raise ValueError('No complete pin-access plan: '+str(plan['available']))
        pv_file = physical(base,plan_file)
        pv = read(pv_file)
        writer = campaign/'m02-48-cell-access/windowed-lef-writer.py'
        inputs = [ref(p) for p in (base,pv_file,plan_file,writer,Path(__file__),TOOLS/'m02_7t_fold_inverter_route.py',TOOLS/'m02_select_native_access.py')]
        for archived in sorted(work.glob('access-*/receipt.json')):
            row = read(archived)
            if row['inputs']==inputs:
                route = load(row['route'])
                view = load(route['source'])
                for key in ('plan','gds','lef','windows','lefEvidence','pv'):
                    checked(view[key])
                if view['plan']['sha256']!=ref(plan_file)['sha256'] or view['gds']!=pv['gds']:
                    raise ValueError('Archived route differs from verified plan or GDS')
                for case in route['cases'].values():
                    for role,entry in case.items():
                        for item in entry if role=='openChecks' else [entry]: checked(item)
                return archived
        out = Path(mkdtemp(prefix='access-',dir=work))
        donor = checked(req['lefEvidence']).with_name('request.json')
        proof = load(req['lefEvidence'])
        if ref(donor)['sha256'] != proof['requestSha256']: raise ValueError('LEF request differs')
        cfg = read(donor)
        gds = checked(pv['gds'])
        for key,hash_key in [('manifest','manifestSha256'),('layerMap','layerMapSha256')]:
            if ref(Path(cfg[key]))['sha256']!=proof[hash_key]: raise ValueError('Physical input changed: '+key)
        boundary = read(Path(cfg['compositeBoundary']))
        if ref(Path(cfg['compositeBoundary']))['sha256']!=proof['compositeBoundary']['sha256']:
            raise ValueError('Physical frame changed')
        boundary['sourceGdsSha256'] = pv['gds']['sha256']
        manifest = read(Path(cfg['manifest']))
        manifest['sourceGdsSha256'] = pv['gds']['sha256']
        save(out/'boundary.json',boundary)
        save(out/'manifest.json',manifest)
        origin = boundary['sourceOriginDbu']
        scale = Decimal('.001')/Decimal(boundary['dbuUm'])
        windows = {pin:[[int(n*scale)+origin[i%2] for i,n in enumerate(box_at(x,y,'M1'))] for x,y,_ in group]
                   for pin,group in plan['selected'].items()}
        win = out/'windows.json'
        save(win,dict(schemaVersion='acg.lef.pin-windows.v1',topcell=plan['master'],dbuUm=boundary['dbuUm'],
                      gdsSha256=pv['gds']['sha256'],manifestSha256=ref(out/'manifest.json')['sha256'],signals=windows))
        for key,name in [('compositeBoundary','boundary.json'),('manifest','manifest.json'),('lef','cell.lef'),
                         ('evidence','lef-evidence.json'),('pinWindows','windows.json')]:
            cfg[key] = str(out/name)
        cfg.update(gds=str(gds),netlist=str(checked(pv['source'])))
        save(out/'request.json',cfg)
        subprocess.run(['klayout','-b','-r',writer,'-rd','request='+str(out/'request.json')],check=True)
        ev = read(out/'lef-evidence.json')
        if ev['pinWindows']['counts']!={pin:plan['count'] for pin in windows} or ev['lefSha256']!=ref(out/'cell.lef')['sha256']:
            raise ValueError('LEF windows differ from verified contact plan')
        save(out/'plan.json',plan)
        save(out/'physical.json',dict(plan=ref(out/'plan.json'),gds=pv['gds'],lef=ref(out/'cell.lef'),windows=ref(win),
                                     lefEvidence=ref(out/'lef-evidence.json'),pv=pv['summary']))
        subprocess.run([sys.executable,TOOLS/'m02_7t_fold_inverter_route.py',campaign,out],check=True)
        save(out/'receipt.json',dict(inputs=inputs,route=ref(out/'route.json')))
        return out/'receipt.json'
