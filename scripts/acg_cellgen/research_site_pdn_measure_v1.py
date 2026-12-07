"""Prospective KLayout full selected-package measurement. No admission authority.

Run only under a reviewed external resource holder. No subprocesses or scheduler.
KLayout -rd request=... -rd request_sha256=... -rd output=... passes globals.
"""
import hashlib
import json
import sys
import types
from collections import Counter
from fractions import Fraction
from pathlib import Path

QUANTUM = Fraction('0.00025')
METAL = (68, 20)
LABELS = {(68, 5), (68, 10), (68, 251)}


def exact_integer(value):
    f = Fraction(value)
    if f.denominator != 1:
        raise ValueError('nonintegral physical coordinate')
    return f.numerator


def pinned_module(ref, name):
    raw = Path(ref['path']).read_bytes()
    if hashlib.sha256(raw).hexdigest() != ref['sha256']:
        raise ValueError('source changed before compile')
    if name in sys.modules:
        raise ValueError('preloaded helper is not an authenticated source')
    mod = types.ModuleType(name); mod.__file__ = ref['path']
    exec(compile(raw, ref['path'], 'exec'), mod.__dict__)
    sys.modules[name] = mod
    return mod


def load_core(q):
    expected = ['common_site_pdn', 'support_role_resolver',
                'research_site_pdn_geometry_v1']
    by_name = {Path(r['path']).stem: r for r in q['sources']}
    if set(by_name) != set(expected):
        raise ValueError('unexpected helper namespace')
    parent = Path(__file__).resolve().parent
    for n in expected:
        if Path(by_name[n]['path']) != parent / (n+'.py'):
            raise ValueError('helpers must share the frozen measurement directory')
        pinned_module(by_name[n], n)
    return sys.modules[expected[-1]]


def read_cell(ref, name, pya, core):
    core.hash_large(ref)
    layout = pya.Layout(); layout.read(ref['path'])
    cell = layout.cell(name)
    if cell is None: raise ValueError('named GDS master absent: '+name)
    # Flatten private in-memory copies; never write input GDS.
    cell.flatten(-1, True)
    return layout, cell


def geometry(layout, cell, pya):
    scale = exact_integer(Fraction(str(layout.dbu)) / QUANTUM)
    if scale <= 0: raise ValueError('invalid source grid')
    regions = {}; labels = Counter()
    transform = pya.ICplxTrans(scale, 0, False, 0, 0)
    for index in layout.layer_indexes():
        info = layout.get_info(index); key = (info.layer, info.datatype)
        reg = pya.Region()
        for shape in cell.shapes(index).each():
            if shape.is_text():
                t = shape.text
                labels[(key, t.string, t.x*scale, t.y*scale)] += 1
            elif shape.is_box(): reg.insert(shape.box)
            elif shape.is_polygon(): reg.insert(shape.polygon)
            elif shape.is_path(): reg.insert(shape.path.polygon())
            else: raise ValueError('unsupported physical shape')
        if not reg.is_empty():
            reg.merge(); regions[key] = reg.transformed(transform)
    return regions, labels


def equal_geometry(a, b):
    if set(a) != set(b): raise ValueError('physical layer sets differ')
    for k in a:
        if not (a[k] ^ b[k]).is_empty():
            raise ValueError('physical union differs on '+str(k))


def frame(entry, master, normalized, labels, pya, core):
    evidence = json.loads(core.checked(entry['frameEvidence']))
    schema = evidence.get('schemaVersion')
    scale = exact_integer(Fraction(1, core._dbu) / QUANTUM)
    if schema == 'acg.source-zero-boundary-union-frame.v1':
        if evidence.get('gds') != entry['gds'] or evidence.get('lef') != entry['lef'] or evidence.get('top') != master['name']:
            raise ValueError('zero frame reference mismatch')
        key = tuple(evidence['boundaryLayer'])
        expected = pya.Region(pya.Box(0, 0, master['width']*scale, master['height']*scale))
        if key not in normalized or not (normalized[key] ^ expected).is_empty():
            raise ValueError('actual zero boundary union differs from LEF')
    elif schema == 'acg.gds.source-frame.evidence.v1':
        if evidence.get('normalizedGdsSha256') != entry['gds']['sha256'] or evidence.get('inputs',{}).get('lef') != entry['lef'] or evidence.get('topcell') != master['name']:
            raise ValueError('translated frame source mismatch')
        unit = Fraction(str(evidence['dbuUm'])) / QUANTUM
        if [exact_integer(Fraction(v)*unit) for v in evidence['sizeDbu']] != [master['width']*scale, master['height']*scale]:
            raise ValueError('translated frame size differs')
        raw_ref = evidence['inputs']['sourceGds']
        ly, cell = read_cell(raw_ref, master['name'], pya, core)
        original, texts = geometry(ly, cell, pya)
        dx, dy = [exact_integer(Fraction(v)*unit) for v in evidence['sourceOriginDbu']]
        transform = pya.Trans(-dx, -dy)
        moved = {k:r.transformed(transform) for k,r in original.items()}
        equal_geometry(moved, normalized)
        moved_labels = Counter({(k,t,x-dx,y-dy):n for (k,t,x,y),n in texts.items()})
        if moved_labels != labels: raise ValueError('frame translation labels differ')
        core.hash_large(raw_ref)
    else:
        raise ValueError('unsupported source-frame schema')
    return dict(schemaVersion=schema, actualFrameReplay=True)


