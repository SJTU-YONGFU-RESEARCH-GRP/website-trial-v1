"""Reopen a resized placement to relate per-buffer input slews to reported output violations."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import subprocess
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save


def tables(text):
    result = {name: {} for name in ('max slew', 'max capacitance')}
    table = None
    for line in text.splitlines():
        if line.startswith('===='):
            table = None
        if line in ('max slew','max capacitance','max fanout'):
            table = line
            result[table] = {}
        match = re.fullmatch(r'(\S+)\s+([\d.-]+)\s+([\d.-]+)\s+([\d.-]+) \(VIOLATED\)',line)
        if table and match:
            if match[1] in result[table]:
                raise ValueError('Repeated violation: '+match[1])
            result[table][match[1]] = float(match[3])
    return result


def evaluate(root, counts, output, tool, rc):
    arm = read(counts)['candidate']
    stage = arm['stages']['3_4_place_resized']
    db = checked(stage['database'])
    report = checked(stage['constraintChecks']['report'])
    original = tables(report.read_text())
    slew, cap = [set(original[name]) for name in ('max slew','max capacitance')]
    if (len(slew),len(cap))!=(stage['constraintChecks']['slewViolations'],stage['constraintChecks']['capacitanceViolations']):
        raise ValueError('Report pin lists and native counts disagree')
    inp = read(checked(read(root/'sampled-ibex-inputs.json')['inputs']))
    domain = inp['bufferDomain']
    outlib = checked(domain['output'])
    if arm['floorplan'] != read(root/'sampled-ibex-floorplan.json')['floorplan']:
        raise ValueError('Placement belongs to another candidate')
    measurement = read(checked(domain['measurement']))
    cell, = json.loads(measurement['artifacts']['characterizationConditionsCanonicalJson'])['cells']
    input_pin, = cell['inputs']
    output.mkdir(exist_ok=True,parents=True)
    pins=output/'pins.txt'
    pins.write_text(''.join(p+'\n' for p in sorted(slew|cap)))
    sdc=db.with_name('2_floorplan.sdc')
    script=Path(__file__).with_suffix('.tcl')
    detail=output/'violators.rpt'
    path=output/'pin-slews.tsv'
    env=dict(os.environ,M02_LIBRARY=str(outlib),M02_DATABASE=str(db),M02_SDC=str(sdc),
             M02_RC=str(rc),M02_PINS=str(pins),M02_SLEWS=str(path),M02_REPORT=str(detail),M02_INPUT_PIN=input_pin)
    with (output/'openroad.log').open('w') as log:
        subprocess.run([tool,'-threads','2','-exit',script],env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
    actual=tables(detail.read_text())
    if any(set(actual[k])!=v for k,v in [('max slew',slew),('max capacitance',cap)]):
        raise ValueError('Independent readback differs from native violation lists')
    with path.open() as stream:
        rows=list(csv.DictReader(stream,delimiter='\t'))
    if len(rows)!=len(slew|cap) or {row['pin'] for row in rows}!=slew|cap:
        raise ValueError('Pin readback incomplete')
    for row in rows:
        if row['master']!=cell['name'] or not row['pin'].endswith('/'+cell['output']):
            raise ValueError('Pin belongs to another cell')
        if not all(math.isfinite(float(row[k])) and float(row[k])>=0 for k in ('inputRiseNs','inputFallNs','outputRiseNs','outputFallNs')):
            raise ValueError('Invalid slew')
    ranges={key:[min(float(row[key]) for row in rows),max(float(row[key]) for row in rows)] for key in
            ('inputRiseNs','inputFallNs','outputRiseNs','outputFallNs') if rows}
    max_sampled = max(domain['inputSlewNs'])
    above_sampled = sum(max(float(row['inputRiseNs']),float(row['inputFallNs']))>max_sampled for row in rows)
    worst_pin = max(slew, key=actual['max slew'].get, default=None)
    worst_row = next((row for row in rows if row['pin']==worst_pin), None)
    for row in rows:
        if row['pin'] in slew and abs(actual['max slew'][row['pin']]-max(float(row[k]) for k in ('outputRiseNs','outputFallNs')))>1e-6:
            raise ValueError('Output transition differs from independent STA check at '+row['pin'])
    result=dict(maxSampledInputNs=max_sampled,inputAboveSampledMaxCount=above_sampled,worstSlewPin=worst_row,database=ref(db),sourceReport=ref(report),library=ref(outlib),tool=ref(tool),rc=ref(rc),sdc=ref(sdc),
                script=ref(script),measurement=domain['measurement'],pins=ref(path),detail=ref(detail),master=cell['name'],
                outputSlewCount=len(slew),outputCapCount=len(cap),both=len(cap&slew),ranges=ranges,
                peakViolatingLoadPf=max(actual['max capacitance'].values(), default=None),peakViolatingOutputSlewNs=max(actual['max slew'].values(), default=None))
    save(output/'comparison.json',result)
    return result


def prepare_grid(root,output):
    """Expand the actual selected request to cover the observed upper input slew and load."""
    import char_bridge
    summary=read(output/'comparison.json')
    result=read(checked(summary['measurement']))
    artifacts=result['artifacts']
    source=checked(artifacts['gds']).parents[1]/'work/char-request.json'
    request=read(source)
    config,assets=char_bridge.validate_input(request)
    for key in ('gds','extractedNetlist','extractionEvidence'):
        if assets[key]!=artifacts[key]:
            raise ValueError('Measured request asset mismatch: '+key)
    expected=json.loads(artifacts['characterizationConditionsCanonicalJson'])
    observed=json.loads(char_bridge.conditions_canonical_json(config))
    if 'directMeasurementExport' not in expected:
        observed.pop('directMeasurementExport',None)
    if observed!=expected:
        raise ValueError('Original characterization conditions differ from selected request')
    old_s=list(config['slewSeconds'])
    old_l=list(config['loadFarads'])
    if 'loadDefinition' in config:
        raise ValueError('Expected the previously expanded explicit load grid')
    ranges = summary['ranges']
    slew = max((ranges[key][1] for key in ('inputRiseNs','inputFallNs') if key in ranges), default=None)
    load = summary['peakViolatingLoadPf']
    if slew is not None and slew > max(old_s)*1e9:
        config['slewSeconds'] = old_s + [math.ceil(slew*1000)*1e-12]
    if load is not None and load > max(old_l)*1e12:
        config['loadFarads'] = old_l + [math.ceil(load*1000)*1e-15]
    if old_s == config['slewSeconds'] and old_l == config['loadFarads']:
        if any((output/name).exists() for name in ('expanded-request.json','grid-source.json')):
            raise ValueError('Existing grid request differs from the current placement observations')
        return
    char_bridge.validate_input(request)
    runtime=read(root/'platform-config.json')['charRuntime']
    bridge=checked(runtime['charBridge'])
    if ref(bridge)['sha256']!=artifacts['bridgeScriptSha256']:
        raise ValueError('Characterization tool changed')
    save(output/'expanded-request.json',request)
    save(output/'grid-source.json',dict(original=ref(source),observations=ref(output/'comparison.json'),
         publication=summary['measurement'],expanded=ref(output/'expanded-request.json'),
         originalSlews=old_s,originalLoads=old_l,tool=ref(bridge)))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('root','counts','output','openroad','rc'):
        p.add_argument(key,type=Path)
    p.add_argument('--prepare-grid',action='store_true')
    args=p.parse_args()
    root=args.root.resolve()
    output=args.output.resolve()
    evaluate(root,args.counts.resolve(),output,args.openroad.resolve(),args.rc.resolve())
    if args.prepare_grid:
        prepare_grid(root,output)
