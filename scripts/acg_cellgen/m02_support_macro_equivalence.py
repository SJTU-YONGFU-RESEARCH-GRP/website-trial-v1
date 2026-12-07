"""Check the exact LEF edits permitted when binding an M02 logic support role."""
from decimal import Decimal
import re

from support_role_resolver import lef_blocks


def rectangle(row):
    fields = row.split()
    if not fields or fields[0] not in ('RECT', 'POLYGON') or fields[-1] != ';':
        return None
    values = list(map(Decimal, fields[1:-1]))
    if fields[0] == 'RECT' and len(values) == 4:
        left, bottom, right, top = values
        if left < right and bottom < top:
            return left, bottom, right, top
    if fields[0] == 'POLYGON' and len(values) == 8:
        points = list(zip(values[::2], values[1::2]))
        xs, ys = set(values[::2]), set(values[1::2])
        if len(xs) == len(ys) == 2 and len(set(points)) == 4 and all(
            (a == c) != (b == d) for (a, b), (c, d) in zip(points, points[1:] + points[:1])
        ):
            return min(xs), min(ys), max(xs), max(ys)
    return None


def check_macro(source, selected, roles):
    if not roles:
        if source.split() != selected.split():
            raise ValueError('Unexpected change to a logic macro without support roles')
        return []
    expected = [f'PROPERTY ACG_SUPPORT_ROLE "{",".join(roles)}" ;',
                'PROPERTY ACG_RAILS "VDD,VSS,met1" ;']
    lines = [line.strip() for line in selected.splitlines() if line.strip()]
    if lines[:2] != expected:
        raise ValueError('Incorrect role or supply annotation')
    body = '\n'.join(lines[2:])
    original_pins = lef_blocks(source, 'PIN')
    proofs = []
    for name in ('VDD', 'VSS'):
        original = original_pins[name]
        revised = lef_blocks(body, 'PIN')[name]
        if revised.split() == original.split():
            continue
        # Only accept the generator's single-port, single-met1-layer edit. The
        # remaining lines and every other pin are compared against the workflow LEF.
        rows = [line.strip() for line in revised.splitlines() if line.strip()]
        if rows.count('PORT') != 1 or rows.count('END') != 1 or rows.count('LAYER met1 ;') != 1:
            raise ValueError('Ambiguous supply port geometry')
        start = rows.index('LAYER met1 ;') + 1
        if not rows.index('PORT') < start <= rows.index('END') or not rows[start].startswith('RECT '):
            raise ValueError('Expected one additional supply rectangle on met1')
        added = rectangle(rows[start])
        if added is None:
            raise ValueError('Invalid added supply rectangle')
        left, bottom, right, top = added
        spans = []
        for line in rows[start+1:]:
            if line.startswith('LAYER ') or line == 'END':
                break
            box = rectangle(line)
            if box and box[1] <= bottom and top <= box[3]:
                spans.append((box[0], box[2]))
        covered = left
        for lo, hi in sorted(spans):
            if lo > covered:
                break
            covered = max(covered, hi)
        if covered < right:
            raise ValueError('Supply rectangle extends beyond original pin metal')
        del rows[start]
        if ' '.join(rows).split() != original.split() or body.count(revised) != 1:
            raise ValueError('Other supply pin changes detected')
        body = body.replace(revised, '\n' + original + '\n', 1)
        proofs.append({'pin':name, 'layer':'met1', 'containedRectUm':[str(v) for v in added]})
    if body.split() != source.split():
        raise ValueError('Other macro statements changed')
    return proofs
