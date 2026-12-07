"""Read actual Q voltages during the available opaque interval and its stuck-open control."""
import argparse
from pathlib import Path

from dff_producer import crossings
from sequential_latch_capacitance_v1 import window
from m02_latch_preconditioned_hold import refined_folder, waveform
from m02_selected_latch_width_scan import COORDINATES, checked, load, read, ref, selected_web, verify_challenge_probe
from m02_selected_dff_state_campaign import publish


def visibility(rows,start,end,low,high,gap):
    interval=window(rows,start,end,gap)
    low_edges=crossings(interval,3,low,True)
    high_edges=crossings(interval,3,high,True)
    first=start if interval[0][3]>=low else next(iter(low_edges),None)
    stable=None
    if interval[-1][3]>=high:
        stable=high_edges[-1] if high_edges else start
    return dict(timeToLowThresholdSeconds=None if first is None else first-start,
                stableHighBeforeReopeningSeconds=None if stable is None else end-stable)


def observed(binding,path,start,end,limit,high,gap):
    rows=waveform(binding,path)
    samples=[(t,q) for t,_,_,q in rows if start<=t<=end]
    if len(samples)<2:
        raise ValueError('Missing measured samples during the opaque interval')
    highest=max(q for _,q in samples)
    return dict(wave=binding,samples=len(samples),firstSeconds=samples[0][0],lastSeconds=samples[-1][0],
                maximumQV=highest,lowMarginV=limit-highest,visibility=visibility(rows,start,end,limit,high,gap),
                samplesAboveLowLimit=sum(q>limit for _,q in samples))


def replay(release,index,output):
    source=ref(index)
    selection=ref(release/'delivered-web-qualifications.json')
    entries=load(source)
    if set(entries)!=set(COORDINATES):
        raise ValueError('Expected all delivered coordinates')
    results={}
    for coordinate,files in entries.items():
        web=selected_web(release,coordinate)
        results[coordinate]={}
        for relative in files:
            phase_file=(release/relative).resolve(strict=True)
            phase=read(phase_file)
            report=verify_challenge_probe(release,web,coordinate,phase_file,persist=False)
            probe=load(phase['probe'])
            condition=report['condition']
            low,high=[condition['vssV']+f*(condition['vddV']-condition['vssV']) for f in (.2,.8)]
            measurement=report['measurement']
            width=phase['widthPs']
            if width in results[coordinate]:
                raise ValueError('Duplicate gate width')
            paths={}
            for path,item in measurement['paths'].items():
                rows=waveform(item['wave'],path)
                start=max(crossings(rows,1,high,True)[-1],crossings(rows,2,high,True)[-1])
                end=crossings(rows,2,high,False)[-1]
                fault=probe['paths'][path]['fault']['wave']
                if phase['paths'][path].get('refinedSampling',phase.get('refinedPath')==path):
                    fault=read(refined_folder(phase_file,phase['paths'][path])/path/'fault/raw-capture.json')['wave']
                gap=phase['policy']['maximumSampleGapSeconds']
                paths[path]=dict(endpoint=item['endpoint'],continuousSeconds=end-start,
                                 minimumSeconds=measurement['minimumDurationSeconds'],lowLimitV=low,
                                 capture=observed(item['wave'],path,start,end,low,high,gap),
                                 fault=observed(fault,path,start,end,low,high,gap))
            results[coordinate][width]=dict(candidate=report['candidate'],phase=ref(phase_file),paths=paths)
    checked(selection)
    checked(source)
    publish(output,dict(selection=selection,index=source,coordinates=results))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('release','index','output'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    replay(args.release.resolve(),args.index.resolve(),args.output.resolve())
