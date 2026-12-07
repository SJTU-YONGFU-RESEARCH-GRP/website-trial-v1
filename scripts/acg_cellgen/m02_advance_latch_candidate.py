"""Add the two measured latch views to an existing M02 eight-cell candidate."""
import argparse
import fcntl
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref
from m02_bind_coordinate_templates import publish
from m02_dff_pair_to_web import continue_pair
from m02_ibex_finish_from_floorplan import checked, save
from m02_paired_latch_producer import produce


def advance(previous, request, fixtures, out):
    delivery = read(previous/'delivery.json')
    inputs = load(delivery['inputs'])
    web = load(delivery['qualification'])
    point = inputs['coordinate']
    if (web['coordinate'] != point or delivery['candidate'] != web['candidate']
            or checked(delivery['qualification']).parent != Path(inputs['web'])):
        raise ValueError('Previous library and web selection differ')
    source = checked(inputs['catalog']).parent
    roles = {load(row['template'])['function']:checked(row['publication']).parent for row in inputs['pair'].values()}
    params = read(request)
    master = params['cellName']
    scale = {'v095':'0.95','v105':'1.05'}[point.split('-')[1]]
    entry, = [e for e in load(inputs['catalog'])['cells'] if e['id']==f'ibex_latch_n_{point[1]}t']
    if (entry['master'] != master or params['sourceProvenance']['thresholdVariant']['scale'] != scale
            or ref(source/'recipe.json') != inputs['recipe']):
        raise ValueError('Latch request differs from selected coordinate')
    out.mkdir(exist_ok=True,parents=True)
    with (out/'advance.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        local = out/'request.json'
        if local.exists() and local.read_bytes()!=request.read_bytes():
            raise ValueError('Existing latch request differs')
        if not local.exists():
            local.write_bytes(request.read_bytes())
        if not (out/'producer').exists():
            produce(local,out/'producer')
        catalog=out/'catalog'
        if not catalog.exists():
            publish(source,catalog,[out],refresh_unselected_latches=False)
        updated=read(catalog/'experimental-catalog.json')['cells']
        selected,=[e for e in updated if e['id']==entry['id']]
        if (load(selected['config'])['charRuntime']['coordinateTemplates'][scale]!=ref(local)
                or [e for e in updated if e['id']!=entry['id']] != [e for e in load(inputs['catalog'])['cells'] if e['id']!=entry['id']]):
            raise ValueError('New catalog changed other cells or selected a different latch')
        delivery_ref=continue_pair(point,catalog,[roles['DFF_RESET'],roles['DFF_SET']],fixtures,
                      Path(inputs['web']),checked(inputs['dataIndex']),Path(inputs['independent']),out/'candidate')
        updated_web=load(load(delivery_ref)['qualification'])
        evidence=updated_web['missingTreatmentMeasurements'][master]
        if (evidence['absentRegistryInputs'] or evidence['verifiedMetrics']!=(44 if 'measuredHighPulse' in params else 43)
                or evidence['unmeasuredLimits']!=([] if 'measuredHighPulse' in params else ['pulse_G_high'])):
            raise ValueError('Web selection did not return both partial latch views')
        save(out/'selected.json',dict(previous=delivery['qualification'],current=load(delivery_ref)['qualification'],
             request=ref(local),comparison=evidence['pathComparison']))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('previous','request','fixtures','out'):
        parser.add_argument(arg,type=Path)
    args=parser.parse_args()
    advance(*(value.resolve() for value in vars(args).values()))
