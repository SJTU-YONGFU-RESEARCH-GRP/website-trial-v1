"""Acquire or replay both D-input setup/hold transitions for each DFF in an exported library."""
import argparse
import fcntl
import math
from pathlib import Path
import subprocess
import sys

from dff_producer import crossings
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save

TOOL = Path(__file__).with_name('m02_measure_extracted_data_constraints.py').resolve()
ARCS = [f'{cell}-{kind}-{edge}' for cell in ('reset','set') for kind in ('setup','hold') for edge in ('rise','fall')]


def selections(library):
    receipt = read(library/'receipt.json')
    catalog = load(receipt['catalog'])
    assembly = load(receipt['preparation']['assembly']['manifest'])
    entries = {}
    for item in receipt['preparation']['items']:
        if item['function'] not in ('DFF_RESET','DFF_SET'):
            continue
        cell, = [v for v in assembly['selection']['cells'] if v['workflowId']==item['childWorkflowId']]
        entry, = [v for v in catalog['cells'] if v['id']==item['binding']['catalogEntry']]
        req = load(entry['config'])['charRuntime']['coordinateTemplates'][str(receipt['settings']['scale'])]
        report = load(cell['evidence']['characterization'])
        params = load(req)
        if (req['sha256'] != ref(checked(report['request']))['sha256'] or not report['accepted']
                or params['master'] != cell['masterName'] or params['function'] != item['function']):
            raise ValueError('Measurement request does not match the exported DFF')
        entries[item['function'][4:].lower()] = dict(master=cell['masterName'],workflowId=cell['workflowId'],request=req)
    if set(entries) != {'reset','set'}:
        raise ValueError('Two distinct measured DFFs are required')
    return entries


def verify_sample(record, directory, req, offset, kind, rising):
    if read(directory/'trial.json') != record or record['offsetPs'] != offset:
        raise ValueError('Stored trial differs')
    for role,name in [('waveform','waveform.dat'),('log','ngspice.log'),('deck','test.cir')]:
        if ref(directory/name) != record[role]:
            raise ValueError('Wrong trial artifact: '+role)
    delay=decode_sample(directory,req,offset,kind,rising)
    if record['captured']!=(delay is not None) or record['clockToQSeconds']!=delay:
        raise ValueError('Captured state or delay differs from waveform')
    return delay


def decode_sample(directory,req,offset,kind,rising):
    deck = (directory/'test.cir').read_text().splitlines()
    if [line for line in deck if line.lower().startswith('.include ')] != [
            '.include "'+req[k]['path']+'"' for k in ('modelEntry','extractedNetlist')]:
        raise ValueError('Trial uses another model or netlist')
    from dff_producer import netlist_ports
    pins=req['pins']
    ports=netlist_ports(req['extractedNetlist']['path'],req['cellName'])
    connections=['0' if pin==pins['VSS'] else pin for pin in ports]
    dut=' '.join(['XU1',*connections,req['cellName']])
    expected_load=load(req['timingEvidence'])['conditions']['loadFarads']
    fixture={
        '.temp': ['.temp',str(float(req['conditions']['temperatureC']))],
        'VDD': ['VDD',pins['VDD'],'0',str(req['conditions']['vddV'])],
        'V'+pins['async']: ['V'+pins['async'],pins['async'],'0',str(req['conditions']['vddV'])],
        'XU1': dut.split(),
        'wrdata': ['wrdata','waveform.dat',*['v('+pins[k]+')' for k in ('Q','CLK','D','async')]],
    }
    statements=[line.split() for line in deck if line.strip()]
    for tag,expected in fixture.items():
        if [row for row in statements if row[0].lower()==tag.lower()]!=[expected]:
            raise ValueError('Incorrect extracted timing fixture: '+tag)
    loads=[row for row in statements if row[0].lower()=='cload']
    if len(loads)!=1 or len(loads[0])!=4 or loads[0][1:3]!=[pins['Q'],'0'] or float(loads[0][3])!=expected_load:
        raise ValueError('Incorrect extracted timing load')
    rows = [list(map(float,line.split())) for line in (directory/'waveform.dat').read_text().splitlines()]
    if (not rows or rows[0][0]>1e-11 or rows[-1][0]<15.99e-9
            or any(len(r)!=5 or any(not math.isfinite(x) for x in r) or r[4]<1.44 for r in rows)
            or any(not 0<b[0]-a[0]<=5.01e-12 for a,b in zip(rows,rows[1:]))):
        raise ValueError('Incomplete waveform or asserted asynchronous input')
    clk = 8e-9
    target = clk+offset*1e-12*(-1 if kind=='setup' else 1)
    for col,up,expected in [(2,True,[3e-9,clk]),(2,False,[5.5e-9]),(3,rising,[target]),
                            (3,not rising,[] if kind=='setup' else [6.1e-9])]:
        for voltage in (0.36,0.9,1.44):
            delta=(voltage/1.8-0.5)*20e-12*(1 if up else -1)
            times=crossings(rows,col,voltage,up)
            if len(times)!=len(expected) or any(abs(t-e-delta)>0.15e-12 for t,e in zip(times,expected)):
                raise ValueError('Incorrect clock/data slew, polarity or offset')
    high = rising if kind=='setup' else not rising
    def level(row,bit): return row[1]>=1.44 if bit else row[1]<=0.36
    if not all(level(r,not high) for r in rows if 7.6e-9<=r[0]<=clk-10e-12):
        raise ValueError('Output initialization differs')
    history=[r for r in rows if r[0]>=7.6e-9]
    edges=crossings(history,1,.9,high)
    captured=(len(edges)==1 and edges[0]>=clk and not crossings(history,1,.9,not high)
              and all(level(r,high) for r in rows if r[0]>=14e-9))
    return edges[0]-clk if captured else None


