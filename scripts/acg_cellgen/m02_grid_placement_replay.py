"""Evaluate a verified two-axis BUF measurement on the archived placement that requested it."""
import argparse
import os
import subprocess
from pathlib import Path

from m02_7t_dff_catalog import read, ref, load
from m02_clock_buffer_domain import apply_measured_limits
from m02_ibex_finish_from_floorplan import checked, save
from m02_placement_pin_slew import tables
from m02_verify_placement_slew_grid import checked_comparison
from repair_resize_semantics_v1 import library_cells


def replay(source, directory):
    comparison = checked_comparison(directory)
    provenance = load(comparison['plan'])
    audit = load(provenance['observations'])
    old = load(provenance['publication'])
    revised = load(comparison['measurement'])
    selected = read(source/'selected-load-grid.json')
    if audit['measurement'] != selected['measurement'] or audit['measurement'] != provenance['publication']:
        raise ValueError('Placement and measured library belong to different buffers')
    master = audit['master']
    merged = checked(selected['library']).read_text()
    old_file, new_file = [checked(item['artifacts']['scanLibcharLiberty']) for item in (old, revised)]
    backend, _, _ = apply_measured_limits(old, master, old_file, merged)
    if backend != checked(audit['library']).read_text():
        raise ValueError('Source library does not reproduce the deployed timing model')
    original = library_cells(merged)[master]
    modified = merged.replace(original, library_cells(new_file.read_text())[master])
    revised_backend, axes, transition = apply_measured_limits(revised, master, new_file, modified)
    output = directory/'fixed-placement-replay'
    output.mkdir(exist_ok=True)
    lib = output/'buffer-only.lib'
    lib.write_text(revised_backend)
    # Use all original offending pins for slew readback. The constraint report covers the entire chip.
    previous = tables(checked(audit['detail']).read_text())
    pins = output/'pins.txt'
    pins.write_text(''.join(p+'\n' for p in sorted(set(previous['max slew']) | set(previous['max capacitance']))))
    results = {}
    for name, model in [('baseline', checked(audit['library'])), ('expanded', lib)]:
        report, slews, log = [output/(name+suffix) for suffix in ('.rpt','.tsv','.log')]
        env = dict(os.environ, M02_LIBRARY=str(model), M02_DATABASE=str(checked(audit['database'])),
                   M02_SDC=str(checked(audit['sdc'])), M02_RC=str(checked(audit['rc'])), M02_PINS=str(pins),
                   M02_REPORT=str(report), M02_SLEWS=str(slews), M02_INPUT_PIN='A')
        with log.open('w') as stream:
            subprocess.run([checked(audit['tool']), '-threads', '2', '-exit', checked(audit['script'])],
                           env=env, stdout=stream, stderr=subprocess.STDOUT, check=True)
        if name=='baseline' and (report.read_bytes()!=checked(audit['detail']).read_bytes()
                                 or slews.read_bytes()!=checked(audit['pins']).read_bytes()):
            raise ValueError('Fixed placement does not reproduce archived measurements')
        summary = tables(report.read_text())
        results[name] = dict(library=ref(model), report=ref(report), pinSlews=ref(slews), log=ref(log),
                             counts={key:len(summary.get(key, {})) for key in ('max slew','max capacitance')})
    save(output/'comparison.json', dict(grid=comparison['measurement'], placement=provenance['observations'],
         inputSlewNs=axes[0], outputLoadPf=axes[1], observedMaxTransitionNs=transition, arms=results))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('directory',type=Path)
    args = parser.parse_args()
    replay(args.source.resolve(), args.directory.resolve())
