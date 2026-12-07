"""Restore measured assertion and power views after correcting a DFF clock width."""
import argparse
import fcntl
from pathlib import Path
import subprocess
import sys

from dff_producer import require
from m02_7t_dff_catalog import load,read,ref
from m02_acquire_dff_pair import run as acquire
from m02_advance_dff_candidate import advance,verified_change
from m02_ibex_finish_from_floorplan import checked, save
from m02_release_dff_event_pair import release
from m02_selected_assertion_timing import compare


def confirm_restored(current, final, output):
    """Bind the repaired clock selection to the final web and effective Ibex power views."""
    start=read(current/'delivery.json')
    finish=load(final)
    first=load(start['qualification'])
    last=load(finish['qualification'])
    initial=load(first['dffClockWidths'])
    selected=load(last['dffClockWidths'])
    require(initial['candidate']==start['candidate']==first['candidate']
            and selected['candidate']==finish['candidate']==last['candidate']
            and initial['coordinate']==selected['coordinate']==first['coordinate']==last['coordinate'],
            'Width recovery crosses candidates or coordinates')
    backend=checked(final).parent/'ibex-preparation'
    clocks=read(backend/'web-clock-widths.json')
    joint=read(backend/'joint-dff-power.json')
    cells=selected['cells']
    expected={m:r['openstaPs'] for m,r in initial['cells'].items()}
    require(len(expected)==2 and set(expected)==set(cells)==set(joint['cells'])
            and clocks['openstaPs']==expected and clocks['candidate']==joint['candidate']==finish['candidate']
            and clocks['qualification']==joint['qualification']==finish['qualification']
            and clocks['liberty']==joint['liberty'] and clocks['inputs']==joint['inputs'],
            'Final Ibex clock and power views differ from the repaired selection')
    effective=load(joint['inputs'])
    checked(joint['liberty'])
    require(joint['liberty']==effective['views']['liberty']
            and effective['receipt']==last['library'], 'Final synthesis input belongs to another library')
    quiet=load(joint['leakage'])
    for master,row in cells.items():
        record=joint['cells'][master]
        require(row['source']==initial['cells'][master]['source'] and row['openstaPs']==expected[master]
                and set(expected[master])=={'low','high'}
                and record['events']==36 and record['leakageStates']==12 and record['powerChecks']==10
                and quiet['cells'][master]['source']==last['dffSelectedQuiet'][master],
                'Restored cell lost its measured clock limits or power coverage: '+master)
    save(output/'restored-delivery.json', dict(original=ref(current/'delivery.json'),delivery=final,
         qualification=finish['qualification'],clockReadback=ref(backend/'web-clock-widths.json'),
         jointPower=ref(backend/'joint-dff-power.json'),openstaPs=expected))


def restore(current, previous, joint, prior_plan, fixtures, output):
    data=read(current/'delivery.json')
    inputs=load(data['inputs'])
    original=load(read(previous/'delivery.json')['inputs'])
    report=read(joint)
    master=report['master']
    selection=read(current/'web/dff-clock-widths.json')
    target=selection['cells'][master]
    require(report['passed'] and target['openstaPs'][report['level']]==report['testedWidthPs']
            and selection['candidate']==data['candidate'] and inputs['coordinate']==original['coordinate']
            and set(inputs['pair'])==set(original['pair']) and len(inputs['pair'])==2,
            'Corrected web selection or coordinate differs')
    new_request=load(target['template'])
    require(load(load(target['source'])['bounds'][report['level']]['source'])['joint']==ref(joint)
            and inputs['pair'][master]['template']==target['template'],'Wrong width evidence selected')
    companion,=[name for name in inputs['pair'] if name!=master]
    other=checked(original['pair'][companion]['publication']).parent
    kept=verified_change(other)
    require({k:v for k,v in kept.items() if k!='selectedAssertionEvidence'}==load(inputs['pair'][companion]['template'])
            and 'selectedAssertionEvidence' in kept, 'Original companion contains other changes')
    historical=load(load(original['pair'][master]['template'])['selectedAssertionEvidence'])
    proof=output/'assertion.json'
    row=historical['cells'][master]
    supplemental=checked(row['supplemental']) if 'supplemental' in row else None
    result=compare(checked(data['qualification']),proof,checked(historical['acquisition']),
                   new_request['asyncControl']['kind'],supplemental)
    require(result['withinFivePercent'], 'Assertion differs from selected measurement')
    cat=checked(inputs['catalog']).parent
    entry,=[e for e in read(cat/'experimental-catalog.json')['cells'] if e['master']==master]
    pub=output/'published-assertion'
    subprocess.run([sys.executable,str(Path(__file__).with_name('m02_publish_dff_release.py')),str(pub),
                    '--catalog',str(cat),'--cell',entry['id'],'--scale',new_request['sourceProvenance']['thresholdVariant']['scale'],
                    '--selected-assertion',str(proof)],check=True)
    candidate=output/'assertion-candidate'
    advance(current,pub,candidate,fixtures,second=other)
    measurements=output/'events'
    acquire(candidate,measurements,[prior_plan])
    final=release(candidate,measurements,output/'published-events',fixtures,complete_leakage=True)
    confirm_restored(current,final,output)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('current','previous','joint','prior_plan','fixtures','output'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    with (args.output/'restore.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        restore(*(p.resolve() for p in vars(args).values()))
