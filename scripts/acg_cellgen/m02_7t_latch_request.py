"""Bind the current 7T latch layout, extraction and measured results for the platform producer."""
import argparse
import json
import re
from pathlib import Path

from m02_7t_latch_constraint import constraint_attempt
from m02_7t_latch_assembly_v1 import put, ref
from sequential_latch_capacitance_v1 import checked, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ['physical', 'layout', 'energy', 'leakage', 'output']:
        parser.add_argument(argument, type=Path)
    parser.add_argument('--measured-model',type=Path)
    parser.add_argument('--high-pulse',type=Path,help='Reuse a new acquisition against the selected extraction')
    parser.add_argument('--routed-timing',type=Path,help='Propagation domain measured on a window-routed latch')
    parser.add_argument('--constraints-root',type=Path,help='Directory of measured constraint brackets')
    parser.add_argument('--geometry-audit',type=Path,help='Layer-by-layer proof when the catalog uses an equivalent row frame')
    args = parser.parse_args()
    physical, layout, energy = (p.resolve() for p in (args.physical, args.layout, args.energy))
    layout_request = layout if layout.is_file() else layout/'request.json'
    cell = json.loads(layout_request.read_text())['cell']
    source_gds = cell['gds']
    if args.geometry_audit:
        audit=json.loads(checked(ref(args.geometry_audit.resolve())))
        require(audit['schemaVersion']=='acg.sky130-row-geometry-equivalence.v1'
                and audit['published']==cell['gds'] and {'64/20','65/20','66/20','68/20'} <= audit['layers'].keys()
                and all(r['labelsMatch'] and r['xorEmpty'] for r in audit['layers'].values()),
                'latch source-frame proof differs')
        source_gds=audit['source']
        checked(source_gds)
    for name in ('gds', 'netlist', 'pex', 'extractionEvidence', 'lef', 'lefEvidence'):
        checked(cell[name])
    lef = checked(cell['lef']).decode()
    master = re.escape(cell['master'])
    macro, = re.findall(rf'(?ms)^MACRO {master}\s*$(.*?)^END {master}\s*$', lef)
    (width, height), = re.findall(r'(?m)^\s*SIZE ([0-9.]+) BY ([0-9.]+) ;', macro)
    if args.routed_timing and not args.measured_model:
        parser.error('--routed-timing requires the sampled model request')
    timing_path = args.routed_timing or physical/'timing-crosscheck/result.json'
    if args.measured_model and not args.routed_timing:
        from m02_sample_latch import measured_timing_result
        timing_path = measured_timing_result(physical)
    timing = ref(timing_path.resolve())
    timing_report = json.loads(checked(timing))
    require(timing_report['gdsSha256'] == source_gds['sha256'], 'timing layout mismatch')
    require(('modelWrapper' in timing_report)==bool(args.routed_timing), 'timing report route selection differs')
    cap = ref(energy/'request.json')
    current = json.loads(checked(cap))
    require(cell['pex'] in current['bindingReferences'] and cell['extractionEvidence'] in current['bindingReferences'],
            'event acquisition extraction mismatch')
    arcs = ('setup_D_fall','setup_D_rise','hold_D_rise','hold_D_fall','pulse_G_low')
    constraints_root = physical/'constraints' if args.measured_model else physical
    if args.constraints_root:
        constraints_root = args.constraints_root.resolve()
    def result_path(arc):
        if args.measured_model:
            return constraint_attempt(constraints_root,arc)/'result.json'
        return constraints_root/('setup-fall' if arc=='setup_D_fall' else arc)/'result.json'
    constraints = {arc:ref(result_path(arc)) for arc in arcs}
    high_pulse = ref((args.high_pulse or result_path('pulse_G_high')).resolve())
    from m02_latch_isolation_control import verify_control
    verify_control(high_pulse)
    leakage = json.loads(args.leakage.read_text())
    if args.routed_timing:
        from m02_routed_latch_evidence import check_deck
        from m02_latch_coordinate_evidence import verify_measurements
        proof = verify_measurements(args.measured_model,cell['pex'],timing,leakage)
        model = json.loads(checked(ref(args.measured_model.resolve())))
        routed_entry = proof['modelEntry']
        require(routed_entry in current['bindingReferences'],'charge evidence missing routed model')
        wrappers = [r for r in current['bindingReferences'] if Path(r['path']).name=='model.sp']
        wrapper, = wrappers
        for paths in current['pairedEvents'].values():
            for method,record in paths.items():
                if method=='direct':
                    prefix,names='Xcell',dict(Q='sd_q',GATE_N='sd_g',D='sd_d',VDD='sd_vdd',VSS='sd_vss')
                elif method=='independent':
                    prefix,names='XU1',dict(Q='Q',GATE_N='GATE_N',D='D',VDD='VDD',VSS='VSSREF')
                else:
                    raise ValueError('Unexpected charge measurement path')
                check_deck(record['deck'],cell['pex'],wrapper,routed_entry,cell['master'],prefix,names)
    elif args.measured_model:
        model = json.loads(checked(ref(args.measured_model.resolve())))
        require(ref(args.measured_model.resolve()) in current['bindingReferences']
                and model['modelEntry'] in current['bindingReferences'],'input charge model binding differs')
        for paths in current['pairedEvents'].values():
            for record in paths.values():
                deck = checked(record['deck']).decode()
                includes = re.findall(r'(?im)^\s*\.include\s+"([^"]+)"\s*$',deck)
                require(len(includes)==2 and set(includes)=={model['modelEntry']['path'],cell['pex']['path']},
                        'input charge deck uses different threshold or extraction')
    for report in [*constraints.values(), high_pulse]:
        trial_request = json.loads(checked(json.loads(checked(report))['request']))
        require(trial_request['bindings']['gds']==source_gds and trial_request['extractedNetlist']==cell['pex'],
                'constraint acquisition layout/extraction mismatch')
        if args.measured_model:
            closure=trial_request['models']
            if args.routed_timing:
                manifest = json.loads(checked(proof['platformManifest']))
                root = Path(routed_entry['path']).parent
                expected_files = {str(root/item['path']):item['sha256'] for item in manifest['files']}
                require(closure['entry']==routed_entry and closure['sectionsByCorner']=={'tt':'tt'}
                        and len(closure['files'])==len(expected_files)
                        and {r['path']:r['sha256'] for r in closure['files']}==expected_files,
                        'routed constraint model differs')
            else:
                require(closure['entry']==model['modelEntry'] and closure['files']==model['models'],
                        'constraint test used different threshold model')
            require(json.loads(checked(trial_request['bindings']['modelClosure']))==closure,
                    'constraint test used different threshold model')
    if not args.routed_timing:
        for pair in leakage.values():
            source = json.loads(checked(json.loads(checked(pair['direct']))['source']))
            require(source['gdsSha256']==source_gds['sha256'] and source['inputs'][cell['pex']['path']]==cell['pex']['sha256'],
                    'leakage acquisition layout/extraction mismatch')
    request = dict(schemaVersion='acg.latch-producer-request.v1', cellName=cell['master'], contract=current['contract'],
                   capacitanceRequest=cap, capacitanceResult=ref(energy/'result.json'), timing=timing,
                   constraints=constraints, testedHighPulse=high_pulse,
                   leakage=leakage, areaUm2=float(width)*float(height),
                   areaEvidence=cell['lefEvidence'], extractedNetlist=cell['pex'], extractionEvidence=cell['extractionEvidence'],
                   netlist=cell['netlist'], gds=cell['gds'], lef=cell['lef'])
    if args.measured_model:
        from m02_latch_coordinate_evidence import verify_measurements
        if not args.routed_timing:
            proof = verify_measurements(args.measured_model,cell['pex'],timing,leakage)
        request['sourceProvenance'] = dict(thresholdVariant=model['sourceProvenance']['thresholdVariant'],
                                           latchMeasurements=proof)
        if args.geometry_audit:
            request['sourceProvenance']['sourceFrameAudit']=ref(args.geometry_audit.resolve())
    put(args.output, request)


if __name__ == '__main__':
    main()
