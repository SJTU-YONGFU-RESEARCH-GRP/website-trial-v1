#!/usr/bin/env python3
"""Host-side runner for the source-derivative generation producer.

Runs `scripts/acg_cellgen/source_derivative.py` inside the pinned research KLayout image with
every referenced file mounted read-only at its canonical absolute path and a fresh output
directory mounted read/write. This is the executable form of the generation source; the server
stage will reuse exactly this argv construction once wired.

CLI: run_source_derivative.py --request request.json --output fresh-dir [--image sha256:...]
"""
import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DEFAULT_IMAGE = 'sha256:412b8b51f1d635cea96e970e50e5c72a5bd3047c23ff71c64de68b5cd57bdfe4'
DEFAULT_ROOT = '/home/duhaochen/.local/share/containers/storage'
DEFAULT_RUNROOT = '/tmp/codex-podman-runtime/containers'
PRODUCER = Path(__file__).resolve().parent / 'source_derivative.py'
TIMEOUT_SECONDS = 120


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def referenced_paths(request):
    paths = [request['parent']['gds']['path'], request['parent']['source']['path'],
             request['parent']['lef']['path'], request['layerMapSource']['path'],
             request['lefWriter']['path']]
    paths += [cell['netlist']['path'] for cell in request['cells']]
    return sorted(set(paths))


def build_argv(request, request_path, work, container_output, image, root, runroot):
    name = 'acg-source-derivative-v1'
    argv = ['podman', '--root', root, '--runroot', runroot, 'run', '--name', name, '--rm',
            '--read-only', '--network=none', '--user', '0:0', '--cgroups=disabled',
            '--tmpfs', '/tmp:rw,mode=1777', '--env', 'HOME=/tmp', '--env', 'OMP_NUM_THREADS=1',
            '--env', 'ACG_DERIVATIVE_INPUT=' + str(request_path),
            '--env', 'ACG_DERIVATIVE_OUTPUT=' + str(container_output),
            '-v', str(PRODUCER) + ':' + str(PRODUCER) + ':ro',
            '-v', str(request_path) + ':' + str(request_path) + ':ro',
            '-v', str(work) + ':' + str(work) + ':rw']
    for path in referenced_paths(request):
        argv += ['-v', path + ':' + path + ':ro']
    argv += ['--entrypoint', 'klayout', image, '-b', '-r', str(PRODUCER)]
    return argv


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--image', default=DEFAULT_IMAGE)
    parser.add_argument('--podman-root', default=DEFAULT_ROOT)
    parser.add_argument('--podman-runroot', default=DEFAULT_RUNROOT)
    parser.add_argument('--receipt', default=None)
    args = parser.parse_args()
    request_path = Path(args.request).resolve()
    output = Path(args.output).resolve()
    if not request_path.is_absolute() or not request_path.is_file():
        raise SystemExit('request must be an existing absolute file')
    if not output.is_absolute() or output.exists():
        raise SystemExit('fresh absolute output directory required')
    request = json.loads(request_path.read_text())
    for path in referenced_paths(request):
        if not Path(path).is_file():
            raise SystemExit('referenced file missing: ' + path)
    # The producer refuses to write into an existing directory, so it writes into a fresh
    # container-visible work directory that is moved to the requested path afterwards.
    work = Path(tempfile.mkdtemp(prefix='acg-source-derivative-work-')).resolve()
    container_output = work / 'geometry'
    argv = build_argv(request, request_path, work, container_output, args.image,
                      args.podman_root, args.podman_runroot)
    started = time.monotonic()
    process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                               start_new_session=True)
    try:
        log, _ = process.communicate(timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        try:
            subprocess.run(['podman', '--root', args.podman_root, '--runroot', args.podman_runroot,
                            'kill', '--signal', 'KILL', 'acg-source-derivative-v1'], timeout=5)
        finally:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
        shutil.rmtree(work, ignore_errors=True)
        raise SystemExit('source derivative timed out')
    receipt = {
        'schemaVersion': 'acg.source-derivative-execution.v1',
        'exitCode': process.returncode,
        'elapsedSeconds': time.monotonic() - started,
        'image': args.image,
        'producer': {'path': str(PRODUCER), 'sha256': sha(PRODUCER)},
        'request': {'path': str(request_path), 'sha256': sha(request_path)},
        'argv': argv,
        'logTail': log[-4000:],
        'nativePvRun': False,
        'nativeSimulationRun': False,
    }
    if container_output.is_dir():
        shutil.move(str(container_output), str(output))
    else:
        output.mkdir(parents=True)
    # The producer records container-visible absolute paths. Rebase them onto the published output
    # directory so the receipt is self-consistent after the temporary work tree is removed.
    def rebase(path):
        if path.is_file():
            text = path.read_text()
            rebased = text.replace(str(container_output), str(output))
            if rebased != text:
                path.write_text(rebased)
    rebase(output / 'geometry-result.json')
    for cell_request in sorted(output.glob('*/request.json')):
        rebase(cell_request)
    # Per-cell generation evidence/verification may record container-visible paths; rebase them and
    # keep the geometry-result reference hashes consistent with the rebased bytes.
    artifact_refs = {}
    for key, filename in (('generationEvidence', 'generation-evidence.json'),
                          ('generationVerification', 'generation-verification.json')):
        for cell_file in sorted(output.glob('*/' + filename)):
            rebase(cell_file)
            artifact_refs[(cell_file.parent.name, key)] = cell_file
    result_path = output / 'geometry-result.json'
    if artifact_refs and result_path.is_file():
        result = json.loads(result_path.read_text())
        changed = False
        for cell in result.get('cells', []):
            for key in ('generationEvidence', 'generationVerification'):
                evidence_file = artifact_refs.get((cell.get('name'), key))
                reference = cell.get(key)
                if evidence_file is None or not isinstance(reference, dict):
                    continue
                digest = sha(evidence_file)
                if reference.get('sha256') != digest:
                    reference['sha256'] = digest
                    changed = True
        if changed:
            result_path.write_text(json.dumps(result, indent=2) + '\n')
    (output / 'producer-run.log').write_text(log)
    shutil.rmtree(work, ignore_errors=True)
    receipt_path = Path(args.receipt).resolve() if args.receipt else output / 'execution.json'
    receipt_path.write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps({'exitCode': process.returncode, 'elapsedSeconds': receipt['elapsedSeconds'],
                      'result': str(output / 'geometry-result.json')}))
    sys.exit(process.returncode)


if __name__ == '__main__':
    main()
