"""Check whether a data pulse leaks through a closed extracted latch."""
import argparse
import fcntl
import math
from pathlib import Path

from dff_producer import crossings
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_latch_fault_window import verify_fault_deck
from m02_latch_narrow_response import capture


def levels(wave, path, width, falling=False, data_width_ps=None):
    with checked(wave).open() as stream:
        expected = ['time','v(sd_d)','v(sd_g)','v(sd_q)'] if path=='direct' else ['time','v(d)','v(gate_n)','v(q)']
        if stream.readline().lower().split()[:4]!=expected:
            raise ValueError('Unexpected waveform channels')
        rows = [list(map(float,line.split()[:4])) for line in stream]
    if (any(len(row)!=4 or not all(map(math.isfinite,row)) for row in rows)
            or any(not 0<b[0]-a[0]<=5.01e-12 for a,b in zip(rows,rows[1:]))):
        raise ValueError('Incomplete waveform')
    if falling:
        rows = [[t,1.8-d,g,1.8-q] for t,d,g,q in rows]
    closed = crossings(rows,2,1.44,True)[-1]
    reopened = crossings(rows,2,1.44,False)[-1]
    actual = crossings(rows,2,.9,False)[-1]-crossings(rows,2,.9,True)[-1]
    up, = crossings(rows,1,.36,True)
    down, = crossings(rows,1,.36,False)
    if (abs(actual-width)>1e-12 or not closed<up<down<reopened
            or max(row[1] for row in rows if up<=row[0]<=down)<1.44
            or rows[-1][0]<reopened+2e-9):
        raise ValueError('Incomplete gate or data excursion')
    if data_width_ps is not None:
        rise, = crossings(rows,1,.9,True)
        fall, = crossings(rows,1,.9,False)
        if abs((fall-rise)*1e12-data_width_ps)>1:
            raise ValueError('Measured data pulse differs from requested width')
    before = [row[3] for row in rows if closed-100e-12<=row[0]<closed]
    if not before or max(before)>.36:
        raise ValueError('Latch did not establish its initial output state')
    peak = max(row[3] for row in rows if closed<=row[0])
    if falling:
        return dict(minimumV=1.8-peak,heldHigh=peak<=.36,reachedLow=peak>=1.44)
    return dict(peakV=peak, heldLow=peak<=.36, reachedHigh=peak>=1.44)


def probe(publication,out,width_ps,falling=False,data_width_ps=None):
    published = read(publication)
    prior = load(published['response'])
    req = load(load(prior['shortSource'])['request'])
    template = load(published['request'])
    receipt = load(published['publishedCheck'])
    if (receipt['request']!=published['request']['sha256']
            or receipt['gds']!=published['storedGdsSha256']
            or receipt['liberty']!=published['storedLibertySha256']
            or template['testedHighPulse']!=prior['wideSource']
            or template['sourceProvenance']['latchMeasurements']['modelEntry']!=req['models']['entry']
            or template['extractedNetlist']!=req['extractedNetlist']):
        raise ValueError('Different extracted latch')
    for binding in [req['extractedNetlist'],*req['models']['files']]:
        checked(binding)
    paths = {}
    for path in ('direct','independent'):
        source = prior['paths'][path]['short'][0]
        deck = checked(source['deck']).read_text()
        includes = [line.split(maxsplit=1)[1].strip('"') for line in deck.splitlines()
                    if line.lower().startswith('.include ')]
        if includes != [str(checked(req['models']['entry'])), str(checked(req['extractedNetlist']))]:
            raise ValueError('Stimulus includes a different extracted netlist or model')
        pair = {}
        for kind in ('capture','fault'):
            item = capture(source,path,req,prior['assessedSeconds'],
                           width_ps*1e-12,out/path/kind,always_open=kind=='fault',
                           raw_wave=True,return_to_low=True,falling_data=falling,data_width_ps=data_width_ps)
            pair[kind] = dict(**item,**levels(item['wave'],path,width_ps*1e-12,falling,data_width_ps))
        verify_fault_deck(pair,path)
        paths[path] = pair
    held, switched = ('heldHigh','reachedLow') if falling else ('heldLow','reachedHigh')
    result = dict(publication=ref(publication),widthPs=width_ps,paths=paths,
                  distinguishes=all(p['capture'][held] and p['fault'][switched] for p in paths.values()))
    if data_width_ps is not None:
        result['dataWidthPs']=data_width_ps
    if falling:
        result['dataPulse']='negative'
    save(out/'verification.json',result)


def compare_gate_widths(reference, current, output, data_width_ps):
    reports = [read(file) for file in (reference,current)]
    first,second = reports
    if (first['publication']!=second['publication'] or first['widthPs']==second['widthPs']
            or first.get('dataPulse','positive')!=second.get('dataPulse','positive')):
        raise ValueError('Comparison requires the same latch and polarity with different gate widths')
    falling = first.get('dataPulse')=='negative'
    observations = {}
    for path in ('direct','independent'):
        observations[path] = {}
        for kind in ('capture','fault'):
            signatures = []
            values = []
            for report in reports:
                item = report['paths'][path][kind]
                lines = checked(item['deck']).read_text().splitlines()
                gate = 'VIN_G ' if path=='direct' else 'VGATE_N '
                data = 'VIN_D ' if path=='direct' else 'VD '
                gate_line, = [line for line in lines if line.startswith(gate)]
                data_line, = [line for line in lines if line.startswith(data)]
                prefix,points = data_line.split('PWL(')
                signatures.append(([line for line in lines if line not in (gate_line,data_line)],
                                   prefix,list(map(float,points.rstrip(')').split()))))
                observed = levels(item['wave'],path,report['widthPs']*1e-12,falling,data_width_ps)
                if any(item[k]!=v for k,v in observed.items()):
                    raise ValueError('Archived output differs from waveform')
                values.append(observed)
            a,b = signatures
            if a[:2]!=b[:2] or len(a[2])!=len(b[2]) or a[2][1::2]!=b[2][1::2] or any(
                    abs(x-y)>1e-18 for x,y in zip(a[2][::2],b[2][::2])):
                raise ValueError('Test benches differ outside the gate stimulus')
            observations[path][kind]=values
    save(output,dict(reference=ref(reference),current=ref(current),dataWidthPs=data_width_ps,
                     gateWidthsPs=[r['widthPs'] for r in reports],observations=observations))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('publication',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('width_ps',type=int)
    parser.add_argument('--falling',action='store_true',help='Start high and apply a returning low data pulse')
    parser.add_argument('--data-width-ps',type=int,help='Hold data width at the 50 percent crossings fixed while varying the gate')
    parser.add_argument('--compare-gate-with',type=Path,help='Verify that only the gate stimulus differs from this previous result')
    args = parser.parse_args()
    if args.compare_gate_with and args.data_width_ps is None:
        parser.error('A gate comparison requires --data-width-ps')
    args.output.mkdir(parents=True,exist_ok=True)
    with (args.output/'probe.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        probe(args.publication.resolve(),args.output.resolve(),args.width_ps,args.falling,args.data_width_ps)
        if args.compare_gate_with:
            compare_gate_widths(args.compare_gate_with.resolve(),args.output/'verification.json',
                                args.output/'gate-comparison.json',args.data_width_ps)
