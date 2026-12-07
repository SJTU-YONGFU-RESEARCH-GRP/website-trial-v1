#!/usr/bin/env python3
"""Diagnostic plain D-latch techmap; no clock-gate, FF or qualification claim."""
import hashlib
import json
import re
from support_role_resolver import NAME, attr, lef_blocks, lib_groups


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(NAME, value):
        raise ValueError('invalid Verilog identifier')
    return value


def _escaped(value):
    return '\\' + _identifier(value) + ' '


def _latch(body):
    # Restrict to one simple two-state-variable latch group. Any unsupported
    # sequential group or attribute is rejected, rather than interpreted.
    if re.search(r'(?i)(?<![A-Za-z0-9_])(?:ff|ff_bank|latch_bank)\s*\(', body):
        raise ValueError('unsupported sequential group')
    pattern = r'(?i)(?<![A-Za-z0-9_])latch\s*\(\s*"?(' + NAME + r')"?\s*,\s*"?(' + NAME + r')"?\s*\)\s*\{([^{}]*)\}'
    matches = re.findall(pattern, body)
    if len(matches) != 1 or len(re.findall(r'(?i)(?<![A-Za-z0-9_])latch\s*\(', body)) != 1:
        raise ValueError('expected exactly one simple latch')
    state, inverse, block = matches[0]
    if state == inverse:
        raise ValueError('invalid latch state')
    attr_pattern = r'(' + NAME + r')\s*:\s*(?:"([^"]*)"|([^;\s]+))\s*;'
    raw_attrs = list(re.finditer(attr_pattern, block))
    residue = re.sub(attr_pattern, '', block)
    attrs = [(m.group(1), m.group(2) if m.group(2) is not None else m.group(3)) for m in raw_attrs]
    if residue.strip() or len(attrs) != 2 or {a for a, _ in attrs} != {'data_in', 'enable'}:
        raise ValueError('unsupported latch control or attributes')
    return state, dict((k, v.strip()) for k, v in attrs)


def build_map(tech, lef, liberty, manifest_text):
    manifest = json.loads(manifest_text)
    if not isinstance(manifest, dict) or set(manifest) != {'schemaVersion', 'support', 'latchCandidates'} or manifest['schemaVersion'] != 'acg.common-role-manifest.v1':
        raise ValueError('invalid common manifest')
    support = manifest['support']
    if not isinstance(support, dict) or support.get('schemaVersion') != 'acg.support-role-manifest.v1':
        raise ValueError('invalid support manifest')
    entries = manifest['latchCandidates']
    if not isinstance(entries, list) or not entries:
        raise ValueError('missing latch candidates')
    macros = lef_blocks(lef, 'MACRO')
    cells = lib_groups(liberty, 'cell')
    # The shared parser only accepts line-start group headers. Refuse any
    # hidden compact/duplicate cell header instead of overlooking it.
    if len(re.findall(r'(?i)(?<![A-Za-z0-9_])cell\s*\(', liberty)) != len(cells):
        raise ValueError('unsupported or duplicate Liberty cell group')
    seen, selected = set(), {'P': [], 'N': []}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {'cell', 'data', 'enable', 'output', 'polarity'}:
            raise ValueError('invalid latch candidate')
        cell, data, enable, output = (_identifier(entry[k]) for k in ('cell', 'data', 'enable', 'output'))
        polarity = entry['polarity']
        if polarity not in selected or cell in seen or len({data, enable, output}) != 3:
            raise ValueError('duplicate or invalid latch candidate')
        seen.add(cell)
        if cell not in macros and cell not in cells:
            continue
        if cell not in macros or cell not in cells:
            raise ValueError('latch missing selected LEF or Liberty cell')
        lpins = lef_blocks(macros[cell], 'PIN')
        cpins = lib_groups(cells[cell], 'pin')
        if len(re.findall(r'(?i)(?<![A-Za-z0-9_])pin\s*\(', cells[cell])) != len(cpins):
            raise ValueError('unsupported or duplicate Liberty pin group')
        state, latch = _latch(cells[cell])
        if latch['data_in'] != data or latch['enable'] != (enable if polarity == 'P' else '!' + enable):
            raise ValueError('latch data or enable polarity mismatch')
        if set(cpins) != {data, enable, output}:
            raise ValueError('unexpected or missing Liberty signal pins')
        for pin, direction in ((data, 'input'), (enable, 'input'), (output, 'output')):
            if pin not in lpins or attr(cpins[pin], 'direction').lower() != direction:
                raise ValueError('missing pin or Liberty direction mismatch')
            d = re.findall(r'(?im)^\s*DIRECTION\s+(\w+)\s*;', lpins[pin])
            if len(d) != 1 or d[0].lower() != direction:
                raise ValueError('LEF pin direction mismatch')
        for pin, body in lpins.items():
            if pin not in {data, enable, output}:
                use = re.findall(r'(?im)^\s*USE\s+(\w+)\s*;', body)
                if len(use) != 1 or use[0].upper() not in {'POWER', 'GROUND'}:
                    raise ValueError('unexpected LEF signal pin')
        if attr(cpins[output], 'function') != state:
            raise ValueError('output is not noninverted latch state')
        selected[polarity].append(entry)
    if any(len(selected[p]) != 1 for p in ('P', 'N')):
        raise ValueError('missing or ambiguous latch polarity')
    lines = []
    for pol in ('P', 'N'):
        e = selected[pol][0]
        lines.append('module \\$_DLATCH_' + pol + '_ (input E, input D, output Q);\n  ' + _escaped(e['cell']) + '_TECHMAP_REPLACE_ (.' + _escaped(e['data']) + '(D), .' + _escaped(e['enable']) + '(E), .' + _escaped(e['output']) + '(Q));\nendmodule\n')
    verilog = '\n'.join(lines)
    inputs = {'tech': tech, 'lef': lef, 'liberty': liberty, 'manifest': manifest_text}
    report = {'schemaVersion': 'acg.generic-latch-map.v1', 'diagnosticOnly': True, 'eligibleForFlow': False,
              'inputsSha256': {k: hashlib.sha256(v.encode('utf-8')).hexdigest() for k, v in inputs.items()},
              'latches': {p: selected[p][0] for p in ('P', 'N')},
              'techmapSha256': hashlib.sha256(verilog.encode()).hexdigest(),
              'scope': 'Plain D latches only; clock gating, FFs, physical qualification and timing closure not proved.'}
    return verilog, report


def main():
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('tech', 'lef', 'liberty', 'manifest', 'map', 'report'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    paths = [args.tech, args.lef, args.liberty, args.manifest]
    if any(not p.is_absolute() for p in paths + [args.map, args.report]):
        parser.error('absolute paths required')
    if args.map == args.report or args.map.exists() or args.report.exists():
        parser.error('distinct fresh outputs required')
    raw = [p.read_bytes() for p in paths]
    mapping, report = build_map(*(b.decode('utf-8') for b in raw))
    if any(p.read_bytes() != b for p, b in zip(paths, raw)):
        raise ValueError('latch input changed during resolution')
    with args.map.open('x') as output:
        output.write(mapping)
    with args.report.open('x') as output:
        json.dump(report, output, indent=2, sort_keys=True)
        output.write('\n')


if __name__ == '__main__':
    main()
