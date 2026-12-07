"""Host geometry preparation for an exact selected LEF package; no admission hook.

The numerical report is LEF evidence, not a trusted physical certificate.  The
companion KLayout measurement must close source/common/PG geometry independently.
"""
import ast
import hashlib
import json
import os
import stat
import re
from fractions import Fraction
from pathlib import Path

from common_site_pdn import derive_geometry
from support_role_resolver import lef_blocks, one

SCHEMA = 'acg.research-site-pdn-geometry-request.v1'
POST_RUN = ['actual master/port consumption', 'actual placements and gaps',
            'routed PG connectivity', 'route DRC, STA, IR and PPA']
KEYS = {'schemaVersion', 'technologyLef', 'selectedLef', 'commonGds',
        'exportManifest', 'contactCatalog', 'physicalSupport', 'bodytapGraph',
        'tapPolicySource', 'bodytapSource', 'measurementSource', 'placement', 'sources'}
POLICY = {'orientations': ['R0'], 'rowPitchHeights': 2,
          'railPolicy': 'continuous-followpin-bridges-gaps-v1'}


def reference(path):
    p = Path(path).resolve(strict=True)
    h = hashlib.sha256()
    with p.open('rb') as f:
        a=os.fstat(f.fileno())
        if not stat.S_ISREG(a.st_mode): raise ValueError('regular input required')
        for chunk in iter(lambda: f.read(1024 * 1024), b''): h.update(chunk)
        b=os.fstat(f.fileno())
        if (a.st_dev,a.st_ino,a.st_size,a.st_mtime_ns,a.st_ctime_ns)!=(b.st_dev,b.st_ino,b.st_size,b.st_mtime_ns,b.st_ctime_ns): raise ValueError('input changed during hash')
    return dict(path=str(p), sha256=h.hexdigest())


