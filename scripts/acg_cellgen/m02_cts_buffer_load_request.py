"""Extend a selected buffer's characterization grid using native CTS overload observations."""
import argparse
import hashlib
import json
from collections import Counter
from decimal import Decimal, ROUND_CEILING
from pathlib import Path

from char_bridge import conditions_canonical_json, validate_input
from m02_ibex_finish_from_floorplan import checked, save
from m02_7t_dff_catalog import read, ref


def extend(plan_path, probes, library, original, output):
    plan = read(plan_path)
    payload = read(original)
    config, _ = validate_input(payload)
    cell, = config['cells']
    master = cell['name']
    manifest = read(library/'export/library-manifest.json')
    selected, = [row for row in manifest['selection']['cells'] if row['masterName']==master]
    evidence = selected['evidence']
    result = read(checked(evidence['characterization']))
    original_conditions=result['artifacts']['characterizationConditionsCanonicalJson']
    archived=json.loads(original_conditions)
    current=json.loads(conditions_canonical_json(config))
    # Older bridge results predate the stdout precision annotation.
    if 'directMeasurementExport' not in archived and 'directMeasurementExport' not in config:
        current.pop('directMeasurementExport',None)
    if (result['code']!='PASS' or result['accepted'] is not True
            or result['artifacts']['conditionsSha256']!=hashlib.sha256(original_conditions.encode()).hexdigest() or archived!=current
            or selected['gds']['sha256']!=payload['gds']['sha256']
            or evidence['extractedNetlist']['sha256']!=payload['extractedNetlist']['sha256']
            or selected['liberty']['sha256']!=result['artifacts']['scanLibcharLiberty']['sha256']):
        raise ValueError('Template differs from selected measured buffer')
    observations = {}
    loads = []
    for side, branch in plan['branches'].items():
        record = read(probes/side/'measured.json')
        if (record['branch']!=side or record['plan']!=ref(plan_path) or record['db']!=branch['database']
                or record['sdc']!=branch['constraints'] or str(checked(record['liberty']))!=branch['effective']['LIB_FILES'][0]):
            raise ValueError('Probe differs from assigned checkpoint')
        for key in ('db','sdc','script','log','rc','simulator'):
            checked(record[key])
        instances=dict(line.split('\t') for line in checked(record['masters']).read_text().splitlines())
        counts=Counter()
        seen=set()
        for line in checked(record['report']).read_text().splitlines():
            if '(VIOLATED)' not in line:
                continue
            pin,limit,cap,slack,status=line.split()
            inst,port=pin.rsplit('/',1)
            value=Decimal(cap)
            if status!='(VIOLATED)' or pin in seen or not (value>Decimal(limit)>0 and Decimal(slack)<0):
                raise ValueError('Invalid or repeated capacitance observation')
            seen.add(pin)
            counts[instances[inst]]+=1
            if side=='research' and instances[inst]==master and port==cell['output']:
                loads.append(value)
        observations[side]=dict(probe=ref(probes/side/'measured.json'),violationsByMaster=dict(counts))
    if not loads:
        raise ValueError('No measured overload on selected buffer')
    loads.sort()
    median=loads[len(loads)//2]
    peak=loads[-1]
    def outward(v):
        return float(v.quantize(Decimal(1).scaleb(v.adjusted()-1),rounding=ROUND_CEILING).scaleb(-12))
    # The wider grid retains the FO4 point and uses explicit fixed capacitances.
    config['powerSampleMeasuredResponse']=True
    config['directAdaptiveOutputSampling']=True
    original_definition=config.pop('loadDefinition',None)
    config['loadFarads']=sorted(set(config['loadFarads']+[outward(median),outward(peak)]))
    validate_input(payload)
    output.mkdir(exist_ok=True,parents=True)
    request=output/'char-request.json'
    if request.is_file() and read(request)!=payload:
        raise ValueError('Output already contains another characterization request')
    save(request,payload)
    save(output/'load-plan.json',dict(original=ref(original),request=ref(request),master=master,selected=ref(library/'export/library-manifest.json'),
         branches=observations,originalLoadDefinition=original_definition,count=len(loads),minPf=str(loads[0]),upperMedianPf=str(median),maxPf=str(peak),loadFarads=config['loadFarads']))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('plan','probes','library','original','output'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    extend(*(path.resolve() for path in (args.plan,args.probes,args.library,args.original,args.output)))
