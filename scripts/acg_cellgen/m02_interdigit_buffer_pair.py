"""Compose and independently verify a 7T buffer from the sampled interdigit inverter."""
import argparse
import fcntl
import os
from pathlib import Path
import subprocess
import sys
from tempfile import mkdtemp

from m02_buffer_placement import checked,load,read,ref,save
from m02_buffer_route_pv import verify_result
from m02_interdigit_inverter_layout import ensure


def bind_pair_extraction(campaign,runtime):
    from m02_interdigit_composed_access import bind_composed_extraction
    # Reuse the observed SKY130 extractor, process fence and zero-threshold policy.
    # The caller binds the actual cell, GDS and ports for this sample.
    bind_composed_extraction(campaign,runtime)


def generate(campaign,point):
    design=read(campaign/'sampled-cell-identities.json')
    variables,=[r['variables'] for r in design['points'] if r['pointId']==point]
    if (variables['cell_height_tracks'],variables['tx_arrangement'])!=(7,'interdigit'):
        raise ValueError('Expected a 7T interdigit point')
    route=ensure(campaign,point,True)
    physical=load(read(route)['source'])
    plan=load(physical['plan'])
    proof=checked(plan['inverter'])
    inv=read(proof)
    source=checked(inv['reference'])
    layout=checked(inv['gds'])
    boundary=read(route.parent/'boundary.json')
    if not inv['physicalPass'] or boundary['sourceGdsSha256']!=inv['gds']['sha256'] or boundary['sourceOriginDbu']!=[0,0]:
        raise ValueError('Inverter boundary or verification does not match its GDS')
    with (proof.parent/'buffer-pair.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for previous in sorted(proof.parent.glob('buffer-pair-*/physical.json')):
            p=read(previous)
            if (p['physicalPass'] and p['route']==ref(route) and load(p['summary'])['pass']
                    and '*.PININFO A:I VSS:B VDD:B Y:O' in checked(p['reference']).read_text().splitlines()):
                checked(p['gds'])
                checked(p['reference'])
                return previous
        root=Path(mkdtemp(dir=proof.parent,prefix='buffer-pair-'))
        print(root,flush=True)
        (root/'run').mkdir()
        master='m02_interdigit_buf_2inv'
        # Keep both stages on the 30 nm site and the 460 nm access track grid.
        dbu=float(boundary['dbuUm'])
        period=round(1.38/dbu)
        min_pitch=boundary['sizeDbu'][0]+round(1.2/dbu)
        save(root/'assembly.json',dict(master=master,sourceMaster=plan['master'],inverter=ref(proof),
             route=ref(route),gds=inv['gds'],sizeDbu=boundary['sizeDbu'],
             pitchDbu=((min_pitch+period-1)//period)*period))
        subprocess.run(['klayout','-b','-r',Path(__file__).with_name('m02_interdigit_buffer_pair_metal.py')],
                       env=dict(os.environ,M02_BUFFER_PAIR=str(root)),check=True)
        lines=[f'.subckt {master} A VSS VDD Y','*.PININFO A:I VSS:B VDD:B Y:O']
        for stage in (0,1):
            nets=dict(A='A' if stage==0 else 'link',Y='link' if stage==0 else 'Y',VDD='VDD',VSS='VSS')
            for line in source.read_text().splitlines():
                if not line.startswith('X'): continue
                name,*fields=line.split()
                lines.append(' '.join([name+'_'+str(stage),*[nets.get(n,f's{stage}_{n}') for n in fields[:4]],*fields[4:]]))
        if len(lines)!=18: raise ValueError('Expected two complete eight-transistor stages')
        reference=root/'cell.sp'
        reference.write_text('\n'.join([*lines,f'.ends {master}','']))
        command=load(inv['command'])
        for arg in (':/inputs:ro','/run:/out:rw'):
            command[command.index(str(proof.parent)+arg)]=str(root)+arg
        for flag in ('--topcell','--cell'): command[command.index(flag)+1]=master
        save(root/'command.json',command)
        with (root/'run.log').open('w') as log:
            run=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=330,
                env=dict(os.environ,XDG_RUNTIME_DIR=str(Path(command[command.index('--runroot')+1]).parent)))
        if verify_result(route,root,master,root/'cell.gds',source,reference,run.returncode):
            raise ValueError('Buffer failed physical verification: '+str(root/'physical.json'))
        return root/'physical.json'


def verify_pair(root,designfile,design,variables,route,physical,plan):
    from m02_interdigit_composed_access import verify_contact_cases
    from m02_7t_fold_inverter_measure import verify_derived_inverter
    proof=load(plan['bufferPair'])
    donor_path=checked(proof['route'])
    parent=read(donor_path)
    geometry=load(parent['source'])
    parent_plan=load(geometry['plan'])
    point,_=verify_derived_inverter(donor_path.parent,designfile,design,variables,parent,geometry,parent_plan)
    assembly=read(root.parent/'assembly.json')
    abstract=load(physical['lefEvidence'])
    dbu=float(abstract['dbuUm'])
    delta_nm=round(assembly['pitchDbu']*dbu*1000)
    selected=dict(A=parent_plan['selected']['A'],Y=[[x+delta_nm,y,layer] for x,y,layer in parent_plan['selected']['Y']])
    centers={pin:sorted([x,y] for x,y,_ in pads) for pin,pads in selected.items()}
    pv=load(physical['pv'])
    if (variables['cell_height_tracks']!=7 or plan['bufferPair']!=ref(root.parent/'physical.json')
            or assembly['route']!=proof['route'] or assembly['inverter']!=parent_plan['inverter']
            or proof['source']!=load(assembly['inverter'])['reference'] or not proof['physicalPass']
            or proof['summary']!=physical['pv'] or proof['gds']!=physical['gds']
            or not pv['pass'] or pv['source_netlist_hash']!='sha256:'+proof['reference']['sha256']
            or plan['master']!=assembly['master'] or plan['master']!=pv['layout_topcell']
            or route['source']!=ref(root/'physical.json') or plan['selected']!=selected
            or any(plan[k]!=parent_plan[k] for k in ('point','variables','design','count','phase'))
            or physical['point']!=point or route['coveredCentersNm']!=centers
            or abstract['gdsSha256']!=physical['gds']['sha256'] or abstract['lefSha256']!=physical['lef']['sha256']
            or abstract['pinWindows']['sha256']!=physical['windows']['sha256'] or abstract['siteHeightNm']!=2100
            or abstract['compositeBoundary']['sizeDbu']!=[assembly['sizeDbu'][0]+assembly['pitchDbu'],assembly['sizeDbu'][1]]):
        raise ValueError('Buffer does not match its inverter stages, physical checks and routed windows')
    checked(proof['reference'])
    verify_contact_cases(route,centers,plan['count'])
    return point


def route_buffer(campaign,proof):
    record=read(proof)
    root=proof.parent
    assembly=read(root/'assembly.json')
    donor_path=checked(record['route'])
    donor=load(read(donor_path)['source'])
    plan=load(donor['plan'])
    evidence=load(donor['lefEvidence'])
    request_path=donor_path.parent/'request.json'
    request=read(request_path)
    if (not record['physicalPass'] or not load(record['summary'])['pass'] or assembly['route']!=ref(donor_path)
            or evidence['requestSha256']!=ref(request_path)['sha256'] or plan['inverter']!=assembly['inverter']):
        raise ValueError('Buffer geometry and inverter abstract differ')
    with (root/'access.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for routefile in sorted(root.glob('windowed-*/route.json')):
            physical=load(read(routefile)['source'])
            if physical['pv']==record['summary'] and load(physical['plan'])['bufferPair']==ref(proof):
                return routefile
        out=Path(mkdtemp(dir=root,prefix='windowed-'))
        master=assembly['master']
        boundary=read(checked(dict(path=request['compositeBoundary'],sha256=evidence['compositeBoundary']['sha256'])))
        pitch=assembly['pitchDbu']
        delta_nm=round(pitch*float(boundary['dbuUm'])*1000)
        boundary.update(sourceGdsSha256=record['gds']['sha256'],topcell=master,
                        sizeDbu=[pitch+assembly['sizeDbu'][0],assembly['sizeDbu'][1]],provenance='Two verified sampled inverter stages.')
        manifest=read(checked(dict(path=request['manifest'],sha256=evidence['manifestSha256'])))
        manifest.update(topcell=master,sourcePhysicalVerification=record['summary'])
        save(out/'manifest.json',manifest)
        save(out/'boundary.json',boundary)
        windows=load(donor['windows'])
        windows['signals']['Y']=[[x1+pitch,y1,x2+pitch,y2] for x1,y1,x2,y2 in windows['signals']['Y']]
        windows.update(topcell=master,gdsSha256=record['gds']['sha256'],manifestSha256=ref(out/'manifest.json')['sha256'])
        save(out/'windows.json',windows)
        request.update(gds=str(checked(record['gds'])),netlist=str(checked(record['reference'])),subckt=master,
                       manifest=str(out/'manifest.json'),compositeBoundary=str(out/'boundary.json'),pinWindows=str(out/'windows.json'),
                       evidence=str(out/'lef-evidence.json'),lef=str(out/'cell.lef'))
        save(out/'request.json',request)
        writer=checked(dict(path=str(campaign/'m02-48-cell-access/windowed-lef-writer.py'),sha256=evidence['writerSha256']))
        subprocess.run(['klayout','-b','-r',writer,'-rd','request='+str(out/'request.json')],check=True)
        plan['selected']['Y']=[[x+delta_nm,y,layer] for x,y,layer in plan['selected']['Y']]
        plan.update(master=master,bufferPair=ref(proof))
        save(out/'plan.json',plan)
        save(out/'physical.json',dict(point=plan['point'],plan=ref(out/'plan.json'),gds=record['gds'],pv=record['summary'],
             windows=ref(out/'windows.json'),lef=ref(out/'cell.lef'),lefEvidence=ref(out/'lef-evidence.json')))
        subprocess.run([sys.executable,Path(__file__).with_name('m02_7t_fold_inverter_route.py'),campaign,out],check=True)
        return out/'route.json'


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign',type=Path)
    parser.add_argument('--point',required=True)
    parser.add_argument('--route',action='store_true')
    parser.add_argument('--measure',action='store_true')
    parser.add_argument('--publish',action='store_true')
    args=parser.parse_args()
    campaign=args.campaign.resolve()
    proof=generate(campaign,args.point)
    if args.route or args.measure or args.publish:
        path=route_buffer(campaign,proof)
        designfile=campaign/'sampled-cell-identities.json'
        design=read(designfile)
        variables,=[r['variables'] for r in design['points'] if r['pointId']==args.point]
        route=read(path)
        physical=load(route['source'])
        verify_pair(path.parent,designfile,design,variables,route,physical,load(physical['plan']))
        print(path,flush=True)
        if args.measure or args.publish:
            from m02_7t_fold_inverter_measure import measure, sampled_measurement_lock
            with sampled_measurement_lock(path.parent,args.point):
                measure(campaign,args.point,'BUF',buffer_root=path.parent)
            if args.publish:
                from m02_7t_fold_inverter_publish import publish
                publish(campaign,args.point,'BUF',buffer_root=path.parent)
    else:
        print(proof)
