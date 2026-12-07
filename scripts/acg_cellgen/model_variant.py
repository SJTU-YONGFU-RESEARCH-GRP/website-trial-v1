#!/usr/bin/env python3
"""Create a verified, isolated SKY130 teaching-closure nominal NFET vth0 variant."""
import argparse
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile

TARGET = 'libs.ref/sky130_fd_pr/spice/sky130_fd_pr__nfet_01v8__tt.pm3.spice'
ENTRY = 'sky130-tt-teaching-cells.spice'
MODEL = re.compile(r'^\s*\.model\s+(sky130_fd_pr__nfet_01v8__model\.(\d+))\s+nmos\s*$', re.I)
DECL = re.compile(r'\bvth0\s*=', re.I)
VALUE = re.compile(r'(\bvth0\s*=\s*\{\s*)([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)(\s*\+\s*MC_MM_SWITCH\*AGAUSS\(0,1\.0,1\)\*\(sky130_fd_pr__nfet_01v8__vth0_slope1?/sqrt\(l\*w\*mult\)\)\s*\})', re.I)
INCLUDE = re.compile(r'^\s*\.include\s+["\']([^"\']+)["\']\s*(?:\$.*)?$', re.I)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def safe_name(name):
    p = PurePosixPath(name)
    if not name or p.is_absolute() or any(x in ('..', '.') for x in name.split('/')) or '\\' in name:
        raise ValueError(f'unsafe inventory path: {name}')
    return p


def rewrite_models(data, scale):
    text = data.decode('ascii')
    lines = text.splitlines(keepends=True)
    starts = [(i, MODEL.fullmatch(line.rstrip('\r\n'))) for i, line in enumerate(lines) if re.match(r'^\s*\.model\b', line, re.I)]
    if len(starts) != 180 or any(m is None for _, m in starts):
        raise ValueError('expected exactly 180 selected NFET model bins')
    if {int(m.group(2)) for _, m in starts} != set(range(180)):
        raise ValueError('missing or duplicate bin identity')
    patches = []
    for n, (start, match) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(lines)
        block = ''.join(lines[start:end])
        if len(DECL.findall(block)) != 1 or not re.search(r'\blevel\s*=\s*54\b', block, re.I):
            raise ValueError(f'ambiguous vth0 or non-BSIM4 bin {match.group(1)}')
        selected = [(i, VALUE.search(lines[i])) for i in range(start, end) if DECL.search(lines[i])]
        if len(selected) != 1 or selected[0][1] is None:
            raise ValueError(f'unsupported vth0 expression in {match.group(1)}')
        i, value = selected[0]
        before = lines[i]
        old = value.group(2)
        new = old if scale == 1 else format(Decimal(old) * scale, 'f')
        lines[i] = before[:value.start(2)] + new + before[value.end(2):]
        patches.append({'model': match.group(1), 'line': i + 1, 'sourceValue': old, 'outputValue': new,
                        'sourceLineSha256': sha(before.encode('ascii')), 'outputLineSha256': sha(lines[i].encode('ascii'))})
    return ''.join(lines).encode('ascii'), patches


def create(source, inventory, inventory_sha256, scale_text, output):
    source, inventory, output = Path(source), Path(inventory), Path(output)
    try:
        scale = Decimal(scale_text)
    except InvalidOperation as exc:
        raise ValueError('invalid scale') from exc
    if not scale.is_finite() or not Decimal('.95') <= scale <= Decimal('1.05'):
        raise ValueError('scale must be finite and within [0.95, 1.05]')
    if source.is_symlink() or not source.is_dir() or output.exists() or output.is_symlink():
        raise ValueError('source must be a directory and output must not exist')
    root = source.resolve(strict=True)
    destination = output.parent.resolve() / output.name
    if root == destination or root in destination.parents:
        raise ValueError('output cannot be inside source')
    raw = inventory.read_bytes()
    if sha(raw) != inventory_sha256.lower() or not re.fullmatch(r'[0-9a-f]{64}', inventory_sha256.lower()):
        raise ValueError('inventory SHA-256 mismatch')
    inv = json.loads(raw)
    if inv.get('schemaVersion') != 'dtco.model-closure.inventory.v1':
        raise ValueError('unsupported inventory')
    files = {}
    for item in inv['files']:
        name = str(safe_name(item['path']))
        if name in files or not re.fullmatch(r'[0-9a-f]{64}', item['sha256']):
            raise ValueError('duplicate path or malformed hash')
        current = root
        for component in PurePosixPath(name).parts:
            current = current / component
            if current.is_symlink():
                raise ValueError('symlink in source closure')
        data = current.read_bytes()
        if sha(data) != item['sha256']:
            raise ValueError(f'source hash mismatch: {name}')
        files[name] = data
    if TARGET not in files or ENTRY not in files:
        raise ValueError('required models missing')
    actual = set()
    for base, dirs, names in os.walk(root, followlinks=False):
        for name in dirs + names:
            path = Path(base) / name
            if path.is_symlink():
                raise ValueError('symlink in source closure')
        actual.update((Path(base) / name).relative_to(root).as_posix() for name in names)
    if actual != set(files):
        raise ValueError('source closure contains unlisted files')
    for name, data in files.items():
        for line in data.decode('ascii').splitlines():
            if re.match(r'^\s*\.include\b', line, re.I):
                m = INCLUDE.fullmatch(line)
                if not m or str(safe_name(m.group(1))) not in files:
                    raise ValueError(f'unsupported or missing include in {name}')
            if re.match(r'^\s*\.lib\b', line, re.I) and not re.fullmatch(r'\s*\.lib\s+[A-Za-z_][A-Za-z0-9_]*\s*', line, re.I):
                raise ValueError('external .lib directives are unsupported')
    rewritten, patches = rewrite_models(files[TARGET], scale)
    outputs = dict(files)
    outputs[TARGET] = rewritten
    records = [{'path': name, 'sourceSha256': sha(files[name]), 'sha256': sha(outputs[name])} for name in sorted(files)]
    digest = sha(json.dumps(records, sort_keys=True, separators=(',', ':')).encode())
    manifest = {'schemaVersion': 'acg.sky130.nfet-vth0-variant.v1', 'sourceInventorySha256': sha(raw),
                'writerSha256': sha(Path(__file__).read_bytes()), 'scale': str(scale),
                'parameter': 'nominal BSIM4 vth0', 'scope': 'sky130_fd_pr__nfet_01v8__model.* nmos',
                'mismatchExpressionUnchanged': True, 'binCount': len(patches), 'patches': patches,
                'files': records, 'closureSha256': digest, 'requiresLibertyRecharacterization': scale != 1}
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix='.model-variant-', dir=destination.parent))
    try:
        for name, data in outputs.items():
            path = tmp / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (tmp / 'variant-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        os.rename(tmp, destination)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('source', 'inventory', 'inventory-sha256', 'scale', 'output'):
        parser.add_argument('--' + name, required=True)
    args = parser.parse_args()
    manifest = create(args.source, args.inventory, args.inventory_sha256, args.scale, args.output)
    print(json.dumps({'closureSha256': manifest['closureSha256'], 'bins': manifest['binCount']}))


if __name__ == '__main__':
    main()
