"""Build sampled pin extensions and verify the new layout against its original schematic."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import mkdtemp
import json

from m02_buffer_placement import checked, load, read, ref, save
from m02_buffer_route_pv import verify_result


def matching_repaired_layout(request, plan_file, plan):
    sample = plan_file.parent
    if sample.name == 'contact-access':
        point = sample.parent
        pattern = 'm02-*/contact-access'
    elif sample.name == 'sample' and sample.parent.name == 'characterization':
        point = sample.parent.parent
        pattern = 'm02-*/characterization/sample'
    else:
        return None
    if point.parent.name != 'electrical':
        return None
    geometry = {key:value for key,value in plan.items() if key != 'grid'}
    current_grid = load(plan['grid'])
    grid_geometry = {key:value for key,value in current_grid.items() if key not in ('point','request')}
    for sibling in sorted(point.parent.glob(pattern)):
        if sibling == sample:
            continue
        for repair in sorted(sibling.glob('pad-pv-*/repair-input.json')):
            receipt = repair.with_name('physical.json')
            if not receipt.is_file():
                continue
            try:
                record = read(receipt)
                if not record['physicalPass'] or not record['lvsPass'] or record['source'] != request['netlist']:
                    continue
                prior = load(record['route'])
                if {k:v for k,v in prior.items() if k != 'grid'} != geometry:
                    continue
                grid = load(prior['grid'])
                if {k:v for k,v in grid.items() if k not in ('point','request')} != grid_geometry:
                    continue
                source = load(grid['request'])
                if any(source[k]!=request[k] for k in ('master','pins','lefEvidence','gds','lef','netlist')):
                    continue
                if source['sourceProvenance']['physical'] != request['sourceProvenance']['physical']:
                    continue
                return receipt, checked(record['gds'])
            except (OSError, KeyError, ValueError):
                continue
    return None


def build(request, plan_file, repair_source=None):
    req = read(request)
    plan = read(plan_file)
    if not plan['selected'] or plan['source'] != {k:req[k] for k in ('gds','lef')}:
        raise ValueError('No complete contact plan for this source')
    proof = load(req['lefEvidence'])
    physical = load(req['sourceProvenance']['physical'])
    if not physical['physicalPass'] or physical['gds'] != req['gds']:
        raise ValueError('Original physical verification differs')
    command_file = checked(physical['command'])
    out = Path(mkdtemp(prefix='pad-pv-',dir=plan_file.parent))
    save(out/'plan.json',plan)
    (out/'run').mkdir()
    gds = out/'cell.gds'
    env = dict(os.environ,SOURCE_GDS=str(checked(req['gds'])),OUTPUT_GDS=str(gds),
               MASTER=req['master'],M02_PIN_PHASE=str(plan['phase']),M02_ACCESS_PLAN=str(out/'plan.json'),
               M02_SOURCE_ORIGIN_DBU=json.dumps(proof['compositeBoundary']['sourceOriginDbu']))
    if repair_source:
        from m02_7t_fold_inverter import notch_boxes
        previous = read(repair_source)
        if (previous['route']['sha256'] != ref(out/'plan.json')['sha256'] or
                not previous['lvsPass'] or set(previous['markersByRule']) != {'m1.2'}):
            raise ValueError('Notch repair requires the same verified plan and only M1 spacing markers')
        polygon_boxes = notch_boxes(repair_source.parent/'run',load(previous['summary']))
        if not json.loads(polygon_boxes):
            raise ValueError('No native marker boxes available for notch repair')
        env.update(M02_PAD_REPAIR='1',M02_REPAIR_BOXES=polygon_boxes)
        save(out/'repair-input.json',ref(repair_source))
    reusable = matching_repaired_layout(req,plan_file,plan) if repair_source is None else None
    if reusable:
        receipt, layout = reusable
        shutil.copyfile(layout,gds)
        save(out/'reused-layout.json',ref(receipt))
    else:
        subprocess.run(['klayout','-b','-r',str(Path(__file__).with_name('m02_7t_fold_inverter_pads.py'))],env=env,check=True)
    reference = checked(physical['source'])
    shutil.copyfile(reference,out/'cell.sp')
    argv = [s.replace(str(command_file.parent),str(out)) for s in read(command_file)]
    save(out/'command.json',argv)
    with (out/'run.log').open('x') as log:
        code = subprocess.run(argv,stdout=log,stderr=subprocess.STDOUT,timeout=330,
                    env=dict(os.environ,XDG_RUNTIME_DIR=str(Path(argv[argv.index('--runroot')+1]).parent))).returncode
    return verify_result(out/'plan.json',out,req['master'],gds,reference,out/'cell.sp',code,ports=set(req['pins'].values()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('plan',type=Path)
    parser.add_argument('--repair-source',type=Path)
    args = parser.parse_args()
    raise SystemExit(build(args.request.resolve(),args.plan.resolve(),args.repair_source))
