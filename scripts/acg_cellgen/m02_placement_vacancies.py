"""Screen independent vacancies on a uniform single-height M02 placement snapshot."""
import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

EXPORT = """
read_db $::env(M02_PLACEMENT_DB)
set block [ord::get_db_block]
set file [open $::env(M02_RECTANGLES) w]
puts $file [list units [$block getDbUnitsPerMicron]]
foreach row [$block getRows] {
    set box [$row getBBox]
    puts $file [list row [$box xMin] [$box yMin] [$box xMax] [$box yMax] [$row getSpacing]]
}
foreach inst [$block getInsts] {
    set box [$inst getBBox]
    puts $file [list inst [$box xMin] [$box yMin] [$box xMax] [$box yMax] [[$inst getMaster] getName] [$inst getPlacementStatus]]
}
close $file
"""


def measure(rectangles, caps, vertical_rows, snap_to_core=False):
    rows, cells = [], []
    units = None
    for line in rectangles:
        kind, *fields = line.split()
        if kind == 'units':
            units = int(fields[0])
        elif kind == 'row':
            rows.append(tuple(map(int, fields)))
        elif kind == 'inst':
            cells.append((*map(int, fields[:4]), *fields[4:]))
        else:
            raise ValueError('Unexpected placement record')
    if not rows or not cells or not units or units < 1:
        raise ValueError('Missing placement geometry')
    rows.sort(key=lambda row: row[1])
    left, bottom, right, top, pitch = rows[0]
    height = top - bottom
    if pitch <= 0 or height <= 0 or right <= left or any(
        row != (left, bottom + i*height, right, top + i*height, pitch)
        for i, row in enumerate(rows)
    ):
        raise ValueError('Expected contiguous rows of uniform pitch, width and height')

    spans = [[] for _ in rows]
    off_row = 0
    edge_overhangs = []
    for x, y, end, upper, master, status in cells:
        if upper-y != height or x >= end or status != 'PLACED':
            raise ValueError('Expected placed single-height cells')
        index = min(len(rows)-1, max(0, (y-bottom+height//2)//height))
        overhang = max(left-x, end-right, 0)
        if overhang:
            edge_overhangs.append(overhang)
        if snap_to_core:
            width = end - x
            if width % pitch or width > right-left:
                raise ValueError('Grid projection requires cell width to fit in whole sites')
            x = min(right-width, left + max(0, (x-left)//pitch)*pitch)
            end = x + width
        spans[index].append((x, end, master))
        off_row += y != rows[index][1]

    gaps, overlaps = [], []
    for i, intervals in enumerate(spans):
        intervals.sort()
        free, occupied_end = [], None
        for j, (x, end, master) in enumerate(intervals):
            if (occupied_end is not None and x < occupied_end) or (j+1 < len(intervals) and intervals[j+1][0] < end):
                overlaps.append((i, x, end-x, master))
            gap_start = max(left, occupied_end if occupied_end is not None else left)
            if gap_start < min(x, right):
                free.append((gap_start, min(x, right)))
            occupied_end = max(occupied_end, end) if occupied_end is not None else end
        gap_start = max(left, occupied_end if occupied_end is not None else left)
        if gap_start < right:
            free.append((gap_start, right))
        gaps.append(free)

    @lru_cache(None)
    def legal_origins(row, width):
        starts, ends = [], []
        for a, b in gaps[row]:
            first = left + ((a-left+pitch-1)//pitch)*pitch
            last = left + ((b-width-left)//pitch)*pitch
            if first <= last:
                starts.append(first)
                ends.append(last)
        return starts, ends

    def has_vacancy(row, x, width, distance):
        for offset in range(vertical_rows+1):
            for other in ((row,) if not offset else (row-offset, row+offset)):
                if 0 <= other < len(rows):
                    starts, ends = legal_origins(other, width)
                    j = bisect_left(ends, x-distance)
                    if j < len(starts) and starts[j] <= x+distance:
                        return True
        return False

    reports = {}
    for cap in caps:
        counts = defaultdict(Counter)
        for row, x, width, master in overlaps:
            counts[master]['overlap'] += 1
            counts[master]['hasVacancy'] += has_vacancy(row, x, width, cap*pitch)
        reports[str(cap)] = dict(rows=len(rows), cells=len(cells), offRow=off_row,
                                 overlapping=len(overlaps), byMaster=counts)
    return dict(crossingRowEdge=len(edge_overhangs),
                beyondHorizontalReach={str(cap): sum(d > cap*pitch for d in edge_overhangs) for cap in caps},
                maximumOverhangUm=max(edge_overhangs, default=0)/units, sitePitchUm=pitch/units, verticalRows=vertical_rows, snapshots=reports)


def digest(path):
    checksum = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024*1024), b''):
            checksum.update(chunk)
    return checksum.hexdigest()


def inspect_snapshot(odb, openroad, horizontal_sites, vertical_rows, snap_to_core):
    source_hash = digest(odb)
    with TemporaryDirectory() as tmp:
        script, rectangles = Path(tmp)/'read.tcl', Path(tmp)/'rectangles'
        script.write_text(EXPORT)
        subprocess.run([openroad, '-exit', '-no_init', '-threads', '1', str(script)],
                       env=dict(os.environ, M02_PLACEMENT_DB=str(odb.resolve()),
                                M02_RECTANGLES=str(rectangles)), stdout=sys.stderr, check=True)
        with rectangles.open() as records:
            report = measure(records, horizontal_sites, vertical_rows, snap_to_core)
    if digest(odb) != source_hash:
        raise ValueError('Snapshot changed during geometry read')
    return dict(input=str(odb), inputSha256=source_hash, snapToCore=snap_to_core, **report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('odb', type=Path)
    parser.add_argument('--openroad', default='openroad')
    parser.add_argument('--horizontal-sites', nargs='+', type=int, default=[500, 1000, 2000])
    parser.add_argument('--vertical-rows', type=int, default=100)
    parser.add_argument('--snap-to-core', action='store_true',
                        help='Snap horizontal origins to sites and fit full cell widths inside row edges before searching')
    args = parser.parse_args()
    if min(args.horizontal_sites) < 0 or args.vertical_rows < 0:
        parser.error('Displacement bounds must be nonnegative')
    report = inspect_snapshot(args.odb, args.openroad, args.horizontal_sites, args.vertical_rows, args.snap_to_core)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
