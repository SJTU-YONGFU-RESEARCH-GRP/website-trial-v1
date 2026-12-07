"""Screen a measured buffer table at the same CTS checkpoint before admitting a new route attempt."""
import argparse
import fcntl
import os
import re
import subprocess
from pathlib import Path

from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save

REPAIR = """
set before [llength [[ord::get_db_block] getInsts]]
repair_design -verbose
set after [llength [[ord::get_db_block] getInsts]]
puts "M02_REPAIR_INSTANCES $before $after"
estimate_parasitics -placement
report_check_types -max_capacitance -violators -digits 6 > after.cap
report_check_types -max_slew -violators -digits 6 > after.slew
"""


def compare(source, output):
    comparison = read(source)
    native = read(checked(comparison['probe']))
    script = checked(comparison['script'])
    output.mkdir(exist_ok=True, parents=True)
    if comparison['branches']['original']['library'] != native['liberty']:
        raise ValueError('Original library differs from the selected CTS probe')
    # Use the same check commands and precision as the independently archived pre-repair reports.
    experiment = output/'repair.tcl'
    experiment.write_text(script.read_text() + REPAIR)
    rows = {}
    for side, branch in comparison['branches'].items():
        folder = output/side
        folder.mkdir(exist_ok=True)
        env = dict(os.environ, PROBE_LIB=str(checked(branch['library'])), PROBE_DB=str(checked(native['db'])),
                   PROBE_SDC=str(checked(native['sdc'])), PROBE_RC=str(checked(native['rc'])),
                   PROBE_REPORT=str(folder/'before.cap'), PROBE_SLEW=str(folder/'before.slew'))
        log = folder/'run.log'
        with log.open('w') as stream:
            subprocess.run([checked(native['simulator']), '-no_init', '-exit', '-threads', '1', experiment],
                           cwd=folder, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=300)
        content = log.read_text()
        (before,after), = re.findall(r'^M02_REPAIR_INSTANCES (\d+) (\d+)$',content,re.M)
        result = dict(library=branch['library'],log=ref(log),instanceDelta=int(after)-int(before))
        for kind in ('cap','slew'):
            original = folder/('before.'+kind)
            repaired = folder/('after.'+kind)
            if original.read_bytes() != checked(branch[kind]).read_bytes():
                raise ValueError('Pre-repair report differs from selected timing replay')
            result[kind] = dict(before=ref(original),after=ref(repaired),
                                originalViolations=original.read_text().count('(VIOLATED)'),
                                residualViolations=repaired.read_text().count('(VIOLATED)'))
        rows[side] = result
    save(output/'verification.json',dict(comparison=ref(source),script=ref(experiment),branches=rows,
                                        scope='in-memory electrical repair with placement-estimated parasitics'))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('comparison',type=Path)
    p.add_argument('output',type=Path)
    args = p.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with (output/'comparison.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prior = output/'verification.json'
        if prior.exists():
            saved = read(prior)
            if saved['comparison'] != ref(args.comparison.resolve()):
                raise ValueError('Output directory belongs to another CTS comparison')
            checked(saved['script'])
            for branch in saved['branches'].values():
                checked(branch['library'])
                checked(branch['log'])
                for metric in ('cap','slew'):
                    for stage in ('before','after'):
                        checked(branch[metric][stage])
        compare(args.comparison.resolve(),output)
