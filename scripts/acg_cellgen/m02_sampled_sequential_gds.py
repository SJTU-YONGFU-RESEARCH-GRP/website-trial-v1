"""Compose the sampled sequential GDS from its routed DEF and original device polygons."""
import argparse
import json
import re
from pathlib import Path


def render(config):
    import pya
    from collections import defaultdict

    def polygons(cell, layer):
        iterator = cell.begin_shapes_rec(layer)
        iterator.shape_flags = pya.Shapes.SBoxes | pya.Shapes.SPolygons | pya.Shapes.SPaths
        return pya.Region(iterator)

    def regions(layout, cell):
        for index in layout.layer_indexes():
            region = polygons(cell, index)
            if not region.is_empty():
                info = layout.get_info(index)
                yield (info.layer, info.datatype), region

    plan = config['plan']
    tech = pya.Technology()
    tech.load(config['technology'])
    options = tech.load_layout_options
    settings = options.lefdef_config
    settings.lef_files = config['lefs']
    settings.produce_blockages = False
    options.lefdef_config = settings
    route = pya.Layout()
    route.read(config['def'], options)
    top = route.top_cell()
    if route.dbu != .001 or top.name != plan['cell']:
        raise ValueError('Unexpected DEF units or top cell')
    parents = {}
    for path in config['parents']:
        layout = pya.Layout()
        layout.read(path)
        parents[layout.top_cell().name] = layout
    planned = plan['instances']
    expected = sorted((i['master'], pya.Trans(*i['originNm']).to_s()) for i in planned)
    actual = sorted((i.cell.name, i.trans.to_s()) for i in top.each_inst() if i.cell.name in parents)
    if expected != actual or any(i['orientation'] != 'R0' for i in planned):
        raise ValueError('Parent geometry or placement differs from plan')
    for name in parents:
        route.cell(name).clear()
    target = pya.Layout()
    target.dbu = .00025
    combined = target.create_cell(top.name)
    geometry = defaultdict(pya.Region)
    for key, region in regions(route, top):
        geometry[key] += region.transformed(pya.ICplxTrans(4, 0, False, 0, 0))
    for item in planned:
        layout = parents[item['master']]
        scale = layout.dbu / target.dbu
        if not scale.is_integer() or scale < 1:
            raise ValueError('Parent coordinates cannot be represented exactly')
        x, y = item['originNm']
        transform = pya.ICplxTrans(scale, 0, False, 4*x, 4*y)
        for key, region in regions(layout, layout.top_cell()):
            geometry[key] += region.transformed(transform)
    ports = {}
    pins = re.search(r'^PINS (\d+) ;\n(.*?)^END PINS$', Path(config['def']).read_text(), re.M | re.S)
    pattern = (r'\s*- (\w+) \+ NET (\w+) \+ DIRECTION (?:INPUT|OUTPUT) \+ USE SIGNAL\s+'
               r'\+ PORT\s+\+ LAYER met2 \( -130 -160 \) \( 130 160 \)\s+'
               r'\+ FIXED \( (\d+) (\d+) \) N\s*;')
    for name, net, x, y in re.findall(pattern, pins[2]):
        if name != net or name in ports:
            raise ValueError('Invalid signal pin')
        x, y = 4*int(x), 4*int(y)
        ports[name] = (69, x, y)
        geometry[(69,20)].insert(pya.Box(x-520,y-640,x+520,y+640))
    if (set(ports) != set(plan['externalPorts']) - {'VDD','VSS'} or len(ports) != int(pins[1])
            or re.sub(pattern,'',pins[2]).strip()):
        raise ValueError('Routed DEF signal ports differ from plan')
    rails = {}
    centers = [4*(i['originNm'][0]+(i['railEndNm']+i['railStartNm'])//2) for i in planned]
    probes = centers + [4*(i['originNm'][0]+i[key]+offset) for i in planned
                        for key,offset in [('railStartNm',100),('railEndNm',-100)]]
    for name, y in [('VDD', plan['parentBoundsNm'][3]), ('VSS', plan['parentBoundsNm'][1])]:
        y = 4*plan.get("supplyStrapYNm",{}).get(name,y)
        matches = [poly for poly in geometry[(68,20)].merged().each()
                   if all(poly.inside(pya.Point(x,y)) for x in probes)]
        if len(matches) != 1:
            raise ValueError('Discontinuous metal1 rail: '+name)
        rails[name] = pya.Region(matches[0])
        ports[name] = (68, centers[0], y)
    if not (rails['VDD'] & rails['VSS']).is_empty():
        raise ValueError('Shorted metal1 supply rails')
    for key, region in geometry.items():
        combined.shapes(target.layer(*key)).insert(region)
    for name, (layer, x, y) in ports.items():
        combined.shapes(target.layer(layer,5)).insert(pya.Text(name,pya.Trans(x,y)))
    target.write(config['output'])
    reopened = pya.Layout()
    reopened.read(config['output'])
    cell = reopened.top_cell()
    if cell.name != combined.name or reopened.dbu != target.dbu or list(cell.each_inst()):
        raise ValueError('Exported top cell, scale or hierarchy differs')
    actual = dict(regions(reopened,cell))
    if set(actual) != set(geometry) or any(not (actual[k] ^ region).is_empty() for k,region in geometry.items()):
        raise ValueError('Reopened GDS differs from routed and placed physical geometry')
    labels = []
    for index in reopened.layer_indexes():
        info = reopened.get_info(index)
        for shape in cell.shapes(index).each():
            if shape.is_text():
                t = shape.text
                labels.append((t.string,info.layer,info.datatype,t.trans.to_s()))
    expected = [(name,layer,5,pya.Trans(x,y).to_s()) for name,(layer,x,y) in ports.items()]
    if sorted(labels) != sorted(expected):
        raise ValueError('Reopened GDS pin labels differ')
    return dict(layers=len(actual),instances=len(planned),ports=sorted(ports),dbuUm=target.dbu)


def export(work, diagnostic=False):
    import tempfile
    import shutil
    import fcntl
    from m02_7t_latch_assembly_v1 import checked_work, PLATFORM, run
    from m02_buffer_placement import checked, read, ref, save
    checked_work(work)
    diagnostics = read(work/'route-diagnostics.json')
    for binding in diagnostics['files'].values():
        checked(binding)
    for name in ('plan.json','routed.def','routed.odb','route.status.json'):
        if diagnostics['files'][name] != ref(work/name):
            raise ValueError('Native diagnostic does not match '+name)
    report = work/'route-drc.rpt'
    if (diagnostics['routeExitCode'] != 0 or not diagnostics['reportPresent']
            or diagnostics['files']['route-drc.rpt'] != ref(report)):
        raise ValueError('Incomplete native route')
    if not diagnostic:
        record = read(work/'detailed-route.json')
        bounds = read(checked(record['bounds']))
        if (report.stat().st_size or bounds['outside'] or bounds['database'] != record['database']
                or bounds['plan'] != record['plan'] or record['drc'] != ref(report)
                or record['defFile'] != ref(work/'routed.def') or record['plan'] != ref(work/'plan.json')
                or record['database'] != ref(work/'routed.odb')):
            raise ValueError('Clean routed layout required')
    parents = sorted(p for p in read(work/'inputs.json')['refs'] if p.endswith('.gds'))
    if len(parents) != 2:
        raise ValueError('Expected two physical primitive GDS inputs')
    script = Path(__file__).resolve()
    tool = Path(shutil.which('klayout')).resolve()
    technology = PLATFORM/'sky130hd.lyt'
    lefs = [PLATFORM/'lef/sky130_fd_sc_hd.tlef',work/'inv/inv.lef',work/'nand/nand.lef']
    bindings = [ref(p) for p in (script,tool,technology,*lefs,work/'inputs.json',work/'plan.json',
                work/'routed.def',report,work/'route-diagnostics.json')]
    with (work/'gds-export.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for path in sorted(work.glob('gds-export-*/geometry.json')):
            prior = read(path)
            if prior['inputs'] == bindings and prior['diagnostic'] == diagnostic:
                checked(prior['gds'])
                return path
        folder = Path(tempfile.mkdtemp(prefix='gds-export-',dir=work))
        config = dict(plan=read(work/'plan.json'), technology=str(technology), lefs=list(map(str,lefs)),
                      parents=parents,output=str(folder/'cell.gds'))
        config['def'] = str(work/'routed.def')
        save(folder/'request.json',config)
        run(folder,'klayout',[str(tool),'-b','-r',str(script),'-rd','request='+str(folder/'request.json')],120)
        result = read(folder/'readback.json')
        save(folder/'geometry.json',dict(result,inputs=bindings,diagnostic=diagnostic,
             routingMarkers=diagnostics['markerCount'],gds=ref(folder/'cell.gds')))
        return folder/'geometry.json'


if 'request' in globals():
    path = Path(request)
    path.with_name('readback.json').write_text(json.dumps(render(json.loads(path.read_text())),indent=2))
elif __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    parser.add_argument('point',nargs='?')
    parser.add_argument('function',nargs='?',choices=('LATCH_N','DFF_RESET','DFF_SET'))
    parser.add_argument('--diagnostic',action='store_true')
    args = parser.parse_args()
    if args.diagnostic:
        if args.point or args.function:
            parser.error('Diagnostic mode takes the existing route directory only')
        work = args.directory.resolve()
    else:
        if not args.point or not args.function:
            parser.error('A campaign point and function are required')
        from m02_interdigit_latch_source import route_latch
        work = route_latch(args.directory.resolve(),args.point,args.function).parent
    print(export(work,args.diagnostic))
