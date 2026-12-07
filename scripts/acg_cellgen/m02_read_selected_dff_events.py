"""Compare selected DFF Liberty event tables with both measured normal-operation paths."""
import math
import re

from char_bridge import attribute, groups
from m02_7t_dff_catalog import load, ref
from support_role_resolver import lib_groups


def table_values(text, req, *, paired=True):
    # These M02 tables store scalar energies in pJ (V * mA * ns).
    header = re.split(r'\bcell\s*\(', text, maxsplit=1)[0]
    for unit, expected in [('current_unit','1mA'),('time_unit','1ns'),('voltage_unit','1V')]:
        if attribute(header,unit) != expected:
            raise ValueError('Unsupported DFF energy units: '+unit)
    body = lib_groups(text,'cell')[req['master']]
    tables = {}
    for pin, content in lib_groups(body,'pin').items():
        for args, group in groups(content,'internal_power'):
            if args or attribute(group,'related_pg_pin') != req['pins']['VDD']:
                raise ValueError('Unsupported DFF power table')
            related = attribute(group,'related_pin') if re.search(r'\brelated_pin\s*:',group) else None
            terms = attribute(group,'when').split('&')
            state = {}
            for term in terms:
                match = re.fullmatch(r'(!?)([A-Za-z_][A-Za-z_0-9]*)',term.strip())
                if not match or match[2] in state:
                    raise ValueError('Unsupported DFF power condition')
                state[match[2]] = int(not match[1])
            if not re.search(r'\b(?:rise|fall)_power\s*\(',group):
                raise ValueError('Empty DFF internal power group')
            for edge in ('rise','fall'):
                entries = groups(group,edge+'_power')
                if not entries and not paired:
                    continue
                (axis,values), = entries
                raw, = re.findall(r'\bvalues\s*\(\s*"([^"]+)"\s*\)\s*;',values)
                key = (pin,related,tuple(sorted(state.items())),edge)
                energy = float(raw)*1e-12
                if key in tables or axis != 'scalar' or not math.isfinite(energy):
                    raise ValueError('Duplicate or non-scalar DFF power table')
                tables[key] = energy
    return tables


def compare(req, library, *, selected_event_power=None):
    binding = load(req['extractedInputLoadEvidence'])
    proof = load(binding['normalPower'])
    coverage = load(proof['coverage'])
    text = library.read_text()
    if selected_event_power is None:
        remaining = table_values(text, req)
    else:
        from m02_dff_full_power_view import extend
        from m02_ibex_finish_from_floorplan import checked
        source = req['fullEventLoadEvidence']
        if selected_event_power != dict(source=source, events=36, path='direct'):
            raise ValueError('Selected power measurement belongs to another request')
        cell = load(source)['cells'][req['master']]
        base = checked(proof['baseLiberty']).read_text()
        rendered, _, _, ledger = extend(base, req, cell, 'direct')
        remaining = table_values(text, req, paired=False)
        if len(ledger) != 36 or remaining != table_values(rendered, req, paired=False):
            raise ValueError('Selected full DFF power inventory differs from measurement')
    ctrl = 'R' if req['asyncControl']['kind']=='reset' else 'S'
    pins = {k:req['pins'][v] for k,v in [('C','CLK'),('D','D'),('Q','Q'),(ctrl,'async')]}
    measured = {}
    complements = 0
    for row in coverage['results'].values():
        pair = load(row['receipt'])
        event = pair['event']
        key = event['id']
        before,after,signal = event['before'],event['after'],event['input']
        if key in measured or key!=row['event'] or set(before)!=set(pins) or before[ctrl]!=1:
            raise ValueError('Duplicate or unexpected normal event')
        held = tuple(sorted((pins[k],v) for k,v in before.items() if k!=signal))
        edge = 'rise' if after[signal] else 'fall'
        energy = remaining.pop((pins[signal],None,held,edge))
        if before['Q'] != after['Q']:
            if signal!='C' or energy!=0:
                raise ValueError('Captured transition counted twice')
            complements += 1
            key_out = (pins['Q'],pins['C'],((pins[ctrl],1),),'rise' if after['Q'] else 'fall')
            energy = remaining.pop(key_out)
        values = {p:pair['results'][p]['measurement']['deembeddedEnergyJ'] for p in ('direct','independent')}
        delta = abs(energy-values['independent'])/max(abs(energy),abs(values['independent']),1e-30)
        if not math.isclose(energy,values['direct'],rel_tol=1e-12,abs_tol=1e-28) or not delta<=.05:
            raise ValueError('Selected DFF event energy differs from measurement: '+key)
        measured[key] = dict(selectedJ=energy,directJ=values['direct'],independentJ=values['independent'],
                             independentRelativeDifference=delta,receipt=row['receipt'])
    if (remaining and selected_event_power is None) or len(measured)!=16 or complements!=2:
        raise ValueError('Incomplete selected DFF normal-power inventory')
    return dict(master=req['master'],liberty=ref(library),source=binding['normalPower'],events=measured,
                zeroInputComplements=complements)
