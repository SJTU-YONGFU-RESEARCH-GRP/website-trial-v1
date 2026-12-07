"""Resolve instance-named routing markers against the branch's placed OpenDB database."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from m02_sampled_routing_recovery import checked, read, ref, save


def summarize(snapshot_path):
    snapshot = read(snapshot_path)
    attempt = snapshot_path.parent
    branch = attempt.parent
    plan = read(branch.parent / 'prepared.json')
    marker = snapshot.get('partialDetailMarkers') or snapshot['detailMarkers']
    report = checked(marker['report'])
    if not report.is_relative_to(attempt / 'work' / 'reports'):
        raise ValueError('Marker report belongs to another attempt')
    if snapshot.get('attempt') != attempt.name or snapshot.get('stage') != 'detailed-route':
        raise ValueError('Snapshot does not identify this detailed-route attempt')
    route_file = branch / 'global-route.json'
    route = read(route_file)
    database = checked(route['database'])
    tool, = plan['branches'][branch.name]['effective']['OPENROAD_EXE']
    with TemporaryDirectory() as temp:
        stage = Path(temp)
        script = stage / 'masters.tcl'
        script.write_text('read_db $::env(M02_MARKER_DB)\nset fh [open $::env(M02_MARKER_INSTANCES) w]\n'
                          'foreach inst [[ord::get_db_block] getInsts] {\n'
                          '  puts $fh "[$inst getName]\\t[[$inst getMaster] getName]"\n}\nclose $fh\n')
        table = stage / 'instances.tsv'
        subprocess.run([tool, '-no_init', '-threads', '1', '-exit', str(script)], check=True,
                       env=dict(os.environ, M02_MARKER_DB=str(database), M02_MARKER_INSTANCES=str(table)),
                       stdout=sys.stderr, timeout=120)
        instances = dict(line.split('\t') for line in table.read_text().splitlines())
    by_master = Counter()
    touched = {}
    by_rule = {}
    records = report.read_text().splitlines()
    source_lines = [line.split()[1:] for line in records[1::3] if line.lstrip().startswith('srcs:')]
    if len(source_lines) != marker['listedMarkers']:
        raise ValueError('Snapshot marker count differs from report')
    named = 0
    for index, sources in enumerate(source_lines):
        names = {source[5:] for source in sources if source.startswith('inst:')}
        if names:
            named += 1
        masters = {instances[name] for name in names}
        rule = records[3*index].removeprefix('violation type: ') + ' / ' + records[3*index+2].split()[-1]
        for name in names:
            touched.setdefault(instances[name], set()).add(name)
        for master in masters:
            by_master[master] += 1
            by_rule.setdefault(master, Counter())[rule] += 1
    totals = Counter(instances.values())
    return dict(point=plan['point'], seed=plan['seed'], side=branch.name, snapshot=ref(snapshot_path),
                database=route['database'], report=marker['report'], iteration=marker['iteration'],
                listedMarkers=len(source_lines), instanceNamedMarkers=named, netsOrOtherOnly=len(source_lines)-named,
                masters=[dict(master=master, markers=count, distinctInstances=len(touched[master]),
                              placedInstances=totals[master], rules=dict(by_rule[master]))
                         for master, count in by_master.most_common()])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = summarize(args.snapshot.resolve())
    save(args.output, result)
    print(json.dumps(result['masters']))
