"""Find whether a narrower, valid rising-data isolation challenge brackets the latch limit."""
import argparse
import fcntl
import re
import sys
import time
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_latch_fault_window import direct_state_check
from m02_latch_narrow_response import capture, challenge_margins


def independent_protocol(short, paths, widths):
    from m02_7t_latch_constraint import KITS, PACKAGE, ROOT
    from m02_7t_latch_assembly_v1 import check_refs
    name, digest = KITS['pulse_G_high']
    manifest = ROOT/name/'input-manifest.json'
    check_refs({manifest:digest})
    check_refs(read(manifest)['files'])
    sys.path[:0] = [str(manifest.parent),str(PACKAGE)]
    import acquisition
    acquisition.HERE = checked(short['request']).parent
    req, _, _, _, ip = acquisition.prepare('pulse_G_high')
    if req != load(short['request']):
        raise ValueError('Different independent measurement request')

    def scenario(ps):
        return acquisition.build(**ip['scenarioArgs'],coordinate_seconds=ps*1e-12)

    admissible = []
    rejected = {}
    for width in widths:
        try:
            scenario(width)
        except acquisition.Unavailable as exc:
            rejected[str(width)] = str(exc)
        else:
            admissible.append(width)
    width = short['widthSeconds']

    def classify(wave, probe_width):
        windows = scenario(probe_width*1e12)['observation_windows']
        with checked(wave).open() as fp:
            if fp.readline().lower().split()[:4] != ['time','v(d)','v(gate_n)','v(q)']:
                raise ValueError('Different independent waveform channels')
            t,d,g,q = zip(*(list(map(float,line.split()[:4])) for line in fp))
        intervals = [(w['start_seconds'],w['end_seconds']) for w in windows]
        return acquisition.classify(t,d,g,q,vdd=ip['scenarioArgs']['vdd'],vss=ip['scenarioArgs']['vss'],
                                    before=intervals[0],after=intervals[1],gap=ip['maxGapSeconds'],requested_width=probe_width)

    trials = [t for t in short['trials'] if t['path']=='independent']
    observations = []
    for trial in trials:
        wave = dict(path=str(Path(trial['workDir'])/'wave.dat'),sha256=trial['waveSha256'])
        check = classify(wave,width)
        if check != trial['pulseCheck'] or not trial['passed'] or check['status'] != 'PASS':
            raise ValueError('Archived independent lower endpoint differs')
        observations.append(dict(wave=wave,check=check))
    if len(observations)!=req['contract']['bracketPolicies']['pulse_G_high']['repeats']:
        raise ValueError('Missing independent repeats')
    fault = paths['alwaysTransparent']['wave']
    return dict(acquisitionManifest=ref(manifest),nominal=observations,alwaysOpen=dict(wave=fault,check=classify(fault,width)),
                nativeProbeWidthsPs=admissible,nativeRejectedWidthsPs=rejected), classify


