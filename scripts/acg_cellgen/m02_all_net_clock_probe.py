"""Compare full-net CTS routing under original and ordinary clock rules before pin access."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from m02_sampled_alignment import checked, read, ref


def read_result(directory, key):
    log = directory / (key + '.log')
    guide = directory / (key + '.guide')
    data = log.read_text()
    _, marker, table = data.rpartition('[INFO GRT-0096] Final congestion report:')
    if not marker:
        raise ValueError('Missing final congestion report for ' + key)
    totals = re.search(r'^Total\s+(\d+)\s+(\d+)\s+[.\d]+%\s+\d+ /\s*\d+ /\s*(\d+)', table, re.M)
    routed = re.search(r'Routed nets: (\d+)', table)
    length = re.search(r'Total wirelength: (\d+) um', table)
    if not all((totals, routed, length)):
        raise ValueError('Incomplete routing totals for ' + key)
    names = re.findall(r'^([^()\s]+)\n\($', guide.read_text(), re.M)
    if not names or len(set(names)) != len(names) or len(names) != int(routed[1]):
        raise ValueError('Guide names differ from the logged net count for ' + key)
    result = dict(routedNets=len(names), resources=int(totals[1]), demand=int(totals[2]),
                  overflow=int(totals[3]), wirelengthUm=int(length[1]), log=ref(log), guides=ref(guide))
    return result, set(names)


def measure(control, output, iterations, timeout):
    branch = read(control)['branches']['research']
    plan = read(checked(branch['standard']).parent / 'routing-preflight.json')
    if checked(plan['control']) != control.resolve():
        raise ValueError('Preflight belongs to another clock control')
    binary, lib, sdc = map(checked, (branch['executable'], plan['liberty'], plan['clock']))
    script = Path(__file__).with_suffix('.tcl').resolve()
    output.mkdir()
    results = {}
    inventories = {}
    for key in ('source', 'standard'):
        db = checked(branch[key])
        guide = output / (key + '.guide')
        log = output / (key + '.log')
        env = dict(os.environ, M02_DB=str(db), M02_ITERATIONS=str(iterations),
                   M02_LIB=str(lib), M02_SDC=str(sdc), M02_GUIDES=str(guide.resolve()))
        command = [str(binary), '-no_init', '-threads', '2', '-exit', str(script)]
        try:
            with log.open('x') as stream:
                subprocess.run(command, env=env, stdout=stream, stderr=subprocess.STDOUT,
                               timeout=timeout, check=True)
            row, inventories[key] = read_result(output, key)
            row['status'] = 'measured'
        except (subprocess.SubprocessError, ValueError, FileNotFoundError) as exc:
            row = dict(status='timeout' if isinstance(exc, subprocess.TimeoutExpired) else 'failed',
                       error=str(exc), log=ref(log))
        results[key] = dict(row, database=ref(db))
    paired = len(inventories) == 2 and inventories['source'] == inventories['standard']
    evidence = dict(paired=paired, iterations=iterations, timeoutSecondsPerBranch=timeout,
                    control=ref(control), script=ref(script), binary=ref(binary),
                    liberty=ref(lib), constraints=ref(sdc), branches=results)
    (output / 'comparison.json').write_text(json.dumps(evidence, indent=2) + '\n')
    return paired


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('control', type=Path)
    cli.add_argument('output', type=Path, help='New directory for this comparison')
    cli.add_argument('--iterations', type=int, choices=range(1, 31), default=1)
    cli.add_argument('--timeout', type=int, default=240, help='Seconds per independent routing branch')
    args = cli.parse_args()
    if args.timeout <= 0:
        cli.error('--timeout must be positive')
    raise SystemExit(0 if measure(args.control, args.output, args.iterations, args.timeout) else 2)
