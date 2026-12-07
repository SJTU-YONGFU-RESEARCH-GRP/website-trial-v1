#!/usr/bin/env python3
"""Prepare an opt-in, provenance-bound SKY130 reference-parallel LVS deck.

The output is a derivative of one pinned open-PDK deck, never an in-place edit.
It combines the schematic's parallel devices before comparison; it does not
run schematic.simplify, alter extracted geometry, or waive exact pin binding.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path

BASE_SHA256 = '447865a68283a0b21ed3ed48162a273f60703bb11851cc9f59e393bf0120bfa2'
POLICY = 'acg.sky130.reference-parallel-combine.v1'
ANCHOR = b'#=== SCHEMATIC OPTIONS ===\n'
ADDITION = b'# ACG reference-parallel-combine.v1 (opt-in)\nschematic.combine_devices\n'


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def prepare(source: bytes, profile: dict) -> tuple[bytes, dict, dict]:
    if digest(source) != BASE_SHA256 or source.count(ANCHOR) != 1:
        raise ValueError('unsupported LVS base deck or ambiguous insertion point')
    assets = profile.get('assets', {})
    if assets.get('lvs_deck', {}).get('sha256') != BASE_SHA256:
        raise ValueError('profile is not bound to the pinned base LVS deck')
    if profile.get('lvs_runner') != 'libs.tech/klayout/lvs/sky130.lvs':
        raise ValueError('unsupported LVS runner path')
    output = source.replace(ANCHOR, ANCHOR + ADDITION, 1)
    new_profile = json.loads(json.dumps(profile))
    new_profile['assets']['lvs_deck']['sha256'] = digest(output)
    manifest = {'schemaVersion': POLICY, 'baseDeckSha256': BASE_SHA256,
                'derivedDeckSha256': digest(output),
                'operation': 'schematic.combine_devices',
                'scope': 'reference-side parallel-device normalization only; exact pin correspondence remains required'}
    return output, new_profile, manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('source-deck', 'source-profile', 'output-deck', 'output-profile', 'output-manifest'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    outputs = [args.output_deck, args.output_profile, args.output_manifest]
    if len({p.resolve() for p in outputs}) != 3 or any(p.exists() for p in outputs):
        parser.error('output paths must be distinct and must not already exist')
    if any(p.resolve() in {args.source_deck.resolve(), args.source_profile.resolve()} for p in outputs):
        parser.error('source and output paths must differ')
    source = args.source_deck.read_bytes()
    profile_bytes = args.source_profile.read_bytes()
    deck, profile, manifest = prepare(source, json.loads(profile_bytes))
    manifest['sourceProfileSha256'] = digest(profile_bytes)
    profile_bytes_out = (json.dumps(profile, indent=2) + '\n').encode()
    manifest['derivedProfileSha256'] = digest(profile_bytes_out)
    for path, data in zip(outputs, (deck, profile_bytes_out, (json.dumps(manifest, indent=2) + '\n').encode())):
        with path.open('xb') as f:
            f.write(data)


if __name__ == '__main__':
    main()
