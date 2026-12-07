"""Render and check the measured event energies of a web-selected DFF at one work point."""
import argparse
import math
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from char_bridge import groups
from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_normal_power_view import render, probe
from m02_ibex_finish_from_floorplan import checked, save
from m02_read_selected_dff_events import table_values
from sequential_bridge_contract import power_events


def extend(source, req, cell, side):
    kind = req['asyncControl']['kind']
    control = 'S' if kind == 'set' else 'R'
    pins = {key: req['pins'][role] for key,role in
            [('C','CLK'),('D','D'),('Q','Q'),(control,'async')]}
    events = power_events('rising_'+kind+'_dff', 0)
    require(set(cell['events']) == {e['id'] for e in events}, 'incomplete full event domain')
    energies = {}
    for e in events:
        row = cell['events'][e['id']]
        window = load(row['sources']['eventEnergy'])
        raw = load(window['source'])
        value = row['paths'][side]['deembeddedEnergyJ']
        require(raw['event'] == e and row['pin'] == pins[e['input']] and math.isfinite(value)
                and value == window['paths'][side]['deembeddedEnergyJ']
                == raw['results'][side]['measurement']['deembeddedEnergyJ'], 'energy source differs')
        energies[e['id']] = value

    # Reuse the validated normal-operation allocation on both measurement paths.
    for args,body in groups(source,'internal_power'):
        group = 'internal_power () {' + body + '}'
        require(not args and group in source, 'unexpected original power table')
        source = source.replace(group,'',1)
    normal = [e for e in events if e['before'][control] and e['input'] != control]
    text,allocation = render(source,req,normal,{e['id']:energies[e['id']] for e in normal})
    tables = {}
    owners = {}
    for e in events:
        role, before, after = e['input'], e['before'], e['after']
        held = tuple(sorted((pins[k],v) for k,v in before.items() if k!=role))
        edge = 'rise' if after[role] else 'fall'
        key = (pins[role],None,held,edge)
        normal_event = role != control and before[control] == 1
        if e['outputToggle']:
            if role == control:
                require(before[control] == 1 and after[control] == 0, 'invalid assertion')
                tables[key] = 0.0
                when = tuple(sorted((pins[k],before[k]) for k in ('D','C')))
            else:
                require(normal_event and role == 'C', 'invalid capture')
                when = ((pins[control],1),)
            key = (pins['Q'],pins[role],when,'rise' if after['Q'] else 'fall')
        require(key not in owners.values(), 'ambiguous energy owner')
        owners[e['id']] = key
        if not normal_event:
            require(key not in tables,'duplicate control table')
            tables[key] = energies[e['id']]
    by_group = {}
    for (pin,related,when,edge), value in tables.items():
        by_group.setdefault((pin,related,when),{})[edge] = value
    for (pin,related,when), edges in by_group.items():
        terms = ' & '.join(('' if v else '!')+name for name,v in when)
        lines = ['      internal_power () {',f'        related_pg_pin : "{req["pins"]["VDD"]}";',
                 f'        when : "{terms}";']
        if related:
            lines.append(f'        related_pin : "{related}";')
        for edge,joules in edges.items():
            lines.append(f'        {edge}_power (scalar) {{ values ("{joules*1e12:.17g}"); }}')
        marker = '    pin ('+pin+') {'
        require(text.count(marker)==1,'missing or duplicate power pin')
        text = text.replace(marker,marker+'\n'+'\n'.join(lines+['      }']))
    observed = table_values(text,req,paired=False)
    require(len(observed)==len(events)+sum(e['outputToggle'] for e in events),
            'unexpected number of allocations')
    for e in events:
        require(math.isclose(observed[owners[e['id']]],energies[e['id']],rel_tol=1e-14,abs_tol=1e-29),
                'event readback differs')
        if e['outputToggle']:
            held = tuple(sorted((pins[k],v) for k,v in e['before'].items() if k!=e['input']))
            edge = 'rise' if e['after'][e['input']] else 'fall'
            require(observed[pins[e['input']],None,held,edge] == 0,'output energy counted twice')
    ledger = {eid:dict(table=key,joules=observed[key]) for eid,key in owners.items()}
    return text,normal,allocation,ledger


