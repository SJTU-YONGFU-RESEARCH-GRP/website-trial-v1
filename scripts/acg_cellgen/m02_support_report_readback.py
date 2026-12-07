"""Read selected M02 support DRC and LVS reports through KLayout's native cross-reference API."""
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path
from xml.etree import ElementTree
import pya


def reference(path):
    return {'path':str(path.resolve()), 'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}


def checked(record):
    path = Path(record['path'])
    if reference(path) != record:
        raise ValueError('Changed physical report input: ' + str(path))
    return path


def read(record):
    return json.loads(checked(record).read_bytes())


def report(top, gds, drc, lvs, pins, count):
    layout = pya.Layout()
    layout.read(str(checked(gds)))
    if [cell.name for cell in layout.top_cells()] != [top]:
        raise ValueError('Different report layout top')
    rules = []
    for record in drc:
        xml = ElementTree.parse(checked(record)).getroot()
        categories = xml.findall('./categories/category')
        if (xml.tag != 'report-database' or xml.findtext('top-cell') != top or not categories
                or xml.find('items') is None or xml.findall('.//items/item')):
            raise ValueError('Invalid or nonempty DRC report')
        rules.append({'report':record,'categories':len(categories),'generator':xml.findtext('generator')})
    if len(rules) != 2 or len({r['report']['sha256'] for r in rules}) != 2 or len({r['generator'] for r in rules}) != 2:
        raise ValueError('Two distinct DRC decks required')
    db = pya.LayoutVsSchematic()
    db.read(str(checked(lvs)))
    xref = db.xref()
    pair, = xref.each_circuit_pair()
    if pair.first().name != top or pair.second().name.casefold() != top.casefold() or pair.status() != xref.Match:
        raise ValueError('LVS top mismatch')
    ports = []
    counts = {}
    for key, each in [('ports',xref.each_pin_pair),('devices',xref.each_device_pair),('nets',xref.each_net_pair),
                      ('subcircuits',xref.each_subcircuit_pair)]:
        pairs = list(each(pair))
        if any(p.status() != xref.Match or p.first() is None or p.second() is None for p in pairs):
            raise ValueError('Unmatched LVS ' + key)
        counts[key] = len(pairs)
        if key == 'ports':
            for p in pairs:
                a,b = p.first().name(),p.second().name()
                if a.casefold() != b.casefold():
                    raise ValueError('Swapped port: '+a)
                ports.append(a)
    if sorted(ports) != sorted(pins) or counts['devices'] != count or not counts['nets'] or counts['subcircuits']:
        raise ValueError('Unexpected extracted circuit inventory')
    return dict(top=top,gds=gds,drc=rules,lvs=lvs,counts=counts,pins=sorted(ports))


def run(membership, output):
    source = json.loads(membership.read_bytes())
    inputs = source['inputs']
    antenna = read(inputs['antenna'])
    bundle = read(inputs['bundle'])
    context = read(bundle['context'])
    if source['masters'][antenna['master']]['gds'] != antenna['gds']:
        raise ValueError('Antenna source differs')
    diode = report(antenna['master'],antenna['gds'],antenna['drc'],antenna['extraction'],['DIODE','VSS'],1)
    rows = []
    if 'bindings' in context:
        if context['bindings'] != bundle['bindings']:
            raise ValueError('7T row source inventory differs')
        reports = [r['report'] for r in context['drc']]
        first = ElementTree.parse(checked(reports[0]))
        if not first.findall('./categories/category'):
            generator = re.fullmatch(r"drc: script='([^']+)'", first.findtext('generator',''))
            if generator is None:
                raise ValueError('Missing archived MR deck identity')
            deck = checked(dict(path=generator[1],sha256='6cbb73fc445eae75e7827a7eaa94d79dd107205dbef28b01c9a15685746919e2'))
            work = Path(tempfile.mkdtemp(prefix='row-mr-',dir=output.parent)).resolve()
            xml = work/'active.xml'
            with (work/'run.log').open('w') as log:
                subprocess.run(['/usr/bin/klayout','-b','-r',str(deck),'-rd','input='+str(checked(context['context'])),
                                '-rd','report='+str(xml),'-rd','feol=1','-rd','beol=1','-rd','offgrid=1'],
                               check=True,timeout=120,stdout=log,stderr=subprocess.STDOUT)
            reports[0] = reference(xml)
        rows.append(report('research_7t_support_row',context['context'],reports,
                           context['lvs'],['A1','Y1','A2','Y2','VDD','VSS'],4))
    else:
        for role in ('tapContext','fillerContext'):
            fixture = read(context[role])
            refs = {Path(r['path']).name:r for r in fixture['refs']}
            if refs['candidate.gds']['sha256'] != fixture['lvs']['gds_sha256']:
                raise ValueError('9T context GDS differs')
            rows.append(report(fixture['top'],refs['candidate.gds'],[r['report'] for r in fixture['drc']],
                               refs['lvs.lvsdb'],fixture['lvs']['named_ports']['expected'],fixture['realMosCount']))
    return dict(membership=reference(membership),checker=reference(Path(__file__)),context=bundle['context'],
                antenna=diode,rows=rows,scope='Standalone antenna and specific flattened row fixtures only')


if 'membership_path' in globals():
    result = run(Path(membership_path),Path(output_path))
    Path(output_path).write_text(json.dumps(result,indent=2)+'\n')


if 'checked_report_path' in globals():
    receipt = read(dict(path=checked_report_path,sha256=checked_report_sha))
    for item in [receipt['antenna'], *receipt['rows']]:
        replay = report(item['top'],item['gds'],[r['report'] for r in item['drc']],
                        item['lvs'],item['pins'],item['counts']['devices'])
        if replay != item:
            raise ValueError('Archived native DRC or LVS evidence differs')
    print('M02_SUPPORT_NATIVE_REPLAY_OK')
