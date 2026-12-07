"""Diagnostic serialization derivative; no physical edits or deck changes."""
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from latch_row_pair import read_ref, polygon_region, layout_records


def world_records(layout, top):
    """Independent recursive world-coordinate multiset, retaining type/text/properties."""
    records=[]
    for li in layout.layer_indexes():
        info=layout.get_info(li)
        it=top.begin_shapes_rec(li)
        while not it.at_end():
            shape=it.shape(); transform=it.trans()
            if shape.is_box(): kind,value='box',shape.box
            elif shape.is_polygon(): kind,value='polygon',shape.polygon
            elif shape.is_path(): kind,value='path',shape.path
            elif shape.is_text(): kind,value='text',shape.text
            else: raise ValueError('unsupported recursive shape type')
            records.append([info.layer,info.datatype,kind,value.transformed(transform).to_s(),
                sorted((repr(k),repr(v)) for k,v in shape.properties().items())])
            it.next()
    return sorted(records)


def flatten(req):
    import pya
    if set(req)!={'schemaVersion','pairGds','pairReference','failedReceipt','outputDirectory'} or req['schemaVersion']!='acg.latch-row-pair.flatten.request.v1':
        raise ValueError('exact flatten request required')
    frozen={k:read_ref(req[k]) for k in ('pairGds','pairReference','failedReceipt')}
    receipt=json.loads(frozen['failedReceipt'][1])
    if receipt.get('status')!='NOT_QUALIFIED_LVS_EXTRACTION_ERROR' or receipt['refs']['pairGds']!=req['pairGds'] or receipt['refs']['pairReference']!=req['pairReference']:
        raise ValueError('must bind actual frozen failed pair')
    layout=pya.Layout(); layout.read(str(frozen['pairGds'][0]))
    if len(layout.top_cells())!=1 or layout.top_cells()[0].name!=receipt['top']:
        raise ValueError('exact pair top required')
    top=layout.top_cells()[0]
    hierarchy=[]
    for cell in layout.each_cell():
        if cell!=top and cell.properties(): raise ValueError('cannot silently discard child cell properties')
        for inst in cell.each_inst():
            if inst.properties(): raise ValueError('cannot silently discard instance properties')
            hierarchy.append({'parent':cell.name,'child':inst.cell.name,'transform':inst.trans.to_s()})
    before=world_records(layout,top)
    expected={layout.get_info(li).to_s():polygon_region(top,li) for li in layout.layer_indexes()}
    top.flatten(True)
    after=world_records(layout,top)
    cells=list(layout.each_cell())
    if list(top.each_inst()) or len(cells)!=1 or after!=before:
        from collections import Counter
        a=Counter(json.dumps(v) for v in before);b=Counter(json.dumps(v) for v in after)
        raise ValueError('flatten record mismatch: '+json.dumps({'actualCells':[c.name for c in cells],'instanceCount':len(list(top.each_inst())),'beforeCount':len(before),'afterCount':len(after),'firstMissing':list((a-b).elements())[:1],'firstExtra':list((b-a).elements())[:1]}))
    layers=[]
    for li in layout.layer_indexes():
        key=layout.get_info(li).to_s(); actual=polygon_region(top,li); xor=actual^expected[key]
        if not xor.is_empty():raise ValueError('flatten polygon XOR: '+key+' '+str(xor.bbox()))
        layers.append({'layer':key,'exact':True,'areaDbu2':actual.area()})
    out=Path(req['outputDirectory'])
    if not out.is_absolute() or out.exists():raise ValueError('new absolute output directory required')
    out.mkdir(parents=True)
    output=out/'pair-flat.gds'; layout.write(str(output))
    check=pya.Layout();check.read(str(output))
    if layout_records(layout)!=layout_records(check) or world_records(check,check.top_cells()[0])!=before:
        raise ValueError('serialized flat derivative changed records')
    (out/'pair.sp').write_bytes(frozen['pairReference'][1])
    proof={'schemaVersion':'acg.latch-row-pair.flatten.geometry.v1','diagnosticOnly':True,
        'eligibleForPlacement':False,'eligibleForFlow':False,'admittedSymmetryX':False,
        'inputs':{k:req[k] for k in frozen},'top':top.name,'dbuUm':str(layout.dbu),
        'sourceHierarchy':hierarchy,'outputCellCount':len(list(check.each_cell())),'outputInstanceCount':0,
        'worldShapeTextPropertyRecordsExact':True,'serializedLayoutRecordsExact':True,
        'worldRecordCount':len(before),'worldRecordSha256':hashlib.sha256(json.dumps(before,separators=(',',':')).encode()).hexdigest(),
        'polygonLayers':layers,'flatGdsSha256':hashlib.sha256(output.read_bytes()).hexdigest(),
        'referenceSha256':hashlib.sha256((out/'pair.sp').read_bytes()).hexdigest(),
        'noPhysicalEdits':True,'noDeckChanges':True,'pgContinuity':'unchanged: shared VDD seam; outer VSS separate',
        'nativeLvsStatus':'NOT_RUN'}
    for path,data in frozen.values():
        if path.read_bytes()!=data:raise ValueError('input changed')
    (out/'geometry.json').write_text(json.dumps(proof,indent=2)+'\n')
    print(json.dumps({'flatGdsSha256':proof['flatGdsSha256'],'worldRecordCount':len(before),'eligibleForPlacement':False}))

if __name__=='__main__':
    if 'request' not in globals():raise ValueError('KLayout -rd request required')
    flatten(json.loads(Path(request).read_text()))
