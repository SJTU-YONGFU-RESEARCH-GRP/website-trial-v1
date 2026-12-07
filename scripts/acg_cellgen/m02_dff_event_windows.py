"""Verify both state windows of a measured DFF event against the bridge contract."""
import argparse
import fcntl
from pathlib import Path

from dff_producer import ref, require
from m02_7t_dff_catalog import read
from m02_dff_pex_event import read_sources, run as replay_normal
from m02_ibex_finish_from_floorplan import checked, save
import sequential_bridge_contract as contract

from sequential_latch_capacitance_v1 import trace, window


def verified_entry(request,folder,pair):
    if 'inputs' in pair:
        index=pair['inputs']['index']
        require(pair['inputs']['request']==ref(request),'different normal-event request')
        replay_normal(request,index,folder,True)
        entry,_=read_sources(index)
        return entry,entry['contract']
    from m02_dff_control_event import analyze_case, prepare
    entry,decks=prepare(request,pair['event']['id'])
    stored=read(checked(pair['entry']))
    require(contract.canonical(entry)==contract.canonical(stored),'event plan changed')
    for side,text in decks.items():
        require(checked(pair['results'][side]['deck']).read_text()==text,'stored stimulus differs')
    require(contract.canonical(analyze_case(entry,folder))==contract.canonical(pair),'waveform remeasurement differs')
    original,_=read_sources(0 if entry['variant']=='set' else 16)
    return entry,original['contract']


def verify_windows(request,folder):
    pair=read(folder/'comparison.json')
    entry,c=verified_entry(request,folder,pair)
    ctrl='S' if entry['variant']=='set' else 'R'
    req=read(request)
    pins={k:req['pins'][v] for k,v in [('D','D'),('C','CLK'),('Q','Q'),(ctrl,'async'),('VDD','VDD'),('VSS','VSS')]}
    control=req['asyncControl']
    require(control['activeLevel']=='low' and control['pin']==pins[ctrl],'wrong asynchronous control')
    bound=contract.make_contract(c['kind'],pins,[entry['condition']],c['grids'],c['bracketPolicies'],
                                 c['stateWindowPolicy'],0)
    key,meta=next((k,m) for k,m in contract.expected_metrics(bound).items()
                  if m['category']=='eventEnergy' and m['event']==entry['event'] and m['coordinates']==entry['coordinates'])
    policy=meta['windowPolicy']
    paths={}
    for side,result in pair['results'].items():
        names,rows=trace(result['waveform'])
        nodes=({'C':'sd_c','D':'sd_d','Q':'sd_q',ctrl:'sd_'+ctrl.lower()} if side=='direct'
               else {'C':'nc','D':'nd','Q':'q',ctrl:'nctrl'})
        phases={}
        for phase in ('before','after'):
            start,end=entry['plan'][phase+'Interval']
            samples=window(rows,start,end,policy['maximumSampleGapSeconds'])
            windows={}
            for role,node in nodes.items():
                column=names.index('v('+node+')')
                points=[[row[0],row[column]] for row in samples]
                windows[role]=dict(expectedLevel=meta['event'][phase][role],startSeconds=start,endSeconds=end,
                    maxSampleGapSeconds=policy['maximumSampleGapSeconds'],samples=points)
            require(contract._windows(windows,meta['event'][phase],meta['condition'],policy),
                    'invalid logic window: '+side+' '+phase)
            phases[phase]=windows
        paths[side]=dict(waveform=result['waveform'],deembeddedEnergyJ=result['measurement']['deembeddedEnergyJ'],
                         windows=phases)
    proof=dict(source=ref(folder/'comparison.json'),request=ref(request),physicalPins=pins,
                metricKey=key,contextSha256=contract.digest(meta),windowPolicy=policy,paths=paths)
    return proof,entry,bound


