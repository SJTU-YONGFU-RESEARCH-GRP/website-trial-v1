"""Derive a Sky130 routing abstract from a physically verified sampled sequential GDS."""
import fcntl
import shutil
from pathlib import Path
from tempfile import mkdtemp

from m02_7t_dff_abstract_v2 import MAP
from m02_7t_latch_assembly_v1 import OR, PLATFORM, run
from m02_buffer_placement import checked, load, read, ref, save


def abstract(physical_file):
    physical = read(physical_file)
    summary = load(physical['summary'])
    geometry = load(physical['route'])
    work = checked(physical['route']).parent.parent
    route = read(work/'detailed-route.json')
    plan = load(route['plan'])
    bounds = load(route['bounds'])
    if (not physical['physicalPass'] or not summary['pass'] or geometry['diagnostic']
            or not summary['lvs']['pin_bindings']['pass'] or physical['markersByRule']
            or geometry['gds'] != physical['gds'] or bounds['outside']
            or bounds['plan'] != route['plan'] or bounds['database'] != route['database']
            or bounds['parentBoundsNm'] != plan['parentBoundsNm']):
        raise ValueError('A verified route and matching physical circuit are required')
    return write_abstract(physical_file, physical, summary, plan, [work/'detailed-route.json'])


def composed_abstract(physical_file, placement_file):
    physical = read(physical_file)
    summary = load(physical['summary'])
    plan = dict(read(placement_file)['plan'])
    x0,y0,x1,y1 = plan['parentBoundsNm']
    height = y1-y0
    if (not physical['physicalPass'] or not physical['lvsPass'] or physical['markersByRule']
            or not summary['pass'] or not summary['lvs']['pin_bindings']['pass']
            or summary['drc']['marker_count'] or height <= 0 or x1 <= x0
            or any(i['originNm'][1] != y0 or i['orientation'] != 'R0' for i in plan['instances'])
            or set(summary['lvs']['named_ports']['expected']) != set(plan['externalPorts'])):
        raise ValueError('Composed row differs from the verified physical circuit')
    plan['rowHeightNm'] = height
    return write_abstract(physical_file, physical, summary, plan, [placement_file,checked(physical['route'])])


def write_abstract(physical_file, physical, summary, plan, evidence_files):
    top = plan['cell']
    pins = {name:{'VDD':'POWER','VSS':'GROUND','Q':'OUTPUT'}.get(name,'INPUT')
            for name in plan['externalPorts']}
    source = checked(physical['source'])
    gds = checked(physical['gds'])
    if (summary['topcell'] != top or summary['gds_hash'] != 'sha256:'+physical['gds']['sha256']
            or summary['source_netlist_hash'] != 'sha256:'+physical['source']['sha256']):
        raise ValueError('Physical verification differs from LEF inputs')
    writer = Path(__file__).with_name('lef_writer.py')
    layer_map = MAP.resolve(strict=True)
    tech = PLATFORM/'lef/sky130_fd_sc_hd.tlef'
    klayout = Path(shutil.which('klayout')).resolve()
    sources = [ref(p) for p in (physical_file,*evidence_files,writer,layer_map,
                                tech,klayout,OR,Path(__file__))]
    root = physical_file.parent
    with (root/'abstract.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for receipt in sorted(root.glob('abstract-*/receipt.json')):
            stored = read(receipt)
            if stored['inputs'] == sources:
                for binding in stored['outputs'].values():
                    checked(binding)
                return receipt
        folder = Path(mkdtemp(dir=root,prefix='abstract-'))
        x0,y0,x1,y1 = plan['parentBoundsNm']
        site = 30
        left = x0//site*site
        right = (x1+site-1)//site*site
        frame = dict(schemaVersion='acg.lef.composite-boundary.v1',sourceGdsSha256=physical['gds']['sha256'],
                     topcell=top,dbuUm='0.00025',sourceOriginDbu=[4*left,4*y0],
                     sizeDbu=[4*(right-left),4*(y1-y0)],provenance='Verified parent row and routed signal bounds')
        save(folder/'boundary.json',frame)
        save(folder/'manifest.json',dict(technology='sky130',schema_version=1,mode='routed',topcell=top,
                 sourceGdsSha256=physical['gds']['sha256'],terminals=[dict(expected_net=n) for n in pins]))
        lef = folder/'cell.lef'
        evidence = folder/'lef-evidence.json'
        req = dict(netlist=str(source),subckt=top,gds=str(gds),manifest=str(folder/'manifest.json'),
                   layerMap=str(layer_map),lef=str(lef),evidence=str(evidence),siteWidthNm=site,
                   siteHeightNm=plan['rowHeightNm'],rowCount=1,pins=pins,compositeBoundary=str(folder/'boundary.json'))
        save(folder/'request.json',req)
        run(folder,'abstract',[str(klayout),'-b','-r',str(writer),'-rd','request='+str(folder/'request.json')],60)
        script = folder/'parse.tcl'
        script.write_text(f'read_lef {tech}\nread_lef {lef}\nexit\n')
        run(folder,'parse',[str(OR),'-no_init','-exit',str(script)],60)
        ev = read(evidence)
        if (ev['lefSha256'] != ref(lef)['sha256'] or ev['gdsSha256'] != physical['gds']['sha256']
                or ev['netlistSha256'] != physical['source']['sha256'] or ev['pinDirections'] != pins
                or any(ev['pinLabelCounts'].get(pin) != 1 for pin in pins)):
            raise ValueError('Parsed abstract differs from physical inputs or terminal labels')
        outputs = {p.name:ref(p) for p in (lef,evidence,folder/'boundary.json',folder/'request.json',
                                            folder/'manifest.json',folder/'parse.status.json')}
        receipt = folder/'receipt.json'
        save(receipt,dict(inputs=sources,outputs=outputs,cell=top,sizeNm=[right-left,y1-y0],ports=pins))
        return receipt
