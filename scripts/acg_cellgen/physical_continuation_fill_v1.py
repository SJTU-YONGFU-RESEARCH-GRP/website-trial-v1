"""R0 actual-row cell filling, for a separately bounded diagnostic native caller.

No launcher, density-metal fill, tap-distance waiver, electrical admission or PPA.
Catalog/LEF references must come from the caller's authenticated branch closure.
Unsupported multi-height/reflective geometry fails before mutation. Native
polygon decompositions are used as exact rectangle keepout unions.
The keepout test is a conservative full-bbox screen, not signoff or a physical
short finding. Typed well/body terminals and OBS remain exact native geometry;
connecting them is not a diffusion-to-tap distance or latchup qualification.
"""
from collections import defaultdict
from bisect import bisect_left, bisect_right
from functools import lru_cache
from hashlib import sha256
import heapq
import math
from pathlib import Path
from physical_bringup_placement import rectangle, db_rect

SCHEMA = 'acg.physical-continuation-fill.v1'
PREFIX = 'acg_gap_fill_'


def checked(ref):
    if (type(ref) is not dict or set(ref) != {'path', 'sha256'}
            or type(ref['path']) is not str or not Path(ref['path']).is_absolute()
            or sha256(Path(ref['path']).read_bytes()).hexdigest() != ref['sha256']):
        raise ValueError('selected filler LEF identity missing or changed')


def validate_catalog(catalog, fill_cells):
    if (catalog.get('schemaVersion') != SCHEMA or type(catalog.get('masters')) is not dict
            or type(fill_cells) is not list or not fill_cells
            or any(type(n) is not str or not n for n in fill_cells)
            or len(set(fill_cells)) != len(fill_cells)
            or set(fill_cells) != set(catalog['masters'])):
        raise ValueError('exact branch FILL_CELLS catalog required')
    allowed = catalog.get('occupiedMasters')
    if (type(allowed) is not list or not allowed or any(type(n) is not str or not n for n in allowed)
            or len(set(allowed)) != len(allowed)):
        raise ValueError('authenticated occupied master whitelist required')
    for name, m in catalog['masters'].items():
        if set(m) != {'site', 'siteWidth', 'width', 'height', 'lef', 'rails', 'obstructions'}:
            raise ValueError('exact master geometry and source required')
        if (any(type(m[k]) is not int or m[k] <= 0 for k in ('siteWidth', 'width', 'height'))
                or m['width'] % m['siteWidth'] or type(m['site']) is not str or not m['site']):
            raise ValueError('positive site-aligned filler size required')
        rails = m['rails']
        if type(rails) is not list or len(rails) < 2 or any(type(r) is not dict for r in rails) or {r.get('sigType') for r in rails} != {'POWER', 'GROUND'}:
            raise ValueError('actual typed power/ground terminals required')
        if len({r.get('pin') for r in rails}) != len(rails):
            raise ValueError('duplicate rail pin')
        for r in rails:
            if set(r) != {'pin', 'net', 'sigType', 'shapes'} or any(type(r[k]) is not str or not r[k] for k in ('pin', 'net')):
                raise ValueError('explicit selected PG pin/net mapping required')
            if not r['shapes']:
                raise ValueError('actual rail geometry required')
            for shape in r['shapes']:
                if type(shape) is not list or len(shape) != 2 or type(shape[0]) is not str or not shape[0]:
                    raise ValueError('layer and DBU rail rectangle required')
                rectangle(shape[1])
        if any(len({r['net'] for r in rails if r['sigType'] == typ}) != 1 for typ in ('POWER','GROUND')) or len({r['net'] for r in rails}) != 2:
            raise ValueError('power and ground nets must differ')
        for layer, box in m['obstructions']:
            if type(layer) is not str or not layer: raise ValueError('obstruction layer required')
            rectangle(box)
            if box[0] < 0 or box[2] > m['width']: raise ValueError('unsupported horizontal filler obstruction overhang')
        checked(m['lef'])


