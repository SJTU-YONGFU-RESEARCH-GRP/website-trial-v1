"""Diagnostic sequential Liberty serialization.

No artifact verifier is wired. In particular,
contract declarations are not evidence that waveform bytes were verified.
"""
import math
import re
from sequential_bridge_contract import expected_metrics, _rebuild
from sequential_energy_mapping_v1 import map_events, measured_load_mean

_NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
UNITS = {'timing': 's', 'constraint': 's', 'capacitance': 'F',
         'leakage': 'W', 'eventEnergy': 'J'}

def validate_inventory(contract, records):
    """Check exact frozen full-domain inventory and units, not artifact authenticity."""
    expected = expected_metrics(contract, 'full')
    if not isinstance(records, dict) or set(records) != set(expected):
        raise ValueError('missing or extra expected metric')
    for key, meta in expected.items():
        item = records[key]
        if not isinstance(item, dict) or set(item) != {'value', 'unit'}:
            raise ValueError('invalid metric record')
        value = item['value']
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError('nonfinite metric')
        if item['unit'] != UNITS[meta['category']]:
            raise ValueError('incorrect metric unit')
        if (meta['category'] == 'capacitance' or
                (meta['category'] == 'timing' and meta['identity'].endswith('/transitionSeconds'))) and value <= 0:
            raise ValueError('zero or negative transition/capacitance')
        if meta['category'] == 'leakage' and value < 0:
            raise ValueError('negative leakage')
    return expected

def state_group(contract):
    """Return state syntax only; never a complete or qualified Liberty cell."""
    c = _rebuild(contract)
    if any(not _NAME.fullmatch(x) or x in ('IQ', 'IQ_N') for x in c['pins'].values()):
        raise ValueError('unsupported Liberty identifier')
    p = c['pins']
    if c['kind'] == 'negative_latch':
        return f'    latch (IQ, IQ_N) {{\n      data_in : "{p["D"]}";\n      enable : "!{p["G"]}";\n    }}\n'
    role = c['control']['role']
    ctrl = p[role] if c['control']['activeLevel'] == 1 else '!'+p[role]
    attr = 'clear' if role == 'R' else 'preset'
    return (f'    ff (IQ, IQ_N) {{\n      next_state : "{p["D"]}";\n'
            f'      clocked_on : "{p["C"]}";\n      {attr} : "{ctrl}";\n    }}\n')

def render_output_energy_groups(groups,pins,slews,loads,lookup,table):
    """Render only proven output pairs; caller must validate complete inventory."""
    lines=[]
    for (location,role,held),edges in groups.items():
        if location!='output': continue
        if set(edges)!={'rise','fall'}: raise ValueError('unsupported unpaired output event')
        when=' & '.join((('' if v else '!')+('IQ' if k=='Q' else pins[k])) for k,v in held)
        lines += ['      internal_power () {']
        if when: lines += [f'        when : "{when}";']
        lines += [f'        related_pin : "{pins[role]}";',f'        related_pg_pin : "{pins["VDD"]}";']
        for direction,event_id in sorted(edges.items()):
            rows=[[lookup(event_id,slew,load)*1e12 for load in loads] for slew in slews]
            lines += table(direction+'_power','energy_grid',rows)
        lines += ['      }']
    return lines

