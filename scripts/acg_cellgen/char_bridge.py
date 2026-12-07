#!/usr/bin/env python3
"""Compare independent ngspice measurements with LibCharX on extracted layout.

This is a bounded measurement bridge, not a device extractor or signoff flow.
CLI: --input bridge.json --output fresh-directory [--timeout 900].
Input schema acg.char-bridge.v1: frozen {path,sha256} gds, extractedNetlist,
extractionEvidence; scanLibcharConfig; libcharxRoot; ngspice. Extraction evidence
schema acg.extracted-spice.v1 binds gdsSha256/extractedNetlistSha256, tool KLayout,
status PASS, frozen extractor/technology, optionally rawExtractedNetlist and
normalization. Both paths characterize the same extracted (possibly explicitly
normalized) device netlist. Input capacitance uses independent source-charge integration; comparison scope
is timing delay/slew, signed internal energy, static leakage and input capacitance.
"""
import argparse
import hashlib
import importlib.util
import itertools
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys

_SCAN_PATH = Path(__file__).resolve().parents[1] / 'dtco/scan_libchar.py'
_spec = importlib.util.spec_from_file_location('acg_scan_libchar', _SCAN_PATH)
scan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scan)
TIMING = ('cell_rise', 'cell_fall', 'rise_transition', 'fall_transition')
POWER = ('rise_power', 'fall_power')


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def metric_key(cell, arc, metric, slew=None, load=None):
    return json.dumps([cell, arc, metric, slew, load], separators=(',', ':'), sort_keys=True)


def sanitize_metrics(metrics, side):
    cleaned, issues = {}, []
    for key,value in metrics.items():
        if finite(value):
            cleaned[key]=value
        else:
            issues.append({'metric':key,'reason':'nonfinite or nonnumeric metric','source':side,
                           'rawValue':repr(value),'rawType':type(value).__name__})
    return cleaned,issues


def compare_metrics(direct, reference):
    """Symmetric 5% rule: denominator max(abs(a),abs(b)); zero/zero agrees.

    No floor hides tiny leakage/internal energies and no path is designated winner.
    """
    clean_direct,direct_issues=sanitize_metrics(direct,'direct')
    clean_reference,reference_issues=sanitize_metrics(reference,'libcharx')
    issues, mismatches = direct_issues+reference_issues, []
    if not direct or not reference:
        issues.append({'reason': 'empty metric set'})
    for key in sorted(set(direct) | set(reference)):
        if key not in direct or key not in reference:
            issues.append({'metric': key, 'reason': 'missing metric',
                           'missingFrom': 'direct' if key not in direct else 'libcharx'})
            continue
        a, b = direct[key], reference[key]
        if not finite(a) or not finite(b):
            continue
        relative = abs(a-b) / max(abs(a), abs(b)) if a or b else 0.0
        if relative > 0.05:
            mismatches.append({'metric': key, 'direct': a, 'libcharx': b,
                               'relativeDifference': relative})
    accepted = not issues and not mismatches
    return {'accepted': accepted, 'code': 'PASS' if accepted else 'TOOL_CRASH',
            'kpi_snapshot': {'directMetrics': clean_direct, 'libcharxMetrics': clean_reference, 'diagnosis': {'issues': issues, 'mismatches': mismatches,
                                         'relativeDifferenceDefinition': 'abs(a-b)/max(abs(a),abs(b)); zero/zero=0',
                                         'limit': 0.05, 'metricCount': len(set(direct)|set(reference)), 'comparedMetrics': sorted(set(direct)|set(reference))}}}


def groups(text, name):
    """Read the bounded Liberty syntax emitted by scan_libchar, including nesting."""
    pattern = re.compile(r'\b' + re.escape(name) + r'\s*\(([^()]*)\)\s*\{')
    result = []
    for match in pattern.finditer(text):
        depth, i, quoted = 1, match.end(), False
        while i < len(text) and depth:
            char = text[i]
            if char == '"': quoted = not quoted
            if not quoted:
                depth += (char == '{') - (char == '}')
            i += 1
        require(depth == 0, 'unbalanced Liberty group')
        result.append((match.group(1).strip(), text[match.end():i-1]))
    return result


def attribute(text, name):
    found = re.findall(r'\b' + name + r'\s*:\s*(?:"([^"]*)"|([^;]+))\s*;', text)
    require(len(found) == 1, 'missing/duplicate Liberty attribute ' + name)
    return (found[0][0] or found[0][1]).strip()


