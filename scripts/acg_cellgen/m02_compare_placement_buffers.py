"""Read only completed physical placement stages in two runs of a sampled seed."""
import argparse
import os
from pathlib import Path
import re
import subprocess

from m02_7t_dff_catalog import ref, read
from m02_architecture_doe import completed_resize_checks
from m02_ibex_finish_from_floorplan import checked, save
from m02_sampled_ibex_pairs import pair_directory

STAGES = ('2_floorplan','3_3_place_gp','3_4_place_resized')


def read_arm(root, seed, tool):
    handoff = read(root/'sampled-ibex-floorplan.json')
    layout = read(checked(handoff['floorplan']))
    research = pair_directory(root,handoff)/f'seed-{seed}'/'research'
    settings = read(research/'pair-settings.json')
    if (settings['seed'] != seed or settings['sample']['point']['pointId'] != handoff['point']
            or settings['sample']['point']['variables'] != handoff['variables']):
        raise ValueError('Placement settings differ from the selected sample')
    src = Path(layout['source']['path']).parent/'work/results'
    variant = Path(layout['database']['path']).parent.relative_to(src)
    master = read(checked(handoff['library']))['masters']['BUF']
    stages = {}
    for stage in STAGES:
        db = research/'work/results'/variant/(stage+'.odb')
        if not db.is_file():
            break
        binding = ref(db)
        env = dict(os.environ, M02_COUNT_DB=str(db))
        run = subprocess.run([tool,'-threads','1','-exit',Path(__file__).with_suffix('.tcl')],
                             env=env,check=True,capture_output=True,text=True)
        cells = {name:int(n) for name,n in re.findall(r'^master_count (\S+) (\d+)$',run.stdout,re.M)}
        if not cells or ref(db)!=binding:
            raise ValueError('Missing counts or placement database changed during readback')
        stages[stage]=dict(database=binding, masterCounts=cells, buffers=cells.get(master,0), total=sum(cells.values()))
    if '3_4_place_resized' in stages:
        stages['3_4_place_resized']['constraintChecks']=completed_resize_checks(research/'work/reports'/variant/'3_resizer.rpt')
    return dict(point=handoff['point'],variables=handoff['variables'],seed=seed,conditions=settings['conditions'],
                buffer=master, floorplan=handoff['floorplan'],settings=ref(research/'pair-settings.json'),stages=stages)


def compare(baseline,candidate,seed,tool,output):
    old,new = [read_arm(root,seed,tool) for root in (baseline,candidate)]
    for key in ('point','variables','seed','conditions','buffer'):
        if old[key]!=new[key]:
            raise ValueError('Placement comparison differs in '+key)
    first=STAGES[0]
    if old['stages'][first]['masterCounts'] != new['stages'][first]['masterCounts']:
        raise ValueError('Initial placement inventories differ')
    differences={}
    for stage in STAGES[1:]:
        if stage in old['stages'] and stage in new['stages']:
            counts=[arm['stages'][stage]['buffers']-arm['stages'][first]['buffers'] for arm in (old,new)]
            differences[stage]=dict(baselineAdded=counts[0],candidateAdded=counts[1],delta=counts[1]-counts[0])
    save(output,dict(baseline=old,candidate=new,openroad=ref(tool),differences=differences))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('baseline','candidate','openroad','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--seed',type=int,required=True)
    args=parser.parse_args()
    compare(args.baseline.resolve(),args.candidate.resolve(),args.seed,args.openroad.resolve(),args.output.resolve())
