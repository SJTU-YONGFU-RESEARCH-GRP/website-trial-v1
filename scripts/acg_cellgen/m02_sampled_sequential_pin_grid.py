"""Enumerate on-grid M1 windows already covered by a sampled cell's physical LEF."""
from decimal import Decimal
from pathlib import Path
import re
import sys

import pya
sys.path.insert(0,str(Path(__file__).resolve().parent))
from gds_source_frame import lef_geometry
from m02_buffer_placement import checked, load, read, ref, save
from pin_access_policy import box_at


def scan(request_file, destination):
    request = read(request_file)
    evidence = load(request['lefEvidence'])
    text = checked(request['lef']).read_text()
    source = request['sourceProvenance']
    geometry = load(source['physical'])
    variables = source['variables']
    if (geometry['gds'] != request['gds'] or not geometry['physicalPass'] or
            evidence['gdsSha256'] != request['gds']['sha256'] or
            evidence['lefSha256'] != request['lef']['sha256'] or evidence['topcell'] != request['master']):
        raise ValueError('Pin-grid source differs from verified geometry')
    unit = Decimal(evidence['dbuUm'])
    scale = Decimal('.001')/unit
    if scale != int(scale):
        raise ValueError('Grid cannot be represented exactly')
    scale = int(scale)
    layers = set(re.findall(r'^\s+LAYER (\w+) ;$',text,re.M))
    size = evidence['compositeBoundary']['sizeDbu']
    _,ports = lef_geometry(text,request['master'],evidence['pinDirections'],layers,unit,size)
    candidates = {}
    for name,direction in evidence['pinDirections'].items():
        if direction in ('GROUND','POWER'):
            continue
        metal = ports[name]['met1'].merged()
        candidates[name] = []
        for y in range(170+340*variables['pin_offset_phase'],size[1]//scale-129,680):
            for x in range(230,size[0]//scale-159,460):
                rect = pya.Box(*(v*scale for v in box_at(x,y,'M1')))
                if (pya.Region(rect)-metal).is_empty():
                    candidates[name].append([x,y])
    result = dict(point=source['point'],cell=request['master'],request=ref(request_file),lef=request['lef'],
                  phase=variables['pin_offset_phase'],requiredPerSignal=variables['pin_access_count'],
                  localCentersNm=candidates,scope='M1 coverage only; routing and via clearance require native verification')
    save(destination,result)


if __name__ == '__main__':
    scan(Path(request_path),Path(output_path))