def control_power(lib, req, cell, side, folder):
    """Drive one signal at a time with forced Q and independently sum the two measured edges."""
    control = 'S' if req['asyncControl']['kind']=='set' else 'R'
    forced = int(control=='S')
    events = power_events('rising_'+req['asyncControl']['kind']+'_dff',0)
    checks = []
    for signal in ('D','C',control):
        others = [k for k in ('D','C',control) if k!=signal]
        for first in (0,1):
            for second in (0,1):
                fixed = dict(zip(others,(first,second)))
                if fixed.get(control,0)!=0: continue
                pair = [e for e in events if e['input']==signal and e['before']['Q']==forced
                        and all(e['before'][k]==v for k,v in fixed.items())]
                require(len(pair)==2 and not any(e['outputToggle'] for e in pair),'invalid forced-state pair')
                terms = [cell['events'][e['id']]['paths'][side]['deembeddedEnergyJ']*.5e6 for e in pair]
                expected = math.fsum(terms)
                # Opposite signed terms can nearly cancel. Bound single-precision
                # roundoff by the magnitudes before cancellation.
                roundoff = 2**-22 * sum(map(abs,terms))
                lines = ['read_liberty $::env(M02_POWER_LIB)','read_verilog probe.v','link_design top',
                         'set_load '+str(load(req['timingEvidence'])['conditions']['loadFarads']*1e12)+' [get_ports Q]']
                for k,port in [('D','D'),('C','CLK'),(control,'A')]:
                    density,duty = (.001,.5) if signal==k else (0,fixed[k])
                    lines.append(f'set_power_activity -input_ports {port} -density {density} -duty {duty}')
                lines.extend([f'set_power_activity -pins x/Q -density 0 -duty {forced}',
                              'report_power -instances x -digits 12','exit'])
                name = f'forced-{signal}-{first}{second}'
                script = folder/(name+'.tcl')
                script.write_text('\n'.join(lines)+'\n')
                log = folder/(name+'.log')
                with log.open('w') as stream:
                    subprocess.run(['/usr/local/bin/sta','-threads','1','-no_init','-exit',script.name],
                                   cwd=folder,env=dict(os.environ,M02_POWER_LIB=str(lib)),stdout=stream,
                                   stderr=subprocess.STDOUT,check=True,timeout=60)
                text=log.read_text()
                require(not re.search(r'\b(?:Error|Warning):',text),'OpenSTA control power diagnostic: '+text)
                values,=[line.split() for line in text.splitlines() if line.split()[-1:]==['x']]
                actual=float(values[0])
                require(math.isclose(actual,expected,rel_tol=2e-6,abs_tol=max(roundoff,1e-18)) and float(values[1])==0,
                        f'OpenSTA {name} power differs: measured {expected}, observed {actual}')
                checks.append(dict(events=[e['id'] for e in pair],expectedInternalW=expected,
                                   internalW=actual,roundoffW=roundoff,log=ref(log)))
    return checks


def build(proof_path, master, output):
    proof = read(proof_path)
    plan = load(proof['plan'])
    row = plan['cells'][master]
    req = load(row['template'])
    cell = proof['cells'][master]
    require(proof['candidate']==plan['candidate'] and proof['coordinate']==plan['coordinate']
            and row['publication']==cell['publication'] and
            row['replayed']=={k:v['sources'] for k,v in cell['events'].items()},'different event inventory')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage=Path(tmp)/'views'
        stage.mkdir()
        results={}
        for side in ('direct','independent'):
            view=cell['views'][side]
            base=checked(dict(path=str(proof_path.parent/(master+'-'+side+'.lib')),sha256=view['sha256']))
            folder=stage/side
            folder.mkdir()
            text,normal,allocation,ledger=extend(base.read_text(),req,cell,side)
            lib=folder/'candidate.lib'
            lib.write_text(text)
            checks=probe(lib,req,normal,allocation,folder)
            controls=control_power(lib,req,cell,side,folder)
            for check in checks+controls:
                check['log']['path']=str(output/side/Path(check['log']['path']).name)
            results[side]=dict(liberty=dict(ref(lib),path=str(output/side/lib.name)),normalPower=checks,forcedStatePower=controls,
                               eventCount=len(cell['events']),events=ledger)
            if 'selectedAssertionEvidence' in req:
                from m02_async_output_arc import sta_assertion
                publication = load(row['publication'])
                measured = load(publication['characterization'])['measurement']['selectedAssertion']
                published = publication['selectedAssertionReadback']
                checks_by_view = {}
                for name, library in [('load', base), ('power', lib)]:
                    observed = sta_assertion(req, library, measured, folder/name)
                    require(all(observed[k] == published[k] for k in ('delayPs', 'slewPs')),
                            'Derived Liberty changed the published asynchronous output timing')
                    observed['log']['path'] = str(output/side/name/'assertion.log')
                    checks_by_view[name] = observed
                results[side]['selectedAssertionReadback'] = checks_by_view
        differences = {}
        for event in cell['events']:
            left,right = (results[side]['events'][event] for side in ('direct','independent'))
            require(left['table']==right['table'],'power table labels differ')
            a,b=left['joules'],right['joules']
            differences[event]=abs(a-b)/max(abs(a),abs(b),1e-30)
        require(max(differences.values())<=.05,'measured event paths disagree')
        save(stage/'verification.json',dict(relativeEnergyDifferences=differences,master=master,source=ref(proof_path),views=results,
             scope='36 event table values at the recorded work point. Aggregate probes cover normal operation and fixed-output forced-state events.'))
        if output.exists():
            require(read(output/'verification.json')==read(stage/'verification.json'),'existing verification differs')
            for side,record in results.items():
                checked(record['liberty'])
                for check in record.get('selectedAssertionReadback', {}).values():
                    checked(check['log'])
                for check in record['normalPower']+record['forcedStatePower']: checked(check['log'])
        else:
            stage.rename(output)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('proof',type=Path)
    parser.add_argument('master')
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    proof=args.proof.resolve()
    plan_path=checked(read(proof)['plan'])
    web=load(read(plan_path)['qualification'])
    release=checked(web['library']).parent.parent
    from m02_dff_complete_event_view import export
    export(release,plan_path,proof.parent)
    build(proof,args.master,args.output.resolve())
