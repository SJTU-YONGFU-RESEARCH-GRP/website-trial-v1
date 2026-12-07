"""Bind the M02 reference Liberty to its SKY130HD distributor Git object."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from m02_7t_dff_catalog import ref
from m02_ibex_finish_from_floorplan import checked
from official_library_source_v1 import verify_official_source

LIB = 'flow/platforms/sky130hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib'
COMMIT = '778c4e556a6f1d104621b92f6a851324bf34ff1a'
ORIGIN = 'https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts.git'


def publish(root, name, value):
    data = (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()
    dest = root / (name + '-' + hashlib.sha256(data).hexdigest() + '.json')
    try:
        with dest.open('xb') as handle:
            handle.write(data)
    except FileExistsError:
        if dest.read_bytes() != data:
            raise ValueError('Existing official provenance differs')
    return ref(dest)


def bind(plan_input, repo, output):
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    def git(*args):
        return subprocess.check_output(['git','--no-replace-objects','-C',str(repo),*args])
    if git('remote','get-url','origin').decode().strip() != ORIGIN:
        raise ValueError('Unexpected SKY130HD distributor repository')
    revision = COMMIT + ':' + LIB
    upstream = git('cat-file','blob',revision)
    source = ref(repo / LIB)
    if checked(source).read_bytes() != upstream:
        raise ValueError('Distributor working copy differs from pinned Git blob')
    request = json.loads(plan_input.read_text())
    plan = json.loads(checked(request['bootstrap']['qualificationPlan']).read_text())
    config = json.loads(checked(request['bootstrap']['candidateConfig']).read_text())
    q, = [t['qualification'] for t in config['templates']]
    selected = plan['branches']['reference']['liberty']
    if checked(selected).read_bytes() != upstream:
        raise ValueError('Selected reference differs from SKY130HD distribution')
    scope = json.loads(checked(q['scope']).read_text())
    inventory = publish(output,'inventory',dict(distributor=ORIGIN,commit=COMMIT,path=LIB,
        gitBlob=git('rev-parse',revision).decode().strip(),sha256=source['sha256']))
    pdk = dict(provider='The OpenROAD Project / OpenROAD-flow-scripts',
               version='sky130hd at '+COMMIT[:12],upstreamCommit=COMMIT,inventory=inventory)
    record = dict(id='orfs-sky130hd-tt-'+source['sha256'][:12],kind='official-library-provenance.v1',
        branch='reference',selectedLiberty=selected,expected=dict(sourceLiberty=source,pdk=pdk,condition=scope['condition']))
    proof = verify_official_source(record,plan,'reference',scope)
    registry = publish(output,'characterization-registry',dict(schemaVersion='acg.platform-workflow-characterization-registry.v1',
        parserSources=q['workflowCharacterization']['parserSources'],records=[],officialBaselines=[record]))
    return dict(point=request['point'],plan=request['bootstrap']['qualificationPlan'],registry=registry,
                proof=publish(output,'proof',proof))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('input','repo','output'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    print(json.dumps(bind(args.input,args.repo.resolve(),args.output.resolve()),indent=2))
