#!/usr/bin/env python3
"""Build the LATCH_N producer request from real prior-session measurement artifacts.

This script only records explicit path+sha256 references (no numbers are invented); the
latch producer authenticates them again and assembles the scoped Liberty from them.
"""
import hashlib
import json
from pathlib import Path

ROOT = Path('/home/duhaochen/dtco-m2-inputs')
B = ROOT / 'latch-pex-cut-aware-v1'
OUT = Path('/home/duhaochen/website-trial-v1/evidence/acg-m02-latch-producer-v1/request.json')
EVIDENCE = Path('/home/duhaochen/AI-Core-Workshop/evidence')
REPO = Path('/home/duhaochen/website-trial-v1')
V5 = Path('/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5')


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def ref(path) -> dict:
    path = Path(path)
    if not path.is_file():
        raise SystemExit(f'missing source: {path}')
    return {'path': str(path), 'sha256': sha(path)}


contract = json.loads((B / 'latch-capacitance-assembly-v2' / 'request.json').read_text())['contract']
request = {
    'schemaVersion': 'acg.latch-producer-request.v1',
    'cellName': 'research_hierarchical_latch',
    'charCategory': 'transparent-latch',
    'function': 'LATCH_N',
    'contract': contract,
    'capacitanceRequest': ref(B / 'latch-capacitance-assembly-v2' / 'request.json'),
    'capacitanceResult': ref(B / 'latch-capacitance-assembly-v2' / 'result.json'),
    'timing': ref(B / 'timing-only-actual-v3' / 'result.json'),
    'constraints': {},
    'testedHighPulse': ref(B / 'high-pulse-censored-repeat-actual-v1' / 'result.json'),
    'leakage': {},
    'netlist': ref(EVIDENCE / 'acg-bounded-row-latch-cut-aware-independent-pv-v1/run/sky130_lvs/reference.sp'),
    'gds': ref(EVIDENCE / 'acg-latch-source-frame-v1/normalized.gds'),
    'lef': ref(EVIDENCE / 'acg-latch-composite-lef-v1/candidate.lef'),
    'pex': ref(B / 'output/extracted.rc.spice'),
    'extractionEvidence': ref(B / 'output/extraction-evidence.json'),
    'extractedNetlist': ref(B / 'output/extracted.rc.spice'),
}
for key, folder in [('setup_D_rise', 'latch-constraint-continuation-actual-v1'),
                    ('setup_D_fall', 'setup-fall-joint-continuation-v2'),
                    ('hold_D_rise', 'hold-rise-joint-actual-v1'),
                    ('hold_D_fall', 'hold-fall-joint-actual-v1'),
                    ('pulse_G_low', 'low-pulse-postcapture-actual-v1')]:
    request['constraints'][key] = ref(B / folder / 'result.json')
for state, folder in [('G0D1Q1', 'latch-leakage-remaining61ns-output-v1'),
                      ('G1D0Q0', 'latch-leakage-g1d0q0-401ns-output-v2'),
                      ('G1D0Q1', 'latch-leakage-remaining-401ns-output-v1/G1D0Q1'),
                      ('G1D1Q0', 'latch-leakage-remaining-401ns-output-v1/G1D1Q0'),
                      ('G1D1Q1', 'latch-leakage-remaining-401ns-output-v1/G1D1Q1')]:
    folder_path = ROOT / folder
    request['leakage'][state] = {
        'report': ref(folder_path / 'report.json'),
        'direct': ref(folder_path / (state + '-direct/case.json')),
        'independent': ref(folder_path / (state + '-libcharx/case.json')),
    }
fine = ROOT / 'latch-leakage-fine-continuation-output-v1'
request['leakage']['G0D0Q0'] = {
    'report': ref(fine / 'report.json'),
    'direct': ref(ROOT / 'latch-leakage-pilot-v3-window/case-01/case.json'),
    'independent': ref(fine / 'fine/case.json'),
    'artifactReports': [ref(fine / 'report.json'), ref(ROOT / 'latch-leakage-pilot-v3-window/report.json')],
}
lef = EVIDENCE / 'acg-latch-composite-lef-v1/candidate.lef'
import re
macro = re.search(r'MACRO research_hierarchical_latch\s+(.*?)END research_hierarchical_latch', lef.read_text(), re.S).group(1)
size = re.search(r'SIZE\s+([\d.]+)\s+BY\s+([\d.]+)', macro)
request['areaUm2'] = float(size.group(1)) * float(size.group(2))
request['areaEvidence'] = ref(lef)
request['producer'] = {
    'path': str(REPO / 'scripts/acg_cellgen/latch_producer.py'),
    'sha256': sha(REPO / 'scripts/acg_cellgen/latch_producer.py'),
}
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(request, indent=2, sort_keys=True) + '\n')
print(json.dumps({'request': ref(OUT)}, sort_keys=True))
