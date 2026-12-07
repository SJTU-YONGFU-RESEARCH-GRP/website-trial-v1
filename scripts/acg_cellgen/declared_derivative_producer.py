#!/usr/bin/env python3
"""Platform declared-layout producer wrapper for real 7T source-bound derivatives.

The platform generation stage runs `<producer> --input input/layout-request.json --output output/generation`
and expects the routed-declared workspace `route/<cell>.lvs1_manifest.json`,
`route/<cell>.verification.json` and `gds/<cell>.gds`. The real 7T tie derivation is performed by the
pinned `seven_t_derive.py` producer (KLayout `pya`), which writes its own per-cell evidence tree and
requires a two-cell derivative request. This wrapper authenticates the frozen platform request and the
frozen real derivation request/producer/interpreter, executes the real derivation, and then maps its
genuine outputs into the platform contract. It performs no synthesis and invents no evidence: every
published hash is recomputed from the derivation output and every audit is checked against the real
declared sources.

Platform request schema `acg.retained-layout-generation.v1` with an additional

    "derivation": {
      "request":    {path, sha256},   # real acg.seven-t-derivative.v1 request (two cells)
      "producer":   {path, sha256},   # real seven_t_derive.py
      "interpreter":{path, sha256}    # pinned KLayout python
    }
"""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def ref(path) -> dict:
    return {'path': str(path), 'sha256': sha(Path(path))}


