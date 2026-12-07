"""Turn a verified interdigit NAND2 into an inverter by connecting input B to VDD."""
import argparse
import fcntl
import os
import subprocess
from pathlib import Path
from tempfile import mkdtemp

from m02_buffer_placement import checked,load,read,ref,save
from m02_buffer_route_pv import verify_result


def generate(path, *, return_proof=False):
    parent=read(path)
    layout=checked(parent['gds'])
    pv=load(parent['pv'])
    windows=load(parent['windows'])
    source=layout.parent/'nand.sp'
    readback=read(path.parent/'pad-readback.json')
    if (pv['pass'] is not True or readback['orders']!=['ABAB','AABBAABB']
            or pv['gds_hash']!='sha256:'+ref(layout)['sha256'] or windows['gdsSha256']!=ref(layout)['sha256']
            or pv['source_netlist_hash']!='sha256:'+ref(source)['sha256'] or readback['gdsSha256']!=ref(layout)['sha256']
            or readback['pvSha256']!=parent['pv']['sha256'] or set(windows['signals'])!={'A','B','Y'}):
        raise ValueError('Expected the independently verified interdigit NAND2')
    root=Path(mkdtemp(dir=path.parent,prefix='inverter-'))
    (root/'run').mkdir()
    master=pv['layout_topcell']
    target=master+'_inv'
    boundary=read(path.parent/'boundary.json')
    if boundary['sourceGdsSha256']!=ref(layout)['sha256'] or boundary['sourceOriginDbu']!=[0,0]:
        raise ValueError('Unexpected window coordinate origin')
    save(root/'strap-request.json',dict(master=master,target=target,gds=str(layout),physical=ref(path),
         tiedInput='B',rail='VDD',pin='Y',anchorsUm=[],windows=windows['signals']['B']))
    print(root,flush=True)
    subprocess.run(['klayout','-b','-r',Path(__file__).with_name('m02_interdigit_tie_metal.py')],
                   env=dict(os.environ,M02_TIE_TRIAL=str(root)),check=True)
    lines=[f'.subckt {target} A VSS VDD Y','*.PININFO A:I VSS:B VDD:B Y:O']
    for line in source.read_text().splitlines():
        if line.startswith('X'):
            name,*fields=line.split()
            lines.append(' '.join([name,*['VDD' if t=='B' else t for t in fields[:4]],*fields[4:]]))
    if len(lines)!=10: raise ValueError('Unexpected transistor count')
    reference=root/'cell.sp'
    reference.write_text('\n'.join([*lines,f'.ends {target}','']))
    command=read(layout.parent/'command.json')
    for inputs,new in [(str(layout.parent)+':/inputs:ro',str(root)+':/inputs:ro'),
                       (str(layout.parent/'run')+':/out:rw',str(root/'run')+':/out:rw'),
                       ('/inputs/nand.sp','/inputs/cell.sp'),('/inputs/nand.gds','/inputs/cell.gds')]:
        command[command.index(inputs)]=new
    for flag in ('--topcell','--cell'):command[command.index(flag)+1]=target
    save(root/'command.json',command)
    with (root/'run.log').open('w') as log:
        run=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=330,
            env=dict(os.environ,XDG_RUNTIME_DIR=str(Path(command[command.index('--runroot')+1]).parent)))
    code=verify_result(path,root,target,root/'cell.gds',source,reference,run.returncode)
    if return_proof:
        if code:
            raise ValueError('Derived inverter failed physical verification: '+str(root/'physical.json'))
        return root/'physical.json'
    return code


def ensure(campaign,point,route_required):
    from m02_interdigit_composed_access import geometry_folder,matches_geometry,verify_route
    from m02_interdigit_tie_access import build
    from m02_7t_fold_inverter_measure import verify_derived_inverter
    designfile=campaign/'sampled-cell-identities.json'
    design=read(designfile)
    variables,=[r['variables'] for r in design['points'] if r['pointId']==point]
    if not matches_geometry(variables):
        raise ValueError('Expected a sampled interdigit placement')
    height=variables['cell_height_tracks']
    parent=campaign/'interdigit-nand-placement-v1'/f'h{height}-composed-source-v1'/geometry_folder(
        variables['pin_access_count'],variables['pin_offset_phase'],height)
    verify_route(parent,variables)
    source=parent/'physical.json'
    with (parent/'inverter-access.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for routefile in sorted(parent.glob('inverter-*/windowed-*/route.json')):
            route=read(routefile)
            physical=load(route['source'])
            plan=load(physical['plan'])
            _,folder=verify_derived_inverter(routefile.parent,designfile,design,variables,route,physical,plan)
            if folder!=parent:
                raise ValueError('Inverter belongs to another parent geometry')
            return routefile if route_required else checked(plan['inverter'])
        proof=None
        for existing in sorted(parent.glob('inverter-*/physical.json')):
            record=read(existing)
            if record['physicalPass'] and record['route']==ref(source) and load(record['summary'])['pass']:
                checked(record['gds'])
                proof=existing
                break
        if proof is None:
            proof=generate(source,return_proof=True)
        return build(proof,campaign) if route_required else proof


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('physical',type=Path)
    parser.add_argument('--point',help='Resolve the sampled parent automatically; positional path is the campaign')
    stage=parser.add_mutually_exclusive_group()
    for flag in ('route','measure','publish'):
        stage.add_argument('--'+flag,action='store_true')
    args=parser.parse_args()
    if args.point:
        campaign=args.physical.resolve()
        result=ensure(campaign,args.point,args.route or args.measure or args.publish)
        print(result,flush=True)
        if args.measure or args.publish:
            from m02_7t_fold_inverter_measure import measure, sampled_measurement_lock
            root=result.parent
            with sampled_measurement_lock(root,args.point):
                measure(campaign,args.point,'INV',inverter_root=root)
            if args.publish:
                from m02_7t_fold_inverter_publish import publish
                publish(campaign,args.point,'INV',inverter_root=root)
    elif args.route or args.measure or args.publish:
        parser.error('A sampled stage requires --point')
    else:
        raise SystemExit(generate(args.physical.resolve()))