def checked(ref, limit=32*1024*1024):
    if not isinstance(ref, dict) or set(ref) != {'path', 'sha256'}:
        raise ValueError('exact path/sha256 reference required')
    p = Path(ref['path'])
    if not p.is_absolute() or str(p.resolve(strict=True)) != str(p) or not p.is_file():
        raise ValueError('canonical regular input required')
    if not re.fullmatch('[0-9a-f]{64}', str(ref['sha256'])):
        raise ValueError('SHA256 required')
    with p.open('rb') as f:
        before = __import__('os').fstat(f.fileno())
        if before.st_size > limit: raise ValueError('input exceeds size bound')
        raw = f.read(limit + 1)
        after = __import__('os').fstat(f.fileno())
    if (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        raise ValueError('input changed during read')
    if len(raw) > limit or hashlib.sha256(raw).hexdigest() != ref['sha256']:
        raise ValueError('input hash mismatch')
    return raw


def hash_large(ref):
    # Large layout files are streamed, never subject to the bounded JSON limit.
    if set(ref) != {'path', 'sha256'} or reference(ref['path']) != ref:
        raise ValueError('layout input mismatch')


def sources():
    return [reference(Path(__file__).with_name(n)) for n in (
        'research_site_pdn_geometry_v1.py', 'common_site_pdn.py', 'support_role_resolver.py')]


def integer(value, dbu):
    n = Fraction(value) * dbu
    if n.denominator != 1: raise ValueError('geometry not on exact technology DBU')
    return n.numerator


def rectangles(pin, dbu):
    result = []; layer = None
    # This deliberately rejects non-rectangular polygons; never use their bbox.
    for line in pin.splitlines():
        w = line.strip().split()
        if not w: continue
        if w[0] == 'LAYER':
            if len(w) != 3 or w[-1] != ';': raise ValueError('LEF layer grammar')
            layer = w[1]
        elif w[0] in ('RECT', 'POLYGON'):
            if layer is None or w[-1] != ';': raise ValueError('unlayered LEF shape')
            v = [integer(x, dbu) for x in w[1:-1]]
            if w[0] == 'RECT':
                if len(v) != 4: raise ValueError('RECT grammar')
                box = v
            else:
                pts = list(zip(v[::2], v[1::2]))
                if len(v) != 8 or len(set(pts)) != 4:
                    raise ValueError('unsupported non-rectangular PG polygon')
                xs = sorted(set(v[::2])); ys = sorted(set(v[1::2]))
                if len(xs) != 2 or len(ys) != 2 or set(pts) != {(x,y) for x in xs for y in ys}:
                    raise ValueError('unsupported non-rectangular PG polygon')
                if any(pts[i][0] != pts[(i+1)%4][0] and pts[i][1] != pts[(i+1)%4][1] for i in range(4)):
                    raise ValueError('self-crossing PG polygon')
                box = [xs[0], ys[0], xs[1], ys[1]]
            if box[0] >= box[2] or box[1] >= box[3]: raise ValueError('empty PG shape')
            result.append([layer] + box)
        elif w[0] in ('PATH', 'VIA', 'ITERATE'):
            raise ValueError('unsupported PG geometry grammar')
        elif w[0] == 'END': layer = None
    if not result: raise ValueError('no explicit PG geometry')
    return result


def macro_signature(body):
    body = re.sub(r'#[^\n]*', '', body)
    body = re.sub(r'(?im)^\s*PROPERTY\s+ACG_\w+\s+[^;]*;', '', body)
    return re.sub(r'\s+', ' ', body).strip()


def derive(technology, selected, selected_names=None):
    technology = re.sub(r'#[^\n]*', '', technology)
    selected = re.sub(r'#[^\n]*', '', selected)
    dbu = int(one(r'(?im)^\s*DATABASE\s+MICRONS\s+(\d+)\s*;', technology, 'DBU'))
    grid = integer(one(r'(?im)^\s*MANUFACTURINGGRID\s+(\S+)\s*;', technology, 'grid'), dbu)
    if dbu <= 0 or grid <= 0: raise ValueError('positive DBU/grid required')
    sites = lef_blocks(technology, 'SITE')
    for n,b in lef_blocks(selected, 'SITE').items():
        if n in sites and macro_signature(sites[n]) != macro_signature(b): raise ValueError('conflicting site')
        sites[n] = b
    layers = {}
    for n,b in lef_blocks(technology, 'LAYER').items():
        if not re.search(r'(?im)^\s*TYPE\s+ROUTING\s*;', b): continue
        layers[n] = dict(level=len(layers)+1,
            direction=one(r'(?im)^\s*DIRECTION\s+(\w+)\s*;', b, 'direction'),
            minWidth=integer(one(r'(?im)^\s*WIDTH\s+(\S+)\s*;', b, 'min width'), dbu), grid=grid)
    masters = []
    macros=lef_blocks(selected, 'MACRO')
    if selected_names is not None:
        if type(selected_names) is not list or not selected_names or len(set(selected_names)) != len(selected_names) or not set(selected_names) <= set(macros): raise ValueError('selected master inventory missing or invalid')
        macros={n:macros[n] for n in selected_names}
    for n,b in macros.items():
        site = one(r'(?im)^\s*SITE\s+(\S+)\s*;', b, 'site')
        if site not in sites: raise ValueError('selected site definition missing')
        wh = one(r'(?im)^\s*SIZE\s+(\S+)\s+BY\s+(\S+)\s*;', b, 'size')
        sw = one(r'(?im)^\s*SIZE\s+(\S+)\s+BY\s+(\S+)\s*;', sites[site], 'site size')
        origin = re.findall(r'(?im)^\s*ORIGIN\s+(\S+)\s+(\S+)\s*;', b)
        if len(origin)>1: raise ValueError('ambiguous origin')
        pg = []
        for p,v in lef_blocks(b, 'PIN').items():
            kinds = re.findall(r'(?im)^\s*USE\s+(\w+)\s*;', v)
            if len(kinds)>1: raise ValueError('ambiguous pin USE')
            kind = kinds[0] if kinds else 'SIGNAL'
            if kind in ('POWER','GROUND'):
                pg.append(dict(name=p,kind=kind,rectangles=rectangles(v,dbu)))
        masters.append(dict(name=n,width=integer(wh[0],dbu),height=integer(wh[1],dbu),
            site=site,siteWidth=integer(sw[0],dbu),siteHeight=integer(sw[1],dbu),
            origin=[integer(x,dbu) for x in origin[0]] if origin else [0,0],
            symmetryX=bool(re.search(r'(?im)^\s*SYMMETRY\s+[^;]*\bX\b',b)),
            symmetryY=bool(re.search(r'(?im)^\s*SYMMETRY\s+[^;]*\bY\b',b)),pg=pg))
    report = derive_geometry(masters,layers)
    report.update(dbuPerUm=dbu,manufacturingGridDbu=grid,
        rowPolicy=POLICY,railBandIsTechnologyMinimumOnly=True)
    return report


def prepare(request_ref):
    q = json.loads(checked(request_ref,2*1024*1024))
    if set(q)!=KEYS or q['schemaVersion']!=SCHEMA or q['sources']!=sources() or q['placement']!=POLICY:
        raise ValueError('exact request/source/R0 policy required')
    tech=checked(q['technologyLef']).decode(); lef=checked(q['selectedLef']).decode()
    export=json.loads(checked(q['exportManifest'])); contacts=json.loads(checked(q['contactCatalog']))
    if export.get('schemaVersion')!='acg.fresh-physical-export.v1' or export.get('commonGds')!=q['commonGds']:
        raise ValueError('source export/common layout differs')
    if contacts.get('schemaVersion')!='acg.master-local-body-contact-catalog.v1': raise ValueError('contact catalog schema')
    support=json.loads(checked(q['physicalSupport']))
    if support != dict(schemaVersion='acg.fresh-physical-support.v1', contactCatalog=q['contactCatalog'], export=q['exportManifest']):
        raise ValueError('physical support differs')
    graph=json.loads(checked(q['bodytapGraph']))
    checked(q['bodytapSource'])
    if graph.get('schema') != 'acg.selected-support.bodytap-graph.v1': raise ValueError('body graph schema')
    checked(graph['request'])
    policy_ast=ast.parse(checked(q['tapPolicySource']).decode())
    tap_policies=[ast.literal_eval(n.value) for n in policy_ast.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='POLICY' for t in n.targets)]
    if len(tap_policies)!=1 or tap_policies[0].get('distanceQualification') is not False:
        raise ValueError('existing unqualified tap reservation policy required')
    checked(q['measurementSource']); hash_large(q['commonGds'])
    report=derive(tech,lef); macros=lef_blocks(lef,'MACRO'); inventory={}
    for name,body in macros.items():
        entry=export['masters'].get(name)
        if entry is None or entry.get('top')!=name: raise ValueError('source master absent '+name)
        source=lef_blocks(checked(entry['lef']).decode(),'MACRO').get(name)
        if source is None or macro_signature(source)!=macro_signature(body): raise ValueError('source/selected macro differs '+name)
        hash_large(entry['gds']); checked(entry['frameEvidence'])
        spacer=bool(re.search(r'(?im)^\s*CLASS\s+CORE\s+SPACER\s*;',body))
        local=contacts['masters'].get(name)
        if not spacer:
            if local is None: raise ValueError('contact source missing '+name)
            if {c.get('net') for c in local.get('contacts',[])} != {'VDD','VSS'}: raise ValueError('both local contact roles required '+name)
            if local.get('sourceGds')!=entry['gds']: raise ValueError('contact source GDS differs '+name)
            for key in ('sourceGds','lef','frameEvidence'): hash_large(local[key])
        inventory[name]=dict(source=entry,role='physical-spacer' if spacer else 'logical',
            contactObservation=local if not spacer else None)
    graph_by_name={m['master']:m for m in graph['masters']}
    logical={n for n,v in inventory.items() if v['role']=='logical'}
    if len(graph_by_name)!=len(graph['masters']) or set(graph_by_name)!=logical: raise ValueError('body graph inventory differs')
    for n in logical:
        r=graph_by_name[n]['source']
        if {k:r[k] for k in ('path','sha256')} != inventory[n]['source']['gds']: raise ValueError('body graph source differs')
    return dict(schemaVersion='acg.research-site-pdn-measurement-input.v1',request=request_ref,
        inputs=q,lefGeometry=report,selectedInventory=inventory,
        unqualifiedTapPolicy=tap_policies[0],retainedBodyGraph=graph_by_name,
        available=False,eligibleForFlow=False,postRunRequired=POST_RUN,
        missing=['Source/common physical union and PG/label measurement not executed.',
                 'No approved pre-run body-contact/distance applicability authority.',
                 'No trusted sitePdn registry/parser integration.'])
