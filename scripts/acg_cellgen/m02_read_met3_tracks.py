"""Read horizontal met3 track clearance against the placed primitive LEF obstructions."""
import argparse
import json
import re
from decimal import Decimal
from pathlib import Path


def nm(token):
    value = Decimal(token) * 1000
    if value != value.to_integral_value():
        raise ValueError('Expected integer nanometres')
    return int(value)


def rectangles(lef):
    shapes = []
    layer = None
    lines = lef.read_text().split('\n  OBS\n', 1)[1].split('\n  END', 1)[0]
    for line in lines.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == 'LAYER':
            layer = parts[1]
        elif layer == 'met3':
            if parts[0] != 'POLYGON' or len(parts) != 10 or parts[-1] != ';':
                raise ValueError('Unsupported met3 obstruction: ' + line)
            coords = list(map(nm, parts[1:-1]))
            points = list(zip(coords[::2], coords[1::2]))
            xs, ys = sorted(set(coords[::2])), sorted(set(coords[1::2]))
            if (len(xs) != 2 or len(ys) != 2 or len(set(points)) != 4 or
                    any(x != u and y != v for (x,y),(u,v) in zip(points,points[1:]+points[:1]))):
                raise ValueError('Expected rectangular Manhattan geometry')
            shapes.append((xs[0], ys[0], xs[1], ys[1]))
    return shapes


def read_tracks(work):
    plan = json.loads((work/'plan.json').read_text())
    left, bottom, right, top = plan['parentBoundsNm']
    routed = (work/'routed.def').read_text()
    if 'UNITS DISTANCE MICRONS 1000 ;' not in routed:
        raise ValueError('DEF units differ from plan nanometres')
    start, count, pitch = map(int,re.search(r'^TRACKS Y (\d+) DO (\d+) STEP (\d+) LAYER met3 ;$',routed,re.M).groups())
    tech = Path((work/'route.tcl').read_text().splitlines()[0].removeprefix('read_lef '))
    rules = tech.read_text().split('\nLAYER met3\n',1)[1].split('\nEND met3',1)[0]
    width = nm(re.search(r'^  WIDTH ([\d.]+) ;', rules,re.M)[1])
    spacing = nm(re.search(r'^     WIDTH 0 ([\d.]+)\s*$',rules,re.M)[1])
    if width % 2:
        raise ValueError('Non-integral wire half-width')
    half = width//2
    masters = {kind:rectangles(work/kind/(kind+'.lef')) for kind in {i['kind'] for i in plan['instances']}}
    boxes = []
    for inst in plan['instances']:
        if inst['orientation'] != 'R0':
            raise ValueError('Unsupported orientation')
        x,y = inst['originNm']
        boxes.extend((x+a,y+b,x+c,y+d) for a,b,c,d in masters[inst['kind']])
    tracks = []
    for y in range(start,start+count*pitch,pitch):
        if not bottom+half <= y <= top-half:
            continue
        # Positive parallel overlap in x plus inadequate y clearance blocks this run.
        # Omits line-end, cut, via and pin rules, so blocked length is a lower bound.
        intervals = sorted((max(left,a),min(right,c)) for a,b,c,d in boxes
                           if y+half+spacing>b and y-half-spacing<d and c>left and a<right)
        merged = []
        for a,b in intervals:
            if merged and a<=merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a,b])
        tracks.append(dict(centerYNm=y,blockedIntervalsNm=merged,blockedLengthNm=sum(b-a for a,b in merged)))
    return dict(parentBoundsNm=plan['parentBoundsNm'],wireWidthNm=width,basicSpacingNm=spacing,
                trackPitchNm=pitch,tracks=tracks)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    print(json.dumps(read_tracks(parser.parse_args().work),indent=2))
