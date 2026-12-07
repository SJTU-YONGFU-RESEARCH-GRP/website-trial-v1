"""Generate and physically check a folded 7T sample inverter and its selected LEF windows."""
import argparse
import json
import xml.etree.ElementTree as ET
import fcntl
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys

from m02_7t_dff_catalog import read,ref
from m02_7t_latch_assembly_v1 import OR,INV,INV_SP
from m02_ibex_finish_from_floorplan import checked,save
from pin_access_policy import box_at

TOOLS=Path(__file__).resolve().parent

def access_directory(campaign,point,function):
    folders={'INV':'folded-7t-inverter-access-v2','NAND2':'folded-7t-nand2-access-v1','BUF':'folded-7t-buf-access-v1','TIEHI':'folded-7t-tiehi-access-v1','TIELO':'folded-7t-tielo-access-v1','LATCH_N':'folded-7t-latch-access-v1','DFF_RESET':'folded-7t-reset-access-v1','DFF_SET':'folded-7t-set-access-v1'}
    return campaign/folders[function]/point

def notch_boxes(directory,summary):
    deck=summary['drc']['decks'][0]
    report=directory/Path(deck['report']).relative_to('/out')
    if ref(report)['sha256']!=deck['report_sha256']:
        raise ValueError('DRC marker report changed')
    boxes=[]
    for item in ET.parse(report).findall('./items/item'):
        if item.findtext('category').strip("'")!='m1.2': continue
        for value in item.findall('./values/value'):
            if not value.text.startswith('edge-pair:'): continue
            xy=[(round(float(x)*1000),round(float(y)*1000)) for x,y in
                re.findall(r'(-?[0-9.]+),(-?[0-9.]+)',value.text)]
            if len(xy)==4:
                xs,ys=zip(*xy)
                boxes.append([min(xs)-1,min(ys)-1,max(xs)+1,max(ys)+1])
    return json.dumps(boxes)

