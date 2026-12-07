"""Combine the two published event-power views with separately measured quiet-state leakage."""
import argparse
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import load, read, ref
from m02_dff_quiet_leakage_view import probe
from m02_verify_dff_quiet_leakage import verify
from m02_ibex_finish_from_floorplan import checked, save


def independent_view(text, request, states, direct, alternate):
    pins = request['pins']
    control = 'R' if request['asyncControl']['kind']=='reset' else 'S'
    conditions = {}
    for key, state in states.items():
        terms = [('' if state[k] else '!')+pins[p] for k,p in
                 [('Q','Q'),('D','D'),('C','CLK'),(control,'async')]]
        conditions[' & '.join(terms)] = key
    seen = set()
    def value(match):
        key = conditions[match['condition']]
        if key in seen or not math.isclose(float(match['watts'])*1e-9,direct[key],rel_tol=1e-12):
            raise ValueError('Leakage table differs from verified parent: '+key)
        seen.add(key)
        return match['begin']+format(alternate[key]*1e9,'.16g')+match['end']
    pattern = r'(?P<begin>\bleakage_power\s*\(\s*\)\s*\{\s*when\s*:\s*"(?P<condition>[^"]+)";\s*value\s*:\s*)(?P<watts>[^;]+)(?P<end>;\s*\})'
    text = re.sub(pattern,value,text)
    if len(seen)!=12 or seen!=set(states):
        raise ValueError('Expected all twelve leakage states')
    def fallback(match):
        if not math.isclose(float(match[2])*1e-9,max(direct.values()),rel_tol=1e-12):
            raise ValueError('Cell leakage fallback differs')
        return match[1]+format(max(alternate.values())*1e9,'.16g')+';'
    text,n = re.subn(r'(\bcell_leakage_power\s*:\s*)([^;]+);',fallback,text)
    if n!=1:
        raise ValueError('Expected one cell leakage value')
    return text


def clock_bounds(request, record):
    proof = load(record['source'])
    if proof['master'] != request['master'] or set(proof['bounds']) != {'high', 'low'}:
        raise ValueError('Expected both clock bounds for the selected master')
    measured = load(proof['request'])
    for key in ('master','pins','conditions','gds','models','modelEntry','modelSection','extractedNetlist','asyncControl'):
        if measured[key] != request[key]:
            raise ValueError('Clock bounds belong to a different '+key)
    bounds = {}
    for level, row in proof['bounds'].items():
        repeated = load(row['source'])
        if 'joint' in repeated:
            from m02_joint_clock_bound import replay
            folder = checked(row['source']).parent
            workflow = read(folder/'workflow.json')
            if workflow['proof'] != row['source']:
                raise ValueError('Joint measurement workflow refers to a different proof')
            verified = replay(checked(workflow['delivery']).parent, folder)
            if (verified != repeated or verified['level'] != level
                    or verified['master'] != request['master'] or verified['request'] != proof['request']
                    or verified['candidate'] != proof['candidate'] or not verified['repeatedStatesAgree']
                    or verified['endpointsPs'] != row['failPassPs']
                    or record['openstaPs'][level] != verified['endpointsPs'][1]):
                raise ValueError('Joint clock measurement differs from selected endpoint')
            bounds[level] = verified['endpointsPs'][1]
            continue
        pair = load(repeated['pair'])
        lo, hi = row['failPassPs']
        bracketed = pair['bothPathsBracketed']
        folder = checked(row['source']).parent
        if not bracketed and folder.name == 'shared-screen':
            from m02_repeat_dff_clock_bounds import repeat
            workflow = read(folder/'workflow.json')
            if workflow['proof'] != row['source']:
                raise ValueError('Shared clock measurement refers to a different repeat')
            bracketed = repeat(checked(workflow['delivery']).parent, folder.parent, shared=True) == repeated
        if (repeated['endpointsPs'] != [lo,hi] or repeated['master'] != request['master']
                or repeated['candidate'] != proof['candidate'] or pair['level'] != level
                or load(pair['screen'])['inputs']['request'] != proof['request']
                or not repeated['repeatedStatesAgree'] or not bracketed
                or record['openstaPs'][level] != hi):
            raise ValueError('Clock evidence differs from selected endpoint')
        for width, state in [(lo,'failed-state-sequence'), (hi,'captured-held-recaptured')]:
            receipts = repeated['endpointRepeats'][str(width)]
            if len(receipts) < 2 or len({r['sha256'] for r in receipts}) != len(receipts):
                raise ValueError('Clock endpoint needs repeated measurements')
            for receipt in receipts:
                trial = load(receipt)
                if (trial['widthPs'] != width or trial['level'] != level or trial['master'] != request['master']
                        or trial['candidate'] != proof['candidate'] or trial['direct'] != state
                        or trial['independent'] != state):
                    raise ValueError('Clock endpoint measurement differs')
        bounds[level] = hi
    return bounds


