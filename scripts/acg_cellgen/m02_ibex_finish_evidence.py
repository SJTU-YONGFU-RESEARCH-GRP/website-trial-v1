"""Read one ORFS variant and record completed detailed-route and finish evidence."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dtco"))
from scan_ibex import read_native_metrics, validate_route_drc


def verify_native_seeds(placement_logs, routing_logs, seed, *, detail_logs=None):
    """Read the commands OpenROAD executed, hashing the same log bytes we inspect."""
    if type(seed) is not int or seed < 0:
        raise ValueError('Invalid physical implementation seed')
    stages = {}
    for folder, stage, command, flag in (
        (placement_logs, '3_1_place_gp_skip_io', 'global_placement', '-random_seed'),
        (placement_logs, '3_3_place_gp', 'global_placement', '-random_seed'),
        (routing_logs, '5_1_grt', 'set_global_routing_random', '-seed'),
        (detail_logs if detail_logs is not None else routing_logs, '5_2_route', 'detailed_route', '-or_seed'),
    ):
        log = folder / (stage + '.log')
        digest = hashlib.sha256()
        count = 0
        with log.open('rb') as source:
            for line in source:
                digest.update(line)
                fields = line.split()
                if fields[:1] != [command.encode()]:
                    continue
                option = flag.encode()
                if fields.count(option) != 1 or fields[fields.index(option)+1:][:1] != [str(seed).encode()]:
                    raise ValueError(f'{stage}: {command} did not use the expected {flag} {seed}')
                count += 1
        if not count:
            raise ValueError(f'{stage}: no executed {command} found')
        stages[stage] = dict(command=command, option=flag, executions=count,
                             log=dict(path=str(log.resolve()), sha256=digest.hexdigest()))
    return dict(seed=seed, stages=stages)


def verify_guides(database, guide, executable):
    """Recover the native router guides from the saved database and compare every rectangle."""
    with tempfile.TemporaryDirectory() as temporary:
        tmp = Path(temporary)
        regenerated = tmp/'database.guide'
        script = tmp/'read.tcl'
        script.write_text('read_db {'+str(database)+'}\nwrite_guides {'+str(regenerated)+'}\nexit\n')
        subprocess.run([str(executable),'-no_init','-threads','1','-exit',str(script)],
                       capture_output=True,check=True,timeout=120)
        digest = hashlib.sha256()
        nets = rectangles = 0
        with guide.open('rb') as recorded, regenerated.open('rb') as actual:
            for line in actual:
                if recorded.readline() != line:
                    raise ValueError('Published route guide differs from routing database')
                digest.update(line)
                if line == b'(\n':
                    nets += 1
                elif line.count(b' ') == 4:
                    rectangles += 1
            if recorded.read(1) or nets <= 0 or rectangles < nets:
                raise ValueError('Incomplete global routing guides')
    return dict(nets=nets, rectangles=rectangles, guideSha256=digest.hexdigest())


def verify_routed_database(database, executable):
    """Require the saved database to pass OpenROAD's native route check."""
    script = Path(__file__).with_name('m02_check_routed_database.tcl').resolve()
    env = dict(os.environ, M02_ROUTED_DATABASE=str(database.resolve()), M02_TEST_OPEN_SIGNAL='0')
    result = subprocess.run([str(executable), '-no_init', '-threads', '1', '-exit', str(script)],
                            env=env, capture_output=True, check=True, text=True, timeout=120)
    routed = re.findall(r'^M02_DESIGN_ROUTED ([01])$', result.stdout, re.MULTILINE)
    counts = re.findall(r'^M02_WIRED_SIGNALS ([0-9]+)$', result.stdout, re.MULTILINE)
    if routed != ['1'] or len(counts) != 1 or int(counts[0]) == 0:
        raise ValueError(f'OpenROAD could not confirm all nets routed in {database}')
    return dict(designIsRouted=True, wiredSignals=int(counts[0]),
                checkerSha256=hashlib.sha256(script.read_bytes()).hexdigest())


_collection_checks = ContextVar("m02_collection_checks", default=None)


@contextmanager
def collection_physical_checks():
    token = _collection_checks.set({})
    try:
        yield
    finally:
        _collection_checks.reset(token)


def collection_check(check, args, dependencies=()):
    cache = _collection_checks.get()
    if cache is None:
        return check(*args)

    def input_versions():
        versions = []
        for source in (*args, *dependencies):
            path = Path(source).resolve(strict=True)
            info = path.stat()
            versions.append((path, info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns))
        return tuple(versions)

    versions = input_versions()
    key = (check, versions)
    if key not in cache:
        result = check(*args)
        if input_versions() != versions:
            raise ValueError("Physical verification inputs changed during native readback")
        cache[key] = result
    return deepcopy(cache[key])


