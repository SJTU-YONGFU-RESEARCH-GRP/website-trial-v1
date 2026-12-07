"""Propose shortening one four-segment met1 detour at a same-net spacing marker."""
from decimal import Decimal
import re


segment = re.compile(r'^( +)NEW met1 \( (-?\d+) (-?\d+) \) \( (\*|-?\d+) (\*|-?\d+)( 0)? \)$')
marker = re.compile(r'^violation type: Metal Spacing\n\s*srcs: net:(\S+)\n'
                    r'\s*bbox = \(([-\d.]+), ([-\d.]+)\) - \(([-\d.]+), ([-\d.]+)\) on Layer met1$',re.M)


def propose(design, report):
    units = int(re.search(r'^UNITS DISTANCE MICRONS (\d+) ;$',design,re.M)[1])
    markers = {}
    for hit in marker.finditer(report):
        markers.setdefault(hit[1],[]).append([Decimal(v)*units for v in hit.groups()[1:]])
    lines = design.splitlines(keepends=True)
    changes = []
    net = None
    start = next(i for i,line in enumerate(lines) if line.startswith('NETS '))
    end = lines.index('END NETS\n',start)
    for i in range(start+1,end):
        line = lines[i]
        if line.lstrip().startswith('- '):
            net = line.split()[1]
        if line.rstrip().endswith(' ;'):
            net = None
        if net not in markers or 'NEW met1' not in line:
            continue
        group = [segment.fullmatch(s.rstrip()) for s in lines[i:i+4]]
        if len(group)!=4 or not all(group):
            continue
        a,b,c,d = group
        if any(g[6] for g in (a,b,c)) or not d[6]:
            continue
        if [a[5],b[4],c[5],d[4]]!=['*']*4 or '*' in (a[4],b[5],c[4],d[5]):
            continue
        x0,y0,x1,y1,x2,y2 = map(int,(a[2],a[3],a[4],b[3],c[2],d[5]))
        if (b[2],b[5],c[3],c[4],d[2],d[3]) != (a[4],a[3],b[3],a[4],c[2],b[3]):
            continue
        if not (min(x0,x1)<x2<max(x0,x1) and min(y0,y1)<y2<max(y0,y1)):
            continue
        if any(left<=x2<=right and min(y2,y0)<=top and bottom<=max(y2,y0)
               for left,bottom,right,top in markers[net]):
            changes.append((i,[f'{a[1]}NEW met1 ( {x0} {y0} ) ( {x2} * )\n',
                               f'{a[1]}NEW met1 ( {x2} {y2} 0 ) ( * {y0} )\n']))
    if len(changes)!=1:
        raise ValueError(f'Expected one candidate, found {len(changes)}')
    index,replacement = changes[0]
    lines[index:index+4] = replacement
    return ''.join(lines)
