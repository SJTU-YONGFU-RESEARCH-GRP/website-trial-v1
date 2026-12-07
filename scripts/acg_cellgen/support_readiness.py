#!/usr/bin/env python3
"""Report a frozen research support-cell inventory; never certify flow eligibility."""
import argparse
import hashlib
import json
from pathlib import Path
import re


def verify_sources(contract):
    sources = contract.get('sources')
    if not isinstance(sources, dict) or not sources:
        raise ValueError('frozen source references are required')
    for name, ref in sources.items():
        if not isinstance(ref, dict) or set(ref) != {'path', 'sha256'} or not re.fullmatch('[0-9a-f]{64}', str(ref['sha256'])):
            raise ValueError('invalid source reference: ' + name)
        path = Path(ref['path'])
        if not path.is_absolute() or not path.is_file():
            raise ValueError('missing frozen source: ' + name)
        if hashlib.sha256(path.read_bytes()).hexdigest() != ref['sha256']:
            raise ValueError('frozen source hash mismatch: ' + name)


def report(contract):
    if contract.get('schemaVersion') != 'acg.support-readiness.contract.v1':
        raise ValueError('invalid contract')
    verify_sources(contract)
    roles = contract.get('roles')
    if not isinstance(roles, list) or not roles:
        raise ValueError('role inventory is required')
    names = set()
    for role in roles:
        if not isinstance(role, dict) or not isinstance(role.get('id'), str) or role['id'] in names:
            raise ValueError('invalid or duplicate role')
        names.add(role['id'])
        if role.get('researchStatus') not in ('missing', 'conditional_unresolved'):
            raise ValueError('this diagnostic only records missing or unresolved roles')
        if not role.get('requiredEvidence') or not role.get('reason'):
            raise ValueError('each role requires a reason and evidence requirements')
    return {'schemaVersion': 'acg.support-readiness.report.v1', 'diagnosticOnly': True,
            'eligibleForFlow': False,
            'reason': 'research support roles, site interface and complete library are not qualified',
            'sources': contract['sources'], 'roles': roles,
            'missing': [r['id'] for r in roles if r['researchStatus'] == 'missing'],
            'conditionalUnresolved': [r['id'] for r in roles if r['researchStatus'] == 'conditional_unresolved'],
            'scope': contract['scope']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contract', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if not args.contract.is_absolute() or not args.output.is_absolute() or args.output.exists():
        parser.error('absolute contract and a new absolute output are required')
    data = report(json.loads(args.contract.read_text()))
    data['contractSha256'] = hashlib.sha256(args.contract.read_bytes()).hexdigest()
    args.output.write_text(json.dumps(data, indent=2) + '\n')


if __name__ == '__main__':
    main()
