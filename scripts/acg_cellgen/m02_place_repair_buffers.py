"""Seed off-grid, single-row repair buffers into free sites of the captured SKY130 row grid."""
import os
from collections import defaultdict
from bisect import bisect_left

import openroad


def free_spans(blocked, start, stop):
    cursor = start
    for left, right in sorted(blocked):
        if left > cursor:
            yield cursor, left
        cursor = max(cursor, right)
    if cursor < stop:
        yield cursor, stop


def nearest_space(rows, ys, x, y, width, pitch, height):
    # Visit rows by increasing vertical distance; stop once a farther row cannot improve the move.
    split = bisect_left(ys, y)
    low, high = split-1, split
    best = None
    while low >= 0 or high < len(ys):
        if high == len(ys) or (low >= 0 and y-ys[low] <= ys[high]-y):
            row_y = ys[low]
            low -= 1
        else:
            row_y = ys[high]
            high += 1
        dy = abs(row_y-y)
        if dy > 100*height or (best and dy > best[0]):
            break
        origin, _, spans = rows[row_y]
        ideal = origin + ((x-origin+pitch//2)//pitch)*pitch
        for index, (left,right) in enumerate(spans):
            if right-left < width:
                continue
            target = min(max(ideal,left),right-width)
            # Keep both remaining intervals fillable under the native one-site-gap rule.
            for site in (target,target-pitch,target+pitch,left,right-width):
                if site<left or site+width>right or site-left==pitch or right-site-width==pitch:
                    continue
                dx = abs(site-x)
                if dx <= 500*pitch:
                    candidate = (dx+dy,dx,row_y,site,index)
                    if best is None or candidate < best:
                        best = candidate
    if not best:
        raise ValueError('No legal free interval within native displacement limits')
    return best


def place(block):
    if block.getBlockages():
        raise ValueError('Placement blockage handling is required for this block')
    rows = {}
    geometry = set()
    for row in block.getRows():
        x,y = row.getOrigin()
        pitch = row.getSpacing()
        height = row.getSite().getHeight()
        if row.getDirection()!='HORIZONTAL' or y in rows or pitch!=row.getSite().getWidth():
            raise ValueError('Expected one continuous horizontal row at each height')
        rows[y] = (x,row.getOrient(),x+row.getSiteCount()*pitch)
        geometry.add((pitch,height))
    (pitch,height), = geometry
    ys = sorted(rows)
    blocked = defaultdict(list)
    movable = []
    for inst in block.getInsts():
        box = inst.getBBox()
        x,y = box.xMin(),box.yMin()
        width = box.xMax()-x
        if box.yMax()-y!=height or width%pitch or inst.getRegion() is not None:
            raise ValueError('Expected unrestricted single-row cells on the site grid')
        if y in rows and (x-rows[y][0])%pitch==0:
            blocked[y].append((x,box.xMax()))
        elif inst.getPlacementStatus()=='PLACED' and inst.getMaster().getType()=='CORE':
            movable.append((inst.getName(),x,y,width,inst))
        else:
            raise ValueError('Off-grid instance cannot be moved: '+inst.getName())
    for y,(origin,orientation,end) in rows.items():
        rows[y] = (origin,orientation,list(free_spans(blocked[y],origin,end)))
    max_move = 0
    moves = []
    for name,x,y,width,inst in sorted(movable,key=lambda row:(-row[3],row[2],row[1],row[0])):
        distance,_,row_y,target,index = nearest_space(rows,ys,x,y,width,pitch,height)
        _,orientation,spans = rows[row_y]
        left,right = spans[index]
        spans[index:index+1] = [(a,b) for a,b in ((left,target),(target+width,right)) if a<b]
        inst.setOrient(orientation)
        inst.setLocation(target,row_y)
        moves.append((name,target,row_y,orientation))
        max_move = max(max_move,distance)
    return moves,max_move


if __name__=='__main__':
    tech=openroad.Tech()
    design=openroad.Design(tech)
    design.evalTclString('read_db -hier $::env(M02_REPAIRED_DB)')
    block=design.getBlock()
    count=len(block.getInsts())
    moves,max_move=place(block)
    print('M02_REPAIR_SEED',len(moves),max_move,flush=True)
    design.evalTclString('set_placement_padding -global -left $::env(M02_REPAIR_PADDING) -right $::env(M02_REPAIR_PADDING)')
    check = design.evalTclString('catch {check_placement} m02_reason')
    if str(check) != '0':
        print('M02_REPAIR_SEED_CHECK',design.evalTclString('set m02_reason'),flush=True)
        design.evalTclString('detailed_placement -incremental')
    if str(design.evalTclString('catch {check_placement -verbose} m02_reason')) != '0':
        raise ValueError(design.evalTclString('set m02_reason'))
    print('M02_REPAIR_LEGAL',count,len(block.getInsts()),flush=True)
