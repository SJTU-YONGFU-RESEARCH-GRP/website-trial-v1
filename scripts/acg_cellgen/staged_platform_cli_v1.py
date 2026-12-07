"""Private JSON bridge to the staged coordinator; server admission remains disabled."""
import sys
sys.dont_write_bytecode = True
import hashlib
import json
import os
import stat
from pathlib import Path

import paired_staged_flow_v1 as flow

SCHEMA = 'acg.paired-staged-command.v1'
RESULT = 'acg.paired-staged-command-result.v1'
OPERATIONS = {
    'create_recipe': ('create_recipe', ('common', 'branches', 'output')),
    'create_run': ('create_run', ('recipe_ref', 'output_root')),
    'prepare_stage': ('prepare_stage', ('run_ref', 'stage')),
    'dispatch_stage': ('dispatch_stage', ('run_ref', 'stage')),
    'check_stage': ('check_stage', ('run_ref', 'stage')),
    'cleanup': ('cleanup_receipt', ('run_ref', 'stage')),
    'no_inner_attempt_receipt': ('no_inner_attempt_receipt', ('run_ref', 'stage')),
    'cancel': ('request_cancel', ('run_ref', 'reason')),
    'cancellation_status': ('cancellation_status', ('run_ref',)),
    'materialize_scientific': ('materialize_scientific', ('run_ref',)),
    'verify_final': ('verify_final', ('run_ref',)),
    'scientific_availability': ('scientific_registry_availability', ('run_ref',)),
}

def execute(path, expected_sha):
    if len(expected_sha) != 64 or any(c not in '0123456789abcdef' for c in expected_sha):
        raise ValueError('invalid command digest')
    command_path = Path(path)
    if not command_path.is_absolute() or command_path.resolve() != command_path:
        raise ValueError('canonical command path required')
    fd = os.open(command_path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1048576:
            raise ValueError('invalid command file')
        with os.fdopen(fd, 'rb', closefd=False) as handle:
            data = handle.read(1048577)
    finally:
        os.close(fd)
    if len(data) > 1048576 or hashlib.sha256(data).hexdigest() != expected_sha:
        raise ValueError('command digest mismatch or size exceeded')
    spec = json.loads(data)
    if not isinstance(spec, dict) or set(spec) != {'schemaVersion', 'operation', 'arguments'} or spec['schemaVersion'] != SCHEMA:
        raise ValueError('invalid command schema')
    op = spec['operation']
    if op not in OPERATIONS:
        raise ValueError('operation unavailable')
    method, names = OPERATIONS[op]
    args = spec['arguments']
    allowed = [set(names)]
    if op == 'create_run':
        allowed.append(set(names) | {'resource_pool_ref'})
    if not isinstance(args, dict) or set(args) not in allowed:
        raise ValueError('invalid command arguments')
    value = getattr(flow, method)(**args)
    return {'schemaVersion': RESULT, 'operation': op, 'ok': True, 'value': value}

def main(argv):
    if len(argv) != 3 or argv[0] != '_command':
        raise ValueError('expected _command SPEC SHA256')
    print(json.dumps(execute(argv[1], argv[2]), allow_nan=False, separators=(',', ':')))

if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except Exception as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        sys.exit(1)
