"""Cross-check selected physical support geometry, resolver output and merged GDS names."""
import argparse
from pathlib import Path
from m02_ibex_finish_from_floorplan import checked, save
from m02_7t_dff_catalog import read, ref
from support_role_materializer_v2 import resolve_v2
from common_gds_assembly import parse


def verify(root, request):
    bundle = read(root/'physical-support.json')
    req = read(request)
    if read(checked(bundle['source']))['outputs']['lef'] != req['branches']['treatment']['lef']:
        raise ValueError('Support bundle belongs to another library')
    tech = checked(req['policies']['technologyLef'])
    lef = checked(bundle['lef'])
    liberty = checked(req['branches']['treatment']['liberty'])
    roles = resolve_v2(tech.read_text(),lef.read_text(),liberty.read_text(),{'well_tap','filler'})
    _, shapes,grid,_ = parse(checked(bundle['commonGds']).read_bytes())
    selected = {p['cell'] for kind in ('well_tap','filler') for p in roles['roles'][kind]}
    if selected != {b['master'] for b in bundle['bindings']} or not selected <= shapes.keys():
        raise ValueError('Resolved physical master inventory differs from GDS')
    save(root/'roles-readback.json',dict(source=ref(root/'physical-support.json'),site=roles['site'],rails=roles['rails'],
         fillers=roles['roles']['filler'],taps=roles['roles']['well_tap'],gdsStructures=len(shapes),grid=str(grid),eligible=False))
    print(bundle['point'],roles['site'],len(shapes),sorted(selected))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle',type=Path)
    parser.add_argument('support_request',type=Path)
    args=parser.parse_args()
    verify(args.bundle.resolve(),args.support_request.resolve())