def build(campaign,point,out,function='INV', *, measure_routed=False):
    design=campaign/'sampled-cell-identities.json'
    out.mkdir(parents=True,exist_ok=True)
    with (out/'geometry.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        env=dict(os.environ,M02_ACCESS_SOURCE=str(out),M02_CAMPAIGN_DESIGN=str(design),M02_SAMPLE_POINT=point,M02_ACCESS_FUNCTION=function,
                 M02_MEASURE_ROUTED=str(int(measure_routed)))
        subprocess.run([OR,'-no_init','-exit','-threads','1','-python',TOOLS/'m02_7t_fold_inverter_plan.py'],env=env,check=True)
        plan=read(out/'plan.json')
        if plan['point']!=point or plan['design']!=ref(design): raise ValueError('Access plan belongs to another point')
        base=checked(plan['source']['gds'])
        request=read(checked(plan['source']['request']) if 'request' in plan['source'] else base.with_name('request.json'))
        for key in ('manifest','layerMap'):
            if key in plan['source']: request[key]=str(checked(plan['source'][key]))
        expected={pin:plan['count'] for pin in plan['selected']}
        inputs=out/'pv-inputs'
        pv_dir=out/'pv-output'
        inputs.mkdir(exist_ok=True)

        gds=inputs/'cell.gds'
        spice=inputs/'cell.sp'
        receipt=out/'physical.json'
        def geometry_key(plan):
            # Threshold voltage changes electrical behavior, while the mask and the access plan stay identical.
            return {k:v for k,v in plan.items() if k not in ('point','variables')} | {
                'physicalVariables':{k:v for k,v in plan['variables'].items() if k!='vth0Scale'}}

        candidates=[receipt] if receipt.is_file() else sorted(out.parent.glob('m02-*/physical.json'))
        for candidate in candidates:
            record=read(candidate)
            original=read(checked(record['plan']))
            if record['point']!=original['point'] or record['point']!=candidate.parent.name:
                raise ValueError('Existing physical receipt belongs to another point')
            if geometry_key(original)!=geometry_key(plan):
                if candidate==receipt: raise ValueError('Existing access geometry differs from the plan')
                continue
            for key in ('gds','lef','windows','lefEvidence','pv'):
                checked(record[key])
            pv=read(checked(record['pv']))
            evidence=read(checked(record['lefEvidence']))
            netlist=checked(plan['source']['netlist'])
            if not (pv['pass'] and pv['lvs']['pass'] and [d['marker_count'] for d in pv['drc']['decks']]==[0,0] and
                    pv['gds_hash']=='sha256:'+record['gds']['sha256'] and pv['source_netlist_hash']=='sha256:'+ref(netlist)['sha256'] and
                    evidence['gdsSha256']==record['gds']['sha256'] and evidence['lefSha256']==record['lef']['sha256'] and
                    evidence['siteHeightNm']==2100 and evidence['pinWindows']['counts']==expected):
                raise ValueError('Existing physical verification differs from the requested sample')
            if candidate!=receipt:
                save(receipt,dict(record,point=point,plan=ref(out/'plan.json'),sharedPhysical=ref(candidate)))
            return
        env.update(M02_PAD_REPAIR='0',MASTER=plan['master'],SOURCE_GDS=str(checked(plan['source']['gds'])),OUTPUT_GDS=str(gds),
                   M02_PIN_PHASE=str(plan['phase']),M02_ACCESS_PLAN=str(out/'plan.json'))
        origin=[0,0]
        dbu_um='0.00025'
        if 'compositeBoundary' in request:
            frame=read(Path(request['compositeBoundary']))
            if frame['sourceGdsSha256']!=ref(base)['sha256']: raise ValueError('Stale donor boundary')
            origin=frame['sourceOriginDbu']
            dbu_um=frame['dbuUm']
        env['M02_SOURCE_ORIGIN_DBU']=json.dumps(origin)
        subprocess.run(['klayout','-b','-r',TOOLS/'m02_7t_fold_inverter_pads.py'],env=env,check=True)
        shutil.copyfile(checked(plan['source']['netlist']),spice)
        source=campaign/'m02-30-dual-nand-v1'
        command=[a.replace(str(source),str(out)).replace('/inputs/nand.','/inputs/cell.') for a in read(source/'inputs.json')['command']]
        command[command.index('--cell')+1]=request['subckt']
        command[command.index('--topcell')+1]=plan['master']
        summary=pv_dir/'pv_summary.json'
        def valid_pv():
            if not summary.is_file(): return False
            v=read(summary)
            return (v['pass'] and v['gds_hash']=='sha256:'+ref(gds)['sha256'] and
                    v['source_netlist_hash']=='sha256:'+ref(spice)['sha256'] and v['lvs']['pass'] and
                    [d['marker_count'] for d in v['drc']['decks']]==[0,0])
        # Reuse a finished check; each new invocation needs an empty backend work directory.
        for attempt in range(1,1000):
            pv_dir=out/('pv-output' if attempt==1 else f'pv-output-{attempt}')
            summary=pv_dir/'pv_summary.json'
            if pv_dir.exists():
                if valid_pv(): break
                if summary.is_file():
                    failed=read(summary)
                    # Only fill local same-metal notches after physical spacing markers in this candidate.
                    if (failed.get('gds_hash')=='sha256:'+ref(gds)['sha256'] and
                            any(d.get('marker_count',0)>0 for d in failed['drc'].get('decks',[]))):
                        env['M02_PAD_REPAIR']='1'
                        env['M02_REPAIR_BOXES']=notch_boxes(pv_dir,failed)
                        subprocess.run(['klayout','-b','-r',TOOLS/'m02_7t_fold_inverter_pads.py'],env=env,check=True)
                continue
            pv_dir.mkdir()
            argv=[a.replace(str(out/'pv-output')+':/out',str(pv_dir)+':/out') for a in command]
            with (pv_dir/'run.log').open('w') as log:
                status=subprocess.run(argv,env=dict(env,XDG_RUNTIME_DIR='/tmp/codex-podman-runtime'),stdout=log,stderr=subprocess.STDOUT)
            if valid_pv(): break
            if env['M02_PAD_REPAIR']=='1' or not summary.is_file():
                raise ValueError(f'Inverter PV failed in {pv_dir}')
            failed=read(summary)
            if not any(d.get('marker_count',0)>0 for d in failed['drc'].get('decks',[])):
                raise ValueError(f'Inverter verification failed in {pv_dir}, exit {status.returncode}')
            env['M02_PAD_REPAIR']='1'
            env['M02_REPAIR_BOXES']=notch_boxes(pv_dir,failed)
            subprocess.run(['klayout','-b','-r',TOOLS/'m02_7t_fold_inverter_pads.py'],env=env,check=True)
        else:
            raise ValueError('No successful physical verification')
        manifest=Path(request['manifest'])
        windows={n:[[round(k*0.001/float(dbu_um))+origin[i%2] for i,k in enumerate(box_at(x,y,'M1'))] for x,y,b in group] for n,group in plan['selected'].items()}
        win=out/'windows.json'
        save(win,dict(schemaVersion='acg.lef.pin-windows.v1',topcell=plan['master'],dbuUm=dbu_um,
                 gdsSha256=ref(gds)['sha256'],manifestSha256=ref(manifest)['sha256'],signals=windows))
        if 'compositeBoundary' in request:
            boundary=read(Path(request['compositeBoundary']))
            if boundary['sourceGdsSha256']!=ref(base)['sha256']: raise ValueError('Stale donor boundary')
            boundary.update(sourceGdsSha256=ref(gds)['sha256'],
                            provenance='Retained source boundary with local met1 access edits inside the site.')
            save(out/'boundary.json',boundary)
            request['compositeBoundary']=str(out/'boundary.json')
        lef=out/'candidate.lef'
        evidence=out/'lef-evidence.json'
        request.update(gds=str(gds),netlist=str(spice),manifest=str(manifest),layerMap=request['layerMap'] if function!='INV' else read(source/'lef-request.json')['layerMap'],
                       pinWindows=str(win),lef=str(lef),evidence=str(evidence))
        req=out/'lef-request.json'
        save(req,request)
        subprocess.run(['klayout','-b','-r',campaign/'m02-48-cell-access/windowed-lef-writer.py','-rd','request='+str(req)],check=True)
        ev=read(evidence)
        if (ev['pinWindows']['counts']!=expected or ev['gdsSha256']!=ref(gds)['sha256']
                or ev['lefSha256']!=ref(lef)['sha256'] or ev['siteHeightNm']!=2100):
            raise ValueError('Exported windows differ from the physical plan')
        save(out/'physical.json',dict(point=point,plan=ref(out/'plan.json'),gds=ref(gds),lef=ref(lef),
                                      windows=ref(win),lefEvidence=ref(evidence),pv=ref(summary)))

