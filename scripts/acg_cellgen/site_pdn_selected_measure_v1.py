"""Measure selected common-GDS power pin geometry for the scoped R0 fixture.

This checks actual GDS M1 and supply labels against the selected LEF, not body
contact distance, arbitrary placement, electrical performance or signoff.
"""
import json
import sys
from pathlib import Path


def multilayer_supplies(master, dbu, regions, labels, measurement, pya):
    from fractions import Fraction

    layers = {'met1': (68, 20), 'via': (68, 44), 'met2': (69, 20)}
    scale = measurement.exact_integer(Fraction(1, dbu) / measurement.QUANTUM)
    extractor = pya.LayoutToNetlist('selected', float(measurement.QUANTUM))
    drawings = {}
    for layer, key in layers.items():
        drawing = regions.get(key)
        if drawing is None:
            raise ValueError(master['name'] + ': missing GDS ' + layer)
        extractor.register(drawing, layer)
        extractor.connect(drawing)
        drawings[layer] = drawing
    extractor.connect(drawings['met1'], drawings['via'])
    extractor.connect(drawings['via'], drawings['met2'])
    extractor.extract_netlist()

    nets = {}
    evidence = {}
    for pin in master['pg']:
        name = pin['name']
        shapes = {}
        for layer, left, bottom, right, top in pin['rectangles']:
            if layer not in layers:
                raise ValueError(master['name'] + ': unsupported PG layer ' + layer)
            rect = pya.Box(left * scale, bottom * scale, right * scale, top * scale)
            shapes.setdefault(layer, pya.Region()).insert(rect)
            if not (pya.Region(rect) - drawings[layer]).is_empty():
                raise ValueError(f"{master['name']}/{name}: {layer} pin outside GDS")
            if layer == 'via' and any(not (pya.Region(rect) - drawings[metal]).is_empty()
                                      for metal in ('met1', 'met2')):
                raise ValueError(f"{master['name']}/{name}: via lacks metal coverage")
            net = extractor.probe_net(drawings[layer], rect.center())
            if net is None or nets.setdefault(name, net.cluster_id) != net.cluster_id:
                raise ValueError(f"{master['name']}/{name}: disconnected PG shapes")
        hits = []
        for (key, text, x, y), count in labels.items():
            layer = {68: 'met1', 69: 'met2'}.get(key[0])
            if layer in shapes and key[1] in (5, 10, 251) and text == name:
                if any(poly.inside(pya.Point(x, y)) for poly in shapes[layer].each()):
                    hits.append((key, text, x, y, count))
        if not hits:
            raise ValueError(f"{master['name']}/{name}: typed supply label absent")
        evidence[name] = {'layerAreasQuantum2': {k: r.merged().area() for k, r in shapes.items()},
                          'labelHits': hits, 'connected': True}
    if set(nets) != {'VDD', 'VSS'} or nets['VDD'] == nets['VSS']:
        raise ValueError(master['name'] + ': missing or shorted supplies')
    return evidence