def reference_metrics(path, config):
    result = {}
    cell_groups = groups(Path(path).read_text(), 'cell')
    cells = dict(cell_groups)
    require(len(cells) == len(cell_groups), 'duplicate Liberty cell')
    require(set(cells) == {c['name'] for c in config['cells']}, 'Liberty cell set differs')
    def add(key, value):
        require(key not in result, 'duplicate metric')
        require(finite(value), 'nonfinite Liberty metric')
        result[key] = value
    for cell in config['cells']:
        body = cells[cell['name']]
        pin_groups = groups(body, 'pin')
        pins = dict(pin_groups)
        require(len(pins) == len(pin_groups), 'duplicate Liberty pin')
        require(cell['output'] in pins, 'Liberty output missing')
        output = pins[cell['output']]
        for pin in cell['inputs']:
            require(pin in pins, 'Liberty input missing')
            for metric in ('rise_capacitance','fall_capacitance'):
                add(metric_key(cell['name'],{'input':pin},metric,config['slewSeconds'][len(config['slewSeconds'])//2],config['loadFarads'][0]),float(attribute(pins[pin],metric))*1e-12)
        arcs = scan.arcs_for(cell)
        for group_name, metrics in [('timing', TIMING), ('internal_power', POWER)]:
            entries = groups(output, group_name)
            require(len(entries) == len(arcs), 'Liberty arc count differs')
            for _, entry in entries:
                pin = attribute(entry, 'related_pin')
                when = re.findall(r'\bwhen\s*:\s*"([^"]*)"\s*;', entry)
                fixed = {}
                if when:
                    require(len(when) == 1, 'duplicate condition')
                    for term in when[0].split('&'):
                        term = term.strip()
                        require(re.fullmatch(r'!?[A-Za-z_][A-Za-z0-9_]*', term), 'unsupported condition')
                        fixed[term.lstrip('!')] = int(not term.startswith('!'))
                matches = [a for a in arcs if a['input'] == pin and a['fixed'] == fixed]
                require(len(matches) == 1, 'Liberty arc condition differs')
                arc = {'input': pin, 'fixed': fixed}
                for metric in metrics:
                    tables = groups(entry, metric)
                    require(len(tables) == 1, 'missing/duplicate Liberty metric ' + metric)
                    table = tables[0][1]
                    axes = []
                    for axis, configured, scale in [('index_1', config['slewSeconds'], 1e-9), ('index_2', config['loadFarads'], 1e-12)]:
                        raw = re.findall(axis + r'\s*\(\s*"([^"]*)"\s*\)', table)
                        require(len(raw) == 1, 'missing table axis')
                        values = [float(v)*scale for v in raw[0].split(',')]
                        require(len(values) == len(configured) and all(math.isclose(a,b,rel_tol=1e-10) for a,b in zip(values,configured)), 'Liberty grid differs')
                        axes.append(configured)
                    raw = re.findall(r'\bvalues\s*\((.*?)\)\s*;', table, re.S)
                    require(len(raw) == 1, 'missing table values')
                    rows = [[float(v) for v in row.split(',')] for row in re.findall(r'"([^"]*)"', raw[0])]
                    require(len(rows) == len(axes[0]) and all(len(row) == len(axes[1]) for row in rows), 'incomplete table')
                    for i,slew in enumerate(axes[0]):
                        for j,load in enumerate(axes[1]):
                            add(metric_key(cell['name'],arc,metric,slew,load), rows[i][j]*(1e-12 if metric in POWER else 1e-9))
        states = groups(body, 'leakage_power')
        require(len(states) == len(cell['truthTable']), 'leakage state set differs')
        for _, entry in states:
            condition = attribute(entry,'when')
            bits = {term.strip().lstrip('!'): int(not term.strip().startswith('!')) for term in condition.split('&')}
            state = ''.join(str(bits[p]) for p in cell['inputs'])
            add(metric_key(cell['name'], {'state':state}, 'leakage'), float(attribute(entry,'value'))*1e-9)
    return result


DIRECT_MEASUREMENT_EXPORT = {'method': 'native-meas-stdout', 'precision': 17, 'version': 2}


def direct_measurement_environment(config):
    env = scan.ngspice_environment(config).copy()
    env['NGSPICE_MEAS_PRECISION'] = str(DIRECT_MEASUREMENT_EXPORT['precision'])
    return env


def precision_measurement_commands(deck):
    # com_meas stores its scalar through %e, losing precision before print.
    # Parse the native measurement output at explicit precision instead.
    first = next((i for i, line in enumerate(deck) if line.startswith('meas tran ')), None)
    require(first is not None and all(line.startswith('meas tran ') for line in deck[first:]), 'measurement export must be a contiguous final block')
    return deck[:first] + ['echo CB_FULL_PRECISION_BEGIN'] + deck[first:] + ['echo CB_FULL_PRECISION_END']


def measurement_values(log, full_precision=False):
    if full_precision:
        require(log.count('CB_FULL_PRECISION_BEGIN')==1 and log.count('CB_FULL_PRECISION_END')==1,'missing full precision measurement export')
        log=log.split('CB_FULL_PRECISION_BEGIN',1)[1].split('CB_FULL_PRECISION_END',1)[0]
    values = {}
    for name, raw in re.findall(r'^\s*(cb_[a-z0-9_]+)\s*=\s*([^\s]+)', log, re.M):
        require(name not in values, 'duplicate ngspice measurement ' + name)
        value = float(raw)
        require(finite(value), 'nonfinite ngspice measurement ' + name)
        values[name] = value
    return values


def direct_edge(config, cell, arc, ports, source, wrapper, ngspice, work, slew, load, rising, timeout, *, refinement=None):
    """Independent .measure implementation: no LibCharX tables/integration used."""
    work.mkdir(parents=True)
    vdd = config['supplyVolts']; window = config['powerWindowSeconds']
    fine = config['powerTimeStepSeconds']; coarse = config.get('powerPlateauTimeStepSeconds',fine)
    start = scan.power_pretransition(config)
    stop = start + max(config['slewSeconds'])/0.6 + window
    end = stop-window*.1; ramp = slew/.6; switch = start+ramp/2
    initial, final = (0,vdd) if rising else (vdd,0)
    before_bits = ''.join(str(arc['fixed'].get(p,0 if rising else 1)) for p in cell['inputs'])
    after_bits = ''.join(str(arc['fixed'].get(p,1 if rising else 0)) for p in cell['inputs'])
    before, after = cell['truthTable'][before_bits], cell['truthTable'][after_bits]
    require(before != after, 'unsensitized direct arc')
    local = max(100*slew,1e-9); count = math.ceil(local/fine)
    require(count <= 100000 and local < window/2, 'direct local sampling bound')
    points = {0:initial, start+ramp:final, stop:final}
    for i in range(count+1):
        offset = i*local/count; fraction = min(1,offset/ramp)
        points[start+offset] = vdd*(fraction if rising else 1-fraction)
    horizon = local
    if refinement is not None:
        horizon, step = refinement
        require(local < horizon < window/2, 'direct output sampling exceeds power window')
        intervals = math.ceil((horizon-local)/step)
        require(0 < intervals <= 100000, 'direct output sampling exceeds point budget')
        for i in range(1, intervals+1):
            points[start+local+(horizon-local)*i/intervals] = final
    waveform = ' '.join(f'{t:.17g} {v:.17g}' for t,v in sorted(points.items()))
    deck = ['ACG independent extracted-cell comparison','.options method=gear maxord=2',f'.include "{wrapper}"',f'.include "{source}"',f'.temp {config["temperatureC"]:.17g}']
    for prefix, state in [('d',None),('s0',before_bits),('s1',after_bits)]:
        nodes = {p:prefix+'_'+p for p in cell['inputs']}
        nodes.update({cell['output']:prefix+'_out',cell['power']:prefix+'_vdd',cell['ground']:'0'})
        scan.bind_body_nodes(cell,nodes)
        deck.append(f'V{prefix} {prefix}_vdd 0 {vdd:.17g}')
        for index,pin in enumerate(cell['inputs']):
            stimulus = 'PWL('+waveform+')' if state is None and pin==arc['input'] else format(vdd*(int(state[index]) if state is not None else arc['fixed'][pin]),'.17g')
            deck.append(f'V{prefix}_{pin} {nodes[pin]} 0 {stimulus}')
        if state is None: deck.append(f'Cload {prefix}_out 0 {load:.17g}')
        deck.append('X'+prefix+' '+' '.join(nodes[p] for p in ports)+' '+cell['name'])
    edge = 'rise' if after else 'fall'
    input_edge = 'rise' if rising else 'fall'
    deck += ['.control','set noaskquit','set numdgt=15',f'tran {coarse:.17g} {stop:.17g}']
    for name,node,fraction,direction in [('input','d_'+arc['input'],.5,input_edge),('output','d_out',.5,edge),('lo','d_out',.2 if after else .8,edge),('hi','d_out',.8 if after else .2,edge)]:
        deck.append(f'meas tran cb_{name} when v({node})={vdd*fraction:.17g} {direction}=1')
    deck.append(f'meas tran cb_charge integ i(Vd) from={start:.17g} to={end:.17g}')
    cap_end=start+ramp+max(20*slew,1e-9)
    deck.append(f'meas tran cb_inputcharge integ i(Vd_{arc["input"]}) from={start:.17g} to={cap_end:.17g}')
    for index,time in enumerate([start-fine,end-window*.2,end-window*.1,end]):
        deck += [f'meas tran cb_i{index} find i(Vd) at={time:.17g}',f'meas tran cb_v{index} find v(d_out) at={time:.17g}']
    for prefix in ('s0','s1'):
        for index,time in enumerate([end-window*.2,end-window*.1,end]):
            deck += [f'meas tran cb_{prefix}_i{index} find i(V{prefix}) at={time:.17g}',f'meas tran cb_{prefix}_v{index} find v({prefix}_out) at={time:.17g}']
    deck = precision_measurement_commands(deck)+['quit','.endc','.end']; filename=work/'direct.cir';filename.write_text('\n'.join(deck)+'\n')
    proc=subprocess.run([str(ngspice),'-b',str(filename)],cwd=work,capture_output=True,text=True,timeout=timeout,env=direct_measurement_environment(config))
    log=proc.stdout+'\n'+proc.stderr;(work/'ngspice.log').write_text(log)
    require(proc.returncode==0 and not re.search(r'(?im)^\s*(?:error|fatal|(?:run|tran) simulation\(s\) aborted|doAnalyses:|timestep too small)',log),'independent ngspice failed')
    m=measurement_values(log,full_precision=True)
    required={'cb_'+key for key in ['input','output','lo','hi','charge','inputcharge']}
    required.update('cb_'+s+str(i) for s in ('i','v') for i in range(4))
    required.update('cb_'+s+'_'+q+str(i) for s in ('s0','s1') for q in ('i','v') for i in range(3))
    require(set(m)==required,'incomplete independent ngspice measurements')
    if config.get('directAdaptiveOutputSampling', False) and coarse > fine:
        crossing = max(m['cb_hi'], m['cb_lo'], m['cb_output']) - start
        if crossing > horizon:
            require(refinement is None, 'output crossing beyond refined sampling window')
            transition = m['cb_hi'] - m['cb_lo']
            require(transition > 0, 'unordered pilot output crossings')
            step = max(fine, min(slew, transition/1000))
            refined = direct_edge(config, cell, arc, ports, source, wrapper, ngspice,
                                  work/'refined', slew, load, rising, timeout,
                                  refinement=(12*crossing, step))
            (work/'sampling-refinement.json').write_text(json.dumps({
                'pilotLastCrossingSecondsAfterInputStart': crossing,
                'refinedWindowSeconds': 12*crossing, 'maximumAddedStepSeconds': step,
                'pilotLog': 'ngspice.log', 'refinedLog': 'refined/ngspice.log'
            }, indent=2))
            return refined
    static=[]
    for prefix,expected in [('s0',before),('s1',after)]:
        baseline=-vdd*m['cb_'+prefix+'_i2']; require(baseline>=0,'negative static leakage')
        tolerance=max(1e-12,abs(baseline)*.05)
        for i in range(3):
            require(abs(m['cb_'+prefix+'_v'+str(i)]-expected*vdd)<=.1*vdd,'static output incorrect')
            require(abs(-vdd*m['cb_'+prefix+'_i'+str(i)]-baseline)<=tolerance,'static current unsettled')
        static.append(baseline)
    for i in range(4):
        expected=before if i==0 else after; baseline=static[0 if i==0 else 1]
        require(abs(m['cb_v'+str(i)]-expected*vdd)<=.1*vdd,'independent output unsettled')
        require(abs(-vdd*m['cb_i'+str(i)]-baseline)<=max(1e-12,abs(baseline)*.05),'independent supply unsettled')
    energy=-vdd*m['cb_charge']-static[0]*(switch-start)-static[1]*(end-switch)-(load*vdd*vdd if after else 0)
    delay=m['cb_output']-m['cb_input']; transition=m['cb_hi']-m['cb_lo']
    require(delay>0 and transition>0 and finite(energy),'invalid independent timing/energy')
    capacitance=abs(m['cb_inputcharge'])/vdd
    require(capacitance>0 and finite(capacitance),'invalid independent input capacitance')
    return {('cell_rise' if after else 'cell_fall'):delay,('rise_transition' if after else 'fall_transition'):transition,('rise_power' if after else 'fall_power'):energy}, {'leakage':{before_bits:static[0],after_bits:static[1]},'inputCapacitanceFarads':capacitance}


def direct_static(config, cell, ports, source, wrapper, ngspice, work, timeout):
    work.mkdir(parents=True)
    vdd=config['supplyVolts']; window=config['powerWindowSeconds']
    step=config.get('powerPlateauTimeStepSeconds',config['powerTimeStepSeconds'])
    deck=['ACG independent static states','.options method=gear maxord=2',f'.include "{wrapper}"',f'.include "{source}"',f'.temp {config["temperatureC"]:.17g}']
    windows=scan.power_measurement_windows(config)
    states=list(sorted(cell['truthTable']))
    for i,bits in enumerate(states):
        prefix='s'+str(i);nodes={p:prefix+'_'+p for p in cell['inputs']}
        nodes.update({cell['output']:prefix+'_out',cell['power']:prefix+'_vdd',cell['ground']:'0'})
        scan.bind_body_nodes(cell,nodes)
        deck.append(f'V{prefix} {prefix}_vdd 0 {vdd:.17g}')
        for pin,bit in zip(cell['inputs'],bits):deck.append(f'V{prefix}_{pin} {nodes[pin]} 0 {vdd*int(bit):.17g}')
        deck.append('X'+prefix+' '+' '.join(nodes[p] for p in ports)+' '+cell['name'])
    deck+=['.control','set noaskquit','set numdgt=15',f'tran {step:.17g} {windows["transientStopSeconds"]:.17g}']
    for i,_ in enumerate(states):
        for j,sample_time in enumerate(windows['staticSampleSeconds']):
            deck.extend([f'meas tran cb_s{i}_i{j} find i(Vs{i}) at={sample_time:.17g}',f'meas tran cb_s{i}_v{j} find v(s{i}_out) at={sample_time:.17g}'])
    deck=precision_measurement_commands(deck)+['quit','.endc','.end'];filename=work/'static.cir';filename.write_text('\n'.join(deck)+'\n')
    proc=subprocess.run([str(ngspice),'-b',str(filename)],cwd=work,capture_output=True,text=True,timeout=timeout,env=direct_measurement_environment(config))
    log=proc.stdout+'\n'+proc.stderr;(work/'ngspice.log').write_text(log)
    require(proc.returncode==0 and not re.search(r'(?im)^\s*(?:error|fatal|(?:run|tran) simulation\(s\) aborted|doAnalyses:|timestep too small)',log),'independent static ngspice failed')
    measured=measurement_values(log,full_precision=True);require(len(measured)==len(states)*6,'incomplete independent static metrics')
    result={}
    for i,bits in enumerate(states):
        power=-vdd*measured[f'cb_s{i}_i2'];require(power>=0,'negative leakage')
        for j in range(3):
            require(abs(measured[f'cb_s{i}_v{j}']-vdd*cell['truthTable'][bits])<=.1*vdd,'static truth table mismatch')
            require(abs(-vdd*measured[f'cb_s{i}_i{j}']-power)<=max(1e-12,abs(power)*.05),'static supply did not settle')
        result[metric_key(cell['name'],{'state':bits},'leakage')]=power
    return result


def emit_direct_liberty(config, metrics):
    """Render only independently measured electrical values; share physical LEF."""
    cells=[]
    for cell in config['cells']:
        arcs=scan.arcs_for(cell);timing=[];powers={};caps={};leakage={}
        for arc in arcs:
            identity={'input':arc['input'],'fixed':arc['fixed']}
            def table(metric):
                return {'index_1':config['slewSeconds'],'index_2':config['loadFarads'],
                        'values':[[metrics[metric_key(cell['name'],identity,metric,slew,load)] for load in config['loadFarads']] for slew in config['slewSeconds']]}
            timing.append((arc,{metric:table(metric) for metric in TIMING}))
            powers[(arc['input'],tuple(arc['fixed'].values()))]={metric:table(metric) for metric in POWER}
        for pin in cell['inputs']:
            caps[pin]={metric:metrics[metric_key(cell['name'],{'input':pin},metric,config['slewSeconds'][len(config['slewSeconds'])//2],config['loadFarads'][0])] for metric in ('rise_capacitance','fall_capacitance')}
        for state in cell['truthTable']:
            leakage[state]=metrics[metric_key(cell['name'],{'state':state},'leakage')]
        area=scan.lef_area(Path(config['lef']['path']).read_text(),cell['name'])
        cells.append((cell,area,timing,caps,powers,leakage))
    return scan.emit(config,cells)


def validate_input(payload):
    require(payload.get('schemaVersion')=='acg.char-bridge.v1','unsupported bridge schema')
    assets={name:{'path':str(scan.frozen(payload[name])),'sha256':payload[name]['sha256']} for name in ('gds','extractedNetlist','extractionEvidence')}
    require(len({item['path'] for item in assets.values()})==3,'distinct extraction assets required')
    evidence=json.loads(Path(assets['extractionEvidence']['path']).read_text())
    require(evidence.get('schemaVersion')=='acg.extracted-spice.v1' and evidence.get('tool')=='KLayout' and evidence.get('status')=='PASS','device extraction has no successful KLayout attestation')
    require(evidence.get('gdsSha256')==assets['gds']['sha256'] and evidence.get('extractedNetlistSha256')==assets['extractedNetlist']['sha256'],'extraction artifact hash binding differs')
    for key in ('extractor','technology'):
        asset=evidence[key];scan.frozen(asset)
        assets[key]={'path':str(Path(asset['path']).resolve()),'sha256':asset['sha256']}
    for key in ('rawExtractedNetlist','normalization'):
        if key in evidence:
            asset=evidence[key];scan.frozen(asset)
            assets[key]={'path':str(Path(asset['path']).resolve()),'sha256':asset['sha256']}
    scope=evidence.get('extractionScope')
    parasitics=evidence.get('parasiticsIncluded')
    require(scope in ('device-only','parasitic-rc') and isinstance(parasitics,bool),'explicit extraction scope required')
    require((scope=='parasitic-rc')==parasitics,'inconsistent parasitic extraction declaration')
    requested=payload.get('requiredExtractionScope','parasitic-rc')
    require(requested in ('device-only','parasitic-rc'),'invalid required extraction scope')
    require(requested=='device-only' or parasitics,'RC parasitic extraction required; device-only is diagnostic only')
    config=payload['scanLibcharConfig']
    require(isinstance(config.get('directAdaptiveOutputSampling', False), bool), 'invalid adaptive sampling flag')
    require(evidence.get('spiceScale',config.get('spiceScale'))==config.get('spiceScale'),'extraction and characterization geometry units differ')
    require(isinstance(config.get('cells'),list) and config['cells'],'characterization cells absent')
    for cell in config['cells']:
        require(scan.frozen(cell['netlist'])==Path(assets['extractedNetlist']['path']) and cell['netlist']['sha256']==assets['extractedNetlist']['sha256'],'both paths must characterize the same extracted netlist')
        scan.arcs_for(cell)
    for key in ('slewSeconds','loadFarads'):scan.number_array(config[key],key)
    require(scan.positive(config['supplyVolts']) and finite(config['temperatureC']),'invalid PVT')
    scan.power_pretransition(config)
    scan.validate_load_definition(config)
    for key in ('powerWindowSeconds','powerTimeStepSeconds'):require(scan.positive(config[key]),'invalid sampling')
    require(config['powerTimeStepSeconds']<=min(config['slewSeconds'])/20,'direct timestep too coarse')
    require(config['powerWindowSeconds']>2*max(config['slewSeconds']),'direct window too short')
    plateau=config.get('powerPlateauTimeStepSeconds',config['powerTimeStepSeconds'])
    require(scan.positive(plateau) and config['powerTimeStepSeconds']<=plateau<=config['powerWindowSeconds']/20 and config['powerWindowSeconds']/plateau<=100000,'invalid plateau sampling')
    for item in [config['modelEntry'],config['lef'],*config['models']]:scan.frozen(item)
    require(config['modelEntry'] in config['models'],'model entry outside frozen closure')
    require(config.get('spiceScale') in (None,'1u'),'unsupported geometry scale')
    scan.ngspice_environment(config)
    if 'ngspiceStartup' in config: assets['ngspiceStartup']=dict(config['ngspiceStartup'])
    for item in [*assets.values(),*config['models'],config['modelEntry'],config['lef']]:
        require(not re.search(r'["\r\n]',item['path']),'unsafe SPICE asset path')
    return config,assets


def conditions_canonical_json(config):
    conditions={k:v for k,v in config.items() if k not in ('cells','lef','models','modelEntry','ngspiceStartup')}
    conditions['cells']=[{k:v for k,v in c.items() if k!='netlist'} for c in config['cells']]
    conditions['models']=sorted(item['sha256'] for item in config['models'])
    conditions['modelEntrySha256']=config['modelEntry']['sha256']
    if 'ngspiceStartup' in config: conditions['ngspiceStartupSha256']=config['ngspiceStartup']['sha256']
    conditions['thresholds']={'delayPercent':50,'slewLowerPercent':20,'slewUpperPercent':80}
    conditions['directMeasurementExport']=dict(DIRECT_MEASUREMENT_EXPORT)
    return json.dumps(conditions,sort_keys=True,separators=(',',':'),allow_nan=False)


def conditions_digest(config):
    return hashlib.sha256(conditions_canonical_json(config).encode()).hexdigest()


def preflight_libcharx(root):
    """The unchanged adapter launches workers with this interpreter."""
    require(sys.version_info >= (3,9), 'LibCharX bridge requires Python >=3.9')
    probe=subprocess.run([sys.executable,'-c',
                          'import sys;sys.path.insert(0,sys.argv[1]);from libcharx.config import LibCharXConfig;from libcharx.characterizer import Characterizer',
                          str(root)],capture_output=True,text=True,timeout=15)
    require(probe.returncode==0,'LibCharX dependencies unavailable for configured bridge interpreter '+sys.executable+'; '+(probe.stderr or probe.stdout)[-2000:])


def run(payload, output, timeout=900):
    out=Path(output).resolve()
    require(not out.exists(),'bridge output directory must be fresh')
    out.mkdir(parents=True)
    result={'schemaVersion':'acg.char-bridge-result.v1','accepted':False,'code':'TOOL_CRASH','artifacts':{},'kpi_snapshot':{'directMetrics':{},'libcharxMetrics':{},'diagnosis':{'issues':[],'mismatches':[],'comparedMetrics':[],'metricCount':0}}}
    measurement_metadata={}
    try:
        require(scan.positive(timeout),'invalid timeout')
        config,assets=validate_input(payload)
        artifacts=result['artifacts'];artifacts.update(assets)
        extraction=json.loads(Path(assets['extractionEvidence']['path']).read_text())
        artifacts.update({'extractionScope':extraction.get('extractionScope'),'parasiticsIncluded':extraction.get('parasiticsIncluded')})
        measurement_metadata={'measurementWindows':scan.power_measurement_windows(config)}
        artifacts['characterizationConditionsCanonicalJson']=conditions_canonical_json(config)
        artifacts.update({'conditionsSha256':conditions_digest(config),'bridgeScriptSha256':digest(__file__),'scanLibcharScriptSha256':digest(_SCAN_PATH)})
        ng=Path(payload['ngspice']).resolve(strict=True);root=Path(payload['libcharxRoot']).resolve(strict=True)
        require(ng.is_file() and os.access(ng,os.X_OK),'ngspice executable unavailable')
        preflight_libcharx(root)
        initial={str(p):digest(p) for p in [ng,Path(__file__),_SCAN_PATH]}
        scan.run(config,str(out/'libcharx'),str(root),str(ng),timeout)
        if 'ngspiceStartup' in config:
            artifacts['ngspiceStartup']=config['ngspiceStartup']
            observed=out/'libcharx/ngspice-startup.json'
            artifacts['ngspiceStartupObservation']={'path':str(observed),'sha256':digest(observed)}
        reference=reference_metrics(out/'libcharx/characterized.lib',config)
        result['kpi_snapshot']['libcharxMetrics']=reference
        for name,file in [('scanLibcharManifest','manifest.json'),('scanLibcharLiberty','characterized.lib')]:
            path=out/'libcharx'/file;artifacts[name]={'path':str(path),'sha256':digest(path)}
        direct={};result['kpi_snapshot']['directMetrics']=direct
        from characterize import statements
        source=Path(assets['extractedNetlist']['path'])
        wrapper=out/'model.spice';entry=scan.frozen(config['modelEntry']);section=config['modelSection']
        wrapper.write_text('.param fnoicor=0 sw_stat_mismatch=0\n'+('.option scale=1u\n' if config.get('spiceScale') else '')+(f'.lib "{entry}" {section}' if section else f'.include "{entry}"')+'\n')
        for ci,cell in enumerate(config['cells']):
            headers=[line.split() for line in statements(source.read_text()) if line.lower().startswith('.subckt ')]
            headers=[h for h in headers if len(h)>1 and h[1]==cell['name']]
            require(len(headers)==1,'extracted subckt missing/duplicated');ports=headers[0][2:];scan.pin_mapping(cell,ports)
            caps={}
            for ai,arc in enumerate(scan.arcs_for(cell)):
                identity={'input':arc['input'],'fixed':arc['fixed']}
                for si,slew in enumerate(config['slewSeconds']):
                    for li,load in enumerate(config['loadFarads']):
                        for rising in (True,False):
                            work=out/f'direct-cell-{ci}-arc-{ai}-slew-{si}-load-{li}-rise-{int(rising)}'
                            measured,edge_extra=direct_edge(config,cell,arc,ports,source,wrapper,ng,work,slew,load,rising,timeout)
                            if si==len(config['slewSeconds'])//2 and li==0:
                                cap_metric='rise_capacitance' if rising else 'fall_capacitance'
                                cap_key=metric_key(cell['name'],{'input':arc['input']},cap_metric,slew,load)
                                caps[cap_key]=max(caps.get(cap_key,0),edge_extra['inputCapacitanceFarads'])
                            for metric,value in measured.items():
                                key=metric_key(cell['name'],identity,metric,slew,load);require(key not in direct,'duplicate independent metric');direct[key]=value
            direct.update(caps)
            direct.update(direct_static(config,cell,ports,source,wrapper,ng,out/f'direct-cell-{ci}-static',timeout))
        if 'ngspiceStartup' in config: scan.frozen(config['ngspiceStartup'])
        direct_liberty=out/'direct-characterized.lib'
        direct_liberty.write_text(emit_direct_liberty(config,direct))
        artifacts['directPathLiberty']={'path':str(direct_liberty),'sha256':digest(direct_liberty)}
        for asset in [*assets.values(),*config['models'],config['modelEntry'],config['lef']]:scan.frozen(asset)
        require(all(digest(path)==sha for path,sha in initial.items()),'tool changed during comparison')
        compared=compare_metrics(direct,reference)
        result.update({k:compared[k] for k in ('accepted','code')})
        result['kpi_snapshot']=compared['kpi_snapshot']
        artifacts['ngspice']={'path':str(ng),'sha256':initial[str(ng)]}
    except Exception as exc:
        result['accepted']=False;result['code']='TOOL_CRASH'
        result['kpi_snapshot']['diagnosis']['issues'].append({'reason':str(exc),'exceptionType':type(exc).__name__})
    snapshot=result['kpi_snapshot']
    snapshot.update(measurement_metadata)
    keys=set(snapshot['directMetrics'])|set(snapshot['libcharxMetrics'])|set(snapshot['diagnosis'].get('comparedMetrics',[]))
    for key,side in [('directMetrics','direct'),('libcharxMetrics','libcharx')]:
        snapshot[key],issues=sanitize_metrics(snapshot[key],side)
        if issues:
            snapshot['diagnosis']['issues'].extend(issues)
            result['accepted']=False;result['code']='TOOL_CRASH'
    snapshot['diagnosis']['comparedMetrics']=sorted(keys)
    snapshot['diagnosis']['metricCount']=len(snapshot['diagnosis']['comparedMetrics'])
    (out/'result.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True);parser.add_argument('--output',required=True)
    parser.add_argument('--timeout',type=float,default=900)
    args=parser.parse_args();payload=json.loads(Path(args.input).read_text())
    result=run(payload,args.output,args.timeout)
    print(json.dumps({'accepted':result['accepted'],'code':result['code'],'result':str(Path(args.output).resolve()/'result.json')}))
    return 0 if result['accepted'] else 1


if __name__=='__main__':
    signal.signal(signal.SIGTERM,scan._terminate_worker)
    signal.signal(signal.SIGINT,scan._terminate_worker)
    sys.exit(main())