def replay(directory, binding, kind, direction):
    result=read(directory/'result.json')
    if 'relaxedSource' in result:
        from m02_extend_dff_data_baseline import extend
        if (result['request'], result['kind'], result['direction'])!=(binding,kind,direction):
            raise ValueError('Unexpected relaxed measurement inputs')
        return extend(checked(result['relaxedSource']),directory,verify_only=True)
    # Replay decodes the retained deck and waves. The backend interpreter need not import the generator.
    generator=checked(result['generator'])
    if generator.name!='sequential_characterization.py' or result['generator']['sha256']!='5d4558527d7119996009da11ecf64904f9c017597747be7156c29225d8a9589b':
        raise ValueError('Unknown LibCharX acquisition generator')
    req=load(binding)
    if (result['request']!=binding or result['extracted']!=req['extractedNetlist'] or result['model']!=req['modelEntry']
            or result['kind']!=kind or result['direction']!=direction or result['protocol']!=ref(TOOL)):
        raise ValueError('Different measurement inputs or protocol')
    for item in [req['extractionEvidence'],req['timingEvidence'],req['extractedNetlist'],req['modelEntry'],*req['models'],req['spinit'],req['ngspice']]:
        checked(item)
    delays={int(k):verify_sample(t,directory/k,req,int(k),kind,direction=='rise') for k,t in result['trials'].items()}
    if not {1000,1500} <= delays.keys():
        raise ValueError('Missing timing baselines')
    limits=None
    status='baseline-unresolved'
    expected={1000,1500}
    if all(delays[k] is not None for k in expected) and abs(delays[1000]-delays[1500])<=5e-12:
        limit=delays[1500]*1.1
        def passed(offset):
            expected.add(offset)
            if offset not in delays:
                raise ValueError(f'Missing required sample at {offset} ps')
            return delays[offset] is not None and delays[offset]<=limit
        low,high=-1000,1000
        if passed(low):
            status='no-failing-endpoint'
        else:
            while high-low>10:
                mid=(low+high)//2
                if passed(mid): high=mid
                else: low=mid
            limits=[low,high]
            status='bracketed'
    if expected!=set(delays) or limits!=result['failPassBracketPs'] or status!=result['status']:
        raise ValueError('Declared boundary differs from waveforms')
    return dict(result=ref(directory/'result.json'),status=result['status'],failPassBracketPs=limits,
                trials=len(delays),baselineSeconds=delays[1500])


def acquisition_inputs(library,publications):
    selected=selections(library)
    identity=dict(library=ref(library/'receipt.json'),cells=dict(selected))
    if not publications:
        return identity
    from m02_publish_dff_release import check
    confirmed={}
    for directory in publications:
        directory=directory.resolve(strict=True)
        receipt=check(directory,verify_existing=True)
        path=directory/'request.json'
        request=read(path)
        name=request['function'][4:].lower()
        if name not in selected or name in confirmed:
            raise ValueError('Duplicate or unexpected DFF pulse publication')
        previous=load(selected[name]['request'])
        release_keys={'releaseEvidence','extractedPulseEvidence'}
        if (not release_keys<=request.keys() or any(k.startswith('extracted') and k not in
                ('extractedNetlist','extractedPulseEvidence') for k in request) or
                {k:v for k,v in request.items() if k not in release_keys}!=
                {k:v for k,v in previous.items() if k not in release_keys} or
                any(request[k]!=previous[k] for k in release_keys if k in previous)):
            raise ValueError('DFF pulse publication does not extend the exported physical request')
        identity['cells'][name]=dict(selected[name],request=ref(path),
                                     workflowId=load(read(directory/'published-check.json')['platform'])['workflow']['id'])
        confirmed[name]=dict(published=receipt,exported=selected[name])
    if set(confirmed)!=set(selected):
        raise ValueError('Both DFF pulse publications are required')
    identity['publicationSources']=confirmed
    return identity