def native_probes(publication, output, widths, replay_only=False):
    origin = read(publication)
    prior = load(origin['response'])
    short = load(prior['shortSource'])
    template = load(origin['request'])
    if (template['extractedNetlist'] != load(short['request'])['extractedNetlist']
            or origin['storedLibertySha256'] != load(origin['publishedCheck'])['liberty']):
        raise ValueError('Independent probe differs from the published latch')
    protocol, classify = independent_protocol(short,prior['paths']['independent'],widths)
    import acquisition
    req, _, inventory, _, ip = acquisition.prepare('pulse_G_high')
    out = output.parent/(output.stem+'-runs')
    out.mkdir(exist_ok=True)
    observations = []
    for width in sorted(set(widths)):
        seconds = width*1e-12
        scenario = acquisition.build(**ip['scenarioArgs'],coordinate_seconds=seconds)
        nominal = scenario['deck']
        instance, = [line for line in nominal.splitlines() if line.startswith('XU1 ')]
        fields = instance.split()
        if fields.count('GATE_N') != 1 or fields[-1] != req['circuit']['subckt']:
            raise ValueError('Unexpected independent gate connection')
        fields[fields.index('GATE_N')] = 'VSSREF'
        verdicts = {}
        for name, deck in [('nominal', nominal), ('always-open', nominal.replace(instance,' '.join(fields)))]:
            folder = out/f'{width}-{name}'
            folder.mkdir(exist_ok=True)
            receipt = folder/'capture.json'
            if receipt.exists() or replay_only:
                cap = read(receipt)
            else:
                completed = [p.parent for p in folder.glob('*/process.json')
                             if read(p)['exitCode'] == 0 and (p.parent/'wave.dat').is_file()]
                if completed:
                    wd, = completed
                else:
                    trial = acquisition.independent.run_transient(request=ip['request'],simulator_path=ip['simulatorPath'],
                        startup_path=ip['startupPath'],deck=deck,tstop_seconds=scenario['stop_seconds'],
                        step_seconds=ip['request']['simulation']['stepSeconds'],work_root=folder,
                        deadline_monotonic=time.monotonic()+180)
                    wd = Path(trial['work_dir'])
                cap = dict(request=short['request'],deck=ref(wd/'bench.sp'),wave=ref(wd/'wave.dat'),process=ref(wd/'process.json'))
            actual = checked(cap['deck'])
            process = read(checked(cap['process']))
            wave = checked(cap['wave'])
            vectors, = re.findall(r'(?im)^\.save\s+(.+)$', deck)
            step = ip['request']['simulation']['stepSeconds']
            stop = scenario['stop_seconds']
            control = '\n'.join(['.control','set noaskquit','set numdgt=17','set wr_vecnames',
                'set wr_singlescale','set',f'tran {step:.17g} {stop:.17g} 0 {step:.17g}',
                f'wrdata {wave} '+ ' '.join(vectors.split()),'quit','.endc'])
            wrapped = deck.rstrip().removesuffix('.end')+control+'\n.end\n'
            if (actual.read_text() != wrapped or cap['request'] != short['request']
                    or process['argv'] != [str(ip['simulatorPath']),'-b',str(actual)]
                    or ref(actual.parent/'spinit')['sha256'] != ref(Path(ip['startupPath']))['sha256']
                    or process['exitCode'] != 0 or process['timedOut'] or process['cancelled']
                    or Path(process['cwd']) != actual.parent or wave != actual.parent/'wave.dat'
                    or wave.parent.parent != folder):
                raise ValueError('Native stimulus, waveform or process differs')
            if not replay_only:
                save(receipt,cap)
            verdicts[name] = dict(capture=ref(receipt),check=classify(cap['wave'],seconds))
        observations.append(dict(widthPs=width,results=verdicts))
    acquisition.direct.revalidate(inventory)
    result=dict(publication=ref(publication),protocol=protocol['acquisitionManifest'],probes=observations,
                scope='Independent native centered isolation challenge; one nominal and one fault per width.')
    if replay_only:
        if result!=read(output):
            raise ValueError('Native capture replay differs')
    else:
        save(output,result)


