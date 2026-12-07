"""Replay both CTS checkpoints with placement-estimated parasitics and report overloaded driver pins."""
import argparse
import fcntl
import os
import subprocess
import tempfile
from pathlib import Path

from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_sampled_routing_recovery import verified_log_lines

PROBE = """read_liberty $::env(PROBE_LIB)
read_db -hier $::env(PROBE_DB)
read_sdc $::env(PROBE_SDC)
source $::env(PROBE_RC)
set_propagated_clock [all_clocks]
estimate_parasitics -placement
report_check_types -max_capacitance -violators -digits 6 > $::env(PROBE_REPORT)
set fd [open $::env(PROBE_INSTANCES) w]
foreach inst [[ord::get_db_block] getInsts] {
 puts $fd "[ $inst getName ]\\t[[$inst getMaster] getName]"
}
close $fd
"""


def probe(plan_path, entries_path, output, timeout):
    plan = read(plan_path)
    entries = read(entries_path)
    if entries['plan']!=ref(plan_path) or set(plan['branches'])!={'official','research'}:
        raise ValueError('Native routing entries differ from paired plan')
    output.mkdir(exist_ok=True,parents=True)
    script = output/'measure.tcl'
    with (output/'probe.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if script.exists() and script.read_text()!=PROBE:
            raise ValueError('Probe script differs')
        if not script.exists():
            script.write_text(PROBE)
        for side,branch in plan['branches'].items():
            d = output/side
            d.mkdir(exist_ok=True)
            progress = entries['branches'][side]['progress']
            log = Path(progress['logPath'])
            if log.parent.parent!=plan_path.parent/side:
                raise ValueError('Route log belongs to a different branch')
            lines = verified_log_lines(log,progress,branch)
            rc, = [Path(line[len('source '):]) for line in lines
                   if line.startswith('source ') and line.endswith('/setRC.tcl')]
            lib, = map(Path,branch['effective']['LIB_FILES'])
            exe, = map(Path,branch['effective']['OPENROAD_EXE'])
            if 'read_liberty '+str(lib) not in lines:
                raise ValueError('Selected Liberty differs from native run')
            db,sdc = (checked(branch[k]) for k in ('database','constraints'))
            inputs=dict(plan=ref(plan_path),branch=side,db=ref(db),sdc=ref(sdc),
                        liberty=ref(lib),rc=ref(rc),script=ref(script),simulator=ref(exe))
            receipt=d/'measured.json'
            if receipt.exists():
                old=read(receipt)
                if not all(old.get(k)==v for k,v in inputs.items()):
                    raise ValueError('Existing probe differs from selected inputs')
                for key in ('masters','report','log'):
                    checked(old[key])
                continue
            attempt=Path(tempfile.mkdtemp(prefix='attempt-',dir=d))
            report,masters,native_log=(attempt/name for name in ('violations.rpt','masters.tsv','run.log'))
            with native_log.open('w') as stream:
                subprocess.run([str(exe),'-no_init','-exit','-threads','1',str(script)],cwd=attempt,
                               stdout=stream,stderr=subprocess.STDOUT,timeout=timeout,check=True,
                               env=dict(os.environ,PROBE_LIB=str(lib),PROBE_DB=str(db),PROBE_SDC=str(sdc),
                                        PROBE_RC=str(rc),PROBE_REPORT=str(report),PROBE_INSTANCES=str(masters)))
            if not report.is_file() or not masters.stat().st_size:
                raise ValueError('Missing completed driver probe')
            save(receipt,dict(**inputs,report=ref(report),masters=ref(masters),log=ref(native_log)))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('plan','entries','output'):
        parser.add_argument(arg,type=Path)
    parser.add_argument('--timeout',type=int,default=120)
    args=parser.parse_args()
    if args.timeout<=0:
        parser.error('timeout must be positive')
    probe(args.plan.resolve(),args.entries.resolve(),args.output.resolve(),args.timeout)