def sky130hd_body_contacts(master, pins, regions, pya):
    """Extract both metal-to-body paths in a combined SKY130 well-tap cell."""
    layer = lambda pair: regions.get(pair,pya.Region())
    tap = layer((65,44))
    nwell = layer((64,20))
    pimplant = layer((94,20))
    nimplant = layer((93,44))
    active = {'pwell':((tap & pimplant)-nwell)-nimplant,
              'nwell':((tap & nimplant)&nwell)-pimplant}
    li,metal = layer((67,20)),layer((68,20))
    # Only complete cuts enclosed on both sides can join two conductors.
    def enclosed(cuts,lower,upper):
        good = pya.Region()
        for polygon in cuts.each():
            shape = pya.Region(polygon)
            if (shape-lower).is_empty() and (shape-upper).is_empty():
                good.insert(polygon)
        return good
    drawings = {**active,'li':li,'metal':metal,
                'licon':enclosed(layer((66,44)),active['pwell']+active['nwell'],li),
                'mcon':enclosed(layer((67,44)),li,metal)}
    extractor = pya.LayoutToNetlist('well_tap',0.00025)
    for name,drawing in drawings.items():
        extractor.register(drawing,name)
        extractor.connect(drawing)
    for bottom,top in [('pwell','licon'),('nwell','licon'),('licon','li'),('li','mcon'),('mcon','metal')]:
        extractor.connect(drawings[bottom],drawings[top])
    extractor.extract_netlist()
    clusters = {}
    for pin,well in [('VPWR','nwell'),('VGND','pwell')]:
        # The n-well LEF pin can cover the complete well. The tap sits within it.
        access = pins[pin][well]
        physical = drawings[well]
        if physical.is_empty() or not (physical-access).is_empty():
            raise ValueError(master + ': body contact outside declared ' + pin)
        if well=='pwell' and not (access-physical).is_empty():
            raise ValueError(master + ': unmatched pwell tap geometry')
        for conductor,region in [('metal',pins[pin]['met1']), (well,physical)]:
            for polygon in region.each():
                # These access shapes must be rectangular for center probing.
                if not polygon.is_box():
                    raise ValueError(master + ': unsupported tap access shape')
                net=extractor.probe_net(drawings[conductor],polygon.bbox().center())
                if net is None or clusters.setdefault(pin,net.cluster_id)!=net.cluster_id:
                    raise ValueError(master + ': disconnected body contact ' + pin)
    if clusters['VPWR']==clusters['VGND']:
        raise ValueError(master + ': shorted body contacts')
    return {'method':'typed tap through licon, li1, mcon, met1',
            'groundContactAreaQuantum2':active['pwell'].area(),'powerContactAreaQuantum2':active['nwell'].area()}


def sky130hd_supplies(master, dbu, regions, labels, measurement, pya):
    """Check the SKY130HD rail and well access shapes on their own GDS layers."""
    from fractions import Fraction

    # Wells expose pin-purpose shapes. In particular the substrate has no
    # positive drawing polygon where an ordinary p-well contact is declared.
    layers = {'met1': ((68,20),(68,5)), 'li1': ((67,20),(67,5)),
              'mcon': ((67,44),None), 'pwell': ((122,16),(64,59)),
              'nwell': ((64,20),(64,5))}
    scale = measurement.exact_integer(Fraction(1,dbu) / measurement.QUANTUM)
    declared = {p['name']:p for p in master['pg']}
    kinds = {'VPWR':'POWER','VGND':'GROUND','VPB':'POWER','VNB':'GROUND'}
    if (set(declared) not in ({'VPWR','VGND'}, set(kinds))
            or len(declared) != len(master['pg'])
            or any(p['kind'] != kinds[n] for n,p in declared.items())):
        raise ValueError(master['name'] + ': ambiguous SKY130HD supply interface')
    pin_layers = {n:{rect[0] for rect in p['rectangles']} for n,p in declared.items()}
    combined_tap = pin_layers == {'VPWR':{'nwell','met1'},'VGND':{'pwell','met1'}}
    shapes = {}
    evidence = {}
    for name,pin in declared.items():
        by_layer = {}
        hits = []
        for layer,x0,y0,x1,y1 in pin['rectangles']:
            if layer not in layers:
                raise ValueError(f"{master['name']}/{name}: unsupported layer {layer}")
            by_layer.setdefault(layer,pya.Region()).insert(pya.Box(x0*scale,y0*scale,x1*scale,y1*scale))
        for layer,region in by_layer.items():
            drawing,label = layers[layer]
            if combined_tap and layer=='pwell':
                drawing=(65,44)
            if drawing not in regions or not (region-regions[drawing]).is_empty():
                raise ValueError(f"{master['name']}/{name}: {layer} outside GDS access geometry")
            for (key,text,x,y),count in labels.items():
                if key == label and text == name and any(poly.inside(pya.Point(x,y)) for poly in region.each()):
                    hits.append((key,text,x,y,count))
        if not hits:
            raise ValueError(f"{master['name']}/{name}: supply label absent")
        shapes[name] = by_layer
        evidence[name] = dict(pin=name,kind=pin['kind'],labelHits=hits,
            layerAreasQuantum2={k:r.merged().area() for k,r in by_layer.items()})
    for power in (n for n in declared if kinds[n]=='POWER'):
        for ground in (n for n in declared if kinds[n]=='GROUND'):
            for layer in shapes[power].keys() & shapes[ground].keys():
                if not (shapes[power][layer] & shapes[ground][layer]).is_empty():
                    raise ValueError(master['name'] + ': opposite supply access overlaps')
    body = {'bodyContactExtraction':sky130hd_body_contacts(master['name'],shapes,regions,pya)} if combined_tap else {}
    return {**body,'pgGeometryVerified':True,
            'typedSupplies':{'VDD':evidence.pop('VPWR'),'VSS':evidence.pop('VGND')},
            'wellPins':evidence}


