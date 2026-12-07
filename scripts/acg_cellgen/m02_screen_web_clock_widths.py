"""Check both polarities on both selected DFFs without searching for new width bounds."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
from pathlib import Path
import subprocess
import sys

import m02_dff_reverse_capture as direct
from dff_producer import require, verify
from m02_7t_dff_catalog import read, load, ref
from m02_dff_clock_width_view import probe
from m02_ibex_finish_from_floorplan import checked, save
from m02_joint_clock_bound import trial_at_width
from m02_check_reverse_initialization import run as check_initialization
from m02_verify_reverse_capture import verify_trial


def screen(release, output, reuse, workers, timeout, web_receipt=None):
    delivery = read(release/'delivery.json')
    qualification = load(delivery['qualification'])
    clocks_path = release/'web/dff-clock-widths.json'
    clocks = read(clocks_path)
    selection = load(qualification['releaseReadback'])
    require(delivery['candidate'] == qualification['candidate'] == clocks['candidate']
            and qualification['plan'] == clocks['plan']
            and clocks['liberty'] == selection['liberty'] == load(clocks['plan'])['branches']['treatment']['liberty'],
            'Different candidate or library')
    if web_receipt is not None:
        listed = read(web_receipt)
        current = load(listed['dffClockWidths'])
        require(listed['candidate']==delivery['candidate'] and listed['plan']==clocks['plan']
                and listed['coordinate']==clocks['coordinate']
                and all(current[k]==clocks[k] for k in ('candidate','plan','coordinate','liberty','cells'))
                and current['release']==listed['releaseReadback']
                and load(current['release'])['liberty']==clocks['liberty'],
                'Web receipt selects different cells, widths or library')
    library = checked(clocks['liberty'])
    jobs = []
    for master, cell in clocks['cells'].items():
        request = load(cell['template'])
        kind = request['asyncControl']['kind']
        require(master == request['master'] and request['function'] == 'DFF_'+kind.upper()
                and cell['template'] == selection['cells'][master]['template']
                and cell['source'] == request['clockWidthEvidence'], 'Different selected transistor circuit')
        for key in ('ngspice', 'spinit', 'extractedNetlist', 'gds', 'modelEntry', 'models', 'timingEvidence'):
            verify(request[key])
        bounds = load(cell['source'])['bounds']
        for level in ('high','low'):
            width = cell['openstaPs'][level]
            require(width == bounds[level]['openstaPs'] and int(width)==width and 25<=width<=1600,
                    'Unsupported selected width')
            jobs.append((kind,level,int(width),cell['template']))
    require(sorted(k for k,level,*_ in jobs if level=='high') == ['reset','set'], 'Both DFFs required')

    def measure(job):
        kind, level, width, template = job
        dest = output/kind/level
        dest.mkdir(parents=True,exist_ok=True)
        row = dict(kind=kind,level=level,widthPs=width)
        try:
            probe(load(template), library, level, width, dest)
            row['sta'] = ref(dest/f'opensta-{level}.log')
            binding = dict(qualification=delivery['qualification'], request=template,level=level,
                           library=clocks['liberty'],producer=ref(Path(direct.__file__).resolve()),
                           capture='rise' if kind=='set' else 'fall')
            if reuse:
                folder = reuse/kind/level/'selected-width'
                trial = folder/'trial.json'
                require((folder/'independent/comparison.json').is_file(), 'Missing replay evidence')
            else:
                folder = dest
                trial = trial_at_width(binding,width,folder,timeout)
            require(read(trial)['inputs']==binding and read(trial)['widthPs']==width,'Different exact-width trial')
            comparison = folder/'independent/comparison.json'
            early = dest/'early-init'
            if not reuse and (early/'comparison.json').is_file():
                check_initialization(release,trial,early,timeout)
                comparison = early/'comparison.json'
            else:
                try:
                    verify_trial(release,trial,folder/'independent')
                except ValueError as exc:
                    if reuse or str(exc)!='independent initialization or isolation failed':
                        raise
                    early.mkdir(exist_ok=True)
                    check_initialization(release,trial,early,timeout)
                    comparison = early/'comparison.json'
            result = read(comparison)
            row.update(comparison=ref(comparison),direct=result['direct'],independent=result['independent'])
            row['status'] = ('disagreed' if not result['agrees'] else
                             'passed' if result['direct']=='captured-held-recaptured' else 'failed-capture')
        except subprocess.TimeoutExpired as exc:
            row.update(status='timeout',error=str(exc))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            row.update(status='error',error=str(exc))
        return row

    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(measure,jobs))
    summary=dict(delivery=ref(release/'delivery.json'),clocks=ref(clocks_path),results=rows)
    if web_receipt is not None:
        summary['webReceipt']=ref(web_receipt)
    save(output/'screen.json',summary)
    return all(row['status']=='passed' for row in rows)


def repair_failed(release, output, workers, timeout):
    from m02_joint_clock_bound import build_joint
    report = read(output/'screen.json')
    clocks = load(report['clocks'])
    roles = {load(cell['template'])['asyncControl']['kind']: master for master,cell in clocks['cells'].items()}
    rows = report['results']
    require(report['delivery']==ref(release/'delivery.json') and len(rows)==4
            and {(row['kind'],row['level']) for row in rows}=={(k,l) for k in roles for l in ('high','low')}
            and all(row['status'] in ('passed','failed-capture') for row in rows),
            'All four selected widths require conclusive measurements before correction')
    def correct(row):
        kind,level = row['kind'],row['level']
        dest = output/kind/level
        master = roles[kind]
        require(row['widthPs']==clocks['cells'][master]['openstaPs'][level], 'Different selected width')
        bound = dest/'reverse-bound'
        first = bound/'0/trial.json'
        work = dest
        if first.exists() and read(first)['inputs']['request']!=clocks['cells'][master]['template']:
            # Preserve a historical search conducted on a different transistor circuit.
            work = dest/master
            bound = work/'reverse-bound'
        args = [sys.executable, str(Path(__file__).with_name('m02_resume_reverse_capture.py')),
                str(release), master, level, str(bound), '--timeout', str(timeout)]
        subprocess.run(args,check=True)
        args = [sys.executable, str(Path(__file__).with_name('m02_verify_joint_clock_width.py')),
                str(release),str(bound/'screen.json'),str(work/'joint-clock'),'--timeout',str(timeout)]
        calibration = dest/'early-init/comparison.json'
        if calibration.exists():
            require(row['comparison']==ref(calibration),'Different initialization calibration')
            args.extend(['--initialization',str(calibration)])
        subprocess.run(args,check=True)
        file = work/'joint-clock/joint-width.json'
        joint = read(file)
        require(joint['master']==master and joint['level']==level and joint['selectedWidthPs']==row['widthPs'],
                'Corrected measurement belongs to another cell, polarity or selected width')
        return kind,file
    failed = [row for row in rows if row['status']=='failed-capture']
    with ThreadPoolExecutor(max_workers=workers) as pool:
        joints = list(pool.map(correct,failed))
    views = {}
    for kind in sorted({kind for kind,_ in joints}):
        files = [file for role,file in joints if role==kind]
        target = (files[0].parent.parent if len(files)==1 else output/kind)/'correction'
        build_joint(release,files[0],target,files[1] if len(files)==2 else None)
        view = target/'view/verification.json'
        result = read(view)
        cell = clocks['cells'][roles[kind]]
        expected = dict(cell['openstaPs'])
        for file in files:
            joint = read(file)
            expected[joint['level']] = joint['testedWidthPs']
        require(result['master']==roles[kind] and {k:v['openstaPs'] for k,v in result['bounds'].items()}==expected,
                'Correction changed a different clock width')
        views[kind] = dict(source=cell['source'], joints=[ref(f) for f in files], view=ref(view), openstaPs=expected)
    save(output/'corrected-widths.json',dict(screen=ref(output/'screen.json'),candidate=clocks['candidate'],
                                            selectedWidthsPassed=not failed,cells=views))


def publish_repairs(release, output, catalog):
    from m02_candidate_clock_widths import width_publication
    summary = read(output/'corrected-widths.json')
    screen_file = output/'screen.json'
    screen = read(screen_file)
    clocks = load(screen['clocks'])
    delivery = read(release/'delivery.json')
    require(summary['screen']==ref(screen_file) and screen['delivery']==ref(release/'delivery.json')
            and clocks['candidate']==summary['candidate']==delivery['candidate']
            and checked(screen['clocks'])==release/'web/dff-clock-widths.json',
            'Repairs belong to a different web selection')
    failed = {(r['kind'],r['level']) for r in screen['results'] if r['status']=='failed-capture'}
    require(set(summary['cells'])=={kind for kind,level in failed}
            and all(r['status'] in ('passed','failed-capture') for r in screen['results']),
            'Repair inventory differs from the selected width screen')
    publications = {}
    for kind,row in summary['cells'].items():
        view_path = checked(row['view'])
        require(view_path.is_relative_to(output/kind) and view_path.parent.name=='view',
                'Correction is outside the selected measurement directory')
        view = read(view_path)
        master = view['master']
        selected = clocks['cells'][master]
        original = load(row['source'])
        require(row['source']==selected['source'] and original['request']==view['request']
                and load(view['request'])['asyncControl']['kind']==kind, 'Different correction parent')
        widths = dict(selected['openstaPs'])
        levels = set()
        for proof in row['joints']:
            joint = load(proof)
            level = joint['level']
            require(joint['passed'] and joint['selected']==screen['clocks'] and joint['master']==master
                    and joint['candidate']==delivery['candidate'] and joint['selectedWidthPs']==widths[level]
                    and level not in levels and load(view['bounds'][level]['source']).get('joint')==proof,
                    'Correction does not use the selected measured endpoint')
            widths[level] = joint['testedWidthPs']
            levels.add(level)
        require(levels=={level for role,level in failed if role==kind}
                and widths==row['openstaPs']=={k:v['openstaPs'] for k,v in view['bounds'].items()},
                'Incomplete correction or changed companion width')
        target = view_path.parent.parent/'published-cell'
        width_publication(dict(master=master,template=view['request']),row['view'],catalog,target)
        publications[kind] = ref(target/'published-check.json')
    save(output/'published-widths.json',dict(candidate=delivery['candidate'],catalog=ref(catalog/'experimental-catalog.json'),
                                             repairs=ref(output/'corrected-widths.json'),publications=publications))


def published_selection(release, output):
    """Bind each replacement to the screened master and keep the other selected publication."""
    delivery = read(release/'delivery.json')
    inputs = load(delivery['inputs'])
    published = read(output/'published-widths.json')
    repairs = load(published['repairs'])
    screen = load(repairs['screen'])
    clocks = load(screen['clocks'])
    require(screen['delivery']==ref(release/'delivery.json') and published['repairs']==ref(output/'corrected-widths.json')
            and published['candidate']==repairs['candidate']==clocks['candidate']==delivery['candidate']
            and published['publications'].keys()==repairs['cells'].keys(), 'Different published repair selection')
    selected = {}
    updates = []
    for master, row in clocks['cells'].items():
        template = load(row['template'])
        role = template['asyncControl']['kind']
        parent = inputs['pair'][master]
        require(template['master']==master and parent['template']==row['template'] and role not in selected,
                'Selected clock repair parent differs')
        replacement = published['publications'].get(role)
        binding = replacement or parent['publication']
        record = load(binding)
        path = checked(binding).parent
        request = read(path/'request.json')
        widths = row['openstaPs']
        if replacement:
            correction = repairs['cells'][role]
            view = load(correction['view'])
            widths = correction['openstaPs']
            require(view['master']==master and request==dict(load(view['request']),clockWidthEvidence=correction['view'])
                    and record['clockWidths']==dict(source=correction['view'],openstaPs=widths)
                    and correction['source']==row['source'], 'Replacement clock limits differ')
            updates.append(path)
        require(request['master']==master and request['sourceProvenance']==template['sourceProvenance'],
                'Published repair belongs to another master or coordinate')
        selected[role] = dict(master=master,publication=binding,template=ref(path/'request.json'),openstaPs=widths,
                              priorEvidenceToRestore=sorted(k for k in template if k.endswith('Evidence') and k not in request))
    require(set(selected)=={'reset','set'} and set(published['publications'])<=set(selected),
            'Incomplete clock repair selection')
    return selected, updates


def published_power_masters(web, masters):
    """Read event attachments from the selected library, independently of qualification status."""
    cells=load(load(web['library'])['preparation']['assembly']['manifest'])['selection']['cells']
    release=load(web['releaseReadback'])
    published=set()
    for master in masters:
        cell,=[c for c in cells if c['masterName']==master]
        evidence=cell['evidence']
        report=load(evidence['characterization'])
        if not report.get('pairedViews'):
            continue
        comparison=load(evidence['pathComparison'])
        template=load(release['cells'][master]['template'])
        events=load(template['fullEventLoadEvidence'])['cells'][master]['events']
        require(comparison['master']==master and comparison['selectedLibertySha256']==cell['liberty']['sha256']
                and comparison['requestSha256']==release['cells'][master]['template']['sha256']==report['request']['sha256']
                and len(events)==36 and set(events)==set(comparison['relativeDifferences'])
                and all(comparison['views'][side]['sha256']==ref(checked(evidence[side+'Liberty']))['sha256']
                        and set(comparison['pathRecords'][side])==set(events) for side in ('direct','independent')),
                'Selected event publication differs from the measured DFF')
        published.add(master)
    return published


def submit_repairs(release, output, fixtures, qualification_binding=None, event_plan=None):
    from m02_advance_dff_candidate import advance
    from m02_candidate_clock_widths import prepare_ibex
    from m02_dff_paired_clock_width_views import repair_selected_views
    selected, updates = published_selection(release, output)
    if qualification_binding and not updates:
        raise ValueError('A qualification override requires a published clock repair')
    preserved = output/'corrected-measured-views'
    repair_selected_views(release,output,preserved)
    previous = ref(release/'delivery.json')
    result = previous
    target = output/'web-candidate'
    if updates:
        result = advance(release, updates[0], target, fixtures, second=updates[1] if len(updates)==2 else None,binding=qualification_binding,clock_repair=True)
    delivered = load(result)
    web = load(delivered['qualification'])
    actual = load(web['dffClockWidths'])
    require(actual['candidate']==delivered['candidate'] and set(actual['cells'])=={v['master'] for v in selected.values()},
            'Wrong repaired web clock inventory')
    for cell in selected.values():
        row = actual['cells'][cell['master']]
        require(row['template']==cell['template'] and row['openstaPs']==cell['openstaPs'],
                'Web candidate selected different clock limits or measurement')
    backend = prepare_ibex(checked(result).parent, (target if updates else output)/'ibex-preparation')
    save(output/'web-repaired-widths.json',dict(previous=previous,publications=ref(output/'published-widths.json'),
            selected=selected,originalMeasuredViews=ref(preserved/'verification.json'),
            delivery=result,qualification=delivered['qualification'],ibex=backend))

    if event_plan is not None:
        from m02_acquire_dff_pair import run as acquire
        from m02_release_dff_event_pair import release as publish_events
        current=checked(result).parent
        masters={row['master'] for row in selected.values()}
        if published_power_masters(web,masters)!=masters:
            events=current/'event-recovery'
            acquire(current,events,[event_plan])
            final=publish_events(current,events,events/'paired-publication',fixtures)
            finalized=load(load(final)['qualification'])
            widths=load(finalized['dffClockWidths'])
            require(published_power_masters(finalized,masters)==masters
                    and all(widths['cells'][row['master']]['openstaPs']==row['openstaPs'] for row in selected.values()),
                    'Final candidate did not preserve repaired widths and both event publications')
            save(output/'web-repaired-power.json',dict(clockDelivery=result,delivery=final,
                 publishedEvents=ref(events/'paired-publication/published-event-readback.json'),
                 ibex=ref(events/'paired-publication/ibex-event-power.json')))


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('release','output'):
        cli.add_argument(name,type=Path)
    cli.add_argument('--reuse',type=Path,help='Replay archived selected-width trial and independent comparison')
    cli.add_argument('--web-receipt', type=Path, help='Require this web qualification to select the same library and both cell measurements')
    cli.add_argument('--workers',type=int,choices=(1,2,4),default=2)
    cli.add_argument('--timeout',type=int,default=300,help='Direct simulation timeout in seconds')
    cli.add_argument('--repair-failed',action='store_true',
                     help='Measure failed limits in both directions, repeat endpoints and write a corrected per-cell Liberty')
    cli.add_argument('--publish-repairs',type=Path,metavar='CATALOG',
                     help='Publish completed corrections from this screen using the matching parent catalog')
    cli.add_argument('--submit-repairs',type=Path,metavar='FIXTURES',
                     help='Submit published cells as an eight-cell web candidate and verify its Ibex clock limits')
    cli.add_argument('--qualification-binding',type=Path,help='Qualify repaired cells with this platform recipe binding')
    cli.add_argument('--restore-event-power-from',type=Path,metavar='PLAN',
                     help='Replay a prior paired event plan and publish missing power views after the clock repair')
    args=cli.parse_args()
    if args.restore_event_power_from:
        if not args.submit_repairs or not args.restore_event_power_from.is_file():
            cli.error('--restore-event-power-from requires an existing plan and --submit-repairs')
        args.restore_event_power_from=args.restore_event_power_from.resolve()
    if args.qualification_binding:
        if not args.submit_repairs or not args.qualification_binding.is_file():
            cli.error('--qualification-binding requires an existing binding and --submit-repairs')
        args.qualification_binding=args.qualification_binding.resolve()
    if args.timeout<=0:
        cli.error('timeout must be positive')
    root=args.output.resolve()
    root.mkdir(parents=True,exist_ok=True)
    with (root/'screen.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if (args.publish_repairs or args.submit_repairs) and not args.repair_failed:
            if args.reuse or args.web_receipt:
                cli.error('A publication-only run uses the completed screen and its recorded web selection')
            if args.publish_repairs:
                publish_repairs(args.release.resolve(),root,args.publish_repairs.resolve())
            if args.submit_repairs:
                submit_repairs(args.release.resolve(),root,args.submit_repairs.resolve(),args.qualification_binding,args.restore_event_power_from)
            raise SystemExit(0)
        ok=screen(args.release.resolve(),root,args.reuse.resolve() if args.reuse else None,args.workers,args.timeout,args.web_receipt)
        if args.repair_failed:
            repair_failed(args.release.resolve(),root,args.workers,args.timeout)
            if args.publish_repairs:
                publish_repairs(args.release.resolve(),root,args.publish_repairs.resolve())
            if args.submit_repairs:
                submit_repairs(args.release.resolve(),root,args.submit_repairs.resolve(),args.qualification_binding,args.restore_event_power_from)
    raise SystemExit(0 if ok or args.repair_failed else 1)
