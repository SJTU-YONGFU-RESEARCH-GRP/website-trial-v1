"""Build and verify the planned dual-window derivative of an isolated M02 buffer."""
import argparse
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import mkdtemp

from m02_buffer_route_pv import verify_result
from m02_interdigit_nand_route import checked, read, ref, save
from pin_access_policy import box_at

TOOLS=Path(__file__).resolve().parent


def build(plan_file, source_pv):
    plan=read(plan_file)
    original=read(source_pv)
    source=plan['source']
    gds=checked(source['gds'])
    spice=checked(source['netlist'])
    if (not original['physicalPass'] or original['gds']!=source['gds']
            or original['reference']!=source['netlist'] or set(plan['selected'])!={'A','Y'}
            or plan['variables']['tx_arrangement']!='interdigit' or plan['variables']['cell_height_tracks']!=9):
        raise ValueError('Plan and verified native buffer do not match')
    root=Path(mkdtemp(dir=plan_file.parent,prefix='access-build-'))
    pv=root/'pv'
    (pv/'run').mkdir(parents=True)
    layout=pv/'cell.gds'
    env=dict(os.environ,MASTER=plan['master'],SOURCE_GDS=str(gds),OUTPUT_GDS=str(layout),
             M02_ACCESS_PLAN=str(plan_file),M02_PIN_PHASE=str(plan['phase']),M02_PAD_REPAIR='0')
    subprocess.run(['klayout','-b','-r',TOOLS/'m02_7t_fold_inverter_pads.py'],env=env,check=True)
    shutil.copyfile(spice,pv/'cell.sp')
    command_path=checked(original['command'])
    for attempt in range(2):
        if attempt:
            from m02_7t_fold_inverter import notch_boxes
            env.update(M02_PAD_REPAIR='1',M02_REPAIR_BOXES=notch_boxes(pv/'run',read(pv/'run/pv_summary.json')))
            pv=root/'pv-local-notch-repair'
            (pv/'run').mkdir(parents=True)
            layout=pv/'cell.gds'
            env['OUTPUT_GDS']=str(layout)
            subprocess.run(['klayout','-b','-r',TOOLS/'m02_7t_fold_inverter_pads.py'],env=env,check=True)
            shutil.copyfile(spice,pv/'cell.sp')
        command=[arg.replace(str(command_path.parent)+':/inputs:',str(pv)+':/inputs:')
                    .replace(str(command_path.parent/'run')+':/out:',str(pv/'run')+':/out:') for arg in read(command_path)]
        if str(pv)+':/inputs:ro' not in command or str(pv/'run')+':/out:rw' not in command:
            raise ValueError('Physical verification mounts differ')
        save(pv/'command.json',command)
        with (pv/'run.log').open('w') as log:
            p=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=330,
                             env=dict(os.environ,XDG_RUNTIME_DIR=str(Path(command[command.index('--runroot')+1]).parent)))
        if not verify_result(checked(original['route']),pv,plan['master'],layout,spice,pv/'cell.sp',p.returncode):
            break
        failure=read(pv/'physical.json')
        if not failure['lvsPass'] or set(failure['markersByRule'])!={'m1.2'} or attempt:
            raise ValueError('Windowed buffer failed independent physical verification')
    return route_verified(root,plan_file,pv)


def route_verified(root,plan_file,pv):
    plan=read(plan_file)
    source=plan['source']
    proof=read(pv/'physical.json')
    layout=checked(proof['gds'])
    if not proof['physicalPass'] or checked(proof['summary']) != pv/'run/pv_summary.json':
        raise ValueError('Expected verified windowed buffer')
    request=read(checked(source['request']))
    unwindowed=read(Path(request['evidence']))
    dbu=unwindowed['dbuUm']
    windows={pin:[[round(v*0.001/float(dbu)) for v in box_at(x,y,'M1')] for x,y,_ in group]
             for pin,group in plan['selected'].items()}
    win=root/'windows.json'
    save(win,dict(schemaVersion='acg.lef.pin-windows.v1',topcell=plan['master'],dbuUm=dbu,
                  gdsSha256=ref(layout)['sha256'],manifestSha256=source['manifest']['sha256'],signals=windows))
    lef=root/'cell.lef'
    evidence=root/'lef-evidence.json'
    request.update(gds=str(layout),pinWindows=str(win),lef=str(lef),evidence=str(evidence))
    save(root/'request.json',request)
    writer=checked(dict(path=str(checked(plan['design']).parent/'m02-48-cell-access/windowed-lef-writer.py'),
                        sha256='91b59f7ccd0ae96f134a4839b1e07b49b7ce2f15ef98514648afb02f101e9f2b'))
    subprocess.run(['klayout','-b','-r',writer,'-rd','request='+str(root/'request.json')],check=True)
    proof=read(evidence)
    if (proof['pinWindows']['counts']!={p:plan['count'] for p in windows}
            or proof['gdsSha256']!=ref(layout)['sha256'] or proof['lefSha256']!=ref(lef)['sha256']):
        raise ValueError('Windowed LEF differs from the verified physical layout')
    save(root/'physical.json',dict(point=plan['point'],plan=ref(plan_file),gds=ref(layout),lef=ref(lef),
                                   windows=ref(win),lefEvidence=ref(evidence),pv=ref(pv/'run/pv_summary.json')))
    campaign=checked(plan['design']).parent
    subprocess.run([sys.executable,TOOLS/'m02_7t_fold_inverter_route.py',campaign,root],check=True)
    return root/'route.json'


