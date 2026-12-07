"""Add verified pulse widths to all three published views of a selected event-power DFF."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import read, ref, load
from m02_dff_clock_width_view import add_width, build, probe
from m02_ibex_finish_from_floorplan import checked, save
from m02_read_selected_dff_leakage import selected_tables


def paired_views(release, proof_file, output):
    proof=read(proof_file)
    delivery=read(release/'delivery.json')
    master=proof['master']
    source=load(delivery['inputs'])['pair'][master]
    request=load(source['template'])
    require(proof['candidate']==delivery['candidate'] and proof['request']==source['template']
            and proof['baseLiberty']==source['liberty'],'Different selected clock measurement')
    qualification=load(delivery['qualification'])
    manifest=load(load(qualification['library'])['preparation']['assembly']['manifest'])
    cell,=[r for r in manifest['selection']['cells'] if r['masterName']==master]
    pair=load(cell['evidence']['pathComparison'])
    measured=load(cell['evidence']['characterization'])
    require(cell['liberty']['sha256']==source['liberty']['sha256']==pair['selectedLibertySha256']
            and pair['requestSha256']==source['template']['sha256']==measured['request']['sha256']
            and measured['measurement']['pairedEventPower']==dict(source=request['fullEventLoadEvidence'],events=36),
            'Parent views differ from selected power measurement')
    watts={}
    if 'selectedQuietEvidence' in request:
        from m02_dff_selected_quiet_producer import sources
        _,_,states=sources(request)
        watts={side:{key:w for key,(_,w) in rows.items()} for side,rows in states.items()}
        require(pair['selectedQuiet']==measured['measurement']['selectedQuiet']==dict(
            source=request['selectedQuietEvidence'],watts=watts),'Different parent leakage measurements')
    output.parent.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage=Path(temp)/'paired'
        stage.mkdir()
        # Re-enter the original selected view to authenticate both the bounds and their sources.
        folders=[checked(r['source']).parent for r in proof['bounds'].values()]
        build(release,master,folders,proof_file.parent)
        views={}
        for side,role in [('selected','liberty'),('direct','directLiberty'),('independent','independentLiberty')]:
            parent=cell[role] if side=='selected' else cell['evidence'][role]
            if side!='selected':
                require(parent['sha256']==pair['views'][side]['sha256'] and len(pair['pathRecords'][side])==36,
                        'Different side or incomplete event power')
            text=checked(parent).read_text()
            for level,row in proof['bounds'].items():
                text=add_width(text,request,level,row['failPassPs'][1])
            target=stage/(side+'.lib')
            target.write_text(text)
            if side=='selected':
                require(target.read_bytes()==checked(proof['liberty']).read_bytes(),'Different selected width view')
            if watts:
                selected_tables(request,target,watts['independent' if side=='independent' else 'direct'])
            folder=stage/side
            folder.mkdir()
            values={k:probe(request,target,k,r['openstaPs'],folder) for k,r in proof['bounds'].items()}
            views[side]=dict(parent=parent,liberty=dict(ref(target),path=str(output/target.name)),openstaPs=values)
        result=dict(candidate=delivery['candidate'],master=master,request=source['template'],measurement=ref(proof_file),
                    parentComparison=cell['evidence']['pathComparison'],views=views)
        save(stage/'verification.json',result)
        if output.exists():
            require(read(output/'verification.json')==result,'Paired-width recovery differs')
            for view in views.values(): checked(view['liberty'])
        else:
            stage.rename(output)
        return result


def repair_selected_views(release, screen_dir, output):
    """Apply published clock corrections to each original selected view, retaining its measurements."""
    from m02_screen_web_clock_widths import published_selection
    from m02_joint_clock_liberty import corrected
    from m02_dff_full_power_view import extend, control_power
    from m02_dff_normal_power_view import probe as power_probe
    from m02_read_selected_dff_events import table_values
    from m02_archive_library_views import tokens
    from support_role_resolver import lib_groups
    selected, _ = published_selection(release, screen_dir)
    repairs = read(screen_dir/'corrected-widths.json')
    delivery = read(release/'delivery.json')
    q = load(delivery['qualification'])
    clocks = load(q['dffClockWidths'])
    cells = load(load(q['library'])['preparation']['assembly']['manifest'])['selection']['cells']
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp)/'views'
        stage.mkdir()
        result = dict(qualification=delivery['qualification'],repairs=ref(screen_dir/'published-widths.json'),cells={})
        for role, correction in repairs['cells'].items():
            master = selected[role]['master']
            cell, = [entry for entry in cells if entry['masterName']==master]
            evidence = cell['evidence']
            measured = load(evidence['characterization'])
            old = clocks['cells'][master]
            req = load(old['template'])
            require(req==load(measured['request']) and req['clockWidthEvidence']==correction['source']
                    and req['master']==master, 'Different selected DFF measurement')
            pair = load(evidence['pathComparison']) if measured.get('pairedViews') else None
            sources = {'selected':cell['liberty']}
            if pair:
                require(pair['selectedLibertySha256']==cell['liberty']['sha256']
                        and pair['requestSha256']==measured['request']['sha256']
                        and pair['loadEvidenceSha256']==req['fullEventLoadEvidence']['sha256'],
                        'Different paired measurement parent')
                events = load(req['fullEventLoadEvidence'])['cells'][master]
                for side in ('direct','independent'):
                    binding = evidence[side+'Liberty']
                    require(pair['views'][side]['sha256']==binding['sha256'],'Different measured side')
                    sources[side] = binding
            chosen = lib_groups(checked(clocks['liberty']).read_text(),'cell')[master]
            require(tokens(chosen)==tokens(lib_groups(checked(cell['liberty']).read_text(),'cell')[master]),
                    'Web master differs from original measured cell')
            views = {}
            for side, parent in sources.items():
                original = checked(parent).read_text()
                text = original
                for binding in correction['joints']:
                    joint = load(binding)
                    level = joint['level']
                    require(joint['passed'] and joint['master']==master and joint['selected']==q['dffClockWidths']
                            and joint['testedWidthPs']==correction['openstaPs'][level],
                            'Clock correction belongs to another measurement')
                    text = corrected(text,req,level,old['openstaPs'][level],joint['testedWidthPs'])
                folder = stage/role/side
                folder.mkdir(parents=True)
                target = folder/'candidate.lib'
                target.write_text(text)
                widths = {k:probe(req,target,k,w,folder) for k,w in correction['openstaPs'].items()}
                row = dict(parent=parent,liberty=dict(ref(target),path=str(output/role/side/target.name)),openstaPs=widths)
                measurements = measured['measurement']
                if 'selectedAssertion' in measurements:
                    from m02_async_output_arc import sta_assertion
                    assertion = sta_assertion(req,target,measurements['selectedAssertion'],folder/'assertion')
                    assertion['log']['path'] = str(output/role/side/'assertion/assertion.log')
                    row['assertion'] = assertion
                if 'selectedQuiet' in measurements:
                    quiet = measurements['selectedQuiet']
                    require(quiet['source']==req['selectedQuietEvidence'], 'Different measured leakage source')
                    states = quiet['watts']['independent' if side=='independent' else 'direct']
                    selected_tables(req,target,states)
                    row['leakageStates'] = len(states)
                if pair and side!='selected':
                    rendered,normal,allocation,ledger = extend(text,req,events,side)
                    require(table_values(text,req,paired=False)==table_values(rendered,req,paired=False)
                            and {e:r['joules'] for e,r in ledger.items()}==pair['pathRecords'][side],
                            'Clock repair changed measured event power')
                    checks = power_probe(target,req,normal,allocation,folder)+control_power(target,req,events,side,folder)
                    row.update(events=len(ledger),openstaPower=[dict(c,log=dict(c['log'],path=str(output/role/side/Path(c['log']['path']).name))) for c in checks])
                views[side] = row
            result['cells'][master] = dict(originalRequest=old['template'],originalMeasurement=evidence['characterization'],
                                          correctedPublication=selected[role]['publication'],views=views)
        save(stage/'verification.json',result)
        if output.exists():
            require(read(output/'verification.json')==result,'Existing repaired measured views differ')
            for entry in result['cells'].values():
                for view in entry['views'].values():
                    checked(view['liberty'])
                    if 'assertion' in view: checked(view['assertion']['log'])
                    for check in view.get('openstaPower',[]): checked(check['log'])
        else:
            stage.rename(output)
        return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('release','proof','output'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    paired_views(args.release.resolve(),args.proof.resolve(),args.output.resolve())
