"""Mandatory daily research-INV GDS -> LEF parity regression (not PV/signoff).

Run with KLayout 0.30.5: klayout -b -r scripts/acg_cellgen/ci_lef_golden.py
-rd outputDirectory=/absolute/new-output-directory
Only repository fixtures are used; missing inputs or runtime are failures.
"""
import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXPECTED = {
    'fixtures/sky130_9t_inv_open_pdk/cell.gds': '2489efdd5a14e109abaad3a16bd6345cae519345235a1e7432b614e2bb35ca33',
    'fixtures/sky130_9t_inv_open_pdk/manifest.json': 'a30d279df61e14afc7549c8b03755cf4760fd06e02832d694a3bf398e5c2039d',
    'fixtures/sky130_9t_inv_open_pdk/netlist.sp': '47a45e7287afe4a09734fba85f046086d8f8e5b82eced6f09c1235d0618d30e1',
    'layer_maps/sky130_research_v2.json': '95a024ee4db1837d1059e4cf9a69776a356f9cc80bd532aa75a8d926b2ac03e0',
}

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_inputs(root):
    for name, expected in EXPECTED.items():
        if sha(root / name) != expected:
            raise ValueError('golden input hash mismatch: ' + name)


def check_size(lef, width, height):
    # SITE has its own SIZE: inspect only the one intended MACRO.
    macros = re.findall(r'^MACRO\s+(\S+)\s*$', lef, re.M)
    if macros != ['sky130_inverter_w1_0']:
        raise ValueError('unexpected golden macro set')
    body = lef.split('MACRO ' + macros[0], 1)[1]
    sizes = re.findall(r'^\s*SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;', body, re.M)
    if len(sizes) != 1 or tuple(map(Decimal, sizes[0])) != (width, height):
        raise ValueError('GDS boundary and LEF SIZE differ')


def run(output):
    import sys
    import pya
    if pya.Application.instance().version() != 'KLayout 0.30.5':
        raise ValueError('requires pinned KLayout 0.30.5')
    verify_inputs(ROOT)
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    fixture = ROOT / 'fixtures/sky130_9t_inv_open_pdk'
    mapping = ROOT / 'layer_maps/sky130_research_v2.json'
    request = dict(gds=str(fixture/'cell.gds'), manifest=str(fixture/'manifest.json'),
                   netlist=str(fixture/'netlist.sp'), subckt='sky130_inverter',
                   layerMap=str(mapping), lef=str(output/'golden.lef'),
                   evidence=str(output/'export.json'), siteWidthNm=30,
                   siteHeightNm=2700, rowCount=1,
                   pins={'A':'INPUT','Y':'OUTPUT','VDD':'POWER','VSS':'GROUND'})
    request_path = output/'request.json'
    request_path.write_text(json.dumps(request, indent=2)+'\n')
    sys.path.insert(0, str(ROOT))
    import lef_writer
    lef_writer.run(str(request_path))
    # Independent fresh GDS read, rather than trusting writer's size metadata.
    layout = pya.Layout(); layout.read(str(fixture/'cell.gds'))
    cell = layout.cell('sky130_inverter_w1_0')
    boundaries = list(cell.shapes(layout.layer(81,12)).each())
    if len(boundaries) != 1 or not boundaries[0].is_box():
        raise ValueError('expected one physical golden boundary rectangle')
    box = boundaries[0].box
    width = Decimal(box.width())*Decimal(str(layout.dbu))
    height = Decimal(box.height())*Decimal(str(layout.dbu))
    if (width,height) != (Decimal('2.4'),Decimal('2.7')):
        raise ValueError('unexpected frozen golden dimensions')
    check_size((output/'golden.lef').read_text(), width, height)
    ev = json.loads((output/'export.json').read_text())
    for field, path in [('gdsSha256',fixture/'cell.gds'),('layerMapSha256',mapping),
                        ('writerSha256',ROOT/'lef_writer.py'),('lefSha256',output/'golden.lef')]:
        if ev[field] != sha(path):
            raise ValueError('export evidence hash mismatch: '+field)
    verify_inputs(ROOT)
    receipt = dict(schemaVersion='acg.ci.golden-inv-parity.v1', status='PASS',
                   scope='Frozen native research INV geometry regression only; no PV, official-library or flow eligibility claim.',
                   runtime=pya.Application.instance().version(),
                   gdsSizeUm=[str(width),str(height)], lefSizeParity=True,
                   layerMap='sky130_research_v2.json',
                   inputSha256=EXPECTED,
                   artifacts={name:sha(output/name) for name in ('request.json','export.json','golden.lef')},
                   scriptSha256=sha(__file__))
    (output/'receipt.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(json.dumps(receipt,indent=2))


if __name__ == '__main__':
    if 'outputDirectory' not in globals():
        raise ValueError('outputDirectory is required')
    run(outputDirectory)
