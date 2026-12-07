#!/usr/bin/env python3
"""Resolve one immutable common role manifest against selected library inputs.

Diagnostic only: sequential mapping, GDS and physical qualification are separate gates.
"""
import hashlib
import json
import re
from pathlib import Path

from support_role_resolver import NAME, lef_blocks, resolve


def resolve_manifest(tech, lef, liberty, manifest):
    if not isinstance(manifest, dict) or set(manifest) != {'schemaVersion', 'candidates'} or manifest['schemaVersion'] != 'acg.support-role-manifest.v1':
        raise ValueError('invalid role manifest')
    candidates = manifest['candidates']
    if not isinstance(candidates, list) or not candidates:
        raise ValueError('empty role candidates')
    macros = lef_blocks(lef, 'MACRO')
    by_name = {}
    for entry in candidates:
        if not isinstance(entry, dict) or set(entry) != {'cell', 'roles', 'rails'}:
            raise ValueError('invalid role candidate')
        cell, roles, rails = entry['cell'], entry['roles'], entry['rails']
        if not isinstance(cell, str) or not re.fullmatch(NAME, cell) or cell in by_name:
            raise ValueError('invalid or duplicate candidate cell')
        if not isinstance(roles, list) or not roles or any(not isinstance(r, str) or not re.fullmatch(r'[a-z_]+(?::' + NAME + r')?', r) for r in roles):
            raise ValueError('invalid candidate roles')
        if not isinstance(rails, list) or len(rails) != 3 or any(not isinstance(r, str) or not re.fullmatch(NAME, r) for r in rails):
            raise ValueError('invalid candidate rails')
        by_name[cell] = (roles, rails)
    if re.search(r'(?im)^\s*PROPERTY\s+ACG_(?:SUPPORT_ROLE|RAILS)\b', lef):
        raise ValueError('selected LEF already contains resolver annotations')
    # Insert only declarations for selected masters. All other candidates are inert;
    # v1 validates the actual selected LEF/Liberty logic, pins, site and rails.
    def decorate(match):
        name = match.group(1)
        if name not in by_name:
            return match.group(0)
        roles, rails = by_name[name]
        return match.group(0) + '\n  PROPERTY ACG_SUPPORT_ROLE "' + ','.join(roles) + '" ;\n  PROPERTY ACG_RAILS "' + ','.join(rails) + '" ;'
    annotated = re.sub(r'(?im)^\s*MACRO\s+(' + NAME + r')\s*$', decorate, lef)
    result = resolve(tech, annotated, liberty)
    result['schemaVersion'] = 'acg.support-role-resolution.v2'
    result['selectedCandidates'] = sorted(set(macros) & set(by_name))
    result['unverifiedGates'] = ['sequential mapping', 'GDS binding', 'abutment and routing access', 'electrical qualification']
    result['eligibleForFlow'] = False
    return result


def resolve_files(tech_path, lef_path, liberty_path, manifest_path):
    paths = [Path(p) for p in (tech_path, lef_path, liberty_path, manifest_path)]
    if any(not p.is_absolute() for p in paths):
        raise ValueError('absolute input paths required')
    data = [p.read_bytes() for p in paths]
    report = resolve_manifest(*(x.decode('utf-8') for x in data[:3]), json.loads(data[3]))
    if any(p.read_bytes() != b for p, b in zip(paths, data)):
        raise ValueError('role input changed during resolution')
    report['inputSha256'] = {k: hashlib.sha256(b).hexdigest() for k, b in zip(('tech', 'lef', 'liberty', 'manifest'), data)}
    return report
