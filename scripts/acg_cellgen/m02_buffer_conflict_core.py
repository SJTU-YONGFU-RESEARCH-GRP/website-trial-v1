"""Reduce a localized buffer routing conflict to independently replayable native clauses."""
import argparse
from pathlib import Path
import re

from m02_interdigit_boolean_replay import boolean_query, checked, read, ref, save, solve


def reduce_window(window_path, output):
    window = read(window_path)
    capture = read(checked(window['source']))
    if window['formula'] != capture['formula'] or window['status'] != 'unsat':
        raise ValueError('Expected an infeasible window of the bound formula')
    names, body, original = boolean_query(checked(capture['formula']).read_text())
    native = {symbol: name for name, symbol in names.items()}
    decl, *clauses = re.split(r'(?=^\(assert )', body, flags=re.M)
    originals = re.split(r'(?=^\(assert )', original, flags=re.M)[1:]
    if len(clauses) != len(originals):
        raise ValueError('Unexpected native clause boundaries')
    selected = []
    for index, clause in enumerate(clauses):
        variables = [native[b] for b in re.findall(r'\bb\d+\b', clause)]
        if not variables or any(v[1:].split('_', 1)[0] not in window['selectedNets'] for v in variables):
            continue
        columns = [int(m[1]) for v in variables if (m := re.search(r'\((\d+), \d+(?:, \d+)?\)\|$', v))]
        if all(window['left'] <= x <= window['right'] for x in columns):
            selected.append(index)

    def status(indices):
        query = ''.join(clauses[i] for i in indices)
        variables = sorted(set(re.findall(r'\bb\d+\b', query)))
        declarations = ''.join(f'(declare-const {b} Bool)\n' for b in variables)
        answer = solve('(set-option :timeout 15000)\n'+declarations+query+
                       '\n(check-sat-using (then simplify propagate-values solve-eqs card2bv bit-blast sat))')
        if answer not in ('sat', 'unsat'):
            raise RuntimeError(answer)
        return answer

    if status(selected) != 'unsat':
        raise ValueError('Window did not reproduce the conflict')
    size = len(selected)
    while size:
        start = 0
        while start < len(selected):
            remainder = selected[:start] + selected[start+size:]
            if status(remainder) == 'unsat':
                selected = remainder
            else:
                start += size
        size //= 2
    if status(selected) != 'unsat' or any(status(selected[:i]+selected[i+1:]) != 'sat' for i in range(len(selected))):
        raise ValueError('Clause minimality check failed')
    save(output, dict(window=ref(window_path), script=ref(Path(__file__).resolve()), formula=capture['formula'],
                      status='unsat', everySingleDeletion='sat', nativeAssertions=[originals[i].strip() for i in selected]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('window', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    reduce_window(args.window.resolve(), args.output.resolve())