@lru_cache(maxsize=128)
def _residues(widths):
    """Minimum representable width per residue; exact numerical-semigroup test."""
    modulus = min(widths)
    if modulus > 10000:
        raise ValueError('unsupported filler residue budget')
    distances = [None] * modulus
    distances[0] = 0
    queue = [(0, 0)]
    while queue:
        value, residue = heapq.heappop(queue)
        if distances[residue] != value:
            continue
        for width in widths:
            nxt = value + width
            r = nxt % modulus
            if distances[r] is None or nxt < distances[r]:
                distances[r] = nxt
                heapq.heappush(queue, (nxt, r))
    return distances


def decompose(width, choices):
    """Exact remainder-aware largest-first packing, not a minimum-count claim.

    A width is representable iff it exceeds the minimum reachable width of its
    residue modulo the smallest denomination. Never rounds a residual gap away.
    Returns compact (master, count) pairs, including wide periodic fillers first.
    """
    if type(width) is not int or width < 0 or not choices:
        raise ValueError('nonnegative integer gap and filler choices required')
    if any(type(w) is not int or w <= 0 for w in choices.values()):
        raise ValueError('positive integer denominations required')
    divisor = math.gcd(*choices.values())
    if width % divisor:
        raise ValueError(f'unfillable gap residue: widthDbu={width}, gcdDbu={divisor}, residueDbu={width % divisor}, denominationsDbu={sorted(set(choices.values()))}')
    scaled = {n: w // divisor for n, w in choices.items()}
    remaining = width // divisor
    distances = _residues(tuple(sorted(set(scaled.values()))))
    def possible(value):
        low = distances[value % len(distances)]
        return low is not None and value >= low
    if not possible(remaining):
        raise ValueError(f'unfillable gap residue: widthDbu={width}, minimumReachableDbu={distances[remaining % len(distances)]}, denominationsDbu={sorted(set(choices.values()))}')
    result = []
    for name, w in sorted(scaled.items(), key=lambda item: (-item[1], item[0])):
        count = remaining // w
        while count and not possible(remaining - count * w):
            count -= 1
        if count:
            result.append((name, count))
            remaining -= count * w
    if remaining:
        raise ValueError('residual gap')
    return result


def audit_geometry(rows, instances, core):
    """Exact contained-segment assignment; touching disjoint row segments allowed."""
    core = rectangle(core)
    ordered = sorted(rows, key=lambda r:(r['bbox'][1], r['bbox'][0]))
    groups = defaultdict(list)
    for row in ordered:
        b = rectangle(row['bbox']); sw = row['siteWidth']
        if (row['orient'] != 'R0' or type(sw) is not int or sw <= 0
                or (b[2]-b[0]) % sw or not core[0] <= b[0] < b[2] <= core[2]
                or not core[1] <= b[1] < b[3] <= core[3]):
            raise ValueError('unsupported row/site/core geometry')
        groups[b[1]].append(row)
    prior_top = None
    for y, segments in sorted(groups.items()):
        if len({r['bbox'][3] for r in segments}) != 1 or (prior_top is not None and y < prior_top):
            raise ValueError('overlapping row bands')
        edge = None
        for row in segments:
            if edge is not None and row['bbox'][0] < edge: raise ValueError('overlapping row segments')
            edge = row['bbox'][2]
        prior_top = segments[0]['bbox'][3]
    assigned = defaultdict(list); names = set()
    for inst in instances:
        b = rectangle(inst['bbox'])
        if inst['name'] in names: raise ValueError('duplicate instance')
        names.add(inst['name'])
        if inst['orient'] != 'R0' or inst['status'] not in ('PLACED','FIRM','LOCKED'):
            raise ValueError('unplaced/unsupported orientation')
        owners = [r for r in groups.get(b[1],[]) if r['bbox'][0] <= b[0] < b[2] <= r['bbox'][2] and b[3] == r['bbox'][3]]
        if len(owners) != 1: raise ValueError('instance crosses/absent from row segment')
        row = owners[0]; q = row['bbox']; sw = row['siteWidth']
        if inst['site'] != row['site'] or (b[0]-q[0]) % sw or (b[2]-b[0]) % sw:
            raise ValueError('instance row/grid/bounds mismatch')
        assigned[tuple(q)].append(b)
    for boxes in assigned.values():
        edge = None
        for b in sorted(boxes):
            if edge is not None and b[0] < edge: raise ValueError('instance overlap')
            edge = b[2]
    if not rows or not instances: raise ValueError('empty placement')
    return assigned


def _row_keepouts(rows, keepouts):
    """Conservative full-bbox screen, not a physical-short/signoff assertion.

    Exact rectangle X projections are indexed by row band, including segmented
    rows. This intentionally ignores layer-specific routing freedoms.
    """
    bands = sorted(set((r['bbox'][1],r['bbox'][3]) for r in rows))
    starts = [b[0] for b in bands]; ends = [b[1] for b in bands]
    projected = defaultdict(list)
    for raw in keepouts:
        q = rectangle(raw)
        for index in range(bisect_right(ends,q[1]), bisect_left(starts,q[3])):
            projected[bands[index][0]].append((q[0],q[2]))
    result = {}
    for y, intervals in projected.items():
        merged = []
        for lo, hi in sorted(intervals):
            if merged and lo <= merged[-1][1]: merged[-1] = (merged[-1][0],max(hi,merged[-1][1]))
            else: merged.append((lo,hi))
        result[y] = (merged,[q[1] for q in merged])
    return result


def _inserted_keepouts(plan):
    result = []
    for item in plan['insertions']:
        x,y = item['bbox'][:2]
        for _, (a,b,c,d) in plan['catalog']['masters'][item['master']]['obstructions']:
            result.append([a+x,b+y,c+x,d+y])
    return result


def plan_fill(snapshot, catalog, fill_cells):
    validate_catalog(catalog, fill_cells)
    rows, instances, core = snapshot['rows'], snapshot['instances'], snapshot['core']
    assigned = audit_geometry(rows, instances, core)
    if any(i['master'] not in catalog['occupiedMasters'] for i in instances):
        raise ValueError('unknown occupied master outside selected branch closure')
    if any(i['name'].startswith(PREFIX) for i in instances):
        raise ValueError('existing fill ledger required; refusing duplicate insertion')
    blocked = _row_keepouts(rows, snapshot.get('keepouts', []))
    names = {i['name'] for i in instances}
    ledger = []
    for row in sorted(rows, key=lambda r: (r['bbox'][1], r['bbox'][0])):
        b = row['bbox']; h = b[3] - b[1]
        choices = {name: m['width'] for name, m in catalog['masters'].items()
                   if m['site'] == row['site'] and m['siteWidth'] == row['siteWidth'] and m['height'] == h}
        if not choices:
            raise ValueError('no selected filler for actual row site')
        edge = b[0]
        for occupied in sorted(assigned[tuple(b)]) + [[b[2], b[1], b[2], b[3]]]:
            gap_end = occupied[0]
            intervals, ends = blocked.get(b[1], ([], []))
            index = bisect_right(ends, edge)
            if gap_end > edge and index < len(intervals) and intervals[index][0] < gap_end:
                raise ValueError('filler intersects actual non-PG keepout')
            for master, count in decompose(gap_end - edge, choices):
                for _ in range(count):
                    m = catalog['masters'][master]
                    rect = [edge, b[1], edge + m['width'], b[3]]
                    name = PREFIX + str(len(ledger))
                    if name in names:
                        raise ValueError('instance name collision')
                    ledger.append(dict(name=name, master=master, bbox=rect, site=m['site'],
                                       orient='R0', status='PLACED', pg={r['pin']: r['net'] for r in m['rails']}))
                    edge = rect[2]
            if edge != gap_end:
                raise ValueError('residual row gap')
            edge = occupied[2]
    return dict(schemaVersion=SCHEMA, status='PLANNED_NOT_APPLIED', insertions=ledger,
                sourceSnapshot=snapshot, catalog=catalog, fillCells=fill_cells,
                densityMetalFill=False, tapCoverage='not-established', eligibleForFlow=False, eligibleForPpa=False)


def audit_readback(before, after, plan):
    """Fresh database readback: all original state exact, each fill+PG exact."""
    if plan_fill(before, plan['catalog'], plan['fillCells']) != plan:
        raise ValueError('fill ledger differs from exact gap plan')
    if plan['sourceSnapshot'] != before:
        raise ValueError('plan source changed')
    if sorted(after.get('keepouts',[])) != sorted(before.get('keepouts',[]) + _inserted_keepouts(plan)):
        raise ValueError('original/new filler obstruction geometry differs')
    for key in ('rows', 'core', 'ports', 'nets'):
        if before.get(key) != after.get(key):
            raise ValueError('original database state changed: ' + key)
    original = {i['name']: i for i in before['instances']}
    actual = {i['name']: i for i in after['instances']}
    if len(actual) != len(after['instances']):
        raise ValueError('duplicate readback instance')
    expected = {i['name']: i for i in plan['insertions']}
    if set(actual) != set(original) | set(expected):
        raise ValueError('unexpected/missing filler or original master')
    for name, i in original.items():
        if actual[name] != i:
            raise ValueError('original instance geometry/connectivity changed')
    for name, i in expected.items():
        if actual[name] != i:
            raise ValueError('actual filler geometry/PG/master differs from ledger')
    occupied = audit_geometry(after['rows'], after['instances'], after['core'])
    for row in after['rows']:
        edge = row['bbox'][0]
        for b in sorted(occupied[tuple(row['bbox'])]):
            if b[0] != edge: raise ValueError('residual row gap or overlap')
            edge = b[2]
        if edge != row['bbox'][2]: raise ValueError('residual row gap')
    return dict(schemaVersion=SCHEMA, status='ACTUAL_GAPS_FILLED', inserted=len(expected),
                originalInstances=len(original), densityMetalFill=False,
                tapCoverage='not-established', eligibleForFlow=False, eligibleForPpa=False)


def _shapes(term):
    result = []
    for pin in term.getMPins():
        for box in pin.getGeometry():
            if box.isVia():
                raise ValueError('unsupported via-valued filler/pin geometry')
            result.append([box.getTechLayer().getName(), db_rect(box)])
    return sorted(result)


def _obstructions(master):
    result = []
    for box in master.getObstructions():
        if box.isVia(): raise ValueError('unsupported via-valued obstruction geometry')
        result.append([box.getTechLayer().getName(),db_rect(box)])
    return sorted(result)


def snapshot_block(block):
    """Actual OpenDB adapter. Single-height R0 occupied instances only."""
    rows = [dict(bbox=db_rect(r.getBBox()), siteWidth=r.getSite().getWidth(),
                 site=r.getSite().getName(), orient=str(r.getOrient())) for r in block.getRows()]
    instances = []; keepouts = []
    for inst in block.getInsts():
        master = inst.getMaster(); site = master.getSite()
        if site is None or str(inst.getOrient()) != 'R0':
            raise ValueError('unsupported placed master/site/orientation')
        bbox = db_rect(inst.getBBox()); x, y = inst.getLocation()
        if bbox != [x, y, x + master.getWidth(), y + master.getHeight()]:
            raise ValueError('unsupported master origin/occupied bounds')
        pins = {t.getMTerm().getName(): (t.getNet().getName() if t.getNet() else None) for t in inst.getITerms()}
        # All original ITerm links retained. Fillers have exactly their PG links.
        record = dict(name=inst.getName(), master=master.getName(), bbox=bbox,
                      site=site.getName(), orient=str(inst.getOrient()), status=str(inst.getPlacementStatus()), pg=pins)
        instances.append(record)
        for term in master.getMTerms():
            if str(term.getSigType()) not in ('POWER', 'GROUND'):
                keepouts += [[a+x, b+y, c+x, d+y] for _, (a,b,c,d) in _shapes(term)]
        for box in master.getObstructions():
            if box.isVia():
                raise ValueError('unsupported via-valued obstruction geometry')
            a,b,c,d = db_rect(box); keepouts.append([a+x,b+y,c+x,d+y])
    ports = sorted((t.getName(), str(t.getSigType()), t.getNet().getName() if t.getNet() else None,
                    tuple(sorted(tuple(db_rect(b)) + (b.getTechLayer().getName(),) for p in t.getBPins() for b in p.getBoxes())))
                   for t in block.getBTerms())
    nets = sorted((n.getName(), str(n.getSigType()), n.isSpecial()) for n in block.getNets())
    return dict(rows=sorted(rows, key=lambda r: r['bbox']), instances=sorted(instances, key=lambda i:i['name']),
                core=db_rect(block.getCoreArea()), ports=ports, nets=nets, keepouts=sorted(keepouts))


def catalog_from_database(database, master_lefs, pg_nets, fill_cells, occupied_masters):
    """Bind an already closure-verified native library to exact selected LEF refs.

    Does not infer FILL_CELLS from every loaded HD/research master. The caller
    supplies the chosen branch's exact role list and authenticated source refs.
    """
    if set(master_lefs) != set(fill_cells) or set(pg_nets) != {'POWER', 'GROUND'}:
        raise ValueError('exact branch filler sources and typed PG mapping required')
    masters = {}
    for name in fill_cells:
        checked(master_lefs[name])
        master = database.findMaster(name)
        if master is None or master.getSite() is None or str(master.getType()) != 'CORE_SPACER':
            raise ValueError('selected spacer missing from actual database')
        rails = []
        for term in master.getMTerms():
            typ = str(term.getSigType())
            if typ not in pg_nets:
                raise ValueError('non-PG filler terminal')
            rails.append(dict(pin=term.getName(), net=pg_nets[typ], sigType=typ, shapes=_shapes(term)))
        masters[name] = dict(site=master.getSite().getName(), siteWidth=master.getSite().getWidth(),
                             width=master.getWidth(), height=master.getHeight(), lef=master_lefs[name],
                             rails=sorted(rails, key=lambda r:r['pin']),
                             obstructions=_obstructions(master))
    catalog = dict(schemaVersion=SCHEMA, masters=masters, occupiedMasters=sorted(occupied_masters))
    validate_catalog(catalog, fill_cells)
    return catalog


def apply_fill(block, database, catalog, fill_cells):
    """No launch. Caller bounds native process and writes/reopens a candidate ODB.

    Returns source snapshot+ledger to pass to audit_readback after fresh read.
    Does not publish/replace source checkpoints or bless tap/endcap coverage.
    """
    import odb
    before = snapshot_block(block)
    plan = plan_fill(before, catalog, fill_cells)
    masters = {}
    for name, m in catalog['masters'].items():
        master = database.findMaster(name)
        if (master is None or str(master.getType()) != 'CORE_SPACER' or master.getSite() is None
                or master.getSite().getName() != m['site'] or master.getSite().getWidth() != m['siteWidth']
                or master.getWidth() != m['width'] or master.getHeight() != m['height']):
            raise ValueError('native selected filler master/site differs')
        if _obstructions(master) != sorted(m['obstructions']):
            raise ValueError('native filler obstruction geometry differs')
        terms = {t.getName(): t for t in master.getMTerms()}
        if set(terms) != {r['pin'] for r in m['rails']}:
            raise ValueError('filler has unknown/non-PG terminals')
        for r in m['rails']:
            net = block.findNet(r['net'])
            if (str(terms[r['pin']].getSigType()) != r['sigType'] or _shapes(terms[r['pin']]) != sorted(r['shapes'])
                    or net is None or str(net.getSigType()) != r['sigType'] or not net.isSpecial()):
                raise ValueError('native filler rail or actual PG net differs')
        masters[name] = master
    for item in plan['insertions']:
        inst = odb.dbInst.create(block, masters[item['master']], item['name'])
        if inst is None:
            raise ValueError('native filler creation failed; discard candidate')
        inst.setOrient('R0'); inst.setLocation(item['bbox'][0], item['bbox'][1]); inst.setPlacementStatus('PLACED')
        for term in inst.getITerms():
            term.connect(block.findNet(item['pg'][term.getMTerm().getName()]))
    after = snapshot_block(block)
    # Native catalog and fresh readback retain every body terminal and OBS shape.
    result = audit_readback(before, after, plan)
    for m in catalog['masters'].values(): checked(m['lef'])
    return dict(plan=plan, readback=result)