def pin_regions(master, dbu, pya):
    scale = exact_integer(Fraction(1,dbu)/QUANTUM)
    result = {}
    for pin in master['pg']:
        reg = pya.Region()
        for layer,x0,y0,x1,y1 in pin['rectangles']:
            if layer != 'met1': raise ValueError('unreviewed PG layer')
            reg.insert(pya.Box(x0*scale,y0*scale,x1*scale,y1*scale))
        reg.merge()
        if reg.is_empty(): raise ValueError('empty PG')
        result[pin['name']] = reg
    if set(result) != {'VDD','VSS'}: raise ValueError('exact typed supplies required')
    if not (result['VDD'] & result['VSS']).is_empty():
        raise ValueError('opposite typed supplies overlap')
    return result


def measure_one(master, entry, common_layout, pya, core):
    name = master['name']; ly, cell = read_cell(entry['gds'], name, pya, core)
    source, texts = geometry(ly,cell,pya)
    common_cell = common_layout.cell(name)
    if common_cell is None: raise ValueError('common named master missing')
    common_cell.flatten(-1,True)
    common, common_texts = geometry(common_layout,common_cell,pya)
    equal_geometry(source,common)
    if texts != common_texts: raise ValueError('source/common labels differ')
    replay = frame(entry,master,source,texts,pya,core)
    pins = pin_regions(master,core._dbu,pya)
    if METAL not in source: raise ValueError('M1 drawing absent')
    pin_evidence = {}
    for name,reg in pins.items():
        if not (reg-source[METAL]).is_empty():
            raise ValueError('LEF PG extends beyond actual source M1')
        # Point inclusion uses the GDS polygon API, not bbox-only matching.
        hits = [(k,t,x,y,n) for (k,t,x,y),n in texts.items()
                if k in LABELS and t == name and any(poly.inside(pya.Point(x,y)) for poly in reg.each())]
        if not hits: raise ValueError('actual supply label not covered by typed LEF pin')
        pin_evidence[name] = dict(areaQuantum2=reg.area(),labelHits=hits)
    return dict(source=entry,frame=replay,physicalUnionExact=True,labelsExact=True,
        layerAreasQuantum2={str(k):r.area() for k,r in sorted(source.items())},
        typedSupplies=pin_evidence)


def run(request_ref, output_dir):
    raw = Path(request_ref['path']).read_bytes()
    if len(raw)>2*1024*1024 or hashlib.sha256(raw).hexdigest()!=request_ref['sha256']:
        raise ValueError('request bytes not authenticated')
    q = json.loads(raw); core = load_core(q)
    if q['measurementSource'] != core.reference(__file__):
        raise ValueError('measurement source differs')
    before = core.prepare(request_ref)
    import pya
    bodytap = pinned_module(q['bodytapSource'], 'site_pdn_bodytap_replay')
    common = pya.Layout(); common.read(q['commonGds']['path'])
    core._dbu = before['lefGeometry']['dbuPerUm']
    rows = {}
    for master in before['lefGeometry']['masters']:
        entry = before['selectedInventory'][master['name']]['source']
        rows[master['name']] = measure_one(master,entry,common,pya,core)
        if before['selectedInventory'][master['name']]['role']=='logical':
            retained=before['retainedBodyGraph'][master['name']]
            actual=bodytap.inspect(retained['source'])
            for field in ('source','top','dbuUm','layers','conductiveComponents','tapComponents','nwellComponents'):
                if json.loads(json.dumps(actual[field])) != retained[field]:
                    raise ValueError('actual body graph differs: '+field)
            if actual['status']!='LOCAL_BODYTIE_GRAPH_PASS': raise ValueError('actual body graph incomplete')
            rows[master['name']]['bodyGraphReplayed']=actual
    if core.prepare(request_ref) != before: raise ValueError('postflight input change')
    destination = Path(output_dir)
    if not destination.is_absolute() or destination.resolve()!=destination:
        raise ValueError('canonical absolute new output required')
    destination.mkdir(exist_ok=False)
    result = dict(schemaVersion='acg.research-site-pdn-measurement.v1',
        request=request_ref,measurementSource=q['measurementSource'],
        status='PRE_RUN_RAIL_SITE_GEOMETRY_MEASURED',masters=rows,
        lefGeometry=before['lefGeometry'],quantumUm=str(QUANTUM),
        available=False,eligibleForFlow=False,distanceQualification=False,
        postRunRequired=core.POST_RUN,
        remaining=['approved body-contact/distance predicate and actual replay',
                   'row-context/no-short and support closure applicability',
                   'independent process receipt and trusted producer registration'])
    (destination/'measurement.json').write_text(json.dumps(result,sort_keys=True,indent=2)+'\n')
    return result


if __name__ == '__main__':
    run(dict(path=request,sha256=request_sha256),output)
