"""Read SKY130HD's fixed ORFS use policy and reconcile it with an actual placed design."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess

from m02_bind_official_characterization import COMMIT, ORIGIN, publish
from m02_7t_dff_catalog import ref
from m02_ibex_finish_from_floorplan import checked


def inventory(repo, readback, placement, output):
    from openroad import Tech, Design
    git = ['git','--no-replace-objects','-C',str(repo)]
    if subprocess.check_output([*git,'remote','get-url','origin']).decode().strip() != ORIGIN:
        raise ValueError('Unexpected distributor')
    relative = 'flow/platforms/sky130hd/config.mk'
    config = ref(repo/relative)
    raw = subprocess.check_output([*git,'cat-file','blob',COMMIT+':'+relative])
    if checked(config).read_bytes() != raw:
        raise ValueError('Platform policy differs from pinned revision')
    joined = raw.decode().replace(chr(92)+'\n',' ')
    declarations = re.findall(r'(?m)^export DONT_USE_CELLS \+= (.+)$',joined)
    if len(declarations)!=1:
        raise ValueError('Expected a single literal platform exclusion list')
    excluded = declarations[0].split()
    if not excluded or any(not re.fullmatch(r'sky130_fd_sc_hd__\w+',n) for n in excluded):
        raise ValueError('Expected explicit SKY130HD master names')

    worker = json.loads(readback.read_text())
    catalog = json.loads(checked(worker['catalog']).read_text())
    candidates = set(worker['masters']['reference'])
    branch = catalog['branches']['reference']
    roles = {p['cell'] for providers in branch['roles'].values() for p in providers}
    from support_role_resolver import lib_groups
    logical = set(lib_groups(checked(branch['liberty']).read_text(), 'cell'))
    if candidates != logical | roles:
        raise ValueError('Worker master inventory differs from bound Liberty and support roles')
    excluded = set(excluded)
    allowed = sorted(candidates - excluded)
    if not roles or not roles.issubset(allowed):
        raise ValueError('Active support roles conflict with reference policy')
    tech = Tech()
    design = Design(tech)
    design.readDb(str(checked(placement)))
    used = Counter(i.getMaster().getName() for i in design.getBlock().getInsts())
    if not used or set(used)-set(allowed):
        raise ValueError('Reference ODB consumes outside-policy masters: '+str(sorted(set(used)-set(allowed))))
    checked(placement)
    output.mkdir(parents=True,exist_ok=True)
    selected = publish(output,'reference-site-masters',dict(schemaVersion='acg.geometry-catalog.v1',candidateMasters=allowed))
    return publish(output,'policy-audit',dict(commit=COMMIT,config=config,fullCatalog=worker['catalog'],
        allDeclared=len(candidates),excludedByDistributor=sorted(candidates & excluded),
        policyNamesOutsideCatalog=sorted(excluded-candidates),retainedRoles=sorted(roles),selected=selected,
        placement=placement,observedCounts=dict(sorted(used.items()))))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('repo','readback','placement','output'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    print(json.dumps(inventory(args.repo,args.readback,ref(args.placement.resolve()),args.output.resolve())))
