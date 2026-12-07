"""Bind the 7T measured-source DFF request and verify two deliberate schematic faults."""
import argparse
import json
import os
from pathlib import Path
import dff_fallback_postlayout as protocol
import dff_producer_request as writer
import m02_7t_latch_assembly_v1 as audit


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rc_dir', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--abstract',type=Path)
    parser.add_argument('--coordinate-request',type=Path)
    parser.add_argument('--coordinate-function',type=Path)
    args=parser.parse_args()
    if bool(args.coordinate_request)!=bool(args.coordinate_function):
        parser.error('Coordinate request and function receipt must be supplied together')
    rc=args.rc_dir.resolve()
    out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=False)
    extract=json.loads((rc/'receipt.json').read_text())
    writer.verify(extract)
    work=Path(extract['gds']['path']).parent
    setup=json.loads(Path(extract['request']['path']).read_text())
    cell=setup['cell']
    variant='reset' if 'RN' in setup['ports'] else 'set'
    pin='RN' if variant=='reset' else 'SN'
    spec=json.loads((audit.HERE.parents[1]/'evidence'/('acg-m02-dff-seqchar-'+variant+'-v1')/'real/request.base.json').read_text())
    if args.coordinate_request:
        functional=args.coordinate_function.resolve()
        positive=json.loads(functional.read_text())
        coord=json.loads(args.coordinate_request.read_text())
        if (positive['passed'] is not True or positive['inputs']['request']!=audit.ref(args.coordinate_request.resolve())
            or positive['inputs']['extraction']!=audit.ref(rc/'receipt.json') or coord['master']!=cell
            or positive['inputs']['reference']!=audit.ref(work/'reference.sp')):
            raise ValueError('coordinate equivalence or extraction mismatch')
        writer.verify(positive)
        schematic=json.loads(Path(positive['cases']['schematic']['path']).read_text())
        writer.verify(schematic)
        good=Path(schematic['files']['test.cir']['path']).read_text()
        for key in ('modelEntry','models','modelSection','conditions','ngspice','spinit'):
            spec[key]=coord[key]
        startup=Path(spec['spinit']['path']).parent
    else:
        functional=rc/'functional-um/receipt.json'
        positive=json.loads(functional.read_text())
        if positive['status']!='PASS':
            raise ValueError('positive schematic/RC equivalence required')
        audit.check_refs(positive['inputs'])
        writer.verify([positive['schematic'],positive['extracted']])
        good=Path(positive['schematic']['test.cir']['path']).read_text()
        startup=rc/'functional-um'
    expected=protocol.SAMPLES_SET if variant=='set' else protocol.SAMPLES_RESET
    if [(c['timeNs'],c['expected'],c['purpose']) for c in positive['checks']]!=list(expected) or not all(c['passed'] for c in positive['checks']):
        raise ValueError('incomplete directed equivalence checks')
    os.environ.update(HOME=str(out), SPICE_SCRIPTS=str(startup))
    control=f'V{pin} {pin} 0 PWL('
    if good.count(control)!=1 or good.count('\n.control\n')!=1:
        raise ValueError('unexpected schematic stimulus')
    controls={}
    for name,deck in [('wrong_polarity',good.replace(control,f'Ewrong {pin} 0 VDD raw 1\nVraw raw 0 PWL(')),
                      ('transparent',good.replace('\n.control\n','\nRwrong D Q 1\n.control\n'))]:
        target=out/name
        target.mkdir()
        (target/'bench.cir').write_text(deck)
        audit.run(target,'ngspice',[spec['ngspice']['path'],'-b','bench.cir'],90)
        wave=target/'trace.dat'
        rows=protocol.rows(wave)
        if not rows or rows[-1][0]<119.99e-9:
            raise ValueError('negative control lacks complete trace')
        failures=[]
        for c in positive['checks']:
            nearest=min(rows,key=lambda row:abs(row[0]-c['timeNs']*1e-9))
            if abs(nearest[0]-c['timeNs']*1e-9)>20.1e-12:
                raise ValueError('missing negative-control sample')
            if not (nearest[1]>=protocol.HIGH_MIN if c['expected'] else nearest[1]<=protocol.LOW_MAX):
                failures.append(c['timeNs'])
        if not failures:
            raise ValueError('negative control escaped '+name)
        controls[name]=dict(failedAtNs=failures,deck=audit.ref(target/'bench.cir'),trace=audit.ref(wave))
    receipt=out/'functional.json'
    audit.put(receipt,dict(schemaVersion='acg.m02-dff-fallback-functional.v1',cell=cell,status='PASS',
        positiveCasesPass=True,negativeControlsCaught=True,equivalence=audit.ref(functional),negativeControls=controls,
        functional=dict(positive=dict(samples=[dict(c,**{'pass':c['passed']}) for c in positive['checks']]))))
    abstract=args.abstract.resolve() if args.abstract else work/'abstract-v2'
    if args.abstract:
        manifest=json.loads((abstract/'receipt.json').read_text())
        if manifest['gds']!=extract['gds'] or manifest['lef']!=audit.ref(abstract/(cell+'.lef')):
            raise ValueError('abstract belongs to another physical source')
    spec.update(cellName=cell,master=cell,officialMaster=cell,netlist=audit.ref(work/'reference.sp'),
        gds=extract['gds'],lef=audit.ref(abstract/(cell+'.lef')),lefEvidence=audit.ref(abstract/'lef-evidence.json'),
        pvSummary=audit.ref(work/'pv-output/pv_summary.json'),extractedNetlist=extract['netlist'],
        extractionEvidence=extract['evidence'],functionalEvidence=audit.ref(receipt),
        sourceProvenance=dict(kind='segmented-7t-composed-dff',assembly=audit.ref(work/'assembly-receipt.json'),
            physical=audit.ref(work/'pv-receipt.json'),abstract=audit.ref(abstract/'receipt.json'),
            extracted=audit.ref(rc/'receipt.json'),postLayoutEquivalence=audit.ref(functional)))
    if args.coordinate_request:
        source=coord['sourceProvenance']['thresholdVariant']
        if source['selectedOrdinaryNfet'] not in spec['models']:
            raise ValueError('variant NFET missing from model closure')
        spec['sourceProvenance']['thresholdVariant']=dict(source,
            scope='Selected coordinate models reused; directed function and negative controls rerun on replacement.',
            coordinateRequest=audit.ref(args.coordinate_request.resolve()))
    writer.build(spec,out/'request.base.json')


if __name__=='__main__':
    main()
