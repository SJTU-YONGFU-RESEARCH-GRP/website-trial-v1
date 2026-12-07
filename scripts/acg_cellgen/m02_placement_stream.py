"""Derive a placement-coordinate GDS from the selected masters' measured LEF origins."""
from decimal import Decimal
import json
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory

from common_gds_assembly import parse, records, references
from m02_7t_dff_catalog import load, read, ref


def translated(data, dx, dy):
    chunks = []
    for kind, dtype, raw in records(data):
        if kind == 16:  # XY on polygons, paths, text and instance placements
            if dtype != 3 or (len(raw)-4) % 8:
                raise ValueError('Invalid GDS XY record')
            raw = raw[:4] + b''.join(struct.pack('>ii', x+dx, y+dy)
                                     for x,y in struct.iter_unpack('>ii', raw[4:]))
        chunks.append(raw)
    return b''.join(chunks)


def required(library):
    receipt = read(library/'receipt.json')
    return receipt.get('pointId') is not None and sampled_frame_required(receipt.get('variables', {}))


def sampled_frame_required(variables):
    # Composed interdigit sequential cells keep their assembly origin in GDS.
    return (variables.get('tx_arrangement') == 'interdigit'
            or (variables.get('cell_height_tracks') == 7 and variables.get('tx_arrangement') == 'fold'))


def fixed_seven_track(library):
    return read(library/'receipt.json').get('coordinate') in ('h7-v095','h7-v105')


def check_physical_ports(library, stream):
    """Check the actual backend stream, including power rails, before physical design."""
    receipt = read(library/'receipt.json')
    sampled = receipt.get('pointId') is not None
    if not sampled and receipt.get('coordinate') not in ('h7-v095','h7-v105','h9-v095','h9-v105'):
        return
    with TemporaryDirectory(dir=library) as tmp:
        report = Path(tmp)/('sampled-physical-ports.json' if sampled else 'fixed-metal-isolation.json')
        subprocess.run(['klayout','-b','-r',str(Path(__file__).with_name('m02_stream_lef_ports.py')),
                        '-rd','directory='+str(library),'-rd','placed_stream='+str(stream),
                        '-rd','include_supplies=1','-rd','check_isolation=1','-rd','output_report='+str(report)], check=True)
        data = read(report)
        if not data['passed'] or data['stream']!=ref(stream) or data['lef']!=ref(library/'export/merged.lef'):
            raise ValueError('Physical pin check used a different stream')
        shared = data.pop('sharedMetal')
        if set(shared)!=set(data['cells']) or any(shared.values()):
            raise ValueError('Different library pins share a metal shape')
        if sampled:
            report.replace(library/report.name)
            return
        coverage = Path(tmp)/'fixed-physical-port-coverage.json'
        coverage.write_text(json.dumps(data,indent=2)+'\n')
        report.replace(library/report.name)
        coverage.replace(library/coverage.name)


def prepare(library):
    library = Path(library).resolve(strict=True)
    destination = library/'placement-stream'
    manifest_file = library/'export/library-manifest.json'
    manifest = read(manifest_file)
    receipt = read(library/'receipt.json')
    if receipt['preparation']['assembly']['manifest']['sha256'] != ref(manifest_file)['sha256']:
        raise ValueError('Placement stream manifest differs from constructed library')
    raw_file = library/'export/common.gds'
    if ref(raw_file)['sha256'] != manifest['outputs']['commonGds']['sha256']:
        raise ValueError('Input stream digest mismatch')
    data = raw_file.read_bytes()
    header, cells, grid, _ = parse(data)
    origins = {}
    evidence = {}
    for c in manifest['selection']['cells']:
        name = c['masterName']
        binding = c['evidence']['lefEvidence']
        writer = load(binding)
        if (name not in cells or name in origins or writer['topcell'] != name
                or writer['gdsSha256'] != c['gds']['sha256'] or writer['lefSha256'] != c['lef']['sha256']):
            raise ValueError('Unbound LEF frame for '+name)
        origin = [v*Decimal(str(writer['dbuUm']))/grid for v in writer['boundaryDbu'][:2]]
        if len(origin)!=2 or any(v != int(v) for v in origin):
            raise ValueError('Placement origin is off grid for '+name)
        origins[name] = list(map(int,origin))
        evidence[name] = binding
    if set(origins) != set(manifest['requiredMasters']):
        raise ValueError('Placement frames differ from selected masters')
    moved = {name for name,origin in origins.items() if any(origin)}
    for name,cell in cells.items():
        if moved & references(cell):
            raise ValueError('Placement master is instantiated inside '+name)
    for name in moved:
        dx,dy = origins[name]
        corrected = translated(cells[name],-dx,-dy)
        if translated(corrected,dx,dy) != cells[name]:
            raise ValueError('Placement transform changed master geometry')
        cells[name] = corrected
    output = b''.join([*header,*cells.values(),data[-4:]])
    with TemporaryDirectory(dir=library) as tmp:
        stage = Path(tmp)/'placement-stream'
        stage.mkdir()
        (stage/'common.gds').write_bytes(output)
        audit = stage/'pin-windows.json'
        admission = library.parent/'latch-admission.json'
        window_profile = receipt.get('pointId') and admission.is_file() and read(admission).get('dualPublications')
        checker = 'm02_stream_pin_windows.py' if window_profile else 'm02_stream_lef_ports.py'
        command = ['klayout','-b','-r',str(Path(__file__).with_name(checker)),
                   '-rd','directory='+str(library),'-rd','placed_stream='+str(stage/'common.gds'),
                   '-rd','output_report='+str(audit)]
        subprocess.run(command, check=True)
        proof = read(audit)
        proof['stream']['path'] = str(destination/'common.gds')
        audit.write_text(json.dumps(proof,indent=2)+'\n')
        result = dict(source=ref(raw_file),manifest=ref(manifest_file),gridUm=str(grid),
                      originDbu=origins,lefEvidence=evidence,stream=proof['stream'],
                      coverage=dict(path=str(destination/audit.name),sha256=ref(audit)['sha256']))
        (stage/'receipt.json').write_text(json.dumps(result,indent=2)+'\n')
        try:
            stage.rename(destination)
        except OSError:
            if not destination.is_dir() or any((destination/p.name).read_bytes()!=p.read_bytes() for p in stage.iterdir()):
                raise
    return result
