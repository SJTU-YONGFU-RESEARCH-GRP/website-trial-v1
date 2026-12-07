"""Recheck a captured ACG feasibility query using Boolean cardinality constraints."""
import argparse
import ctypes
import json
import re
import time
from pathlib import Path

from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save

Z3 = dict(path='/home/duhaochen/AutoCellGen_TY/tools/z3/build/install/usr/local/lib64/libz3.so.4.8.11.0',
          sha256='ed70663c941a1dd5d4105444e4fbadcca1f6ea10726a51b3547be680329ac7ad')
NAME = r'\|[^|]+\|'
SUM = re.compile(r'\((=|<=)\s+\(\+\s+0((?:\s+' + NAME + r')+)\)\s+(\d+)\)')
ATOM = re.compile(r'\((=|>=|<=) (' + NAME + r') ([01])\)')


def cardinality(op, args, count):
    terms = ' '.join(args)
    if op == '=' and count == 0:
        return f'(not (or {terms}))'
    upper = f'((_ at-most {count}) {terms})'
    if op == '<=':
        return upper
    return f'(and {upper} ((_ at-least {count}) {terms}))'


def boolean_query(formula):
    names = re.findall(r'^\(declare-fun (' + NAME + r') \(\) Int\)$', formula, re.M)
    bounds = re.findall(r'\(assert \(and \(>= (' + NAME + r') 0\) \(<= \1 1\)\)\)', formula)
    if not names or len(names) != len(set(names)) or set(names) != set(bounds):
        raise ValueError('Expected explicit binary bounds on every integer')
    symbols = {name:f'b{i}' for i,name in enumerate(names)}
    def atom(m):
        op,name,n = m.groups()
        b = symbols[name]
        if (op,n) in {('>=','0'),('<=','1')}:
            return 'true'
        if op != '=':
            raise ValueError('Unexpected bound')
        return b if n == '1' else f'(not {b})'
    def total(m):
        return cardinality(m[1], [symbols[n] for n in re.findall(NAME,m[2])], int(m[3]))
    start = formula.index('(assert ')
    preamble = formula[:start].splitlines()
    if any(line.strip() and not line.startswith(('(set-option :opt.', '(declare-fun ')) for line in preamble):
        raise ValueError('Unexpected native preamble')
    if len(names)!=formula.count('(declare-fun ') or formula.count('(check-sat)')!=1:
        raise ValueError('Unexpected native query structure')
    assertions, end = formula[start:].split('(check-sat)')
    if end.strip():
        raise ValueError('Unexpected trailing commands')
    body = ATOM.sub(atom, SUM.sub(total, assertions))
    if '|' in body or re.search(r'\((?:=|<=|>=|\+)\s',body):
        raise ValueError('Unconverted integer expression')
    return symbols, ''.join(f'(declare-const {b} Bool)\n' for b in symbols.values())+body, assertions


def solve(query):
    lib = ctypes.CDLL(str(checked(Z3)))
    ptr, string = ctypes.c_void_p, ctypes.c_char_p
    for name,result,args in [('Z3_mk_config',ptr,[]),('Z3_mk_context',ptr,[ptr]),
                             ('Z3_eval_smtlib2_string',string,[ptr,string]),
                             ('Z3_del_context',None,[ptr]),('Z3_del_config',None,[ptr])]:
        fn = getattr(lib,name)
        fn.restype,fn.argtypes = result,args
    cfg = lib.Z3_mk_config()
    ctx = lib.Z3_mk_context(cfg)
    try:
        return lib.Z3_eval_smtlib2_string(ctx,query.encode()).decode().strip()
    finally:
        lib.Z3_del_context(ctx)
        lib.Z3_del_config(cfg)


def replay(capture_path, output, timeout):
    capture = read(capture_path)
    for binding in [capture['source'], *capture['inputs'], capture['exporter']]:
        checked(binding)
    formula = checked(capture['formula']).read_text()
    symbols, body, assertions = boolean_query(formula)
    query = f'(set-option :timeout {timeout})\n'+body+'\n(check-sat-using (then simplify propagate-values solve-eqs card2bv bit-blast sat))'
    start = time.monotonic()
    status = solve(query)
    if status not in {'sat','unsat','unknown'}:
        raise ValueError(status[:200])
    result = dict(capture=ref(capture_path),script=ref(Path(__file__).resolve()),z3=Z3,
                  status=status,seconds=time.monotonic()-start,timeoutMs=timeout,
                  assertions=assertions.count('(assert '),variables=len(symbols))
    if status == 'sat':
        model = solve(query+'\n(get-value ('+' '.join(symbols.values())+'))')
        pairs = re.findall(r'\((b\d+) (true|false)\)',model)
        values = {b:int(v=='true') for b,v in pairs}
        if not model.startswith('sat\n') or set(values)!=set(symbols.values()):
            raise ValueError('Missing Boolean assignment')
        original = {n:values[b] for n,b in symbols.items()}
        grounded = re.sub(NAME,lambda m:str(original[m[0]]),assertions)
        if solve(grounded+'\n(check-sat)')!='sat':
            raise ValueError('Model violates the original native integer constraints')
        assignment = output.with_suffix('.assignment.json')
        save(assignment,original)
        result['integerVerifiedAssignment'] = ref(assignment)
    save(output,result)
    print(json.dumps(result),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--timeout-ms',type=int,default=55000)
    args=parser.parse_args()
    if args.timeout_ms<=0:
        parser.error('The timeout must be positive')
    replay(args.capture.resolve(),args.output.resolve(),args.timeout_ms)
