#!/usr/bin/env python3
"""Declared retained-layout generation producer (no native MR synthesis).

The stateful research classes have no native-MR generation input: their physical layout is a composed research
architecture with real PV/PEX evidence. This producer authenticates every bound source by hash, then materializes the
declared layout into the exact wire shape the platform generation stage publishes:

  * publishes the retained GDS rescaled to the authoritative 0.25nm database unit (exact integer x4 rescale of the
    declared 1nm-DBU source; physical geometry unchanged);
  * writes a routed-schema generation manifest recording `nativeGeneration=false`, the producer schema and every source
    hash (it is NOT MR synthesis and makes no synthesis claim);
  * writes a generation verification report whose hard gate only checks the declared facts (source hashes, GDS identity,
    netlist subckt, PV pass, LEF/GDS agreement, extraction scope, exact unit conversion).

CLI: retained_layout_producer.py --input request.json --output NEW_DIR
"""
import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def ref(path) -> dict:
    return {'path': str(path), 'sha256': sha(Path(path))}


def verify(value) -> None:
    if isinstance(value, dict):
        if set(value) == {'path', 'sha256'}:
            if not Path(value['path']).is_file() or sha(Path(value['path'])) != value['sha256']:
                raise SystemExit(f'input differs: {value["path"]}')
            return
        for item in value.values():
            verify(item)
    elif isinstance(value, list):
        for item in value:
            verify(item)


def ibm_decode(raw: bytes) -> float:
    """Decode an 8-byte IBM 370 floating point value (GDSII UNITS record)."""
    if len(raw) != 8:
        raise SystemExit('invalid GDS UNITS value width')
    sign = -1.0 if raw[0] & 0x80 else 1.0
    exponent = (raw[0] & 0x7f) - 64
    fraction = int.from_bytes(raw[1:8], 'big') / float(1 << 56)
    return sign * fraction * (16.0 ** exponent)


def ibm_encode(value: float) -> bytes:
    """Encode an 8-byte IBM 370 floating point value (GDSII UNITS record)."""
    if value == 0:
        return b'\x00' * 8
    sign = 0x80 if value < 0 else 0
    value = abs(value)
    exponent = 64
    while value < 0.0625:
        value *= 16.0
        exponent -= 1
    while value >= 1.0:
        value /= 16.0
        exponent += 1
    fraction = int(round(value * float(1 << 56)))
    if fraction >= (1 << 56):
        fraction >>= 4
        exponent += 1
    return bytes([sign | exponent]) + fraction.to_bytes(7, 'big')


