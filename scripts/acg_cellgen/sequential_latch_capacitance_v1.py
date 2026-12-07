"""Hash-bound latch charge assembly; never grants library or flow admission."""
import bisect
import hashlib
import json
import math
from pathlib import Path
from sequential_bridge_contract import _rebuild, expected_metrics
from sequential_scoped_ff_liberty_v2 import capacitance_record_from_charge
from timestamp_bounds_ulp_v2 import interval_within_limit

def require(ok, message):
    if not ok: raise ValueError(message)

def finite(x):
    return type(x) in (int,float) and math.isfinite(x)

def ref(path):
    p=Path(path)
    return dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest())

def checked(r):
    require(isinstance(r,dict) and set(r)=={'path','sha256'},'exact artifact reference required')
    require(ref(r['path'])==r,'artifact hash mismatch')
    return Path(r['path']).read_bytes()

def close(a,b):
    return finite(a) and finite(b) and abs(a-b)<=max(abs(a),abs(b))*1e-12

def difference(a,b):
    require(finite(a) and finite(b),'nonfinite paired metric')
    return 0. if a==b==0 else abs(a-b)/max(abs(a),abs(b))

def trace(r):
    lines=checked(r).decode().splitlines()
    names=[x.lower() for x in lines[0].split()]
    require(len(set(names))==len(names) and names[0]=='time','ambiguous waveform columns')
    rows=[list(map(float,line.split())) for line in lines[1:] if line.strip()]
    require(len(rows)>=3 and all(len(x)==len(names) and all(map(finite,x)) for x in rows),
            'missing or invalid waveform')
    require(all(a[0]<b[0] for a,b in zip(rows,rows[1:])),'unordered waveform')
    return names,rows

def window(rows, start,end,maxgap):
    require(finite(start) and finite(end) and rows[0][0]<=start<end<=rows[-1][0],
            'actual waveform must strictly cover measurement window')
    times=[r[0] for r in rows]
    def at(t):
        i=bisect.bisect_left(times,t)
        if times[i]==t:return rows[i]
        a,b=rows[i-1:i+1]
        require(interval_within_limit(a[0], b[0], maxgap),
                'raw waveform gap at interpolation boundary exceeds declared step')
        w=(t-a[0])/(b[0]-a[0])
        return [t]+[x+(y-x)*w for x,y in zip(a[1:],b[1:])]
    lo=bisect.bisect_right(times,start);hi=bisect.bisect_left(times,end)
    data=[at(start)]+rows[lo:hi]+[at(end)]
    require(all(interval_within_limit(a[0],b[0],maxgap) for a,b in zip(data,data[1:])),
            'observed gap exceeds declared step')
    return data

def integral(rows,index):
    return sum((b[0]-a[0])*(a[index]+b[index])/2 for a,b in zip(rows,rows[1:]))

def measured(record, meta, path, pins):
    require(set(record)=={'measurement','spec','waveform','deck','process',
                         'voltageColumn','currentColumn'},'exact acquisition inventory required')
    m=json.loads(checked(record['measurement']));s=json.loads(checked(record['spec']))
    checked(record['deck']);process=json.loads(checked(record['process']))
    require(process.get('exitCode',process.get('returncode'))==0,'native acquisition did not succeed')
    for key in ('waveform','spec','deck','process'):
        if key in m:require(m[key]==record[key],'measurement artifact identity mismatch')
    if 'acquisitionPath' in m:require(m['acquisitionPath']==path,'wrong acquisition path')
    p=s['plan'];e=meta['event'];role=e['input']
    require(p['before']==e['before'] and p['after']==e['after'],'event state/edge mismatch')
    require(p['slewSeconds']==meta['coordinates'][0],'event slew mismatch')
    if 'meta' in s:
        require(s['meta']['event']==e and s['meta']['condition']==meta['condition'] and
                s['meta']['coordinates']==meta['coordinates'],'event coordinate mismatch')
    names,rows=trace(record['waveform'])
    require(record['voltageColumn'].lower() in names and record['currentColumn'].lower() in names,
            'missing actual voltage/current waveform')
    vi=names.index(record['voltageColumn'].lower());ci=names.index(record['currentColumn'].lower())
    expected_v=('v(sd_'+role.lower()+')' if path=='direct' else 'v('+pins[role].lower()+')')
    expected_i=('i(vin_'+role.lower()+')' if path=='direct' else 'i(v'+pins[role].lower()+')')
    require(record['voltageColumn'].lower()==expected_v and
            record['currentColumn'].lower()==expected_i,
            'source current / role binding mismatch')
    gap=s['maximumStepSeconds'];require(finite(gap) and gap>0,'invalid step')
    volts={};means={}
    span=meta['condition']['vddV']-meta['condition']['vssV']
    for phase in ('before','after'):
        intervals=s['baselineWindows'][phase];require(len(intervals)>=2,'quiet envelope missing')
        snapshots=[]
        for a,b in intervals:
            data=window(rows,a,b,gap)
            # This producer saves VSS-referenced voltage sources as absolute nodes.
            for signal in ('D','G','Q'):
                column=('v(sd_'+signal.lower()+')' if path=='direct' else
                        'v('+pins[signal].lower()+')')
                require(column in names,'missing actual full-state voltage waveform')
                target=meta['condition']['vssV']+span*e[phase][signal]
                index=names.index(column)
                require(all(abs(x[index]-target)<=span*.1 for x in data),
                        'wrong full-state plateau logic')
            snapshots.append(integral(data,vi)/(b-a))
        volts[phase]=snapshots[0]
        a,b=intervals[0];means[phase]=integral(window(rows,a,b,gap),ci)/(b-a)
    a,b=p['energyInterval'];data=window(rows,a,b,gap)
    t=m['measuredInputT50Seconds'];require(a<t<b,'measured input crossing outside event')
    raw=integral(data,ci);baseline=means['before']*(t-a)+means['after']*(b-t)
    q=m['signedDiagnosticInputChargeCoulombs']
    require(finite(q),'missing signed charge')
    # Actual native integral is retained separately; saved trace quadrature is
    # checked against it, without replacing the independently measured value.
    raw_entry=m['rawCharges'].get(record['currentColumn'].lower(),m['rawCharges'].get(role))
    require(isinstance(raw_entry,dict),'missing native current integral')
    require(close(raw,raw_entry['savedCoulombs']),'saved current integration differs')
    native=raw_entry['nativeCoulombs']
    require(difference(raw,native)<=.05,'native/saved current integral differs by >5%')
    require(difference(q,-native+baseline)<=.05,'signed baseline-corrected charge mismatch')
    edge='rise' if e['after'][role] else 'fall'
    result=capacitance_record_from_charge(dict(signedChargeC=q,
        measuredBeforeVoltageV=volts['before'],measuredAfterVoltageV=volts['after'],
        edge=edge,currentConvention='positive-into-cell',
        beforeWindowSeconds=s['baselineWindows']['before'][0],
        afterWindowSeconds=s['baselineWindows']['after'][0],
        rawReferences=dict(waveform=record['waveform'],chargeMeasurement=record['measurement'],
            beforePlateau=record['spec'],afterPlateau=record['spec'])))
    result.update(rawCurrentReplay=dict(savedChargeC=raw,nativeChargeC=native,
        signedBaselineRawChargeC=baseline),acquisition=record)
    return result

