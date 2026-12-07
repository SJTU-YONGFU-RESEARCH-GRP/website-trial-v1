"""Managed SITE/PG native entrypoint. Authority stays with the platform job.

OpenROAD invokes this with --request and --request-sha256 after -python;
KLayout passes request and request_sha256 globals via -rd. No subprocesses.
"""
import argparse
import hashlib
import json
import os
import stat
import sys
import types
from pathlib import Path


def checked(ref, limit=None):
    if type(ref) is not dict or set(ref) != {'path', 'sha256'}:
        raise ValueError('exact source reference required')
    p = Path(ref['path'])
    if not p.is_absolute() or p.resolve(strict=True) != p:
        raise ValueError('canonical path required')
    if type(ref['sha256']) is not str or len(ref['sha256']) != 64 or any(c not in '0123456789abcdef' for c in ref['sha256']):
        raise ValueError('invalid source hash')
    with p.open('rb') as f:
        a = os.fstat(f.fileno())
        if not stat.S_ISREG(a.st_mode) or (limit is not None and a.st_size > limit):
            raise ValueError('source is not a bounded regular file')
        data = f.read()
        b = os.fstat(f.fileno())
    if (a.st_dev,a.st_ino,a.st_size,a.st_mtime_ns,a.st_ctime_ns) != (b.st_dev,b.st_ino,b.st_size,b.st_mtime_ns,b.st_ctime_ns):
        raise ValueError('source changed while reading')
    if hashlib.sha256(data).hexdigest() != ref['sha256']:
        raise ValueError('source hash mismatch')
    return data


def execute(request_ref):
    raw = checked(request_ref, 2 * 1024 * 1024)
    q = json.loads(raw)
    if type(q) is not dict or set(q) != {'schemaVersion','phase','source','closure','inputs','output'} or q['schemaVersion'] != 'acg.site-pdn-managed-step.v1':
        raise ValueError('invalid managed SITE/PG request')
    if q['phase'] not in ('fixture','measurement') or type(q['closure']) is not list or not q['closure']:
        raise ValueError('invalid phase or source closure')
    if len({x.get('path') for x in q['closure']}) != len(q['closure']) or q['source'] not in q['closure']:
        raise ValueError('ambiguous source closure')
    source = checked(q['source'], 4 * 1024 * 1024)
    for ref in q['closure']:
        checked(ref, 32 * 1024 * 1024)
    output = Path(q['output'])
    if not output.is_absolute() or output.parent.resolve(strict=True) != output.parent or output.exists():
        raise ValueError('new canonical output directory required')
    expected = 'common_site_pdn.py' if q['phase'] == 'fixture' else 'site_pdn_selected_measure_v1.py'
    if Path(q['source']['path']).name != expected:
        raise ValueError('wrong phase source')
    name = '_site_pdn_managed_' + q['phase']
    if name in sys.modules:
        raise ValueError('producer module already loaded')
    mod = types.ModuleType(name)
    mod.__file__ = q['source']['path']
    exec(compile(source, mod.__file__, 'exec'), mod.__dict__)
    if q['phase'] == 'fixture':
        if type(q['inputs']) is not dict or set(q['inputs']) != {'tech','lef','liberty','catalog'}:
            raise ValueError('invalid fixture inputs')
        for ref in q['inputs'].values(): checked(ref)
        args = argparse.Namespace(**{k:v['path'] for k,v in q['inputs'].items()}, output=str(output))
        mod.native_fixture(args)
        for ref in q['inputs'].values(): checked(ref)
        target = output / 'report.json'
    else:
        if type(q['inputs']) is not dict or set(q['inputs']) != {'request'}:
            raise ValueError('invalid measurement inputs')
        checked(q['inputs']['request'], 2 * 1024 * 1024)
        mod.run(q['inputs']['request'], str(output))
        checked(q['inputs']['request'], 2 * 1024 * 1024)
        target = output / 'measurement.json'
    if not target.is_file() or target.is_symlink():
        raise ValueError('expected producer output absent')
    for ref in q['closure']: checked(ref, 32 * 1024 * 1024)
    if checked(request_ref, 2 * 1024 * 1024) != raw:
        raise ValueError('managed request changed')
    return target


def main():
    if 'request' in globals() and 'request_sha256' in globals():
        ref = {'path':globals()['request'], 'sha256':globals()['request_sha256']}
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument('--request', required=True)
        parser.add_argument('--request-sha256', required=True)
        args = parser.parse_args()
        ref = {'path':args.request, 'sha256':args.request_sha256}
    execute(ref)


if __name__ == '__main__': main()