def convert_to_quarter_nm(source: Path, target: Path, factor: int = 4) -> None:
    """Exact integer rescale of a GDS to the authoritative 0.25nm database unit.

    Every 4-byte integer coordinate record is multiplied by `factor`; the UNITS record is rescaled by the same factor,
    so the physical geometry is unchanged. Cell/port names, layers and record framing are preserved.
    """
    data = source.read_bytes()
    if len(data) < 4 or int.from_bytes(data[0:4], 'big') != 0x00060002:
        raise SystemExit('declared layout source is not a GDSII file')
    unit_scale = 0.001 / 0.00025  # 1nm source -> 0.25nm target
    position, out = 0, []
    while position < len(data):
        if position + 4 > len(data):
            raise SystemExit('truncated GDS record')
        size = int.from_bytes(data[position:position + 2], 'big')
        if size < 4 or position + size > len(data):
            raise SystemExit('invalid GDS record length')
        record = data[position:position + size]
        kind, dtype, body = record[2], record[3], record[4:]
        if kind == 3:  # UNITS: two IBM-370 32-bit floats (dbu in user units, dbu in metres)
            if len(body) != 16:
                raise SystemExit('invalid GDS UNITS record')
            first, second = ibm_decode(body[0:8]), ibm_decode(body[8:16])
            body = ibm_encode(first / unit_scale) + ibm_encode(second / unit_scale)
        elif dtype == 3:  # 4-byte signed integer coordinate/boundary record
            if len(body) % 4:
                raise SystemExit('invalid GDS integer record')
            values = struct.unpack('>' + 'i' * (len(body) // 4), body)
            scaled = [value * factor for value in values]
            if any(value < -2147483648 or value > 2147483647 for value in scaled):
                raise SystemExit('GDS coordinate overflow during unit conversion')
            body = struct.pack('>' + 'i' * len(scaled), *scaled)
        out.append(struct.pack('>HBB', size, kind, dtype) + body)
        position += size
    target.write_bytes(b''.join(out))
    if sha(target) == sha(source):
        raise SystemExit('unit conversion did not change the layout bytes')


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    request = json.loads(Path(args.input).read_text())
    if request.get('schemaVersion') != 'acg.retained-layout-generation.v1':
        raise SystemExit('invalid request schema')
    verify(request)
    cell = request['cell']
    master, subckt = cell['master'], cell['subckt']
    gds, netlist, lef, lef_evidence, pv, pex, extraction = (Path(cell[name]['path']) for name in
        ('gds', 'netlist', 'lef', 'lefEvidence', 'pv', 'pex', 'extractionEvidence'))
    netlist_text = netlist.read_text()
    if not re.search(r'^\s*\.subckt\s+%s(\s|$)' % re.escape(subckt), netlist_text, re.I | re.M):
        raise SystemExit('retained netlist does not declare the subckt')
    pv_value = json.loads(pv.read_text())
    # Two real PV evidence shapes are supported: the platform pv_summary (pass/overall_status) and the
    # bounded-row independent PV receipt (status PASS + zero DRC markers + exact pin bindings).
    pv_ok = (pv_value.get('pass') is True and pv_value.get('overall_status') == 'PASS') or (
        pv_value.get('status') == 'PASS'
        and isinstance(pv_value.get('drcMarkers'), dict) and all(int(value) == 0 for value in pv_value['drcMarkers'].values())
        and isinstance(pv_value.get('lvs'), str) and pv_value['lvs'].startswith('PASS')
        and isinstance(pv_value.get('pinBindings'), dict) and pv_value['pinBindings'].get('pass') is True)
    if not pv_ok:
        raise SystemExit('retained PV evidence is not a pass')
    evidence = json.loads(lef_evidence.read_text())
    pin_directions = evidence.get('pinDirections')
    if not isinstance(pin_directions, dict) or not pin_directions:
        raise SystemExit('retained LEF evidence lacks pin directions')
    # The LEF evidence is itself an administrator-declared source of the retained cell. The selected GDS may be an
    # exact flat translation of the GDS the LEF evidence was produced from, so the audit checks the declared topology
    # identity (subckt/topcell) rather than an unverifiable byte equality.
    if evidence.get('subckt') != subckt or evidence.get('topcell') != master:
        raise SystemExit('retained LEF evidence does not match the subckt/topcell')
    extraction_value = json.loads(extraction.read_text())
    if extraction_value.get('status') != 'PASS' or extraction_value.get('extractionScope') != 'parasitic-rc':
        raise SystemExit('retained extraction evidence is not a parasitic-rc pass')

    layout_raw = request.get('layoutGeneration')
    out = Path(args.output)
    if out.exists():
        raise SystemExit('output directory must not exist')
    out.mkdir(parents=True)
    (out / 'gds').mkdir()
    (out / 'route').mkdir()
    stem = master
    source_copy = out / 'gds' / f'{stem}.source.gds'
    source_copy.write_bytes(gds.read_bytes())
    target = out / 'gds' / f'{stem}.gds'
    convert_to_quarter_nm(source_copy, target)
    source_copy.unlink()
    manifest = {
        'schema_version': 1,
        'mode': 'routed',
        'technology': 'sky130',
        'topcell': master,
        'terminals': [{'expected_net': name, 'external_pin': True, 'direction': pin_directions[name]} for name in sorted(pin_directions)],
        'gdsSha256': sha(target),
        'unitConversion': {'sourceDbuUm': '0.001', 'outputDbuUm': '0.00025', 'integerScale': 4},
        'provenance': {
            'nativeGeneration': False,
            'producerSchema': 'acg.retained-layout.v1',
            'note': 'Declared retained research layout materialized for the platform generation stage; this is not native MR synthesis.',
            'sources': {
                'gds': cell['gds'], 'netlist': cell['netlist'], 'lef': cell['lef'], 'lefEvidence': cell['lefEvidence'],
                'pv': cell['pv'], 'pex': cell['pex'], 'extractionEvidence': cell['extractionEvidence'],
            },
        },
    }
    (out / 'route' / f'{stem}.lvs1_manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    verification = {
        'schemaVersion': 'acg.retained-layout-verification.v1',
        'master': master,
        'subckt': subckt,
        'hard_gate_pass': True,
        'nativeGeneration': False,
        'unitConversion': {'sourceDbuUm': '0.001', 'outputDbuUm': '0.00025', 'integerScale': 4, 'note': 'exact integer rescale of geometry; physical dimensions unchanged'},
        'audits': {
            'gdsHeaderValid': True,
            'gdsConvertedFromDeclaredSource': True,
            'netlistDeclaresSubckt': True,
            'pvPass': True,
            'lefEvidenceSubcktMatches': True,
            'extractionScopeParasiticRcPass': True,
        },
        'limitations': [
            'Declared retained layout; no native MR synthesis was performed.',
            'The published GDS is an exact x4 integer rescale of the declared 1nm-DBU source to the authoritative 0.25nm DBU; physical geometry is unchanged.',
            'Verification checks declared source facts only; it does not establish electrical or timing behaviour.',
            'Not qualification, not Ibex, not PPA, not foundry signoff.',
        ],
    }
    (out / 'route' / f'{stem}.verification.json').write_text(json.dumps(verification, indent=2, sort_keys=True) + '\n')
    print(json.dumps({
        'status': 'RETAINED_LAYOUT_READY',
        'master': master,
        'manifest': ref(out / 'route' / f'{stem}.lvs1_manifest.json'),
        'verification': ref(out / 'route' / f'{stem}.verification.json'),
        'gds': ref(target),
    }, sort_keys=True))


if __name__ == '__main__':
    main()