def sky130hd_grid_marker(master, dbu, regions, labels, measurement, pya):
    """Validate the two upstream VNB rectangles in ORFS 778c4e556a6f, in nm."""
    from fractions import Fraction
    nm = measurement.exact_integer(Fraction(1, 1000) / measurement.QUANTUM)
    scale = measurement.exact_integer(Fraction(1, dbu) / measurement.QUANTUM)
    raw = pya.Region()
    abstract = pya.Region()
    for box in [(145, -85, 315, 85), (1975, -67, 2145, 103)]:
        raw.insert(pya.Box(*(v * nm for v in box)))
        abstract.insert(pya.Box(*(round(Fraction(v, 5)) * 5 * nm for v in box)))
    if not (raw ^ regions.get((122, 16), pya.Region())).is_empty():
        raise ValueError('GDS VNB differs from pinned SKY130HD marker geometry')
    pins = {pin['name']:pin for pin in master['pg']}
    def shapes(pin, layer):
        r = pya.Region()
        for name, *box in pins[pin]['rectangles']:
            if name == layer:
                r.insert(pya.Box(*(v * scale for v in box)))
        return r
    if not (abstract ^ shapes('VNB', 'pwell')).is_empty():
        raise ValueError('LEF VNB differs from grid projection')
    union = raw + abstract
    if not (union - shapes('VGND', 'met1')).is_empty() or not (union - regions.get((68, 20), pya.Region())).is_empty():
        raise ValueError('VNB outside ground metal')
    if any(not (union & regions.get(layer, pya.Region())).is_empty() for layer in [(64, 20), (64, 18)]):
        raise ValueError('VNB intersects an isolating well')
    common = raw & abstract
    if not any(key == (64, 59) and label == 'VNB' and count > 0 and
               any(poly.inside(pya.Point(x, y)) for poly in common.each())
               for (key, label, x, y), count in labels.items()):
        raise ValueError('Missing VNB label within common pin area')
    result = sky130hd_supplies(master, dbu, {**regions, (122, 16):abstract}, labels, measurement, pya)
    result['vnbGridProjection'] = dict(gridNm=5, commonAreaQuantum2=common.area(),
                                       lefOutsideRawAreaQuantum2=(abstract - raw).area())
    return result


