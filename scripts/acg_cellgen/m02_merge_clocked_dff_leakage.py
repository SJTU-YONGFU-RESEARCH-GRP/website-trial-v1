"""Replay both DFF leakage measurements in copies of the web-selected library."""
import argparse
import fcntl
from pathlib import Path

from char_bridge import groups
from dff_producer_request import require
from m02_7t_dff_catalog import load, read, ref
from m02_archive_library_views import tokens
from m02_candidate_clock_widths import inspect
from m02_dff_clock_width_view import probe as probe_clock
from m02_dff_quiet_leakage_view import probe as probe_leakage
from m02_ibex_finish_from_floorplan import checked, save
from m02_read_selected_dff_leakage import selected_tables
from m02_selected_dff_quiet_views import measured_rows, render
from measured_characterization_v1 import check_library_context


def merge(release, measurements, output, measured_release=None):
    inventory = inspect(release)
    selected = checked(inventory['selectedLiberty']).read_text()
    pair = load(read(release/'delivery.json')['inputs'])['pair']
    origin = inventory
    if measured_release is not None and measured_release != release:
        origin = inspect(measured_release)
        previous = load(read(measured_release/'delivery.json')['inputs'])['pair']
        require(origin['coordinate'] == inventory['coordinate'] and origin['cells'] == inventory['cells']
                and previous == pair, 'DFF publications differ between the measurement and target candidates')
    original = dict(groups(selected, 'cell'))
    web = load(inventory['qualification'])
    library = checked(web['library']).parent
    members = read(library/'export/library-manifest.json')['selection']['cells']
    functional = {member['masterName'] for member in members}
    antenna = read(checked(inventory['selectedLiberty']).parent/'antenna-views.json')['master']
    require(len(functional) == 8 and antenna not in functional and original.keys() == functional | {antenna},
            'Selected functional or antenna cell inventory differs')
    views = {}
    output.mkdir(parents=True, exist_ok=True)
    with (output/'merge.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for side in ('direct', 'alternate'):
            merged = selected
            cells = original.copy()
            probes = {}
            for role, cell in inventory['cells'].items():
                master = cell['master']
                request = load(cell['template'])
                binding = pair[master]
                proof_file = ref(measurements/role/'verification.json')
                proof = load(proof_file)
                identity = load(proof['inputs'])
                require(identity == dict(candidate=origin['candidate'], qualification=origin['qualification'],
                                         cell=cell, publication=binding['publication'], baseLiberty=binding['liberty']),
                        'Leakage measurements belong to another selection')
                progress = load(proof['measurements'])
                require(progress['inputs'] == proof['inputs'], 'Measurement inputs differ')
                rows = measured_rows(request, progress['states'], side)
                parent = checked(binding['liberty']).read_text()
                check_library_context(selected, parent)
                body = original[master]
                require(tokens(body) == tokens(dict(groups(parent, 'cell'))[master]) and merged.count(body) == 1,
                        'Selected cell differs from the measured parent')
                source = checked(proof['views'][side]['liberty']).read_text()
                require(source == render(request, parent, rows), 'Measured Liberty differs from waveform replay')
                cells[master] = dict(groups(source, 'cell'))[master]
                merged = merged.replace(body, cells[master], 1)
                probes[master] = (request, rows, cell['publishedPs'], proof_file)
            require(dict(groups(merged, 'cell')) == cells, 'Merged library differs from expected inventory')
            target = output/(side+'.lib')
            if target.exists():
                require(target.read_text() == merged, 'Existing derived library differs')
            else:
                target.write_text(merged)
            results = {}
            for master, (request, rows, widths, source) in probes.items():
                work = output/side/master
                work.mkdir(parents=True, exist_ok=True)
                selected_tables(request, target, {k: v for k, (_, v) in rows.items()})
                watts = probe_leakage(target, request, rows, work)
                clock = {k: probe_clock(request, target, k, v, work) for k, v in widths.items()}
                results[master] = dict(measurement=source, openstaWatts=watts, openstaClockPs=clock)
            views[side] = dict(liberty=ref(target), cells=results)
        receipt = dict(candidate=inventory['candidate'], parent=inventory['selectedLiberty'],
                       qualification=inventory['qualification'], views=views)
        if origin != inventory:
            receipt['measurementQualification'] = origin['qualification']
        save(output/'verification.json', receipt)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('release', 'measurements', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--measured-release', type=Path, help='Original candidate with identical DFF publications')
    args = parser.parse_args()
    merge(args.release.resolve(), args.measurements.resolve(), args.output.resolve(),
          args.measured_release.resolve() if args.measured_release else None)
