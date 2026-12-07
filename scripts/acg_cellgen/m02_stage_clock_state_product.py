"""Stage and independently validate a selected DFF publication from clock exports."""
import argparse
import fcntl
from pathlib import Path
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import load, read, ref, save
from m02_dff_clock_state_producer import produce
from m02_selected_dff_energy_tables import selected_dff_energy
from m02_verify_paired_width_product import verify_outputs


def stage(manifests, output):
    if not manifests:
        raise ValueError('At least one clock export is required')
    bindings = {}
    origin = None
    for manifest in manifests:
        proof = read(manifest)
        row = load(proof['measurement'])
        identity = (row['request'],row['qualification'],proof['workflow'])
        if origin is not None and identity!=origin:
            raise ValueError('Clock exports must share one request, web qualification and workflow')
        origin = identity
        level = row['level']
        if level not in ('high','low') or level in bindings:
            raise ValueError('Invalid or duplicate clock polarity')
        bindings[level] = ref(manifest)
    request = dict(load(row['request']),clockStateEvidence=bindings)
    output.mkdir(parents=True,exist_ok=True)
    with (output/'stage.lock').open('a') as lock, TemporaryDirectory(dir=output) as temp:
        fcntl.flock(lock,fcntl.LOCK_EX)
        target = output/'request.json'
        if target.exists() and read(target)!=request:
            raise ValueError('This directory belongs to a different request')
        if not target.exists():
            pending = Path(temp)/'request.json'
            save(pending,request)
            pending.replace(target)
        prod = output/'producer'
        if not prod.exists():
            produce(target,prod)
        verify_outputs(target,prod,producer=produce)
        web = load(row['qualification'])
        assembly = load(load(web['library'])['preparation']['assembly']['manifest'])
        cell, = [c for c in assembly['selection']['cells'] if c['workflowId']==proof['workflow']]
        cell['evidence'].update({k:ref(prod/name) for k,name in [('directLiberty','paired/direct.lib'),
            ('independentLiberty','paired/independent.lib'),('pathComparison','paired/comparison.json'),
            ('characterization','result.json')]})
        cell['pairedEventPower'] = True
        inputs = save(Path(temp)/'cells.json',dict(cells=[cell]))
        conditions = request['conditions']
        condition = dict(processCorner=conditions['corner'],vddV=conditions['vddV'],vssV=0,
                         temperatureC=conditions['temperatureC'])
        result, = selected_dff_energy(inputs,[cell['workflowId']],ref(prod/'candidate.lib'),condition)
        return save(output/'qualification-kernel.json',result)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('manifests',type=Path,nargs='+')
    args = parser.parse_args()
    print(stage([p.resolve() for p in args.manifests],args.output.resolve()))
