"""Generate a constant cell from a verified interdigit buffer and check its three ports."""
import argparse
import fcntl
import os
from pathlib import Path
import subprocess
from tempfile import mkdtemp
from m02_buffer_route_pv import verify_result
from m02_interdigit_nand_route import checked, read, ref, save


def generate(physical, pin):
    proof = read(physical)
    plan = read(checked(proof['plan']))
    gds = checked(proof['gds'])
    pv = read(checked(proof['pv']))
    if (plan['variables']['tx_arrangement'] != 'interdigit' or pv['pass'] is not True
            or pv['gds_hash'] != 'sha256:'+ref(gds)['sha256']):
        raise ValueError('Expected an independently verified interdigit layout')
    source = gds.parent/'cell.sp'
    if pv['source_netlist_hash'] != 'sha256:'+ref(source)['sha256']:
        raise ValueError('Unexpected buffer source')
    master = plan['master']
    target = master+'_tie'+pin.lower()
    rail = 'VDD' if pin=='HI' else 'VSS'
    root = Path(mkdtemp(prefix='tie'+pin.lower()+'-',dir=physical.parent))
    (root/'run').mkdir()
    windows = read(checked(proof['windows']))
    if windows['gdsSha256'] != proof['gds']['sha256'] or windows['topcell'] != master:
        raise ValueError('Windowed layout differs')
    lef = read(checked(proof['lefEvidence']))
    donor_request = physical.parent/'request.json'
    if lef['requestSha256']!=ref(donor_request)['sha256']:
        raise ValueError('Buffer abstract request differs')
    manifest = checked(dict(path=read(donor_request)['manifest'],sha256=lef['manifestSha256']))
    pair = 'bufferPair' in plan
    if pair:
        parent = read(checked(plan['bufferPair']))
        if (not parent['physicalPass'] or parent['gds'] != proof['gds'] or parent['summary'] != proof['pv']
                or checked(parent['reference']) != source or plan['master'] != 'm02_interdigit_buf_2inv'):
            raise ValueError('Buffer pair differs from verified physical source')
    anchors = [t['physical_anchor'] for t in read(manifest)['terminals'] if t['expected_net']=='A' and 'physical_anchor' in t]
    if (not pair and not anchors) or any(a['unit']!='um' or a['layer']!='M1' for a in anchors):
        raise ValueError('Buffer input gate anchors are missing')
    save(root/'strap-request.json',dict(gds=str(gds),master=master,target=target,rail=rail,pin=pin,
                                       anchorsUm=[[a['x'],a['y']] for a in anchors],windows=windows['signals']['A'],physical=ref(physical)))
    subprocess.run(['klayout','-b','-r',Path(__file__).with_name('m02_interdigit_tie_metal.py')],
                   check=True,env=dict(os.environ,M02_TIE_TRIAL=str(root)))
    lines = [f'.subckt {target} {pin} VDD VSS',f'*.PININFO {pin}:O VDD:B VSS:B']
    for line in source.read_text().splitlines():
        if line.startswith('X'):
            name,*fields = line.split()
            terms = [rail if x=='A' else pin if x=='Y' else x for x in fields[:4]]
            lines.append(' '.join([name,*terms,*fields[4:]]))
    if len(lines)!=(18 if pair else 6):
        raise ValueError('Unexpected transistor count in verified buffer')
    reference = root/'cell.sp'
    reference.write_text('\n'.join([*lines,f'.ends {target}','']))
    command = [v.replace(str(gds.parent)+':/inputs:',str(root)+':/inputs:')
                .replace(str(gds.parent/'run')+':/out:',str(root/'run')+':/out:')
                for v in read(gds.parent/'command.json')]
    if str(root)+':/inputs:ro' not in command or str(root/'run')+':/out:rw' not in command:
        raise ValueError('Incorrect physical verification mounts')
    for key in ('--cell','--topcell'):
        command[command.index(key)+1] = target
    save(root/'command.json',command)
    with (root/'run.log').open('w') as log:
        run = subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=330,
                             env=dict(os.environ,XDG_RUNTIME_DIR=str(Path(command[command.index('--runroot')+1]).parent)))
    code = verify_result(physical,root,target,root/'cell.gds',source,reference,run.returncode,ports={pin,'VDD','VSS'})

    if code:
        raise ValueError('Constant failed physical verification: '+str(root/'physical.json'))
    return root/'physical.json'


def ensure_route(physical, pin):
    from m02_interdigit_tie_access import build
    from m02_interdigit_composed_access import verify_contact_cases
    with (physical.parent/('tie'+pin.lower()+'.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        candidates=sorted(physical.parent.glob('tie'+pin.lower()+'-*/physical.json'))
        for path in candidates:
            proof=read(path)
            if not proof['physicalPass'] or proof['route']!=ref(physical):
                continue
            checked(proof['gds'])
            for route in sorted(path.parent.glob('windowed-*/route.json')):
                record=read(route)
                source=read(checked(record['source']))
                plan=read(checked(source['plan']))
                if plan['constant']!=ref(path) or source['gds']!=proof['gds']:
                    raise ValueError('Constant route belongs to a different GDS')
                centers={pin:sorted([x,y] for x,y,_ in plan['selected'][pin])}
                if record['coveredCentersNm']!=centers: raise ValueError('Output window mismatch')
                verify_contact_cases(record,centers,plan['count'])
                return route
            return build(path)
        return build(generate(physical,pin))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('physical',type=Path)
    parser.add_argument('pin',choices=('HI','LO'))
    parser.add_argument('--route',action='store_true')
    parser.add_argument('--point')
    parser.add_argument('--through',choices=('measure','publish'))
    args=parser.parse_args()
    if bool(args.point)!=bool(args.through):
        parser.error('--point and --through must be supplied together')
    if args.through:
        physical=args.physical.resolve(strict=True)
        plan=read(checked(read(physical)['plan']))
        campaign=checked(plan['design']).parent
        root=ensure_route(physical,args.pin).parent
        from m02_7t_fold_inverter_measure import measure, sampled_measurement_lock
        with sampled_measurement_lock(root, args.point):
            measure(campaign,args.point,'TIE'+args.pin,tie_root=root)
        if args.through=='publish':
            from m02_7t_fold_inverter_publish import publish
            publish(campaign,args.point,'TIE'+args.pin,tie_root=root)
        raise SystemExit(0)
    print((ensure_route if args.route else generate)(args.physical.resolve(),args.pin))