def ensure_routed(campaign,point,function='INV', *, measure_routed=False):
    out=access_directory(campaign,point,function)
    build(campaign,point,out,function,measure_routed=measure_routed)
    with (out/'route.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        receipt=out/'route.json'
        if not receipt.exists():
            subprocess.run([sys.executable,TOOLS/'m02_7t_fold_inverter_route.py',campaign,out],check=True)
        routed=read(receipt)
        physical=read(checked(routed['source']))
        if physical['point']!=point or routed['source']!=ref(out/'physical.json'):
            raise ValueError('Routed evidence differs from physical source')
        plan=read(checked(physical['plan']))
        centers={pin:sorted([x,y] for x,y,_ in paths) for pin,paths in plan['selected'].items()}
        if routed['coveredCentersNm']!=centers or len(routed['cases'])!=plan['count']:
            raise ValueError('Incomplete routed signal windows')
        for case in routed['cases'].values():
            for role in ('layout','database','route','drc','connectivity','nativeSelection'):
                checked(case[role])
            for control in case['openChecks']: checked(control)
    return out


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('campaign',type=Path)
    p.add_argument('point')
    p.add_argument('--route',action='store_true')
    p.add_argument('--cell',choices=('INV','NAND2','BUF','TIEHI','TIELO','LATCH_N','DFF_RESET','DFF_SET'),default='INV')
    args=p.parse_args()
    if not re.fullmatch(r'm02-[0-9]{2}',args.point): p.error('Expected a sampled M02 point identifier')
    campaign=args.campaign.resolve()
    out=access_directory(campaign,args.point,args.cell)
    if args.route:
        ensure_routed(campaign,args.point,args.cell,measure_routed=True)
    else:
        build(campaign,args.point,out,args.cell)
