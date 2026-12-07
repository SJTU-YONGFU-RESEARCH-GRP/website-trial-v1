#!/usr/bin/env python3
"""Derive the selected-interface support catalog from pinned candidate assets."""

import argparse
import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from types import ModuleType

SCHEMA = 'acg.candidate-support-request.v1'
SOURCES = (
    'candidate_support_catalog.py',
    'research_admission.py',
    'support_role_materializer_v2.py',
    'support_role_resolver.py',
    'research_physical_registry.py',
)
BRANCHES = ('reference', 'treatment')
POLICIES = ('technologyLef', 'rolePolicy', 'flowPolicy')
JSON_BYTES = 2 * 1024 * 1024
LIBRARY_BYTES = 64 * 1024 * 1024
GDS_BYTES = 2 * 1024 * 1024 * 1024


def exact(value, keys, label):
    if type(value) is not dict or set(value) != set(keys):
        raise ValueError(label + ': invalid keys')
    return value


def file_state(metadata):
    return (metadata.st_dev, metadata.st_ino, metadata.st_size,
            metadata.st_mtime_ns, metadata.st_ctime_ns)


def authenticated_bytes(ref, limit, *, retain=True):
    exact(ref, ('path', 'sha256'), 'file reference')
    name, expected = ref['path'], ref['sha256']
    if type(name) is not str or type(expected) is not str:
        raise ValueError('invalid file reference')
    path = Path(name)
    if not path.is_absolute() or str(path.resolve(strict=True)) != name:
        raise ValueError('noncanonical reference')
    if len(expected) != 64 or any(c not in '0123456789abcdef' for c in expected):
        raise ValueError('invalid reference digest')

    digest = hashlib.sha256()
    chunks = []
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= limit:
            raise ValueError('invalid referenced file size or type')
        size = 0
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            size += len(chunk)
            if size > limit:
                raise ValueError('referenced file exceeded the size limit')
            digest.update(chunk)
            if retain:
                chunks.append(chunk)
        after = os.fstat(stream.fileno())
    if (file_state(before) != file_state(after)
            or file_state(after) != file_state(path.lstat())
            or size != before.st_size or digest.hexdigest() != expected):
        raise ValueError('reference bytes changed or digest mismatch')
    return b''.join(chunks)


def parse_json(raw):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError('duplicate JSON key')
            value[key] = item
        return value

    def invalid_constant(_):
        raise ValueError('invalid JSON numeric constant')

    return json.loads(raw.decode('utf-8'), object_pairs_hook=unique, parse_constant=invalid_constant)


def verifier_sources(refs):
    if type(refs) is not list or len(refs) != len(SOURCES):
        raise ValueError('complete support verifier source closure required')
    directory = Path(__file__).resolve(strict=True).parent
    source_bytes = {}
    for name, ref in zip(SOURCES, refs):
        exact(ref, ('path', 'sha256'), 'source reference')
        if ref['path'] != str(directory / name):
            raise ValueError('unexpected support verifier source')
        source_bytes[name] = authenticated_bytes(ref, JSON_BYTES)
    return source_bytes


def load_source(filename, source):
    name = Path(filename).stem
    module = ModuleType(name)
    module.__file__ = str(Path(__file__).resolve(strict=True).with_name(filename))
    sys.modules[name] = module
    exec(compile(source, module.__file__, 'exec'), module.__dict__)
    return module


def validate_flow_policy(flow, policy, materializer):
    exact(flow, ('schemaVersion', 'cts', 'antenna'), 'flow policy')
    if (flow['schemaVersion'] != 'acg.support-flow-policy.v1'
            or flow['cts'] != 'required'
            or flow['antenna'] not in ('required', 'disabled-by-frozen-flow')):
        raise ValueError('unsupported common stage policy')
    needed = {'cts_buffer', 'cts_inverter'}
    if flow['antenna'] == 'required':
        needed.add('antenna')
    if not needed <= materializer.validate_policy(policy):
        raise ValueError('missing common required roles')


def derive(request_ref):
    request = parse_json(authenticated_bytes(request_ref, JSON_BYTES))
    exact(request, ('schemaVersion', 'branches', 'commonGds', 'policies', 'sources'), 'support request')
    if request['schemaVersion'] != SCHEMA:
        raise ValueError('unsupported support request schema')
    branches = exact(request['branches'], BRANCHES, 'support branches')
    policies = exact(request['policies'], POLICIES, 'policies')
    for branch in branches.values():
        exact(branch, ('liberty', 'lef'), 'selected branch')

    # Compile the authenticated bytes so imports cannot pick up a replaced source or cached bytecode.
    sources = verifier_sources(request['sources'])
    resolver = load_source('support_role_resolver.py', sources['support_role_resolver.py'])
    materializer = load_source('support_role_materializer_v2.py', sources['support_role_materializer_v2.py'])

    checked_refs = [(request_ref, JSON_BYTES), *((ref, JSON_BYTES) for ref in request['sources'])]
    checked_refs.append((request['commonGds'], GDS_BYTES))
    authenticated_bytes(request['commonGds'], GDS_BYTES, retain=False)
    tech = authenticated_bytes(policies['technologyLef'], LIBRARY_BYTES).decode('utf-8')
    policy = parse_json(authenticated_bytes(policies['rolePolicy'], JSON_BYTES))
    flow = parse_json(authenticated_bytes(policies['flowPolicy'], JSON_BYTES))
    checked_refs.extend((policies[name], LIBRARY_BYTES if name == 'technologyLef' else JSON_BYTES) for name in POLICIES)
    validate_flow_policy(flow, policy, materializer)

    catalog_branches, masters = {}, {}
    for name in BRANCHES:
        branch = branches[name]
        liberty = authenticated_bytes(branch['liberty'], LIBRARY_BYTES).decode('utf-8')
        lef = authenticated_bytes(branch['lef'], LIBRARY_BYTES).decode('utf-8')
        checked_refs.extend((ref, LIBRARY_BYTES) for ref in branch.values())
        result, _ = materializer.materialize(tech, lef, liberty, policy)
        roles = {
            key: [{field: provider[field] for field in ('cell', 'pin', 'inputPin')} for provider in providers]
            for key, providers in result['roles'].items()
        }
        libs = resolver.lib_groups(liberty, 'cell')
        lefs = resolver.lef_blocks(lef, 'MACRO')
        selected = set(libs) | {p['cell'] for providers in roles.values() for p in providers}
        if not selected or not selected <= set(lefs):
            raise ValueError('exact selected master interface closure differs')
        catalog_branches[name] = {**branch, 'roles': roles}
        masters[name] = sorted(selected)

    for ref, limit in checked_refs:
        authenticated_bytes(ref, limit, retain=False)
    return {
        'catalog': {
            'schemaVersion': 'acg.paired-support-master-catalog.v1',
            'commonGdsSha256': request['commonGds']['sha256'],
            'branches': catalog_branches,
        },
        'masters': masters,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', required=True)
    parser.add_argument('--request-sha256', required=True)
    args = parser.parse_args()
    try:
        result = derive({'path': args.request, 'sha256': args.request_sha256})
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError, RecursionError) as error:
        parser.exit(2, 'candidate support catalog failed: ' + str(error) + '\n')
    print(json.dumps(result, sort_keys=True, separators=(',', ':'), allow_nan=False))


if __name__ == '__main__':
    main()