def verify_route_antennas(database, metrics_file, report, executable):
    return collection_check(_check_route_antennas, (database, metrics_file, report, executable))


def _check_route_antennas(database, metrics_file, report, executable):
    """Cross-check final ORFS antenna counts against the saved, post-repair route database."""
    metric_names = ('antenna__violating__nets','antenna__violating__pins')
    native = json.loads(metrics_file.read_bytes())
    expected = {k:native['detailedroute__'+k] for k in metric_names}
    if any(type(v) is not int or v < 0 for v in expected.values()):
        raise ValueError('Invalid final native antenna counts')
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        script = tmp/'check.tcl'
        script.write_text('read_db $::env(M02_ANTENNA_DB)\ncheck_antennas -report_file antennas.log\nexit\n')
        subprocess.run([str(executable),'-no_init','-threads','1','-metrics','metrics.json','-exit',str(script)],
                       cwd=tmp, env=dict(os.environ,M02_ANTENNA_DB=str(database.resolve())),
                       capture_output=True,check=True,timeout=180)
        observed = json.loads((tmp/'metrics.json').read_bytes())
        if any(observed.get(k)!=v for k,v in expected.items()):
            raise ValueError('Reopened route database disagrees with final antenna counts')
        archived = report.read_bytes()
        if archived != (tmp/'antennas.log').read_bytes():
            raise ValueError('Reopened route database disagrees with final antenna report')
    return dict(violatingNets=expected[metric_names[0]],violatingPins=expected[metric_names[1]],
                reportSha256=hashlib.sha256(archived).hexdigest())


def verify_final_gds(database, gds, openroad, klayout):
    dependencies = (Path(__file__).with_name('m02_final_gds_readback.py'),
                    Path(__file__).with_name('m02_check_routed_database.tcl'))
    return collection_check(_check_final_gds, (database, gds, openroad, klayout), dependencies)


def _check_final_gds(database, gds, openroad, klayout):
    connectivity = verify_routed_database(database, openroad)
    return dict(verify_stream_placement(database, gds, openroad, klayout), routedDatabase=connectivity)


def verify_stream_placement(database, gds, openroad, klayout):
    macro = Path(__file__).with_name('m02_final_gds_readback.py')
    with tempfile.TemporaryDirectory() as temporary:
        tmp = Path(temporary)
        inventory, script, output = (tmp/name for name in ('instances.tsv','extract.tcl','check.json'))
        script.write_text('read_db {'+str(database)+'}\nset b [ord::get_db_block]\n'
            'set f [open {'+str(inventory)+'} w]\nputs $f "[$b getName] [$b getDbUnitsPerMicron]"\n'
            'foreach i [$b getInsts] {puts $f "[[$i getMaster] getName] [$i getOrigin] [$i getOrient]"}\n'
            'close $f\nexit\n')
        subprocess.run([str(openroad),'-no_init','-threads','1','-exit',str(script)],stdout=sys.stderr,check=True,timeout=120)
        subprocess.run([str(klayout),'-b','-r',str(macro),'-rd','inventory='+str(inventory),
                        '-rd','stream='+str(gds),'-rd','output='+str(output)],stdout=sys.stderr,check=True,timeout=180)
        return json.loads(output.read_text())


def inspect(work, variant):
    logs = work / "logs" / variant
    reports = work / "reports" / variant
    results = work / "results" / variant
    route = logs / "5_2_route.json"
    finish = logs / "6_report.json"
    markers = reports / "5_route_drc.rpt"
    finish_log = logs / "6_report.log"
    files = [route, markers, finish, finish_log, reports / "6_finish.rpt", results / "5_2_route.odb"]
    files.extend(results / f"6_final.{ext}" for ext in ("odb", "def", "gds", "spef", "sdc"))

    def identity(path):
        info = path.stat()
        return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns

    initial = {source: identity(source) for source in files}
    errors = validate_route_drc(json.loads(route.read_bytes()))
    if markers.stat().st_size != 0:
        raise ValueError("Detailed routing still has markers")
    metrics = read_native_metrics(finish, finish_log.read_text())
    artifacts = {}
    for source in files:
        size = source.stat().st_size
        if source != markers and size == 0:
            raise ValueError(f"Empty native product {source}")
        with source.open("rb") as stream:
            hasher = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                hasher.update(chunk)
            digest = hasher.hexdigest()
        artifacts[str(source.relative_to(work))] = {"bytes": size, "sha256": digest}
    for source in files:
        if identity(source) != initial[source]:
            raise ValueError(f"Native product changed during finish inspection: {source}")
    return {"variant": str(variant), "work": str(work.resolve()), "routerDrcCount": errors,
            "nativeMetrics": metrics, "nativeArtifacts": artifacts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("variant", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(inspect(args.work, args.variant), indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