def assemble(contract, paired_events, *, binding_references):
    """Complete paired event inventory -> signed measured capacitance records.

    Admission still requires independent physical/model/source and event-budget
    verification. Hash authenticity and metric replay do not grant that authority.
    """
    c=_rebuild(contract);require(c['kind']=='negative_latch','latch contract required')
    require(isinstance(binding_references,list) and len(binding_references)>=1,
            'retained physical / paired verification references required')
    for r in binding_references:checked(r)
    events={k:m for k,m in expected_metrics(c,'full').items() if m['category']=='eventEnergy'}
    require(set(paired_events)==set(events),'complete exact latch event inventory required')
    candidates={};provenance={};pairs={}
    for key,meta in events.items():
        pair=paired_events[key];require(set(pair)=={'direct','independent'},'two paths required')
        d=measured(pair['direct'],meta,'direct',c['pins']);i=measured(pair['independent'],meta,'independent',c['pins'])
        require(pair['direct']['process']!=pair['independent']['process'],'independent process records required')
        qdiff=difference(d['transform']['signedChargeIntoCellC'],i['transform']['signedChargeIntoCellC'])
        cdiff=difference(d['metric']['value'],i['metric']['value'])
        require(max(qdiff,cdiff)<=.05,'paired charge/capacitance exceeds fixed 5%')
        role=meta['event']['input'];state=meta['event']['before']
        matches=[k for k,m in expected_metrics(c,'full').items() if m['category']=='capacitance'
            and m['condition']==meta['condition'] and m['coordinates']==meta['coordinates'][:1]
            and m['input']==role and m['state']==state]
        require(len(matches)==1,'event cannot map uniquely to capacitance coordinate')
        capkey=matches[0];candidates.setdefault(capkey,[]).append(d['metric']['value'])
        provenance.setdefault(capkey,[]).append(dict(eventKey=key,direct=d,independent=i))
        pairs[key]=dict(chargeRelativeDifference=qdiff,capacitanceRelativeDifference=cdiff)
    required={k for k,m in expected_metrics(c,'full').items() if m['category']=='capacitance'}
    require(set(candidates)==required,'missing capacitance state inventory')
    # Each state/edge may be measured at several declared loads; conservative max
    # is explicit. It never substitutes an unrelated state or device geometry.
    records={k:dict(value=max(v),unit='F') for k,v in candidates.items()}
    for r in binding_references:checked(r)
    for pair in paired_events.values():
        for acquisition in pair.values():
            for name in ('measurement','spec','waveform','deck','process'):checked(acquisition[name])
    return dict(schema='acg.latch-capacitance-assembly.v1',records=records,
        provenance=provenance,pairedComparisons=pairs,artifactHashesVerified=True,
        physicalBindingAuthoritative=False,eventBudgetAuthority=False,
        bindingReferences=binding_references,eligibleForFlow=False,
        projection='maximum actual measured effective C over declared loads per state/edge',
        fullModeQualified=False)

