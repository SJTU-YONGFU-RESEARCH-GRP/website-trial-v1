"""Carry a selected DFF's measured event-power tables into the Ibex Liberty."""
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_full_power_view import extend, control_power
from m02_dff_normal_power_view import probe
from m02_ibex_finish_from_floorplan import checked
from m02_read_selected_dff_events import table_values
from measured_characterization_v1 import check_library_context
from support_role_resolver import lib_groups


def verify_independent_energy(text, request, measured, comparison, direct_ledger):
    """Resolve each independent energy to its actual Liberty pin, state and transition."""
    observed = table_values(text, request, paired=False)
    rendered, _, _, ledger = extend(text, request, measured, 'independent')
    records = {event: row['joules'] for event, row in ledger.items()}
    require(records == comparison['pathRecords']['independent']
            and set(records) == set(direct_ledger) == set(comparison['relativeDifferences']),
            'Independent DFF event inventory differs from measurements')
    for event, row in ledger.items():
        key = row['table']
        direct = direct_ledger[event]
        require(key == direct['table'], 'Independent DFF energy assigned to a different state or pin')
        a, b = direct['joules'], row['joules']
        difference = abs(a-b) / max(abs(a), abs(b), 1e-30)
        require(difference == comparison['relativeDifferences'][event] and difference <= .05,
                'Independent and direct DFF energies disagree')
    require(observed == table_values(rendered, request, paired=False),
            'Independent DFF Liberty energy differs from measured events')


def derive(cells, base, destination, *, create):
    from m02_archive_library_views import tokens
    merged = base.read_text()
    selected = lib_groups(merged,'cell')
    expected = dict(selected)
    bindings = {}
    probes = {}
    for cell in cells:
        evidence = cell['evidence']
        if not evidence.get('pathComparison') and not cell.get('pairedEventPower'):
            continue
        report = load(evidence['characterization'])
        if report['schemaVersion'] != 'acg.dff-char-result.v1':
            require(not cell.get('pairedEventPower'),'unexpected paired power on non-DFF')
            continue
        require(destination is not None,'Missing selected DFF power in backend inputs')
        master = cell['masterName']
        req = load(report['request'])
        pair = load(evidence['pathComparison'])
        manifest = load(evidence['charManifest'])
        require(master == req['master'] == report['master'] == pair['master']
                and report['pairedViews'] is True and pair['eligibleForFlow'] is False
                and report['manifest']['sha256'] == evidence['charManifest']['sha256']
                and pair['selectedLibertySha256'] == report['liberty']['sha256'] == cell['liberty']['sha256']
                and pair['requestSha256'] == report['request']['sha256']
                and pair['loadEvidenceSha256'] == req['fullEventLoadEvidence']['sha256'],
                'DFF power belongs to a different selection')
        for key,role in [('direct','directLiberty'),('independent','independentLiberty'),('comparison','pathComparison')]:
            checked(evidence[role])
            require(manifest['pathComparison'][key]['sha256']==evidence[role]['sha256'],'power attachment differs')
            if key in ('direct','independent'):
                require(pair['views'][key]['sha256']==evidence[role]['sha256'],'compared power view differs')
        source = checked(cell['liberty']).read_text()
        check_library_context(merged,source)
        original = selected[master]
        require(tokens(original)==tokens(lib_groups(source,'cell')[master]) and merged.count(original)==1,
                'Ibex DFF differs from selected base')
        proof = load(req['fullEventLoadEvidence'])['cells'][master]
        from m02_dff_paired_width_producer import extends_paired
        if extends_paired(req):
            from m02_dff_clock_width_view import add_width
            widths = load(req['clockWidthEvidence'])
            parent = checked(widths['baseLiberty']).read_text()
            def apply_widths(text):
                for level,row in widths['bounds'].items():
                    text = add_width(text,req,level,row['failPassPs'][1])
                return text
            rendered,normal,allocation,ledger = extend(parent,req,proof,'direct')
            rendered = apply_widths(rendered)
            if 'selectedEventPower' in report['measurement']:
                require(tokens(lib_groups(source,'cell')[master])==tokens(lib_groups(rendered,'cell')[master]),
                        'Selected pulse widths or full event power differ from the measured parent')
            else:
                require(apply_widths(parent)==source, 'Selected pulse widths differ from the measured parent')
        else:
            rendered,normal,allocation,ledger = extend(source,req,proof,'direct')
        attached = checked(evidence['directLiberty']).read_text()
        check_library_context(merged,attached)
        body = lib_groups(attached,'cell')[master]
        if (tokens(body) != tokens(lib_groups(rendered,'cell')[master])
                and req.get('clockWidthEvidence') and 'selectedEventPower' in report['measurement']):
            # The selected producer can add widths after rendering the power groups.
            # Reconstruct that order using only the two measured clock attributes.
            from m02_dff_clock_width_view import add_width
            from m02_clock_state_binding import effective_widths
            from m02_web_candidate_from_release import parent_characterization
            values = effective_widths(parent_characterization(req),report['measurement'])
            require(set(values)=={'high','low'} and load(req['clockWidthEvidence'])['master']==master,
                    'Different measured widths on the selected event-power view')
            anchor = '    pin ('+req['pins']['CLK']+') {'
            prefix = anchor + ''.join(f'\n      min_pulse_width_{level} : {values[level]/1000:.12g};'
                                      for level in ('low', 'high'))
            require(source.count(prefix) == 1, 'Selected clock prefix differs from measured widths')
            bare = source.replace(prefix, anchor, 1)
            rendered,normal,allocation,ledger = extend(bare,req,proof,'direct')
            for level in ('high', 'low'):
                rendered = add_width(rendered,req,level,values[level])
        require(tokens(body)==tokens(lib_groups(rendered,'cell')[master])
                and len(ledger)==36 and {k:v['joules'] for k,v in ledger.items()}==pair['pathRecords']['direct'],
                'selected DFF power disagrees with measured events')
        independent = checked(evidence['independentLiberty']).read_text()
        check_library_context(merged,independent)
        verify_independent_energy(independent,req,proof,pair,ledger)
        probes[master] = (req,proof,normal,allocation)
        expected[master] = body
        merged = merged.replace(original,body,1)
        bindings[master] = dict(workflow=cell['workflowId'],base=cell['liberty'],direct=evidence['directLiberty'],
                                independent=evidence['independentLiberty'],comparison=evidence['pathComparison'],events=len(ledger))
    if not bindings:
        return None
    require(lib_groups(merged,'cell')==expected,'unexpected changes to remaining library cells')
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        lib = root/'merged.lib'
        lib.write_text(merged)
        for master,(req,proof,normal,allocation) in probes.items():
            work = root/master
            work.mkdir()
            checks = probe(lib,req,normal,allocation,work) + control_power(lib,req,proof,'direct',work)
            bindings[master]['opensta'] = [{k:v for k,v in row.items() if k!='log'} for row in checks]
    if create:
        with destination.open('x') as stream:
            stream.write(merged)
    else:
        require(destination.read_text()==merged,'Ibex power library differs from selected measurements')
    return dict(base=ref(base),output=ref(destination),cells=bindings)
