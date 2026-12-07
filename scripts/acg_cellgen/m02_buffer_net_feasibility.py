"""Check single-net and joint constraints from a captured M02 buffer routing query."""
import argparse
from itertools import combinations
from pathlib import Path
import re

from m02_interdigit_boolean_replay import boolean_query, checked, read, ref, save, solve


def diagnose(capture, output):
    formula = read(capture)['formula']
    names, body, original = boolean_query(checked(formula).read_text())
    owners = {symbol: name[1:].split('_', 1)[0] for name, symbol in names.items()}
    nets = sorted(set(owners.values()))
    if set(nets) != {'A', 'Y', 'n1', 'VDD', 'VSS'}:
        raise ValueError('Expected the five named nets of the 7T buffer')
    declarations, *assertions = re.split(r'(?=^\(assert )', body, flags=re.M)
    if len(assertions) != original.count('(assert '):
        raise ValueError('Unexpected assertion boundaries')
    groups = {}
    for assertion in assertions:
        scope = frozenset(owners[b] for b in re.findall(r'\bb\d+\b', assertion))
        groups.setdefault(scope, []).append(assertion)
    results = []
    conflicts = []
    for count in range(1, len(nets)+1):
        for selection in combinations(nets, count):
            selected = set(selection)
            if any(conflict <= selected for conflict in conflicts):
                continue
            clauses = [c for scope, group in groups.items() if scope <= selected for c in group]
            query = ('(set-option :timeout 15000)\n' + declarations + ''.join(clauses)
                     + '\n(check-sat-using (then simplify propagate-values solve-eqs card2bv bit-blast sat))')
            status = solve(query)
            if status not in ('sat', 'unsat'):
                raise RuntimeError((selection, status))
            results.append(dict(nets=selection, status=status, assertions=len(clauses)))
            if status == 'unsat':
                conflicts.append(selected)
    save(output, dict(capture=ref(capture), formula=formula, translator=ref(Path(boolean_query.__code__.co_filename)),
                      diagnostic=ref(Path(__file__).resolve()), results=results,
                      minimalNetConflicts=[sorted(c) for c in conflicts]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    diagnose(args.capture.resolve(), args.output.resolve())