def add_clock_bounds(text, pin, bounds):
    from support_role_resolver import lib_groups
    anchor = '    pin ('+pin+') {'
    if text.count(anchor) != 1 or 'time_unit : "1ns"' not in text:
        raise ValueError('Unexpected clock pin or Liberty time unit')
    body = lib_groups(text,'pin')[pin]
    for level, width in bounds.items():
        key = 'min_pulse_width_'+level
        values = re.findall(r'\b'+key+r'\s*:\s*([^;]+);',body)
        if values:
            if len(values)!=1 or abs(float(values[0])*1000-width) >= .001:
                raise ValueError('Existing clock width differs from measurement')
        else:
            text = text.replace(anchor,anchor+f'\n      {key} : {width/1000:.12g};')
    return text


def build(cell, output, widths=None, *, verify_power=False):
    e = cell['evidence']
    report = load(e['characterization'])
    request = load(report['request'])
    pair = load(e['pathComparison'])
    master = cell['masterName']
    if (not cell.get('pairedEventPower') or master!=request['master'] or master!=pair['master']
            or pair['requestSha256']!=report['request']['sha256']
            or pair['selectedLibertySha256']!=cell['liberty']['sha256']):
        raise ValueError('Different DFF selection')
    quiet = load(request['extractedQuietEvidence'])
    index = checked(quiet['measurement'])
    measurement = read(index)
    parent = checked(measurement['inputs']['request']).parent
    source_request = read(parent/'request.json')
    for key in ('master','pins','conditions','gds','models','modelEntry','modelSection','extractedNetlist','asyncControl'):
        if source_request[key]!=request[key]:
            raise ValueError('Quiet capture belongs to a different '+key)
    verified = verify(index,parent)
    if not verified['complete'] or verified['measurement']!=quiet['measurement']:
        raise ValueError('Incomplete quiet-state replay')
    states = {k:v['state'] for k,v in measurement['states'].items()}
    measured = {label:{k:v['integratedWatts'][label] for k,v in verified['states'].items()}
                for label in ('direct','alternate')}
    bounds = clock_bounds(request,widths) if widths is not None else {}
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp)/'views'
        stage.mkdir()
        views = {}
        for side,role,label in [('direct','directLiberty','direct'),('independent','independentLiberty','alternate')]:
            binding = e[role]
            if binding['sha256']!=pair['views'][side]['sha256']:
                raise ValueError('Power library differs')
            text = checked(binding).read_text()
            work = stage/side
            work.mkdir()
            liberty = work/'candidate.lib'
            if side=='independent':
                text = independent_view(text,request,states,measured['direct'],measured['alternate'])
            if bounds:
                text = add_clock_bounds(text,request["pins"]["CLK"],bounds)
            liberty.write_text(text)
            watts = probe(liberty,request,{k:(v,measured[label][k]) for k,v in states.items()},work)
            views[side] = dict(source=binding,liberty=dict(ref(liberty),path=str(output/side/liberty.name)),
                               openstaWatts=watts)
            if bounds:
                from m02_dff_clock_width_view import probe as probe_width
                views[side]["openstaClockPs"] = {level:probe_width(request,liberty,level,width,work)
                                                for level,width in bounds.items()}
            if verify_power:
                from m02_dff_full_power_view import extend, control_power
                from m02_dff_normal_power_view import probe as probe_power
                proof = load(request['fullEventLoadEvidence'])['cells'][master]
                _, events, allocation, ledger = extend(checked(cell['liberty']).read_text(),request,proof,side)
                if len(ledger)!=36 or {k:v['joules'] for k,v in ledger.items()}!=pair['pathRecords'][side]:
                    raise ValueError('Different selected DFF event energies')
                power_work = work/'power'
                power_work.mkdir()
                checks = probe_power(liberty,request,events,allocation,power_work)
                checks += control_power(liberty,request,proof,side,power_work)
                for row in checks:
                    logfile = checked(row['log'])
                    row['log'] = dict(row['log'],path=str(output/logfile.relative_to(stage)))
                views[side]['openstaEventPower'] = checks
        result = dict(master=master,workflow=cell['workflowId'],measurement=quiet['measurement'],views=views,
                      relativeDifferences={k:abs(v-measured['alternate'][k])/max(v,measured['alternate'][k])
                                           for k,v in measured['direct'].items()})
        if widths is not None:
            result['clockWidthEvidence'] = widths['source']
        save(stage/'verification.json',result)
        if output.exists():
            if read(output/'verification.json')!=result:
                raise ValueError('Previously archived leakage views differ')
            for row in views.values():
                checked(row['liberty'])
                for power_check in row.get('openstaEventPower',[]):
                    checked(power_check['log'])
        else:
            stage.rename(output)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--clock-widths',type=Path,help='Selected clock width receipt for the same physical DFFs')
    args=parser.parse_args()
    widths = read(args.clock_widths)['cells'] if args.clock_widths else None
    cells = [cell for cell in read(args.manifest)['selection']['cells'] if cell.get('pairedEventPower')]
    if not cells:
        parser.error('Expected a selected DFF with paired event-power evidence')
    for cell in cells:
        build(cell,args.output.resolve()/cell['masterName'], widths[cell['masterName']] if widths is not None else None)
