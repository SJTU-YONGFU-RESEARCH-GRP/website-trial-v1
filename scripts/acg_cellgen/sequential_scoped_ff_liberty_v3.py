"""Scoped normal-operation FF diagnostic serializer; never artifact authority.

Derived from retained v1 serialization, with an explicit inactive-control power
domain and exact-once measured-event allocation. No async power zero is inferred.
"""
import math
import re
from sequential_bridge_contract import expected_metrics, _rebuild, make_contract
from sequential_energy_mapping_v1 import measured_load_mean
from sequential_ff_energy_allocation_v2 import allocate

_NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
UNITS = {'timing': 's', 'constraint': 's', 'capacitance': 'F',
         'leakage': 'W', 'eventEnergy': 'J'}

def _scoped_expected_one(contract):
    c = _rebuild(contract)
    if c['kind'] not in ('rising_reset_dff', 'rising_set_dff'):
        raise ValueError('normal FF scope requires a rising reset/set FF')
    role = c['control']['role']; inactive = 1-c['control']['activeLevel']
    quiet = {','.join(k+str(st[k]) for k in sorted(st)) for st in c['quietStates'] if st[role]==inactive}
    events = {e['id'] for e in c['events'] if e['input'] in ('D','C') and e['before'][role]==e['after'][role]==inactive}
    if len(quiet)!=8 or len(events)!=16:
        raise ValueError('invalid normal-operation state/event domain')
    timing={a['id'] for a in c['timingArcs'] if a['source']=='C'}
    constraints={a['id'] for a in c['constraintArcs']
        if a.get('constrained')=='D' or (a['kind']=='pulse' and a['related']=='C')}
    return {k:m for k,m in expected_metrics(c,'full').items()
        if (m['category']!='leakage' or m['identity'] in quiet)
        and (m['category']!='eventEnergy' or m['identity'] in events)
        and (m['category']!='timing' or m['arc']['id'] in timing)
        and (m['category']!='constraint' or m['identity'] in constraints)
        and (m['category']!='capacitance' or
            (m['input'] in ('D','C') and m['state'][role]==inactive))}


def power_contract_for(c, power_slew, power_load):
    c = _rebuild(c)
    if any(type(v) not in (int,float) or not math.isfinite(v) or v <= 0 for v in (power_slew,power_load)):
        raise ValueError('invalid power coordinate')
    grids=dict(c['grids'],slewsSeconds=[power_slew],loadsFarads=[power_load])
    return make_contract(c['kind'],c['pins'],c['conditions'],grids,c['bracketPolicies'],
                         c['stateWindowPolicy'],c['control']['activeLevel'])

def scoped_expected(contract, power_slew, power_load):
    timing=_scoped_expected_one(contract)
    power=_scoped_expected_one(power_contract_for(contract,power_slew,power_load))
    result={k:v for k,v in timing.items() if v['category'] not in ('capacitance','eventEnergy')}
    result.update({k:v for k,v in power.items() if v['category'] in ('capacitance','eventEnergy')})
    return result