def serialize(contract, records, deembedded_energy, *, cell_name, area_um2, energy_policy, power_state_reference="internal-state"):
    """Produce a diagnostic Liberty from complete declared SI-valued measurements.

    The caller must separately verify artifacts and the deembedding. This function
    does not authenticate evidence and its output is never flow qualification.
    """
    if energy_policy != 'diagnostic-v2-edge-partition-unverified':
        raise ValueError('explicit unverified energy policy required')
    c = _rebuild(contract)
    expected = validate_inventory(c, records)
    if not _NAME.fullmatch(cell_name) or type(area_um2) not in (float, int) or not math.isfinite(area_um2) or area_um2 <= 0:
        raise ValueError('invalid cell name or area')
    if len(c['conditions']) != 1:
        raise ValueError('one Liberty per PVT required')
    event_keys = {k for k, m in expected.items() if m['category'] == 'eventEnergy'}
    if not isinstance(deembedded_energy, dict) or set(deembedded_energy) != event_keys:
        raise ValueError('missing or extra deembedded event energy')
    for item in deembedded_energy.values():
        if (not isinstance(item, dict) or set(item) != {'value', 'unit'} or item['unit'] != 'J'
                or type(item['value']) not in (int, float) or not math.isfinite(item['value'])):
            raise ValueError('invalid deembedded signed energy or units')
    p=c['pins']; cond=c['conditions'][0]
    # OpenSTA uses the absolute related power voltage, not VDD-VSS, for
    # switching power.  Nonzero VSS therefore needs a separate validated policy.
    if cond['vssV'] != 0:
        raise ValueError('nonzero VSS unsupported by diagnostic OpenSTA power policy')
    if not _NAME.fullmatch(cond['corner']):
        raise ValueError('unsupported operating-condition name')
    if power_state_reference not in ('internal-state','output-pin') or (power_state_reference=='output-pin' and c['kind']!='negative_latch'):
        raise ValueError('Unsupported sequential power state reference')
    state_pin=p['Q'] if power_state_reference=='output-pin' else 'IQ'
    energy_groups=map_events(c['kind'], c['events'], active_level=c.get('control', {}).get('activeLevel', 0))
    def f(v): return format(v, '.17g')
    def find(category, identity, coordinates):
        hits=[k for k,m in expected.items() if m['category']==category and m['identity']==identity and m['coordinates']==coordinates]
        if len(hits)!=1: raise ValueError('ambiguous metric coordinates')
        return records[hits[0]]['value']
    def table(name, template, rows, indent='        '):
        vals=', '.join('"'+', '.join(f(v) for v in row)+'"' for row in rows)
        return [f'{indent}{name} ({template}) {{',f'{indent}  values ({vals});',f'{indent}}}']
    sl=c['grids']['slewsSeconds']; ld=c['grids']['loadsFarads']; cs=c['grids']['constraintSlewsSeconds']
    # Fixed axis order binds metric coordinate [related slew, data slew].
    if sl!=sorted(sl) or ld!=sorted(ld) or cs!=sorted(cs): raise ValueError('grid must be increasing')
    axis=lambda xs,scale:', '.join(f(x*scale) for x in xs)
    lines=['/* DIAGNOSTIC ONLY: unverified edge energy partition; not flow eligible. */','library (acg_sequential_diagnostic) {','  technology : cmos;','  delay_model : table_lookup;',
       '  time_unit : "1ns";','  voltage_unit : "1V";','  current_unit : "1mA";',
       '  leakage_power_unit : "1nW";','  capacitive_load_unit (1, pf);',
       '  input_threshold_pct_rise : 50;', '  input_threshold_pct_fall : 50;',
       '  output_threshold_pct_rise : 50;', '  output_threshold_pct_fall : 50;',
       '  slew_lower_threshold_pct_rise : 20;', '  slew_lower_threshold_pct_fall : 20;',
       '  slew_upper_threshold_pct_rise : 80;', '  slew_upper_threshold_pct_fall : 80;',
       f'  nom_voltage : {f(cond["vddV"]-cond["vssV"])};',f'  nom_temperature : {f(cond["temperatureC"])};',
       f'  voltage_map ({p["VDD"]}, {f(cond["vddV"])});', f'  voltage_map ({p["VSS"]}, {f(cond["vssV"])});',
       f'  default_operating_conditions : {cond["corner"]};',
       f'  operating_conditions ({cond["corner"]}) {{ process : 1; voltage : {f(cond["vddV"]-cond["vssV"])}; temperature : {f(cond["temperatureC"])}; }}',
       '  lu_table_template (timing_grid) {','    variable_1 : input_net_transition;','    variable_2 : total_output_net_capacitance;',f'    index_1 ("{axis(sl,1e9)}");',f'    index_2 ("{axis(ld,1e12)}");','  }',
       '  lu_table_template (constraint_grid) {','    variable_1 : related_pin_transition;','    variable_2 : constrained_pin_transition;',f'    index_1 ("{axis(sl,1e9)}");',f'    index_2 ("{axis(cs,1e9)}");','  }',
       '  lu_table_template (pulse_grid) {','    variable_1 : related_pin_transition;',f'    index_1 ("{axis(sl,1e9)}");','  }',
       '  power_lut_template (input_energy_grid) {','    variable_1 : input_transition_time;',f'    index_1 ("{axis(sl,1e9)}");','  }',
       '  power_lut_template (energy_grid) {','    variable_1 : input_transition_time;','    variable_2 : total_output_net_capacitance;',f'    index_1 ("{axis(sl,1e9)}");',f'    index_2 ("{axis(ld,1e12)}");','  }',
       f'  cell ({cell_name}) {{',f'    area : {f(area_um2)};',state_group(c).rstrip(),
       f'    pg_pin ({p["VDD"]}) {{ pg_type : primary_power; voltage_name : "{p["VDD"]}"; }}',
       f'    pg_pin ({p["VSS"]}) {{ pg_type : primary_ground; voltage_name : "{p["VSS"]}"; }}']
    for state in c['quietStates']:
        ident=','.join(k+str(state[k]) for k in sorted(state))
        when=' & '.join((('' if state[k] else '!')+(state_pin if k=='Q' else p[k])) for k in sorted(state))
        value=find('leakage',ident,[])
        lines += ['    leakage_power () {',f'      when : "{when}";',f'      value : {f(value*1e9)};','    }']
    roles=['D','G'] if c['kind']=='negative_latch' else ['D','C',c['control']['role']]
    for role in roles:
        # Contract provides capacitance by prestate and slew but no edge polarity.
        # Conservative maximum over all measured states/slews; no invented value.
        vals=[records[k]['value'] for k,m in expected.items() if m['category']=='capacitance' and m['input']==role]
        lines += [f'    pin ({p[role]}) {{','      direction : input;',f'      capacitance : {f(max(vals)*1e12)};',f'      related_power_pin : "{p["VDD"]}";',f'      related_ground_pin : "{p["VSS"]}";']
        constraint_groups = {}
        for arc in c['constraintArcs']:
            if arc.get('constrained') != role and not (arc['kind']=='pulse' and arc['related']==role): continue
            related = None if arc['kind']=='pulse' else arc['related']
            typ = 'min_pulse_width' if arc['kind']=='pulse' else arc['kind']+'_rising'
            edge = (('rise' if (arc['level']==1 or (arc['level']=='active' and c['control']['activeLevel']==1)) else 'fall') if arc['kind']=='pulse' else arc['constrainedEdge'])
            if edge=='release': edge='rise' if c['control']['activeLevel']==0 else 'fall'
            group=constraint_groups.setdefault((related,typ), {})
            if edge in group: raise ValueError('duplicate constraint edge')
            group[edge]=arc
        for (related,typ), edges in constraint_groups.items():
            lines += ['      timing () {',f'        timing_type : {typ};']
            if related is not None: lines += [f'        related_pin : "{p[related]}";']
            for edge,arc in sorted(edges.items()):
                if typ=='min_pulse_width':
                    lines += table(edge+'_constraint','pulse_grid',[[find('constraint',arc['id'],[s,None])*1e9 for s in sl]])
                else:
                    lines += table(edge+'_constraint','constraint_grid',[[find('constraint',arc['id'],[s,t])*1e9 for t in cs] for s in sl])
            lines += ['      }']
        for (location,group_role,held),edges in energy_groups.items():
            if location!='input' or group_role!=role: continue
            when=' & '.join((('' if v else '!')+(state_pin if k=='Q' else p[k])) for k,v in held)
            lines += ['      internal_power () {',f'        when : "{when}";',f'        related_pg_pin : "{p["VDD"]}";']
            for direction,event_id in sorted(edges.items()):
                row=[]
                for slew in sl:
                    values=[]
                    for load in ld:
                        key=next(k for k,m in expected.items() if m['category']=='eventEnergy' and m['identity']==event_id and m['coordinates']==[slew,load])
                        values.append(deembedded_energy[key]['value'])
                    row.append(measured_load_mean(ld,values)*1e12)
                lines += table(direction+'_power','input_energy_grid',[row])
            lines += ['      }']
        lines += ['    }']
    lines += [f'    pin ({p["Q"]}) {{','      direction : output;','      function : "IQ";',f'      related_power_pin : "{p["VDD"]}";',f'      related_ground_pin : "{p["VSS"]}";']
    lines += render_output_energy_groups(energy_groups,p,sl,ld,lambda event_id,slew,load: deembedded_energy[next(k for k,m in expected.items() if m['category']=='eventEnergy' and m['identity']==event_id and m['coordinates']==[slew,load])]['value'],table)
    timing_groups={}
    for arc in c['timingArcs']:
        edge=arc['outputEdge'];source=arc['source'];sourceedge=arc['sourceEdge']
        typ=('combinational' if source=='D' else ('clear' if source=='R' else 'preset') if source in ('R','S') else ('falling_edge' if sourceedge=='fall' else 'rising_edge'))
        when = '!'+p['G'] if source=='D' else None
        group=timing_groups.setdefault((source,typ,when),{})
        if edge in group: raise ValueError('duplicate timing edge')
        group[edge]=arc
    for (source,typ,when),edges in timing_groups.items():
        lines += ['      timing () {',f'        related_pin : "{p[source]}";',f'        timing_type : {typ};']
        if when is not None: lines += [f'        when : "{when}";']
        for edge,arc in sorted(edges.items()):
            for suffix,name in [('delaySeconds','cell_'+edge),('transitionSeconds',edge+'_transition')]:
                rows=[[find('timing',arc['id']+'/'+suffix,[s,l])*1e9 for l in ld] for s in sl]
                lines += table(name,'timing_grid',rows)
        lines += ['      }']
    lines += ['    }','  }','}']
    return '\n'.join(lines)+'\n'