def assess(publication, output, plan_only=False):
    origin = read(publication)
    response = load(origin['response'])
    short = load(response['shortSource'])
    req = load(short['request'])
    if (load(origin['request'])['extractedNetlist'] != req['extractedNetlist']
            or origin['storedLibertySha256'] != load(origin['publishedCheck'])['liberty']):
        raise ValueError('Source differs from published latch')
    for item in [req['extractedNetlist'], *req['models']['files']]:
        checked(item)
    low, high = req['simulation']['constraintRangesSeconds']['pulse_G_high']
    policy = req['contract']['bracketPolicies']['pulse_G_high']
    step = policy['resolutionSeconds']
    if (response['assessedSeconds'] != low or short['widthSeconds'] != low or not 0 < step < low < high
            or policy['passDirection'] != 'increasing' or policy['constraintAcceptanceCriterion']['kind'] != 'state_only'):
        raise ValueError('Unexpected latch sweep policy')
    source = response['paths']['direct']['short'][0]
    if direct_state_check(source,source,low*1e12) != 'PASS':
        raise ValueError('Original lower endpoint did not pass')
    # Below this width the complete D transition cannot fit between the 80% G crossings.
    # These are measured margins from the same centered, fixed-slew source waveform.
    margins = challenge_margins(source['wave'],False)
    geometrical_floor = low*1e12 - 2*min(margins['beforePs'],margins['afterPs'])
    plan = dict(publication=ref(publication),request=short['request'],configuredRangeSeconds=[low,high],
                lowerEndpointStatus='PASS',geometricalFloorPs=geometrical_floor,stepPs=step*1e12,
                lowerEndpointTrials=[dict(wave=item['wave'],status=direct_state_check(item,item,low*1e12))
                                     for item in response['paths']['direct']['short']])
    if len(plan['lowerEndpointTrials']) != policy['repeats'] or any(r['status'] != 'PASS' for r in plan['lowerEndpointTrials']):
        raise ValueError('Lower endpoint repeats disagree')
    plan['lowerAlwaysOpenStatus'] = direct_state_check(response['paths']['direct']['alwaysTransparent'],source,low*1e12)
    widths = []
    for n in range(1, int(low/step)+1):
        width = round((low-n*step)*1e12, 6)
        if width <= geometrical_floor + 1e-6:
            break
        widths.append(width)
    plan['exploratoryWidthsPs'] = widths
    plan['independentProtocol'], classify_independent = independent_protocol(short,response['paths']['independent'],widths)
    if plan_only:
        save(output,plan)
        return
    rows = []
    for width in widths:
        runs = {}
        for side in ('direct','independent'):
            original = response['paths'][side]['short'][0]
            runs[side] = {}
            for name in ('nominal','always-open'):
                folder = output.parent/(output.stem+'-captures')/str(width)/side/name
                trial = capture(original,side,req,low,width*1e-12,folder,always_open=name=='always-open',raw_wave=True)
                margin = challenge_margins(trial['wave'],False)
                if not margin['fits']:
                    raise ValueError('Data challenge outside the measured gate interval')
                runs[side][name] = dict(wave=trial['wave'], **{k:v for k,v in margin.items() if k!='wave'})
                if side == 'direct':
                    runs[side][name]['protocolStatus'] = direct_state_check(trial,original,width)
                elif width in plan['independentProtocol']['nativeProbeWidthsPs']:
                    runs[side][name]['nativeWindowCheck'] = classify_independent(trial['wave'],width*1e-12)
        rows.append(dict(widthPs=width,paths=runs))
        if runs['direct']['nominal']['protocolStatus'] == 'FAIL':
            break
    save(output,dict(**plan,rows=rows,nominalFailureObserved=any(
                         r['paths']['direct']['nominal']['protocolStatus']=='FAIL' for r in rows),
                     scope='Below-range exploratory probes at fixed slew with centered rising D. One trial per path and condition.'))