def capacitance_record_from_charge(measurement):
    """Transform retained signed measurements; this does not authenticate files."""
    required={'signedChargeC','measuredBeforeVoltageV','measuredAfterVoltageV',
        'edge','currentConvention','beforeWindowSeconds','afterWindowSeconds','rawReferences'}
    if not isinstance(measurement,dict) or set(measurement)!=required:
        raise ValueError('explicit signed charge, plateaus and evidence required')
    def finite(value):
        return type(value) in (int,float) and math.isfinite(value)
    if not all(finite(measurement[k]) for k in
            ('signedChargeC','measuredBeforeVoltageV','measuredAfterVoltageV')):
        raise ValueError('nonfinite charge/voltage')
    windows=[]
    for key in ('beforeWindowSeconds','afterWindowSeconds'):
        window=measurement[key]
        if (not isinstance(window,list) or len(window)!=2 or not all(map(finite,window))
                or not 0<=window[0]<window[1]):
            raise ValueError('invalid measured plateau window')
        windows.append(window)
    if windows[0][1]>=windows[1][0]:
        raise ValueError('plateau windows must be ordered and disjoint')
    refs=measurement['rawReferences']
    if not isinstance(refs,dict) or set(refs)!={'waveform','chargeMeasurement','beforePlateau','afterPlateau'}:
        raise ValueError('missing raw charge/plateau/trace references')
    for ref in refs.values():
        if (not isinstance(ref,dict) or set(ref)!={'path','sha256'}
                or not isinstance(ref['path'],str) or not ref['path']
                or not isinstance(ref['sha256'],str)
                or not re.fullmatch(r'[0-9a-f]{64}',ref['sha256'])):
            raise ValueError('invalid raw record reference')
    signs={'positive-into-cell':1,
        'ngspice-voltage-source-positive-plus-to-minus':-1}
    convention=measurement['currentConvention']
    if not isinstance(convention,str) or convention not in signs:
        raise ValueError('unsupported source-current sign convention')
    delta=measurement['measuredAfterVoltageV']-measurement['measuredBeforeVoltageV']
    edge=measurement['edge']
    if edge not in ('rise','fall') or (delta<=0 if edge=='rise' else delta>=0):
        raise ValueError('measured voltage swing contradicts edge')
    charge=measurement['signedChargeC']*signs[convention]
    value=charge/delta
    if not math.isfinite(value) or value<=0:
        raise ValueError('nonpositive effective input capacitance needs diagnosis')
    import copy
    return dict(metric=dict(value=value,unit='F'),transform=dict(
        schema='acg.measured-input-capacitance.v1',measurement=copy.deepcopy(measurement),
        signedChargeIntoCellC=charge,measuredSignedDeltaV=delta,
        sourceCurrentToCellMultiplier=signs[convention],
        formula='signedChargeIntoCellC / measuredSignedDeltaV',
        artifactAuthentication=False))


def assemble_capacitance_inputs(contract,records,measurements, power_slew, power_load):
    """Assemble all required measured caps; never insert a default or absolute value."""
    if not isinstance(records,dict) or not isinstance(measurements,dict):
        raise ValueError('metric and charge inventories must be mappings')
    spec=scoped_expected(contract,power_slew,power_load)
    required={k for k,m in spec.items() if m['category']=='capacitance'}
    if set(measurements)!=required:
        raise ValueError('complete exact measured-charge capacitance inventory required')
    assembled=dict(records);provenance={}
    for key in sorted(required):
        measurement=measurements[key]
        meta=spec[key]
        required_edge='rise' if meta['state'][meta['input']]==0 else 'fall'
        if not isinstance(measurement,dict) or measurement.get('edge')!=required_edge:
            raise ValueError('measured capacitance edge contradicts declared prestate')
        transformed=capacitance_record_from_charge(measurement)
        if key in assembled and assembled[key]!=transformed['metric']:
            raise ValueError('supplied capacitance differs from signed-charge transform')
        assembled[key]=transformed['metric'];provenance[key]=transformed['transform']
    return assembled,provenance


def validate_inventory(contract, records, power_slew, power_load):
    """Check exact frozen full-domain inventory and units, not artifact authenticity."""
    expected = scoped_expected(contract,power_slew,power_load)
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
        when=' & '.join((('' if v else '!')+(pins['Q'] if k=='Q' else pins[k])) for k,v in held)
        lines += ['      internal_power () {']
        if when: lines += [f'        when : "{when}";']
        lines += [f'        related_pin : "{pins[role]}";',f'        related_pg_pin : "{pins["VDD"]}";']
        for direction,event_id in sorted(edges.items()):
            rows=[[lookup(event_id,slew,load)*1e12 for load in loads] for slew in slews]
            lines += table(direction+'_power','energy_grid',rows)
        lines += ['      }']
    return lines