def run(library,root,arcs,reuse,candidate=None,publications=(),baseline_probes=None,extend_baseline=False,direct_checks=None):
    identity=acquisition_inputs(library,publications)
    entries=identity['cells']
    root.mkdir(exist_ok=True,parents=True)
    with (root/'release.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        index=root/'data-constraints.json'
        state=read(index) if index.exists() else dict(**identity,arcs={})
        if {k:v for k,v in state.items() if k not in ('arcs','allBracketed')}!=identity:
            raise ValueError('Output belongs to a different export')
        unverified=[]
        for name in arcs:
            cell,kind,direction=name.split('-')
            req=entries[cell]['request']
            prior=state['arcs'].get(name)
            if prior:
                folder=checked(prior['result']).parent
                if name in reuse and reuse[name]!=folder:
                    origin=read(folder/'result.json').get('relaxedSource')
                    if not origin or checked(origin).parent!=reuse[name]:
                        raise ValueError('Explicit reuse conflicts with the stored result')
            elif name in reuse:
                folder=reuse[name]
            elif completed:=sorted(root.glob(f'{name}-attempt-*/result.json')):
                if len(completed)!=1:
                    raise ValueError('Multiple completed attempts require explicit --reuse')
                folder=completed[0].parent
            else:
                folder=next(root/f'{name}-attempt-{n}' for n in range(1,10000) if not (root/f'{name}-attempt-{n}').exists())
                subprocess.run([sys.executable,str(TOOL),req['path'],str(folder),kind,direction],check=True)
            proof=replay(folder,req,kind,direction)
            if prior and prior!=proof: raise ValueError('Previous release record changed')
            if extend_baseline and proof['status']=='baseline-unresolved' and 'relaxedSource' not in read(checked(proof['result'])):
                from m02_extend_dff_data_baseline import extend
                proof=extend(checked(proof['result']),root/(name+'-relaxed'))
            state['arcs'][name]=proof
            state['allBracketed']=all(state['arcs'].get(k,{}).get('status')=='bracketed' for k in ARCS)
            save(index,state)
            if baseline_probes and proof['status']=='baseline-unresolved':
                from m02_probe_dff_data_baseline import probe
                diagnostics=probe(index,name,baseline_probes/name)
                print(name,'direct extended baseline spread (ps)',diagnostics['extendedDirectSpreadPs'],flush=True)
            if direct_checks:
                from m02_dff_data_crosscheck import crosscheck
                if proof['status']!='bracketed' or not crosscheck(index,name,direct_checks/name)['verified']:
                    unverified.append(name)
            if candidate is not None:
                from m02_compare_dff_data_arcs import compare
                comparison=compare(candidate,index)
                save(root/('comparison-'+comparison['candidate']+'.json'),comparison)
            print(name,proof['status'],proof['failPassBracketPs'],flush=True)
        if unverified:
            raise SystemExit('Unverified data boundaries: '+', '.join(unverified))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('library',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--pulse-publication',action='append',type=Path,default=[],help='Use a verified pulse publication extending an exported DFF. Supply both cells.')
    parser.add_argument('--direct-checks',type=Path,help='Independently verify each measured boundary and fail if any selected arc lacks verification')
    parser.add_argument('--extend-baseline',action='store_true',help='Repeat unresolved measurements at two longer relaxed offsets before searching the boundary')
    parser.add_argument('--baseline-probes',type=Path,help='Probe unresolved baselines with independent relaxed stimuli and retain the original release status')
    parser.add_argument('--candidate',type=Path,help='Compare each completed arc against this web qualification receipt')
    parser.add_argument('--arc',action='append',choices=ARCS)
    parser.add_argument('--reuse',nargs=2,action='append',default=[],metavar=('ARC','COMPLETED_DIR'))
    args=parser.parse_args()
    arcs=args.arc or ARCS
    reuse={k:Path(v).resolve(strict=True) for k,v in args.reuse}
    if len(reuse)!=len(args.reuse) or not set(reuse)<=set(arcs): parser.error('Reused arcs must be selected once')
    if args.pulse_publication and args.candidate:
        parser.error('Updated publications require their own exported library for a candidate comparison')
    run(args.library.resolve(),args.out.resolve(),arcs,reuse,args.candidate,args.pulse_publication,args.baseline_probes.resolve() if args.baseline_probes else None,args.extend_baseline,args.direct_checks.resolve() if args.direct_checks else None)
