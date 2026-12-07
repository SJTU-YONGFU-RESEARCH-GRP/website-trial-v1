"""Compare a latch's response after reopening at the shortest tested pulse with its wide-pulse response."""
import argparse
import fcntl
import math
import os
from pathlib import Path
import subprocess

from dff_producer import crossings
from m02_7t_dff_catalog import read, load, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_latch_isolation_control import verify_control


def response(wave,path,width,falling_data=False,data_advance_ps=0):
    with wave.open() as stream:
        names=stream.readline().lower().split()[:4]
        expected=['time','v(sd_d)','v(sd_g)','v(sd_q)'] if path=='direct' else ['time','v(d)','v(gate_n)','v(q)']
        if names!=expected: raise ValueError('Unexpected voltage channels')
        rows=[list(map(float,line.split()[:4])) for line in stream]
    if not rows or any(len(row)!=4 or not all(map(math.isfinite,row)) for row in rows):
        raise ValueError('Incomplete voltage data')
    if any(not 0<b[0]-a[0]<=5.01e-12 for a,b in zip(rows,rows[1:])): raise ValueError('Waveform gap')
    if falling_data:
        rows=[[t,1.8-d,g,1.8-q] for t,d,g,q in rows]
    data,=crossings(rows,1,.9,True)
    closed=max(t for t in crossings(rows,2,.9,True) if t<data)
    opened,=[t for t in crossings(rows,2,.9,False) if t>closed]
    if abs(opened-closed-width)>1e-12 or abs(data-((closed+opened)/2-data_advance_ps*1e-12))>1e-12:
        raise ValueError('Gate pulse or data challenge differs')
    history=[v for v in rows if v[0]>=closed-200e-12]
    q,=crossings(history,3,.9,True)
    if (crossings(history,3,.9,False) or q<data or history[0][3]>.36 or history[-1][0]<opened+2e-9 or
            not all(v[3]>=1.44 for v in history if v[0]>=history[-1][0]-1e-9)):
        raise ValueError('Output history differs')
    return dict(wave=ref(wave),reopenToQPs=(q-opened)*1e12,dataToQPs=(q-data)*1e12)


def trials(observation,req):
    paths={'direct':[],'independent':[]}
    if len({t['runId'] for t in observation['trials']})!=4: raise ValueError('Expected four distinct captures')
    for trial in observation['trials']:
        path=trial['path']
        if not trial['passed'] or trial['coordinateSeconds']!=observation['widthSeconds']:
            raise ValueError('Unexpected original isolation result')
        if path=='direct':
            m=load(trial['measurement'])
            deck,wave=checked(m['deck']),checked(m['waveform'])
        else:
            folder=Path(trial['workDir']).resolve(strict=True)
            deck,wave,proc=[checked(dict(path=str(folder/name),sha256=trial[key])) for name,key in
                            [('bench.sp','deckSha256'),('wave.dat','waveSha256'),('process.json','processSha256')]]
            if read(proc)['exitCode']!=0: raise ValueError('Incomplete independent acquisition')
        lines=deck.read_text().splitlines()
        includes=[line.split(maxsplit=1)[1].strip('"') for line in lines if line.lower().startswith('.include ')]
        expected=[str(checked(req['models']['entry'])),req['extractedNetlist']['path']]
        if includes!=expected: raise ValueError('Different model or extracted netlist in trial')
        paths[path].append(dict(deck=ref(deck),**response(wave,path,observation['widthSeconds'])))
    if any(len(rows)!=2 for rows in paths.values()): raise ValueError('Missing repeated measurements')
    return paths


def independent_fault(source,req,out,verify_only):
    deck=checked(source['deck'])
    original=deck.read_text()
    instance,=[line for line in original.splitlines() if line.startswith('XU1 ')]
    if instance.split().count('GATE_N')!=1 or instance.split()[-1]!=req['circuit']['subckt']:
        raise ValueError('Unexpected extracted instance')
    destination=out/'fault.dat'
    old='wrdata '+source['wave']['path']+' '
    if original.count(old)!=1 or original.lower().count('wrdata ')!=1: raise ValueError('Unexpected waveform destination')
    body=original.replace(instance,instance.replace('GATE_N','VSSREF')).replace(old,'wrdata fault.dat ')
    local=out/'fault.sp'
    log=out/'fault.log'
    receipt=out/'fault-capture.json'
    if not receipt.exists():
        if verify_only: raise ValueError('Missing independent fault capture')
        local.write_text(body)
        with log.open('w') as stream:
            subprocess.run([checked(req['bindings']['simulator']),'-b',local.name],cwd=out,stdout=stream,stderr=subprocess.STDOUT,
                           env=dict(os.environ,HOME=str(out),SPICE_SCRIPTS=str(checked(req['ngspiceStartup']).parent),
                                    OMP_NUM_THREADS='1'),check=True,timeout=180)
        save(receipt,dict(source=source['deck'],deck=ref(local),log=ref(log),wave=ref(destination)))
    stored=read(receipt)
    if local.read_text()!=body or stored!=dict(source=source['deck'],deck=ref(local),log=ref(log),wave=ref(destination)):
        raise ValueError('Independent fault replay differs')
    return destination


