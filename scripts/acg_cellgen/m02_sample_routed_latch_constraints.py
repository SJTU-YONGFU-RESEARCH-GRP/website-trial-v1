"""Prepare or measure the six routed-latch constraints under the selected point's model."""
from collections import deque
import argparse
import fcntl
import json
import os
import pwd
from pathlib import Path
import subprocess
import sys

from m02_7t_latch_constraint import constraint_attempt, KITS, ROOT, RESUMABLE_DEADLINE
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_sample_routed_latch_timing import selected
from sequential_latch_capacitance_v1 import require


def libcharx_python():
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    return Path(os.environ.get('M02_LIBCHARX_PYTHON') or home/'LibCharX/.venv/bin/python').absolute()


def advance(point, publication, inputs, out, prepare_only, read_progress=False, *, completed_only=False):
    function, _, sweep = selected(point,publication)
    handoff = read(inputs)
    if publication.name=='functional.json':
        require(inputs==publication.with_name('extracted-latch.json') and handoff['point']==point
                and handoff['netlist']==function['input'],'Foreign folded constraint inputs')
        pex=function['input']
        source_args=['--folded-function',str(publication)]
    else:
        extraction = checked(handoff['extraction'])
        local_function = extraction.parent/'directed-function/receipt.json'
        require(handoff['point']==point and handoff['publication']==ref(publication)
                and handoff['function']==ref(local_function) and load(handoff['function'])==function
                and handoff['pex']==sweep['extracted']==read(extraction)['netlist']
                and handoff['model']==function['modelManifest'], 'Foreign routed constraint inputs')
        pex=handoff['pex']
        source_args=['--routed-source',str(extraction)]
    records = {}
    failures = []
    partial = {}
    completed = {}
    rejected = {}
    kit = Path(__file__).with_name('m02_7t_latch_constraint.py')
    interpreter = str(libcharx_python())
    pending = deque(KITS)
    while pending:
        arc = pending.popleft()
        work = out/'plans'/arc if prepare_only else constraint_attempt(out,arc)
        command = [interpreter,str(kit),str(ROOT),str(work),arc,*source_args,'--resume']
        prefix = None
        if read_progress:
            if completed_only and not (work/'result.json').is_file():
                continue
            from m02_sample_latch import read_constraint_trials
            if not (work/'trials.json').is_file() and not (work/'result.json').is_file():
                continue
            verified = read_constraint_trials(work,arc,command)
            if 'result' not in verified:
                prefix = verified
        else:
            if prepare_only:
                command.append('--check-only')
            with (out/(arc+'.log')).open('a') as log:
                acquired = subprocess.run(command,stdout=log,stderr=subprocess.STDOUT)
                # This exit requires new authenticated trials and confirmed simulator cleanup.
                if acquired.returncode == RESUMABLE_DEADLINE and not prepare_only:
                    pending.append(arc)
                    print('Queued verified trial history for the next acquisition round',file=log,flush=True)
                    continue
            if acquired.returncode:
                failures.append(arc)
                continue
        request=read(work/'request.json')
        require(request['extractedNetlist']==pex and request['bindings']['gds']==sweep['gds']
                and request['models']['entry']==function['model'] and request['models']['files']==function['models'],
                'Constraint acquisition changed its measured input')
        if prefix is not None:
            require(prefix['arc']==arc and prefix['request']==ref(work/'request.json'),'Wrong partial constraint receipt')
            partial[arc] = prefix
            continue
        record=ref(work/('prepared.json' if prepare_only else 'result.json'))
        receipt = load(record)
        require(receipt['arc']==arc and receipt['request']==ref(work/'request.json'),'Wrong constraint receipt')
        if read_progress:
            require(verified['result']==record,'Constraint result changed during replay')
        if arc == 'pulse_G_high' and not prepare_only:
            if receipt.get('status') != 'TESTED_CONSERVATIVE_WIDTH_ONLY':
                if read_progress:
                    rejected[arc] = verified
                else:
                    with (out/(arc+'.log')).open('a') as log:
                        print('High-pulse measurement rejected:', receipt.get('status'), file=log)
                failures.append(arc)
                continue
            from m02_latch_isolation_control import verify_control
            from sequential_latch_promotion_v1 import tested_high_width
            if not read_progress:
                verify_control(record)
                tested_high_width(record)
        if read_progress:
            completed[arc] = verified
        records[arc]=record
    summary=dict(point=point,inputs=ref(inputs),records=records,failedArcs=failures)
    if read_progress:
        if rejected:
            summary['rejectedResults'] = rejected
        summary['verifiedResults'] = completed
        summary['verifiedPrefixes'] = partial
        summary['pendingArcs'] = [arc for arc in KITS if arc not in records and arc not in failures]
        return summary
    save(out/('plans.json' if prepare_only else 'acquisition.json'),summary)
    if failures:
        raise ValueError('Constraint stages failed: '+', '.join(failures))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('point')
    parser.add_argument('publication',type=Path)
    parser.add_argument('inputs',type=Path)
    parser.add_argument('out',type=Path)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--read-progress', action='store_true')
    modes.add_argument('--prepare-only',action='store_true')
    args=parser.parse_args()
    interpreter = libcharx_python()
    if Path(sys.executable) != interpreter:
        os.execv(interpreter,[str(interpreter),*sys.argv])
    out=args.out.resolve()
    if args.read_progress:
        print(json.dumps(advance(args.point,args.publication.resolve(),args.inputs.resolve(),out,False,read_progress=True),indent=2))
        sys.exit(0)
    out.mkdir(parents=True,exist_ok=True)
    with (out/'sample.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        advance(args.point,args.publication.resolve(),args.inputs.resolve(),out,args.prepare_only)
