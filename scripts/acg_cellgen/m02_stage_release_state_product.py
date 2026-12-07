"""Stage and qualify a release-state Liberty export against its selected platform workflow."""
import argparse
import fcntl
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import read,ref,load,save
from m02_dff_release_state_producer import produce
from m02_selected_dff_energy_tables import selected_dff_energy
from m02_verify_paired_width_product import verify_outputs


def stage(manifest, folder):
    binding = ref(manifest)
    proof = load(binding)
    req = dict(load(proof['request']),releaseStateEvidence=binding)
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'stage.lock').open('a') as lock, TemporaryDirectory(dir=folder) as tmp:
        fcntl.flock(lock,fcntl.LOCK_EX)
        template = folder/'request.json'
        if not template.exists():
            save(template,req)
        require(read(template)==req,'Product directory belongs to another request')
        product = folder/'producer'
        if not product.exists():
            produce(template,product)
        verify_outputs(template,product,producer=produce)
        web = load(proof['qualification'])
        assembly = load(load(web['library'])['preparation']['assembly']['manifest'])
        cell, = [c for c in assembly['selection']['cells'] if c['workflowId']==proof['workflow']]
        require(cell['masterName']==req['master'],'Unexpected selected master')
        cell['evidence'].update({key:ref(product/name) for key,name in [('directLiberty','paired/direct.lib'),
            ('independentLiberty','paired/independent.lib'),('pathComparison','paired/comparison.json'),
            ('characterization','result.json'),('charManifest','manifest.json')]})
        cell['liberty'] = ref(product/'candidate.lib')
        cell['pairedEventPower'] = True
        inputs = save(Path(tmp)/'selection.json',dict(cells=[cell]))
        condition = req['conditions']
        pvt = dict(processCorner=condition['corner'],temperatureC=condition['temperatureC'],vddV=condition['vddV'],vssV=0)
        result, = selected_dff_energy(inputs,[cell['workflowId']],cell['liberty'],pvt)
        require(result['asyncRelease']['stateEvidence']==binding,'Qualification omitted repeated release measurements')
        return save(folder/'qualification-kernel.json',result)


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('manifest',type=Path)
    p.add_argument('output',type=Path)
    args = p.parse_args()
    print(stage(args.manifest.resolve(),args.output.resolve()))