def compare(short_control,wide_file,out,verify_only=False):
    ctrl=read(short_control)
    short=load(ctrl['source'])
    wide=read(wide_file)
    verify_control(ref(wide_file))
    req=load(short['request'])
    other=load(wide['request'])
    binding=req['bindings']
    if (set(binding)!=set(other['bindings']) or any(checked(v).read_bytes()!=checked(other['bindings'][k]).read_bytes()
            for k,v in binding.items() if v!=other['bindings'][k]) or
            {k:v for k,v in req.items() if k!='bindings'}!={k:v for k,v in other.items() if k!='bindings'}):
        raise ValueError('Physical model, acquisition, or stimulus contract changed')
    for item in [req['extractedNetlist'],*req['models']['files']]: checked(item)
    low,high=req['simulation']['constraintRangesSeconds']['pulse_G_high']
    if short['widthSeconds']!=low or not low<wide['widthSeconds']<=high: raise ValueError('Unexpected reference or lower endpoint')
    narrow=trials(short,req)
    baseline=trials(wide,other)
    nominal=narrow['direct'][0]
    deck=checked(nominal['deck']).read_text()
    instance,=[s for s in deck.splitlines() if s.startswith('Xcell ')]
    if (ctrl['originalDeck']!=nominal['deck'] or ctrl['measurements']['nominal']['wave']!=nominal['wave']
            or instance.split().count('sd_g')!=1 or checked(ctrl['controlDeck']).read_text()!=deck.replace(instance,instance.replace('sd_g','sd_vss'))):
        raise ValueError('Unexpected direct fault binding')
    if verify_only and not (out/'response.json').is_file(): raise ValueError('No archived response')
    out.mkdir(parents=True,exist_ok=True)
    with (out/'probe.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        faults={'direct':checked(ctrl['measurements']['alwaysTransparent']['wave']),
                'independent':independent_fault(narrow['independent'][0],req,out,verify_only)}
        results={}
        for path in faults:
            times=[v['reopenToQPs'] for v in baseline[path]]
            reference=sum(times)/len(times)
            if reference<=0 or max(times)-min(times)>.05*reference: raise ValueError('Unstable wide-pulse delay')
            fault=response(faults[path],path,low)
            delays=[v['reopenToQPs'] for v in narrow[path]]
            nominal_match=all(abs(v/reference-1)<=.05 for v in delays)
            fault_match=abs(fault['reopenToQPs']/reference-1)<=.05
            results[path]=dict(wide=baseline[path],short=narrow[path],wideReferencePs=reference,
                               alwaysTransparent=fault,nominalMatches=nominal_match,faultMatches=fault_match)
        pairs=[(results['direct'][name][0]['reopenToQPs'],results['independent'][name][0]['reopenToQPs']) for name in ('wide','short')]
        agreement=all(x>0 and y>0 and abs(x-y)/max(x,y)<=.05 for x,y in pairs)
        proof=dict(shortSource=ctrl['source'],shortControl=ref(short_control),wideSource=ref(wide_file),paths=results,
                   assessedSeconds=low,betweenPathAgreement=agreement,
                   distinguishesAtLowerEndpoint=agreement and all(v['nominalMatches'] and not v['faultMatches'] for v in results.values()),
                   scope='Response after reopening relative to wide-pulse reference; intrinsic minimum unknown')
        receipt=out/'response.json'
        if receipt.exists():
            if read(receipt)!=proof: raise ValueError('Stored response differs from waveforms')
        else:
            save(receipt,proof)
        return proof


def verify_layout(template, raw):
    checked(raw)
    checked(template['gds'])
    if raw != template['gds']:
        audit = load(template['sourceProvenance']['sourceFrameAudit'])
        if (audit['schemaVersion'] != 'acg.sky130-row-geometry-equivalence.v1' or
                audit['source'] != raw or audit['published'] != template['gds'] or
                not {'64/20','65/20','66/20','68/20'} <= audit['layers'].keys() or
                not all(row['labelsMatch'] and row['xorEmpty'] for row in audit['layers'].values())):
            raise ValueError('Response and publication layout differ')


def bind_publication(out, publication, proof):
    from m02_verify_latch_publication import check

    published = check(publication/'workflow', publication/'producer')
    template_path = publication/'request.json'
    template = read(template_path)
    source = load(load(proof['shortSource'])['request'])
    if (not proof['distinguishesAtLowerEndpoint'] or
            published != read(publication/'published-check.json') or
            published['request'] != ref(template_path)['sha256'] or
            template['testedHighPulse'] != proof['wideSource'] or
            template['extractedNetlist'] != source['extractedNetlist'] or
            template['sourceProvenance']['latchMeasurements']['modelEntry'] != source['models']['entry']):
        raise ValueError('Response and stored cell do not share measurement provenance')
    raw = source['bindings']['gds']
    verify_layout(template, raw)
    receipt = publication/'workflow/receipt.json'
    save(out/'published-response.json', dict(response=ref(out/'response.json'), workflow=ref(receipt),
         publishedCheck=ref(publication/'published-check.json'), request=ref(template_path),
         testedLayout=raw, geometryAudit=template['sourceProvenance'].get('sourceFrameAudit'),
         storedGdsSha256=published['gds'], storedLibertySha256=published['liberty']))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('short_control','wide_result','out'): p.add_argument(name,type=Path)
    p.add_argument('--check-only',action='store_true')
    p.add_argument('--publication',type=Path,help='Bind the verified response to a stored platform publication')
    args=p.parse_args()
    result=compare(args.short_control.resolve(),args.wide_result.resolve(),args.out.resolve(),args.check_only)
    if args.publication:
        bind_publication(args.out.resolve(), args.publication.resolve(), result)
    print(result['distinguishesAtLowerEndpoint'])
    raise SystemExit(0 if result['distinguishesAtLowerEndpoint'] else 1)
