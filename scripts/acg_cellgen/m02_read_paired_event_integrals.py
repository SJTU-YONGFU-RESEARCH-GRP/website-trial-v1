"""Read the five signed-current integrals at both native steps from a completed DFF event domain."""
import argparse
from pathlib import Path

from m02_7t_dff_catalog import load, ref
from m02_dff_event_refinement import record
from m02_refine_rejected_charge import signed_integrals
from sequential_latch_capacitance_v1 import require


def bound_waveforms(event, selection, receipt, verified):
    entry = load(receipt)
    folder = Path(receipt['path']).parent
    require(entry['fine']==ref(folder/'verification.json'), 'Fine result belongs to another event')
    fine = load(entry['fine'])
    request = load(fine['case'])
    require(fine['case']==ref(folder/'case.json') and fine['event']==request['entry']['event']['id']==event
            and fine['delivery']==selection['delivery'] and load(fine['selection'])['capture']==selection['capture'],
            'Event or selected library differs')
    if verified:
        waveform, log, result = entry['coarseTrace'], entry['coarseLog'], entry['coarseResult']
    else:
        waveform, log, result = entry['waveform'], entry['nativeLog'], entry['result']
    fine_result = load(fine['result'])
    coarse_result = load(result)
    require(fine_result['traceSha256']==fine['trace']['sha256'] and
            (coarse_result['status']=='PASS' and coarse_result['traceSha256']==waveform['sha256']
             if verified else coarse_result['status']=='ERROR' and coarse_result['error']==entry['reason']),
            'Native result differs from event status or waveform')
    for acquisition, wave, native, report in [('acquisition',fine['trace'],fine['nativeLog'],fine['result']),
                                               ('coarse-acquisition',waveform,log,result)]:
        require(all(binding==ref(folder/acquisition/name) for binding,name in
                    [(wave,'trace.txt'),(native,'native.log'),(report,'result.json')]),
                'Waveform, log or result belongs to another acquisition')
    return request['entry']['plan']['energyInterval'],waveform,log,fine


def inspect(domain_file, output):
    domain_ref = ref(domain_file)
    domain = load(domain_ref)
    selection = load(domain['selection'])
    events = selection['events']
    verified, rejected = domain['verified'], domain['rejected']
    require(not domain['pending'] and len(events)==len(set(events))==36 and
            set(verified).isdisjoint(rejected) and set(verified)|set(rejected)==set(events),
            'Complete disjoint 36-event inventory required')
    records = {}
    counts = {'5ps':0, '2.5ps':0, 'both':0}
    for event in events:
        receipt = (verified if event in verified else rejected)[event]
        bounds,waveform,log,fine = bound_waveforms(event,selection,receipt,event in verified)
        steps = {}
        for label, step, wave, native in [('5ps',5e-12,waveform,log),('2.5ps',2.5e-12,fine['trace'],fine['nativeLog'])]:
            figures = signed_integrals(wave,native,bounds,step)
            figures['outsideLimit'] = [pin for pin, row in figures['integrals'].items() if not row['withinFivePercent']]
            counts[label] += int(not figures['outsideLimit'])
            steps[label] = figures
        counts['both'] += int(all(not values['outsideLimit'] for values in steps.values()))
        records[event] = dict(source=receipt, interval=bounds, steps=steps)
    require(ref(domain_file)==domain_ref, 'Domain changed during readback')
    record(output,dict(domain=domain_ref,events=records,allFiveWithinLimit=counts,eligibleForFlow=False))
    print(counts,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('domain',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    inspect(args.domain.resolve(),args.output.resolve())