def archive_windows(request,folder):
    with (folder/'bridge-windows.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return archive_verified(request,folder)


def archive_verified(request,folder):
    result,entry,bound=verify_windows(request,folder)
    output=folder/'state-windows.json'
    if output.exists():
        require(read(output)==result,'archived state windows differ')
    else:
        save(output,result)
    from sequential_scoped_ff_liberty_v2 import capacitance_record_from_charge
    pair=read(checked(result['source']))
    event=entry['event']
    role=event['input']
    key,= [k for k,m in contract.expected_metrics(bound).items()
           if m['category']=='capacitance' and m['condition']==entry['condition'] and m['input']==role
           and m['coordinates']==entry['coordinates'][:1] and m['state']==event['before']]
    transforms={}
    for side,row in pair['results'].items():
        measurement=row['measurement']
        before,after=measurement['measuredInputPlateauVolts']
        charge=capacitance_record_from_charge(dict(signedChargeC=measurement['signedChargeIntoCellC'],
            currentConvention='positive-into-cell',measuredBeforeVoltageV=before,measuredAfterVoltageV=after,
            edge='rise' if event['after'][role] else 'fall',beforeWindowSeconds=list(entry['plan']['beforeInterval']),
            afterWindowSeconds=list(entry['plan']['afterInterval']),rawReferences=dict(waveform=row['waveform'],
            chargeMeasurement=result['source'],beforePlateau=ref(output),afterPlateau=ref(output))))
        require(charge['metric']['value']==measurement['effectiveCapacitanceF'],'signed charge transform differs')
        transforms[side]=charge
    def relative(field):
        x,y=(row['transform'][field] for row in transforms.values())
        return abs(x-y)/max(abs(x),abs(y))
    require(relative('signedChargeIntoCellC')<=.05 and pair['relativeDifferences']['effectiveCapacitanceF']<=.05,
            'independent charge or capacitance differs')
    binding=dict(metricKey=key,request=result['request'],physicalPin=result['physicalPins'][role],
                 stateWindows=ref(output),comparison=result['source'],paths=transforms)
    cap=folder/'input-charge.json'
    if cap.exists():
        require(read(cap)==binding,'archived capacitance differs')
    else:
        save(cap,binding)
    return ref(output)


def collect(request,coverages,out):
    req=read(request)
    publication=ref(request.parent/'published-check.json')
    rows=[]
    for coverage in coverages:
        status=read(coverage)
        identity=status.get('inputs',status)
        require(identity['publication']==publication and identity['extractedNetlist' if 'results' in status
                else 'modelNetlist']==req['extractedNetlist'],'coverage publication or PEX differs')
        measured=status['results'] if 'results' in status else status['measured']
        rows.extend(row['receipt'] for row in measured.values())
    require(rows,'empty measured inventory')
    source,_=read_sources(0 if req['asyncControl']['kind']=='set' else 16)
    expected=contract.expected_metrics(source['contract'])
    by_category={name:{} for name in ('eventEnergy','capacitance')}
    for row in rows:
        folder=checked(row).parent
        state=archive_windows(request,folder)
        for category,file in [('eventEnergy',state),('capacitance',ref(folder/'input-charge.json'))]:
            entry=read(checked(file))
            key=entry['metricKey']
            require(key in expected and expected[key]['category']==category and key not in by_category[category],
                    'duplicate or unknown metric')
            by_category[category][key]=file
    missing={name:sorted(k for k,v in expected.items() if v['category']==name and k not in by_category[name])
             for name in by_category}
    result=dict(request=ref(request),publication=publication,conditions=req['conditions'],
                measured=by_category,missing=missing)
    with out.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if out.exists():
            previous=read(out)
            require(previous['request']==result['request'] and previous['publication']==publication,
                    'output belongs to a different publication')
            for category,items in previous['measured'].items():
                require(all(by_category[category].get(key)==value for key,value in items.items()),
                        'updated inventory would drop or replace verified measurements')
        save(out,result)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('event',type=Path,nargs='?')
    parser.add_argument('--coverage',action='append',type=Path,help='Verified campaign coverage; repeat to combine')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if args.event and not (args.coverage or args.output):
        archive_windows(args.request.resolve(),args.event.resolve())
    elif args.coverage and args.output and not args.event:
        collect(args.request.resolve(),args.coverage,args.output)
    else:
        parser.error('Supply one event, or campaign coverage and an output inventory')
