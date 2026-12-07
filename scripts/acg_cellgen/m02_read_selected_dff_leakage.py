"""Check the exact twelve stored Liberty conditions against integrated supply current."""
import math
import re

from char_bridge import attribute, groups
from dff_producer import require
from m02_7t_dff_catalog import load, read
from m02_ibex_finish_from_floorplan import checked
from m02_verify_dff_quiet_leakage import integrated_power


def read_tables(request,library):
    text=library.read_text()
    require(attribute(text,'leakage_power_unit')=='1nW','Unexpected selected leakage power unit')
    cell,=[body for name,body in groups(text,'cell') if name.strip('"')==request['master']]
    ctrl='R' if request['asyncControl']['kind']=='reset' else 'S'
    pins=request['pins']
    roles={pins[p]:k for k,p in [('C','CLK'),('Q','Q'),('D','D'),(ctrl,'async')]}
    tables={}
    for args,body in groups(cell,'leakage_power'):
        condition={}
        for term in attribute(body,'when').split('&'):
            match=re.fullmatch(r'(!?)([A-Za-z_][A-Za-z_0-9]*)',term.strip())
            require(match and match[2] in roles and roles[match[2]] not in condition,
                    'Invalid selected leakage condition')
            condition[roles[match[2]]]=int(not match[1])
        require(not args and set(condition)==set(roles.values()),'Incomplete selected leakage condition')
        key=''.join(k+str(condition[k]) for k in sorted(condition))
        require(key not in tables,'Duplicate selected leakage condition')
        tables[key]=float(attribute(body,'value'))*1e-9
    default = float(attribute(cell,'cell_leakage_power'))*1e-9
    require(all(math.isfinite(w) and w >= 0 for w in [default,*tables.values()]),
            'Invalid selected leakage power')
    return tables,default


def state_coverage(request,library):
    from m02_dff_quiet_leakage import quiet_states, state_id
    kind=request['asyncControl']['kind']
    require(kind in ('reset','set') and request['asyncControl']['activeLevel']=='low',
            'Expected an active-low reset or set DFF')
    legal={state_id(s) for s in quiet_states('rising_'+kind+'_dff',0)}
    actual,default=read_tables(request,library)
    require(len(legal)==12 and actual.keys() <= legal,'Unexpected selected DFF quiet states')
    return dict(explicitWatts=actual,defaultWatts=default,missingStates=sorted(legal-actual.keys()))


def selected_tables(request,library,raw):
    tables,default=read_tables(request,library)
    require(tables.keys()==raw.keys(),'Missing or illegal selected leakage state')
    for key,value in tables.items():
        require(math.isclose(value,raw[key],rel_tol=1e-12),'Selected Liberty leakage differs at '+key)
    require(math.isclose(default,max(raw.values()),rel_tol=1e-12),
            'Selected default leakage differs from maximum measured state')


def compare(request,library):
    proof=load(request['extractedQuietEvidence'])
    raw=load(proof['measurement'])['states']
    require(len(raw)==12,'Twelve measured quiet states required')
    watts={k:integrated_power(checked(s['cases']['direct']['wave']),request['conditions']['vddV'])
           for k,s in raw.items()}
    selected_tables(request,library,watts)
    return watts


def verify_selected_quiet(web, master, template):
    """Reintegrate both quiet-state preparations and check the three selected Liberty views."""
    from m02_dff_selected_quiet_producer import sources
    from m02_plan_dff_measurements import event_request_changed
    selection = load(web['releaseReadback'])
    selected = load(web['plan'])['branches']['treatment']['liberty']
    require(selection['cells'][master]['template']==template and selection['liberty']==selected,
            'Different selected leakage template or library')
    request = load(template)
    source = request['selectedQuietEvidence']
    measured = load(source)
    if 'progress' in measured:
        from m02_waveform_pair_producer import sources as waveform_sources
        from m02_waveform_quiet_publication import native_quiet_records
        timing, _, _ = waveform_sources(request)
        watts = native_quiet_records(read(timing),source)['selectedQuiet']['watts']
    else:
        inventory = load(measured['inputs'])
        parent = load(inventory['cells'][request['function']]['request'])
        event_request_changed(parent,request)
        _, _, states = sources(dict(parent,selectedQuietEvidence=source))
        watts = {side:{key:value for key,(_,value) in rows.items()} for side,rows in states.items()}
    manifest = load(load(web['library'])['preparation']['assembly']['manifest'])
    cell, = [c for c in manifest['selection']['cells'] if c['masterName']==master]
    evidence = cell['evidence']
    comparison = load(evidence['pathComparison'])
    record = load(web['dffSelectedQuiet'][master])
    require(load(evidence['characterization'])['request']['sha256']==template['sha256']
            and comparison['requestSha256']==template['sha256']
            and record==dict(source=source,watts=watts,workflow=cell['workflowId'],
                             selectedLibrary=selected,comparison=evidence['pathComparison']),
            'Stored leakage readback differs from reintegrated waveforms or selected workflow')
    for side in ('direct','independent'):
        view = evidence[side+'Liberty']
        require(view['sha256']==comparison['views'][side]['sha256'],'Different published leakage view')
        selected_tables(request,checked(view),watts[side])
    selected_tables(request,checked(selected),watts['direct'])
    differences = {state:abs(value-watts['independent'][state])/max(value,watts['independent'][state])
                   if max(value,watts['independent'][state]) else 0.
                   for state,value in watts['direct'].items()}
    return dict(source=source,workflow=cell['workflowId'],template=template,liberty=selected,
                comparison=evidence['pathComparison'],watts=watts,relativeDifferences=differences)


if __name__=='__main__':
    import argparse
    from pathlib import Path
    from m02_7t_dff_catalog import ref
    from m02_ibex_finish_from_floorplan import save
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('qualification',type=Path)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    selection = ref(args.qualification.resolve())
    web = load(selection)
    cells = {master:verify_selected_quiet(web,master,row['template'])
             for master,row in load(web['releaseReadback'])['cells'].items()}
    require(len(cells)==2 and cells.keys()==web['dffSelectedQuiet'].keys(),'Incomplete DFF selection')
    save(args.output,dict(qualification=selection,candidate=web['candidate'],cells=cells))