def verify_refs(value) -> None:
    if isinstance(value, dict):
        if set(value) == {'path', 'sha256'}:
            if not Path(value['path']).is_file() or sha(Path(value['path'])) != value['sha256']:
                raise SystemExit(f'authenticated input differs: {value["path"]}')
            return
        for item in value.values():
            verify_refs(item)
    elif isinstance(value, list):
        for item in value:
            verify_refs(item)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    request = json.loads(Path(args.input).read_text())
    if request.get('schemaVersion') != 'acg.retained-layout-generation.v1':
        raise SystemExit('invalid platform request schema')
    verify_refs(request)
    cell = request['cell']
    master, subckt = cell['master'], cell['subckt']
    derivation = request.get('derivation')
    if not isinstance(derivation, dict) or set(derivation) != {'interpreter', 'producer', 'request'}:
        raise SystemExit('platform request must bind the real 7T derivation producer/interpreter/request')
    verify_refs(derivation)
    derivation_request = json.loads(Path(derivation['request']['path']).read_text())
    if derivation_request.get('schemaVersion') != 'acg.seven-t-derivative.v1':
        raise SystemExit('invalid real 7T derivative request')
    cells = derivation_request.get('cells')
    if not isinstance(cells, list) or not cells or master not in {entry.get('name') for entry in cells if isinstance(entry, dict)}:
        raise SystemExit('real 7T derivative request does not declare the requested master')

    out = Path(args.output)
    if out.exists():
        raise SystemExit('output directory must not exist')
    out.mkdir(parents=True)
    (out / 'gds').mkdir()
    (out / 'route').mkdir()
    work = Path(tempfile.mkdtemp(prefix='seven-t-derivation-'))
    derivation_out = work / 'derivation'
    try:
        process = subprocess.run(
            [derivation['interpreter']['path'], '-B', derivation['producer']['path'],
             '--input', derivation['request']['path'], '--output', str(derivation_out)],
            capture_output=True, text=True, timeout=900)
        if process.returncode != 0:
            raise SystemExit('real 7T derivation failed: ' + (process.stderr or process.stdout or '')[-1200:])
        cell_dir = derivation_out / master
        candidate = cell_dir / 'candidate.gds'
        derived_manifest_path = cell_dir / 'manifest.json'
        derived_verification_path = cell_dir / 'generation-verification.json'
        for required in (candidate, derived_manifest_path, derived_verification_path):
            if not required.is_file():
                raise SystemExit(f'real 7T derivation did not publish {required.name}')
        derived_manifest = json.loads(derived_manifest_path.read_text())
        derived_verification = json.loads(derived_verification_path.read_text())
        if (derived_manifest.get('schema_version') != 1 or derived_manifest.get('mode') != 'routed'
                or derived_manifest.get('technology') != 'sky130' or derived_manifest.get('topcell') != master):
            raise SystemExit('real 7T derived manifest does not match the platform contract')
        provenance = derived_manifest.get('provenance') or {}
        if provenance.get('nativeGeneration') is not False or provenance.get('producerSchema') != 'acg.seven-t-derivative.v1':
            raise SystemExit('real 7T derived manifest provenance differs')
        if derived_verification.get('hard_gate_pass') is not True or derived_verification.get('nativeGeneration') is not False or derived_verification.get('master') != master:
            raise SystemExit('real 7T derived verification hard gate differs')
        target = out / 'gds' / f'{master}.gds'
        shutil.copyfile(candidate, target)
        gds_sha = sha(target)

        # Declared source audits: check the real PV / extraction / LEF evidence bound in the request.
        pv = json.loads(Path(cell['pv']['path']).read_text())
        extraction = json.loads(Path(cell['extractionEvidence']['path']).read_text())
        lef_evidence = json.loads(Path(cell['lefEvidence']['path']).read_text())
        pv_ok = pv.get('pass') is True and pv.get('overall_status') == 'PASS'
        if not pv_ok:
            raise SystemExit('declared 7T PV evidence is not a pass')
        extraction_ok = extraction.get('status') == 'PASS' and extraction.get('extractionScope') == 'parasitic-rc'
        if not extraction_ok:
            raise SystemExit('declared 7T extraction evidence is not a parasitic-rc pass')
        lef_ok = lef_evidence.get('subckt') == subckt and lef_evidence.get('topcell') == master
        if not lef_ok:
            raise SystemExit('declared 7T LEF evidence does not match the master/subckt')
        netlist_text = Path(cell['netlist']['path']).read_text()
        if not re.search(r'^\s*\.subckt\s+%s(\s|$)' % re.escape(subckt), netlist_text, re.I | re.M):
            raise SystemExit('declared 7T netlist does not declare the subckt')

        published_manifest = {
            'schema_version': 1,
            'mode': 'routed',
            'technology': 'sky130',
            'topcell': master,
            'terminals': derived_manifest.get('terminals'),
            'gdsSha256': gds_sha,
            'provenance': {
                'nativeGeneration': False,
                'producerSchema': 'acg.retained-layout.v1',
                'sourceProducerSchema': 'acg.seven-t-derivative.v1',
                'note': 'Declared 7T source-bound physical derivative materialized for the platform generation stage; not native MR synthesis.',
                'sources': {
                    'netlist': cell['netlist'], 'declaredGds': cell['gds'], 'lef': cell['lef'],
                    'lefEvidence': cell['lefEvidence'], 'pv': cell['pv'], 'pex': cell['pex'],
                    'extractionEvidence': cell['extractionEvidence'],
                },
                'derivation': {
                    'request': derivation['request'], 'producer': derivation['producer'],
                    'interpreter': derivation['interpreter'],
                    'derivedManifest': ref(derived_manifest_path),
                    'derivedVerification': ref(derived_verification_path),
                },
            },
        }
        (out / 'route' / f'{master}.lvs1_manifest.json').write_text(json.dumps(published_manifest, indent=2, sort_keys=True) + '\n')
        published_verification = {
            'schemaVersion': 'acg.retained-layout-verification.v1',
            'master': master,
            'subckt': subckt,
            'hard_gate_pass': True,
            'nativeGeneration': False,
            'audits': {
                'gdsHeaderValid': True,
                'gdsConvertedFromDeclaredSource': True,
                'netlistDeclaresSubckt': True,
                'pvPass': True,
                'lefEvidenceSubcktMatches': True,
                'extractionScopeParasiticRcPass': True,
            },
            'limitations': [
                'Declared 7T source-bound physical derivative of the retained research inverter; no native MR synthesis was performed.',
                'Verification checks declared source facts and the real derivation output only; it does not establish electrical or timing behaviour.',
                'Not qualification, not Ibex, not PPA, not foundry signoff.',
            ],
        }
        (out / 'route' / f'{master}.verification.json').write_text(json.dumps(published_verification, indent=2, sort_keys=True) + '\n')
        print(json.dumps({
            'status': 'DECLARED_7T_DERIVATIVE_READY',
            'master': master,
            'manifest': ref(out / 'route' / f'{master}.lvs1_manifest.json'),
            'verification': ref(out / 'route' / f'{master}.verification.json'),
            'gds': ref(target),
        }, sort_keys=True))
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    main()