def run(request_ref, output_dir):
    # Managed wrapper authenticated the complete fixed source closure before entry.
    q = json.loads(Path(request_ref['path']).read_bytes())
    if set(q) != {'schemaVersion','technologyLef','selectedLef','commonGds','fixture','placement','selectedMasters','sources'} or q['schemaVersion'] != 'acg.site-pdn-selected-measure-request.v1':
        raise ValueError('invalid selected measurement request')
    refs = {Path(r['path']).stem:r for r in q['sources']}
    required = ['common_site_pdn','support_role_resolver','research_site_pdn_geometry_v1','research_site_pdn_measure_v1']
    if len(refs) != len(q['sources']) or set(refs) != set(required):
        raise ValueError('invalid fixed source inventory')
    # Use the existing authenticated one-read loader for every local module.
    import hashlib, types
    for name in required:
        ref = refs[name]; p = Path(ref['path'])
        if not p.is_absolute() or p.resolve(strict=True) != p or p.parent != Path(__file__).resolve().parent or name in sys.modules:
            raise ValueError('noncanonical or preloaded source')
        raw = p.read_bytes()
        if hashlib.sha256(raw).hexdigest() != ref['sha256']: raise ValueError('source changed')
        mod = types.ModuleType(name); mod.__file__ = str(p)
        exec(compile(raw, str(p), 'exec'), mod.__dict__); sys.modules[name] = mod
    core = sys.modules['research_site_pdn_geometry_v1']; measurement = sys.modules['research_site_pdn_measure_v1']
    if q['placement'] != core.POLICY: raise ValueError('unsupported R0 policy')
    tech = core.checked(q['technologyLef']).decode(); lef = core.checked(q['selectedLef']).decode(); core.hash_large(q['commonGds'])
    fixture = json.loads(core.checked(q['fixture']))
    if fixture.get('schemaVersion') != 'acg.common-site-pdn.v1' or fixture.get('inputSha256',{}).get('tech') != q['technologyLef']['sha256'] or fixture.get('inputSha256',{}).get('lef') != q['selectedLef']['sha256']:
        raise ValueError('fixture input mismatch')
    names = q['selectedMasters']; derived = core.derive(tech,lef,names); masters = derived['masters']
    if type(names) is not list or not names or len(set(names)) != len(names) or {m['name'] for m in masters} != set(names):
        raise ValueError('complete selected master inventory required')
    import pya
    layout = pya.Layout(); layout.read(q['commonGds']['path']); core._dbu = derived['dbuPerUm']; rows = {}
    for master in masters:
        cell = layout.cell(master['name'])
        if cell is None: raise ValueError('selected GDS master missing')
        cell.flatten(-1, False)
        regions, texts = measurement.geometry(layout,cell,pya)
        if master['name'].startswith('sky130_fd_sc_hd__') and {'VPWR','VGND'} <= {pin['name'] for pin in master['pg']}:
            checker = sky130hd_supplies
            if (master['name'] in ('sky130_fd_sc_hd__a2111o_1', 'sky130_fd_sc_hd__a2111oi_1')
                    and q['selectedLef']['sha256'] == '81ac03b4de899026fe40701179d1fad5fe458dcac0ab46ebbc8506ea0b6bdaa3'
                    and q['technologyLef']['sha256'] == '57c5bbd404ad485d272b6be0e5baf22dd01eab17e1855222c52ca24f9012e18d'):
                checker = sky130hd_grid_marker
            rows[master['name']] = checker(master,core._dbu,regions,texts,measurement,pya)
            continue
        if any(rect[0] != 'met1' for pin in master['pg'] for rect in pin['rectangles']):
            supplies = multilayer_supplies(master, core._dbu, regions, texts, measurement, pya)
            rows[master['name']] = {'pgGeometryVerified': True, 'typedSupplies': supplies}
            continue
        pins = measurement.pin_regions(master,core._dbu,pya)
        if measurement.METAL not in regions: raise ValueError('M1 drawing absent')
        evidence = {}
        for name,region in pins.items():
            if not (region-regions[measurement.METAL]).is_empty(): raise ValueError('LEF PG outside GDS M1')
            hits = [(k,t,x,y,n) for (k,t,x,y),n in texts.items() if k in measurement.LABELS and t == name and any(poly.inside(pya.Point(x,y)) for poly in region.each())]
            if not hits: raise ValueError('typed supply label absent')
            evidence[name] = {'areaQuantum2':region.area(),'labelHits':hits}
        rows[master['name']] = {'pgGeometryVerified':True,'typedSupplies':evidence}
    core.checked(q['technologyLef']); core.checked(q['selectedLef']); core.checked(q['fixture']); core.hash_large(q['commonGds'])
    output = Path(output_dir); output.mkdir(exist_ok=False)
    result = {'schemaVersion':'acg.site-pdn-selected-measurement.v1','status':'PRE_RUN_RAIL_SITE_GEOMETRY_MEASURED','request':request_ref,'masters':rows,'scope':'Selected common GDS PG geometry and labels only; no body distance, arbitrary placement or signoff.'}
    (output/'measurement.json').write_text(json.dumps(result,sort_keys=True,indent=2)+'\n')
    return result
