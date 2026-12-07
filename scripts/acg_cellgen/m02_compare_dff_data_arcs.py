"""Compare replayed post-layout D-input constraints with the same web candidate's OpenSTA values."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_read_dff_data_arcs import read_arcs
from m02_release_data_constraints import ARCS, replay, selections


def paired_data_readback(cell, request, out):
    evidence = cell['evidence']
    comparison = load(evidence['pathComparison'])
    manifest = load(evidence['charManifest'])
    if (comparison['master'] != cell['masterName'] or comparison['requestSha256'] != request['sha256']
            or comparison['selectedLibertySha256'] != cell['liberty']['sha256']
            or manifest['pathComparison']['comparison']['sha256'] != evidence['pathComparison']['sha256']):
        raise ValueError('Paired timing views belong to a different DFF')
    views = {}
    for side, role in [('direct','directLiberty'), ('independent','independentLiberty')]:
        binding = evidence[role]
        if not binding['sha256']==comparison['views'][side]['sha256']==manifest['pathComparison'][side]['sha256']:
            raise ValueError('Selected '+side+' timing library differs from the published comparison')
        measured = read_arcs(load(request), checked(binding), out/side)
        views[side] = dict(liberty=binding, picoseconds=measured['picoseconds'])
    return views


def combined_readback(cell, req, selected, paired, out):
    from m02_dff_input_load import readback
    proof = load(selected['pairedLeakageReadback'])
    if 'clockWidthEvidence' not in proof:
        return {}
    master = cell['masterName']
    loads = selected['pairedInputLoads']
    if (proof['workflow'] != cell['workflowId'] or proof['master'] != master
            or proof['clockWidthEvidence'] != req['clockWidthEvidence']
            or loads['source'] != req['fullEventLoadEvidence']):
        raise ValueError('Combined timing and load checks belong to another selected DFF')
    from m02_web_candidate_from_release import paired_dff_input_loads
    if paired_dff_input_loads(req,cell,load(cell['evidence']['pathComparison'])) != loads:
        raise ValueError('Selected pin loads differ from measured events')
    pins = {req['pins'][k] for k in ('D','CLK','async')}
    measured = {}
    for side in ('direct','independent'):
        view = proof['views'][side]
        if view['source'] != paired[side]['liberty'] or set(loads['openstaPf'][side]) != pins:
            raise ValueError('Combined view source or pin inventory differs')
        path = checked(view['liberty'])
        picoseconds = read_arcs(req,path,out/side)['picoseconds']
        if picoseconds != paired[side]['picoseconds']:
            raise ValueError('Combined Liberty changed a selected data constraint')
        expected = {pin:{'maximumPf':pf} for pin,pf in loads['openstaPf'][side].items()}
        measured[side] = dict(liberty=view['liberty'],picoseconds=picoseconds,
                              inputLoadPf=readback(path,master,expected))
    return measured


def state_data_rows(request, report, web_record, published, paired, snapshot, independent, role, workflow):
    from m02_selected_dff_energy_tables import repeated_data_bounds
    binding = request['stateDataEvidence']
    manifest = load(binding)
    bounds = repeated_data_bounds(request,report)
    expected = {arc:dict(failPassBracketPs=pair) for arc,pair in bounds.items()}
    if (web_record != dict(source=binding,bounds=expected,opensta=published)
            or set(paired) != {'direct','independent'}):
        raise ValueError('State-data readback lacks the selected or paired Liberty views')
    rows = {}
    for arc, pair in bounds.items():
        name = role+'-'+arc
        job_ref = manifest['repeatedMeasurements'][arc]
        job = load(job_ref)
        scan = snapshot['arcs'][name]['result']
        other = ref(independent/name/'crosscheck.json')
        if (job['source'] != scan or job['independent'] != other or job['role'] != role
                or request['extractedDataEvidence']['baseRequest'] != snapshot['cells'][role]['request']):
            raise ValueError('State-data replay uses different independent acquisition inputs')
        measured = published['picoseconds'][arc]
        views = {side:dict(liberty=view['liberty'],picoseconds=view['picoseconds'][arc])
                 for side,view in paired.items()}
        rows[name] = dict(master=request['master'],workflow=workflow,publishedPs=measured,
                          extractedFailPassPs=pair,passingMinusPublishedPs=pair[1]-measured,
                          status='bracketed',evidence=scan,independent=other,repeatedStateMeasurement=job_ref,
                          independentlyVerified=True,boundToCandidate=True,pairedViews=views,
                          accepted=all(abs(value-pair[1])<.001 for value in
                                       (measured,views['direct']['picoseconds'],views['independent']['picoseconds'])))
    return rows


def compare(candidate, index, independent=None):
    qual=read(candidate)
    snapshot=read(index)
    library=checked(qual['library'])
    entries=selections(library.parent)
    assembly=load(read(library)['preparation']['assembly']['manifest'])
    if independent is not None:
        if read(checked(snapshot['library']))['coordinate']!=qual['coordinate'] or set(snapshot['cells'])!=set(entries):
            raise ValueError('Different measurement coordinate')
        for cell,item in entries.items():
            target=load(item['request'])
            measured=snapshot['cells'][cell]
            # These two extensions change other pin properties. Require the web
            # readback for this exact candidate before reusing the data timing.
            from m02_web_candidate_from_release import parent_characterization
            target = dict(parent_characterization(target))
            for annotation, field in [('clockWidthEvidence','dffClockWidths'),
                                      ('fullEventLoadEvidence','dffFullEventLoads')]:
                if annotation in target:
                    record = load(qual[field])
                    selected = record['cells'][item['master']]
                    if (record['candidate'] != qual['candidate'] or record['coordinate'] != qual['coordinate']
                            or record['liberty'] != load(qual['releaseReadback'])['liberty']
                            or selected['source'] != target[annotation]):
                        raise ValueError('Different candidate or measured DFF extension')
                    del target[annotation]
            if 'selectedAssertionEvidence' in target:
                release=load(qual['releaseReadback'])
                observed=release['cells'][item['master']]
                if (observed['template']!=item['request'] or 'selectedAssertionReadback' not in observed
                        or release['liberty']!=load(qual['plan'])['branches']['treatment']['liberty']):
                    raise ValueError('Assertion readback differs from the selected timing library')
                del target['selectedAssertionEvidence']
            if 'selectedQuietEvidence' in target:
                member, = [row for row in assembly['selection']['cells'] if row['workflowId']==item['workflowId']]
                proof=load(qual['dffSelectedQuiet'][item['master']])
                comparison=load(member['evidence']['pathComparison'])
                if (proof['source']!=target['selectedQuietEvidence'] or proof['workflow']!=member['workflowId']
                        or proof['comparison']!=member['evidence']['pathComparison']
                        or proof['selectedLibrary']!=load(qual['releaseReadback'])['liberty']
                        or comparison['selectedQuiet']!=dict(source=proof['source'],watts=proof['watts'])):
                    raise ValueError('Quiet-state extension belongs to another DFF or selected library')
                del target['selectedQuietEvidence']
            if item['master']!=measured['master'] or {
                    k:v for k,v in target.items() if k not in ('extractedDataEvidence','extractedClockEvidence','extractedAssertionEvidence','extractedInputLoadEvidence','extractedQuietEvidence','wideAssertionEvidence','pairedClockEvidence')
                    }!=load(measured['request']):
                raise ValueError('Independent measurement uses another physical or timing request')
    elif snapshot['library']!=qual['library'] or snapshot['cells']!=entries:
        raise ValueError('Measurements belong to a different library export')
    chain=load(qual['chain'])
    if (chain['view']['data']['id']!=qual['candidate'] or chain['coordinate']!=qual['coordinate']
            or set(chain['workflowIds'])!={v['childWorkflowId'] for v in read(library)['preparation']['items']}):
        raise ValueError('Unexpected candidate identity')
    sta=load(qual['dataReadback'])
    plan=load(qual['plan'])
    liberty=checked(plan['branches']['treatment']['liberty'])
    if sta['liberty']!=ref(liberty) or sta['release']!=qual['releaseReadback']:
        raise ValueError('Unexpected selected Liberty')
    release=load(sta['release'])
    if release['liberty']!=sta['liberty'] or release['coordinate']!=qual['coordinate']:
        raise ValueError('Unexpected readback coordinate')
    rows={}
    combined={}
    if not set(snapshot['arcs'])<=set(ARCS):
        raise ValueError('Unexpected data arc name')
    with TemporaryDirectory() as tmp:
        for cell,entry in entries.items():
            master=entry['master']
            req=entry['request']
            if req!=release['cells'][master]['template']:
                raise ValueError('Published DFF uses a different request')
            published=sta['cells'][master]
            checked(published['log'])
            observed=read_arcs(load(req),liberty,Path(tmp)/cell)
            if observed['picoseconds']!=published['picoseconds']:
                raise ValueError('Stored OpenSTA values differ from selected Liberty')
            selected, = [item for item in assembly['selection']['cells'] if item['workflowId']==entry['workflowId']]
            paired = (paired_data_readback(selected,req,Path(tmp)/cell/'paired')
                      if independent is not None and selected.get('pairedEventPower') else {})
            missing = qual.get('missingTreatmentMeasurements',{}).get(master,{})
            if paired and missing.get('pairedLeakageReadback'):
                view = combined_readback(selected,load(req),missing,paired,Path(tmp)/cell/'combined')
                if view:
                    combined[master] = view
            request = load(req)
            if independent is not None and 'stateDataEvidence' in request:
                rows.update(state_data_rows(request,load(selected['evidence']['characterization']),
                            qual.get('dffStateData',{}).get(master),published,paired,snapshot,
                            independent,cell,entry['workflowId']))
                continue
            for arc in ARCS:
                target,kind,direction=arc.split('-')
                if cell!=target or arc not in snapshot['arcs']: continue
                record=snapshot['arcs'][arc]
                proof=replay(checked(record['result']).parent,snapshot['cells'][cell]['request'],kind,direction)
                if proof!=record: raise ValueError('Data arc evidence differs')
                old=observed['picoseconds'][kind+'-'+direction]
                bounds=proof['failPassBracketPs']
                rows[arc]=dict(master=master,workflow=entry['workflowId'],publishedPs=old,
                    extractedFailPassPs=bounds,passingMinusPublishedPs=bounds[1]-old if bounds else None,
                    status=proof['status'],evidence=proof['result'])
                if independent is not None:
                    from m02_dff_data_crosscheck import crosscheck
                    receipt=independent/arc/'crosscheck.json'
                    if not receipt.is_file():
                        rows[arc].update(independent=None,independentlyVerified=False,accepted=False,
                                         reason='Independent measurement receipt missing')
                        continue
                    cross=crosscheck(index,arc,receipt.parent,verify_only=True)
                    candidate_evidence=load(req).get('extractedDataEvidence',{})
                    bound=(candidate_evidence.get('arcs',{}).get(kind+'-'+direction)==record['result']
                           and candidate_evidence.get('baseRequest')==snapshot['cells'][cell]['request'])
                    rows[arc].update(independent=ref(receipt),
                                     independentlyVerified=cross['verified'],boundToCandidate=bound,
                                     accepted=bool(cross['verified'] and bound and bounds and abs(bounds[1]-old)<.001))
                    if paired:
                        timing = {side:dict(liberty=row['liberty'],picoseconds=row['picoseconds'][kind+'-'+direction])
                                  for side,row in paired.items()}
                        rows[arc]['pairedViews'] = timing
                        rows[arc]['accepted'] = (rows[arc]['accepted']
                            and abs(timing['direct']['picoseconds']-bounds[1])<.001
                            and abs(timing['independent']['picoseconds']-cross['bracketPs'][1])<.001)
    return dict(candidate=qual['candidate'],coordinate=qual['coordinate'],qualification=ref(candidate),
                library=qual['library'],selectedLiberty=sta['liberty'],arcs=rows,
                **({'combinedViews':combined} if combined else {}),
                remaining=[k for k in ARCS if (not rows.get(k,{}).get('accepted') if independent is not None
                                           else rows.get(k,{}).get('status')!='bracketed')])


def compare_clock_outputs(verified, output):
    from dff_producer import crossings
    from m02_check_dff_clock_output import sta_clock_readback
    candidate = checked(verified['qualification'])
    if verified['remaining']:
        raise ValueError('Clock output replay requires verified candidate data arcs')
    release = load(read(candidate)['releaseReadback'])
    liberty = checked(verified['selectedLiberty'])
    cells = {}
    for name, arc in verified['arcs'].items():
        cell, kind, direction = name.split('-')
        if kind != 'setup':
            continue
        master = arc['master']
        row = release['cells'][master]
        request = load(row['template'])
        acquisition = load(arc['evidence'])
        offset = max(acquisition.get('relaxedOffsetsPs', [1000, 1500]))
        trial = load(arc['independent'])['trials'][str(offset)]
        samples = [list(map(float, line.split())) for line in checked(trial['waveform']).read_text().splitlines()]
        capture = [sample for sample in samples if sample[0] >= 9.5e-9]
        rising = direction == 'rise'
        vdd = request['conditions']['vddV']
        if (request['conditions']['temperatureC'], vdd, request['conditions']['corner']) != (25, 1.8, 'tt'):
            raise ValueError('Independent waveform requires the original direct fixture conditions')
        times = []
        for fraction in ((.2,.5,.8) if rising else (.8,.5,.2)):
            threshold = fraction * vdd
            crossing, = crossings(capture, 1, threshold, rising)
            if crossings(capture, 1, threshold, not rising):
                raise ValueError('Multiple clock-to-Q transitions')
            times.append(crossing)
        clock, = crossings(capture, 2, vdd/2, True)
        delay = (times[1]-clock)*1e12
        if not clock <= times[0] < times[1] < times[2] or abs(delay-trial['clockToQPs']) > .001:
            raise ValueError('Direct clock reference differs')
        observed = dict(delayPs=delay, slewPs=(times[2]-times[0])*1e12)
        source = row.get('pairedClockReadback') or row['clockReadback']
        target = source['picoseconds'][direction]
        error = {key:abs(value-target[key])/abs(target[key]) for key,value in observed.items()}
        cells.setdefault(master,{})[direction] = dict(independentPs=observed,selectedPs=target,
            relativeDifference=error,withinFivePercent=all(v<=.05 for v in error.values()),
            waveform=trial['waveform'],crosscheck=arc['independent'],offsetPs=offset)
    for master, edges in cells.items():
        row = release['cells'][master]
        expected = {edge:dict(measuredDelayPs=edges[edge]['selectedPs']['delayPs'],
                              measuredSlewPs=edges[edge]['selectedPs']['slewPs']) for edge in ('rise','fall')}
        proof = sta_clock_readback(load(row['template']),liberty,expected,output.parent/'clock-output-sta'/master)
        if any(proof['picoseconds'][edge]!=edges[edge]['selectedPs'] for edge in expected):
            raise ValueError('Selected clock propagation differs from the stored readback')
        for edge in expected:
            edges[edge]['openstaLog'] = proof['log']
    accepted = len(cells)==2 and all(row['withinFivePercent'] for edges in cells.values() for row in edges.values())
    save(output,dict(candidate=verified['candidate'],qualification=ref(candidate),liberty=ref(liberty),
                     cells=cells,withinFivePercent=accepted))
    return accepted


def verify_candidate(candidate,index,independent,output):
    result=compare(candidate,index,independent)
    save(output,result)
    if result['remaining']:
        raise SystemExit('Missing independent coverage or selected release bindings: '+', '.join(result['remaining']))
    cells = load(read(candidate)['releaseReadback'])['cells']
    if cells and all(row.get('clockReadback') or row.get('pairedClockReadback') for row in cells.values()):
        if not compare_clock_outputs(result,output.parent/'direct-clock-output/verification.json'):
            raise ValueError('Selected clock-to-Q delay or slew differs from independent waveforms')
    from m02_selected_assertion_timing import compare as compare_assertion
    from m02_selected_assertion_timing import measured_roles
    roles = measured_roles(cells)
    if roles:
        role = None if set(roles) == {'reset', 'set'} else roles[0]
        folder = 'assertion-timing' if role is None else 'assertion-timing-' + role
        proof = compare_assertion(candidate, output.parent/folder/'verification.json', kind=role)
        if not proof['withinFivePercent'] or any(row.get('selectedArcMissing') for row in proof['cells'].values()):
            raise ValueError('Selected library assertion timing differs from independent waveforms')




if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('qualification','measurements','output'):
        parser.add_argument(key,type=Path)
    parser.add_argument('--independent',type=Path,help='Verify replayed direct trials and their exact bindings in a successor web library')
    parser.add_argument('--clock-outputs',action='store_true',help='Compare direct relaxed setup waveforms with selected clock-to-Q delay and slew')
    args=parser.parse_args()
    if args.clock_outputs:
        if not args.independent:
            parser.error('--clock-outputs requires --independent')
        result=compare(args.qualification.resolve(),args.measurements.resolve(),args.independent.resolve())
        ok=compare_clock_outputs(result,args.output.resolve())
        raise SystemExit(0 if ok else 1)
    if args.independent:
        verify_candidate(args.qualification.resolve(),args.measurements.resolve(),args.independent.resolve(),args.output)
    else:
        save(args.output,compare(args.qualification.resolve(),args.measurements.resolve()))