def serialize_scoped(contract, records, deembedded_energy, *, capacitance_measurements, cell_name, area_um2, energy_policy, operating_scope, power_slew, power_load):
    """Produce a diagnostic Liberty from complete declared SI-valued measurements.

    The caller must separately verify artifacts and the deembedding. This function
    does not authenticate evidence and its output is never flow qualification.
    """
    if operating_scope != 'steady-state-async-inactive-startup-excluded-v1':
        raise ValueError('explicit normal-operation shared workload policy required')
    if energy_policy != 'normal-ff-exact-once-allocation-v2':
        raise ValueError('explicit unverified energy policy required')
    c = _rebuild(contract)
    if power_slew != 1.2e-11 or power_load != 8.716644520785195e-15:
        raise ValueError('finite-window model requires its measured coordinate')
    if len(c['conditions']) != 1 or any(c['conditions'][0][k] != v for k,v in {'corner':'tt','temperatureC':25,'vddV':1.8,'vssV':0.0}.items()):
        raise ValueError('finite-window model requires its measured PVT')
    records,capacitance_transforms=assemble_capacitance_inputs(c,records,capacitance_measurements,power_slew,power_load)
    expected = validate_inventory(c, records,power_slew,power_load)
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
    control=c['control']['role']; inactive=1-c['control']['activeLevel']
    normal_events=[e for e in c['events'] if e['input'] in ('D','C') and e['before'][control]==e['after'][control]==inactive]
    allocations={}
    for slew in [power_slew]:
        for load in [power_load]:
            values={m['identity']:deembedded_energy[k]['value'] for k,m in expected.items()
                if m['category']=='eventEnergy' and m['coordinates']==[slew,load]}
            allocations[(slew,load)]=allocate(c['kind'],normal_events,values,active_level=c['control']['activeLevel'])
    energy_groups=next(iter(allocations.values()))['groups']
    def f(v): return format(v, '.17g')
    def find(category, identity, coordinates):
        hits=[k for k,m in expected.items() if m['category']==category and m['identity']==identity and m['coordinates']==coordinates]
        if len(hits)!=1: raise ValueError('ambiguous metric coordinates')
        return records[hits[0]]['value']
    def table(name, template, rows, indent='        '):
        vals=', '.join('"'+', '.join(f(v) for v in row)+'"' for row in rows)
        return [f'{indent}{name} ({template}) {{',f'{indent}  values ({vals});',f'{indent}}}']
    sl=c['grids']['slewsSeconds']; ld=c['grids']['loadsFarads']; cs=c['grids']['constraintSlewsSeconds']; ps=[power_slew]; pl=[power_load]
    # Fixed axis order binds metric coordinate [related slew, data slew].
    if sl!=sorted(sl) or ld!=sorted(ld) or cs!=sorted(cs): raise ValueError('grid must be increasing')
    axis=lambda xs,scale:', '.join(f(x*scale) for x in xs)
    lines=['/* DIAGNOSTIC ONLY: 17.02 ns finite-window energy at 12 ps/8.716644520785195 fF; off-point use is an approximation; not flow eligible. */','library (acg_sequential_diagnostic) {','  technology : cmos;','  delay_model : table_lookup;',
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
       '  power_lut_template (input_energy_grid) {','    variable_1 : input_transition_time;',f'    index_1 ("{axis(ps,1e9)}");','  }',
       '  power_lut_template (energy_grid) {','    variable_1 : input_transition_time;','    variable_2 : total_output_net_capacitance;',f'    index_1 ("{axis(ps,1e9)}");',f'    index_2 ("{axis(pl,1e12)}");','  }',
       f'  cell ({cell_name}) {{',f'    area : {f(area_um2)};',state_group(c).rstrip(),
       f'    pg_pin ({p["VDD"]}) {{ pg_type : primary_power; voltage_name : "{p["VDD"]}"; }}',
       f'    pg_pin ({p["VSS"]}) {{ pg_type : primary_ground; voltage_name : "{p["VSS"]}"; }}']
    for state in c['quietStates']:
        if state[control]!=inactive: continue
        ident=','.join(k+str(state[k]) for k in sorted(state))
        when=' & '.join((('' if state[k] else '!')+(p['Q'] if k=='Q' else p[k])) for k in sorted(state))
        value=find('leakage',ident,[])
        lines += ['    leakage_power () {',f'      when : "{when}";',f'      value : {f(value*1e9)};','    }']
    roles=['D','G'] if c['kind']=='negative_latch' else ['D','C',c['control']['role']]
    admitted_timing={m['arc']['id'] for m in expected.values() if m['category']=='timing'}
    admitted_constraints={m['identity'] for m in expected.values() if m['category']=='constraint'}
    for role in roles:
        # Contract provides capacitance by prestate and slew but no edge polarity.
        # Conservative maximum over all measured states/slews; no invented value.
        vals=[records[k]['value'] for k,m in expected.items() if m['category']=='capacitance' and m['input']==role]
        lines += [f'    pin ({p[role]}) {{','      direction : input;']
        if vals: lines += [f'      capacitance : {f(max(vals)*1e12)};']
        elif role in ('D','C'): raise ValueError('required measured normal input capacitance missing')
        lines += [f'      related_power_pin : "{p["VDD"]}";',f'      related_ground_pin : "{p["VSS"]}";']
        constraint_groups = {}
        for arc in c['constraintArcs']:
            if arc['id'] not in admitted_constraints: continue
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
            when=' & '.join((('' if v else '!')+(p['Q'] if k=='Q' else p[k])) for k,v in held)
            lines += ['      internal_power () {',f'        when : "{when}";',f'        related_pg_pin : "{p["VDD"]}";']
            for direction,event_id in sorted(edges.items()):
                row=[]
                for slew in ps:
                    values=[]
                    for load in pl:
                        entry=allocations[(slew,load)]['groups'][(location,group_role,held)][direction]
                        values.append(entry['valueJ'])
                    row.append(measured_load_mean(pl,values)*1e12)
                lines += table(direction+'_power','input_energy_grid',[row])
            lines += ['      }']
        lines += ['    }']
    lines += [f'    pin ({p["Q"]}) {{','      direction : output;','      function : "IQ";',f'      related_power_pin : "{p["VDD"]}";',f'      related_ground_pin : "{p["VSS"]}";']
    lines += render_output_energy_groups({g:{edge:entry['measuredEventId'] for edge,entry in edges.items()} for g,edges in energy_groups.items()},p,ps,pl,lambda event_id,slew,load: deembedded_energy[next(k for k,m in expected.items() if m['category']=='eventEnergy' and m['identity']==event_id and m['coordinates']==[slew,load])]['value'],table)
    timing_groups={}
    for arc in c['timingArcs']:
        if arc['id'] not in admitted_timing: continue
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
    return dict(liberty='\n'.join(lines)+'\n', eligibleForFlow=False,
        operatingScope=operating_scope, energyPolicy=energy_policy,
        powerModel=dict(measuredSlewSeconds=power_slew,measuredLoadFarads=power_load, finiteWindowSeconds=17.02e-9, offPoint="approximation/extrapolation; not measured coverage", periodicSteadyStateValidated=False),
        capacitanceTransforms=capacitance_transforms,
        unavailable=['async-asserted leakage/event energy', 'async timing/constraints/control capacitance', 'general correlated-activity qualification'],
        requiresActualBothBranchInactiveProof=True, artifactAuthentication=False,
        allocationLedger=[dict(slewSeconds=s,loadFarads=l,events=a['ledger'],
            tables=[dict(location=g[0],input=g[1],held=list(g[2]),edges=edges) for g,edges in a['groups'].items()])
            for (s,l),a in allocations.items()])