def compare_lower_probes(publication, assessment_file, native_file, output, *, reopen_response=False):
    """Replay the native and direct tests at every feasible below-range width."""
    from m02_latch_reopen_delay import response as measure_response
    from m02_latch_fault_window import verify_fault_deck
    from m02_latch_narrow_response import stimulus
    assessment = read(assessment_file)
    native = read(native_file)
    response = load(read(publication)['response'])
    short = load(response['shortSource'])
    original = response['paths']['direct']['short'][0]
    if (assessment['publication'] != native['publication'] or native['publication'] != ref(publication)
            or assessment['request'] != short['request']):
        raise ValueError('Latch captures belong to different publications')
    widths = assessment['independentProtocol']['nativeProbeWidthsPs']
    probe_rows = {row['widthPs']:row for row in native['probes']}
    if not widths or set(probe_rows) != set(widths) or len(probe_rows) != len(native['probes']):
        raise ValueError('Expected every native-admissible width exactly once')
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as temp:
        plan_file=Path(temp)/'plan.json'
        assess(publication,plan_file,plan_only=True)
        for key,value in read(plan_file).items():
            if assessment.get(key)!=value:
                raise ValueError('Lower-endpoint assessment differs from the published protocol')
    native_probes(publication,native_file,list(probe_rows),replay_only=True)
    results=[]
    for width in sorted(widths):
        seconds = width*1e-12
        direct, = [row['paths']['direct'] for row in assessment['rows'] if row['widthPs']==width]
        verdicts={}
        delays={}
        for side,records in [('direct',direct),('independent',probe_rows[width]['results'])]:
            pair={}
            statuses={}
            for name in ('nominal','always-open'):
                item=records[name]
                if side=='direct':
                    folder=assessment_file.parent/(assessment_file.stem+'-captures')/str(width)/side/name
                    if checked(item['wave']).parent!=folder:
                        raise ValueError('Direct waveform belongs to a different trial')
                    cap=read(folder/'raw-capture.json')
                    if any(cap[key]!=ref(folder/file) for key,file in
                           [('deck','bench.sp'),('wave','sample.dat'),('log','simulator.log')]):
                        raise ValueError('Direct capture files differ')
                    if name=='nominal':
                        expected=stimulus(checked(original['deck']).read_text(),side,response['assessedSeconds'],seconds)
                        if checked(cap['deck']).read_text()!=expected:
                            raise ValueError('Direct stimulus differs from original protocol')
                    status=direct_state_check(cap,original,width)
                    if cap['wave']!=item['wave'] or status!=item['protocolStatus']:
                        raise ValueError('Direct capture differs from archived verdict')
                else:
                    cap=load(item['capture'])
                    status=item['check']['status']
                pair['capture' if name=='nominal' else 'fault']=cap
                statuses[name]=status
            if side=='direct':
                verify_fault_deck(pair,side)
            if reopen_response:
                wide=response['paths'][side]['wide']
                references=[measure_response(checked(trial['wave']),side,load(response['wideSource'])['widthSeconds'])['reopenToQPs']
                            for trial in wide]
                reference=sum(references)/len(references)
                if len(references)!=2 or reference<=0 or max(references)-min(references)>.05*reference:
                    raise ValueError('Unstable wide-pulse reference for '+side)
                readings={}
                for condition,cap in pair.items():
                    measured=measure_response(checked(cap['wave']),side,seconds)
                    readings[condition]=dict(**measured,withinFivePercent=abs(measured['reopenToQPs']/reference-1)<=.05)
                delays[side]=dict(wideReferencePs=reference,nominal=readings['capture'],alwaysOpen=readings['fault'])
            verdicts[side]=statuses
        results.append(dict(widthPs=width,paths=verdicts,**(dict(reopenResponse=delays) if reopen_response else {}),
            bothDetectFault=all(v=={'nominal':'PASS','always-open':'FAIL'} for v in verdicts.values()),
            bothNominalFail=all(v['nominal']=='FAIL' for v in verdicts.values())))
    save(output,dict(publication=ref(publication),assessment=ref(assessment_file),native=ref(native_file),results=results,
                     scope='One trial per path and condition at all native-admissible below-range widths.'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('publication',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--plan-only',action='store_true',help='Replay the lower endpoint and list valid probe widths without simulation')
    parser.add_argument('--native-lower-range',action='store_true',
                        help='Acquire every native-admissible width below the published sweep at the contract resolution')
    parser.add_argument('--native-probe-ps',type=int,action='append',help='Acquire independent nominal and fault waveforms at this native scenario width')
    parser.add_argument('--compare-lower',type=Path,nargs=2,metavar=('ASSESSMENT','NATIVE'),
                        help='Compare direct and native waveforms across all admissible below-range widths')
    parser.add_argument('--reopen-response', action='store_true', help='Also compare Q response delay with the wide-pulse reference during lower-range replay')
    args = parser.parse_args()
    if args.reopen_response and not args.compare_lower:
        parser.error('--reopen-response requires --compare-lower')
    if sum(map(bool,(args.compare_lower,args.plan_only,args.native_probe_ps,args.native_lower_range)))>1:
        parser.error('Select one acquisition or replay mode')
    out = args.output.resolve()
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.with_suffix('.lock').open('a') as handle:
        fcntl.flock(handle,fcntl.LOCK_EX)
        if args.compare_lower:
            compare_lower_probes(args.publication.resolve(),*(p.resolve() for p in args.compare_lower),out,reopen_response=args.reopen_response)
        elif args.native_lower_range:
            from tempfile import TemporaryDirectory
            with TemporaryDirectory() as temp:
                plan_file=Path(temp)/'plan.json'
                assess(args.publication.resolve(),plan_file,plan_only=True)
                widths=read(plan_file)['independentProtocol']['nativeProbeWidthsPs']
            if not widths:
                raise ValueError('No native-admissible widths below the lower endpoint')
            native_probes(args.publication.resolve(),out,[int(w) if w==int(w) else w for w in widths])
        elif args.native_probe_ps:
            native_probes(args.publication.resolve(),out,args.native_probe_ps)
        else:
            assess(args.publication.resolve(),out,args.plan_only)
