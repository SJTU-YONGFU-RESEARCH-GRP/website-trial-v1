"""Trace the reference branch masters to the pinned SKY130HD distributor LEF/GDS."""
import argparse
import json
from pathlib import Path
import re
import subprocess

from common_gds_assembly import parse, references, scale_structure
from m02_bind_official_characterization import COMMIT, ORIGIN, publish
from m02_ibex_finish_from_floorplan import checked
from m02_7t_dff_catalog import ref
from support_role_resolver import lef_blocks, lib_groups

LEF = 'flow/platforms/sky130hd/lef/sky130_fd_sc_hd_merged.lef'
GDS = 'flow/platforms/sky130hd/gds/sky130_fd_sc_hd.gds'


from m02_official_geometry_source import compare_lef


def verify(input_dir, repo, output):
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    def git(*args):
        return subprocess.check_output(['git','--no-replace-objects','-C',str(repo),*args])
    if git('remote','get-url','origin').decode().strip() != ORIGIN:
        raise ValueError('Unexpected distributor')
    distributor = {}
    for file in (LEF,GDS):
        rev = COMMIT+':'+file
        local = ref(repo/file)
        if git('cat-file','blob',rev) != checked(local).read_bytes():
            raise ValueError('Distributor file differs from Git: '+file)
        distributor[file] = dict(source=local,gitBlob=git('rev-parse',rev).decode().strip())
    anchor = json.loads((input_dir/'verification-input.json').read_text())
    worker = json.loads((input_dir/'worker/readback.json').read_text())
    if worker['plan'] != anchor['bootstrap']['qualificationPlan']:
        raise ValueError('Catalog belongs to different candidate')
    plan = json.loads(checked(worker['plan']).read_text())
    catalog = json.loads(checked(worker['catalog']).read_text())
    branch = plan['branches']['reference']
    if catalog['commonGdsSha256'] != plan['common']['gds']['sha256'] or any(catalog['branches']['reference'][k]!=v for k,v in branch.items()):
        raise ValueError('Catalog differs from plan')
    roles = catalog['branches']['reference']['roles']
    lef = checked(branch['lef']).read_text()
    annotated = compare_lef(checked(distributor[LEF]['source']).read_text(),lef,roles)
    logical = set(lib_groups(checked(branch['liberty']).read_text(),'cell'))
    masters = logical | {item['cell'] for providers in roles.values() for item in providers}
    if sorted(masters) != worker['masters']['reference'] or not masters <= lef_blocks(lef,'MACRO').keys():
        raise ValueError('Official master inventory differs')
    _, selected, grid, _ = parse(checked(plan['common']['gds']).read_bytes())
    _, upstream, source_grid, _ = parse(checked(distributor[GDS]['source']).read_bytes())
    factor = source_grid/grid
    if factor < 1 or factor != int(factor):
        raise ValueError('Incompatible GDS grid')
    pending = list(masters)
    covered = set()
    while pending:
        name = pending.pop()
        if name in covered:
            continue
        if name not in upstream or selected.get(name) != scale_structure(upstream[name],int(factor)):
            raise ValueError('Official structure differs: '+name)
        covered.add(name)
        pending.extend(references(upstream[name])-covered)
    return publish(output,'official-geometry',dict(point=anchor['point'],plan=worker['plan'],catalog=worker['catalog'],
        distributor=ORIGIN,commit=COMMIT,files=distributor,selectedLef=branch['lef'],selectedGds=plan['common']['gds'],
        annotated=annotated,logicalMasters=len(logical),physicalOnly=sorted(masters-logical),requiredMasters=len(masters),
        verifiedStructures=sorted(covered),gridFactor=int(factor),scope='Official source geometry only; no new physical signoff'))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('input','repo','output'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    print(json.dumps(verify(args.input.resolve(),args.repo.resolve(),args.output.resolve())))
