#!/usr/bin/env python3
"""Create a locked, opt-in ORFS detail-route template; not production enabled.

A caller must independently run genuine pin_access, apply the policy, preserve
routing guides, and place the validated filtered ODB in RESULTS_DIR. This helper
only patches the known ORFS script; it does not attest those prerequisites.
"""
import hashlib
from pathlib import Path

SOURCE_SHA256 = 'e4041889c5949b6ea62f6e0605588c8bcdc55ea62bf9b71c51474bfd5d560952'
LOAD = 'load_design 5_1_grt.odb 5_1_grt.sdc\n'
ARGS = '  log_cmd detailed_route {*}$all_args\n'
FILTERED_NAME = '5_1_grt.acg-filtered.odb'


def make_template(source: bytes, enable: bool) -> bytes:
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise ValueError('unsupported ORFS detail_route.tcl hash')
    if not enable:
        return source
    text = source.decode('utf-8')
    if text.count(LOAD) != 1 or text.count(ARGS) != 1:
        raise ValueError('unexpected ORFS routing structure')
    # The fixed name is produced by a separately verified process; it is not
    # supplied by a user or inferred from the branch label.
    text = text.replace(LOAD, f'load_design {FILTERED_NAME} 5_1_grt.sdc\n')
    text = text.replace(ARGS, '  lappend all_args -no_pin_access\n' + ARGS)
    return text.encode('utf-8')


def write_template(source: Path, destination: Path, enable: bool) -> None:
    data = make_template(source.read_bytes(), enable)
    with destination.open('xb') as output:
        output.write(data)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--experimental-filtered-odb', action='store_true')
    args = parser.parse_args()
    write_template(args.source, args.output, args.experimental_filtered_odb)