def plan_access(design,point,lef_evidence):
    root=Path(mkdtemp(dir=lef_evidence.parent.parent,prefix='access-'))
    env=dict(os.environ,M02_ACCESS_SOURCE=str(root),M02_CAMPAIGN_DESIGN=str(design),
             M02_SAMPLE_POINT=point,M02_ACCESS_FUNCTION='BUF',
             M02_INTERDIGIT_BUF_LEF_EVIDENCE=str(lef_evidence))
    binary=Path.home()/'OpenROAD-flow-scripts/tools/install/OpenROAD/bin/openroad'
    with (root/'plan.log').open('w') as log:
        subprocess.run([binary,'-no_init','-exit','-threads','1','-python',TOOLS/'m02_7t_fold_inverter_plan.py'],
                       env=env,check=True,timeout=180,stdout=log,stderr=subprocess.STDOUT)
    return root/'plan.json'


def sampled_access_route(design, point, evidence, source_pv):
    from m02_7t_fold_inverter_measure import verify_buffer_layout_point
    sample, = [r['variables'] for r in read(design)['points'] if r['pointId'] == point]
    if (sample['cell_height_tracks'],sample['tx_arrangement']) != (9,'interdigit'):
        raise ValueError('Expected a 9T interdigit buffer sample')
    root = evidence.parent.parent
    lock = root/f"access-{sample['pin_access_count']}-{sample['pin_offset_phase']}.lock"
    with lock.open('a') as stream:
        fcntl.flock(stream,fcntl.LOCK_EX)
        donor = read(source_pv)
        for route in sorted(root.glob('access-*/access-build-*/route.json')):
            physical = read(checked(read(route)['source']))
            plan = read(checked(physical['plan']))
            if (plan['variables'] != dict(sample,vth0Scale=plan['variables']['vth0Scale'])
                    or plan['design'] != ref(design) or plan['source']['request'] != ref(evidence.with_name('request.json'))
                    or plan['source']['gds'] != donor['gds'] or plan['source']['netlist'] != donor['reference']):
                continue
            verify_buffer_layout_point(design,plan,physical,point)
            return route
        return build(plan_access(design,point,evidence),source_pv)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_pv',type=Path,nargs='?')
    parser.add_argument('--measure',action='store_true')
    parser.add_argument('--publish',action='store_true',help='Measure then publish to a versioned isolated catalog')
    stages=parser.add_mutually_exclusive_group(required=True)
    stages.add_argument('--verified-route',type=Path)
    stages.add_argument('--plan',type=Path)
    stages.add_argument('--lef-evidence',type=Path)
    parser.add_argument('--design',type=Path)
    parser.add_argument('--point')
    args=parser.parse_args()
    if args.verified_route:
        if not (args.measure or args.publish):
            parser.error('--verified-route requires --measure or --publish')
        route=args.verified_route.resolve(strict=True)
    else:
        if not args.source_pv:
            parser.error('Building an access derivative requires source_pv')
        if args.plan:
            route=build(args.plan.resolve(),args.source_pv.resolve())
        elif args.design and args.point:
            route=sampled_access_route(args.design.resolve(),args.point,args.lef_evidence.resolve(),args.source_pv.resolve())
        else:
            parser.error('--lef-evidence requires --point and --design')
    if args.measure or args.publish:
        from m02_7t_fold_inverter_measure import measure, sampled_measurement_lock
        physical=read(checked(read(route)['source']))
        plan=read(checked(physical['plan']))
        if route != route.parent/'route.json':
            parser.error('Expected route.json for the verified buffer')
        target = args.point or plan['point']
        with (route.parent/(target+'.lock')).open('a') as point_lock:
            fcntl.flock(point_lock,fcntl.LOCK_EX)
            with sampled_measurement_lock(route.parent, target):
                measure(checked(plan['design']).parent,target,'BUF',buffer_root=route.parent)
            if args.publish:
                from m02_7t_fold_inverter_publish import publish
                publish(checked(plan['design']).parent,target,'BUF',buffer_root=route.parent)
                print(route.parent/'platform'/target/'verified-window-profile/publication.json')
            else:
                print(route.parent/'electrical'/target/'receipt.json')
    else:
        print(route)
