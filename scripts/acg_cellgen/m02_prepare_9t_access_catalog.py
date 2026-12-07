"""Build an isolated v5-derived catalog from the measured 9T envelope-v6 inverter."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

CATALOG_HASH = '8e1cb3fc80231ffe417549b6e7a17a35f3e196ffceda6f1292d802cfafa5d945'
COMPARISON_HASH = 'e97ac4e92d26438c32599fbbbecae71e125e911d86373ad7ae29d819d3b80b27'


def reference(path):
    path = Path(path).resolve(strict=True)
    return {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def verified(item):
    path = Path(item['path'])
    if reference(path)['sha256'] != item['sha256']:
        raise ValueError(f'Changed input: {path}')
    return path


def read(item):
    return json.loads(verified(item).read_bytes())


def save(path, data):
    content = (json.dumps(data, indent=2) + '\n').encode()
    try:
        with path.open('xb') as stream:
            stream.write(content)
    except FileExistsError:
        if path.read_bytes() != content:
            raise ValueError(f'Output already contains different data: {path}')
    return reference(path)


def prepare(catalog_path, source, out):
    catalog_ref = {'path': str(catalog_path), 'sha256': CATALOG_HASH}
    catalog = read(catalog_ref)
    comparison_ref = {'path': str(source / 'verified-comparison-receipt.json'), 'sha256': COMPARISON_HASH}
    comparison = read(comparison_ref)
    build_ref = {'path': str(source / 'build-identity.json'), 'sha256': comparison['files']['build-identity.json']}
    build = read(build_ref)
    binary = verified({'path': str(source / 'build/bin/autocell'), 'sha256': build['binarySha256']})
    entry = next(entry for entry in catalog['entries'] if entry['tracks'] == 9)
    cfg = read(entry['config'])
    native = read(cfg['nativeProfile'])
    gen = native['generation']
    allowed, base, rules = [], None, None
    for case in comparison['cases']:
        result = case['result']
        if result['exitCode'] != 0 or result['timedOut'] or not case['independentPvReceipt']:
            continue
        for artifact in read(case['independentPvReceipt'])['inputsAndEvidence']:
            verified(artifact)
        case_path = source / case['case']
        config = json.loads((case_path / 'config.json').read_bytes())
        access = config.pop('experimental_sky130_access')
        pair = [access['count'], access['phase']]
        rule_ref = reference(case_path / 'rules.json')
        if pair != [result['count'], result['phase']] or reference(case_path / 'reference.sp')['sha256'] != gen['netlist']['sha256']:
            raise ValueError('Cell or access configuration differs from archived run')
        if base is not None and (config != base or rule_ref['sha256'] != rules['sha256']):
            raise ValueError('Shared native configuration differs between measured cases')
        base, rules = config, rule_ref
        allowed.append(pair)
    if sorted(allowed) != [[1, 0], [1, 1], [2, 1]]:
        raise ValueError('Expected three independently checked access configurations')
    storage = cfg['containerStorage']
    podman = ['/usr/bin/podman', '--root', storage['graphRoot'], '--runroot', storage['runRoot']]
    env = dict(os.environ, XDG_RUNTIME_DIR=storage['xdgRuntimeDir'])
    def run(*args):
        return subprocess.check_output([*podman, *args], env=env, text=True, timeout=120)
    base_image = 'sha256:' + cfg['imageId']
    actual = json.loads(run('image', 'inspect', base_image))[0]
    if actual['Digest'] != 'sha256:' + cfg['imageDigest']:
        raise ValueError('Source image digest changed')
    out.mkdir(parents=True, exist_ok=True)
    # An immutable base and a single reviewed executable; building requires no network.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copy2(binary, root / 'autocell')
        verified({'path': str(root / 'autocell'), 'sha256': build['binarySha256']})
        (root / 'Containerfile').write_text(f"FROM {cfg['imageId']}\nCOPY autocell /opt/acg/bin/autocell\n")
        run('build', '--timestamp', '0', '--network', 'none', '--pull=never', '--iidfile', str(root / 'iid'), tmp)
        image = (root / 'iid').read_text().strip()
    inspection = json.loads(run('image', 'inspect', image))
    check = run('run', '--rm', '--read-only', '--network=none', '--memory=256m', '--pids-limit=32',
                '--entrypoint', '/usr/bin/sha256sum', image, '/opt/acg/bin/autocell')
    if check.split()[0] != build['binarySha256']:
        raise ValueError('Image executable differs from the checked binary')
    cfg.update(imageId=inspection[0]['Id'], imageDigest=inspection[0]['Digest'].removeprefix('sha256:'))
    cfg['imageInspection'] = save(out / 'image-inspection.json', inspection)
    cfg['imageContent']['autocell']['sha256'] = build['binarySha256']
    gen.update(config=save(out / 'generation-config.json', base), rules=rules, nativeAccessSource=build_ref)
    gen['nativeAccessProfile'] = save(out / 'access-profile.json', dict(schemaVersion='acg.native-access-profile.v1',
        cellName='sky130_inverter', heightTracks=9, imageDigest=cfg['imageDigest'], sourceSha256=build_ref['sha256'],
        allowed=sorted(allowed), implementation='envelope-v6', shapeMode='envelope'))
    cfg['nativeProfile'] = save(out / 'native-profile.json', native)
    entry['config'] = save(out / 'diagnostic-config.json', cfg)
    return save(out / 'single-height-catalog.json', dict(schemaVersion='acg.experimental-single-height.v1',
        scope='research-diagnostic-only', entries=[entry]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ['catalog', 'source', 'output']:
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.catalog.resolve(), args.source.resolve(), args.output.resolve())))
