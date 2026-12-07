"""Place post-CTS repair cells in free intervals of the original row grid."""
import os
import sys
from collections import defaultdict
from pathlib import Path

import openroad

sys.path.insert(0, str(Path(__file__).resolve().parent))
from m02_place_repair_buffers import free_spans, nearest_space


def suggestions(block, original):
    if block.getName() != original.getName() or block.getBlockages():
        raise ValueError('Unsupported block or placement blockages')
    old = {inst.getName() for inst in original.getInsts()}
    blocked = defaultdict(list)
    pending = []
    rows = {}
    sizes = set()
    for row in block.getRows():
        x, y = row.getOrigin()
        pitch = row.getSpacing()
        if y in rows or row.getDirection() != 'HORIZONTAL' or pitch != row.getSite().getWidth():
            raise ValueError('Expected continuous placement rows')
        sizes.add((pitch, row.getSite().getHeight()))
        rows[y] = (x, row.getOrient(), x + row.getSiteCount() * pitch)
    (pitch, height), = sizes
    for inst in block.getInsts():
        box = inst.getBBox()
        x, y = box.xMin(), box.yMin()
        width = box.xMax() - x
        if box.yMax()-y != height or width % pitch or inst.getRegion() is not None:
            raise ValueError('Expected unrestricted single-row instances')
        if inst.getName() in old:
            if y not in rows or (x - rows[y][0]) % pitch:
                raise ValueError('Original instance is off grid')
            blocked[y].append((x, x + width))
        elif inst.getPlacementStatus() == 'PLACED' and inst.getMaster().getType() == 'CORE':
            pending.append((y, x, inst.getName(), width, inst))
        else:
            raise ValueError('New instance cannot be moved')
    for y, (x, orient, end) in rows.items():
        rows[y] = (x, orient, list(free_spans(blocked[y], x, end)))
    ys = sorted(rows)
    moves = []
    for y, x, name, width, inst in sorted(pending):
        _, _, dest_y, dest_x, index = nearest_space(rows, ys, x, y, width, pitch, height)
        _, orient, spans = rows[dest_y]
        left, right = spans[index]
        spans[index:index+1] = [(a,b) for a,b in ((left,dest_x),(dest_x+width,right)) if a<b]
        if (x,y,inst.getOrient()) != (dest_x,dest_y,orient):
            if any(c in name for c in '\r\n\t'):
                raise ValueError('Unrepresentable instance name')
            moves.append((name,*inst.getLocation(),inst.getOrient(),dest_x,dest_y,orient))
    return moves


def main():
    path = Path(os.environ['M02_REPAIRED_DB'])
    original_tech = openroad.Tech()
    original = openroad.Design(original_tech)
    original.readDb(str(path.with_name('4_cts.odb')))
    tech = openroad.Tech()
    design = openroad.Design(tech)
    design.readDb(str(path))
    try:
        moves = suggestions(design.getBlock(), original.getBlock())
    except ValueError as exc:
        print('M02_NATIVE_PLACEMENT_REQUIRED', str(exc))
        lines = ['native']
    else:
        lines = [str(len(moves)), *('\t'.join(map(str,m)) for m in moves)]
    with Path(os.environ['M02_SITE_MOVES']).open('x') as stream:
        stream.write('\n'.join(lines)+'\n')


if __name__ == '__main__':
    main()
