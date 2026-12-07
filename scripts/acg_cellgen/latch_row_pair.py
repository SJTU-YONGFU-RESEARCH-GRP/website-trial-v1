"""Experimental exact 2-copy latch R0/MX pair. KLayout embedded Python only for build.

klayout -b -r latch_row_pair.py -rd request=/absolute/request.json
No source geometry edits, straps, symmetry declarations or placement eligibility.
"""
import hashlib
import json
from pathlib import Path
import re

PINS = ('D','GATE_N','Q','VDD','VSS')
PAIR_PINS = ('D0','GATE_N0','Q0','D1','GATE_N1','Q1','VDD','VSS')


def paired_reference(source, top='research_latch_r0_mx_pair'):
    lines=[x.strip() for x in source.splitlines() if x.strip() and not x.lstrip().startswith('*')]
    if len(lines)!=20 or lines[0].split()[0].lower()!='.subckt' or lines[0].split()[2:]!=list(PINS) or lines[-1].split()[0].lower()!='.ends':
        raise ValueError('exact original five-port 18-MOS source required')
    cards=[x.split() for x in lines[1:-1]]
    if any(len(c)!=8 or not c[0].startswith('X') or not c[6].lower().startswith('w=') or not c[7].lower().startswith('l=') for c in cards):
        raise ValueError('unsupported original MOS card')
    if len({c[0].casefold() for c in cards})!=18:
        raise ValueError('duplicate original device')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',top):
        raise ValueError('invalid top name')
    output=['.subckt '+top+' '+' '.join(PAIR_PINS),'*.PININFO D0:I GATE_N0:I Q0:O D1:I GATE_N1:I Q1:O VDD:B VSS:B']
    proof=[]
    for index in range(2):
        def node(n):
            return n if n in ('VDD','VSS') else (n+str(index) if n in PINS else 'c'+str(index)+'_'+n)
        for c in cards:
            renamed=['Xc'+str(index)+'_'+c[0][1:],*[node(n) for n in c[1:5]],*c[5:]]
            output.append(' '.join(renamed))
            proof.append({'copy':index,'sourceDevice':c[0],'pairDevice':renamed[0],
                          'sourceTerminals':c[1:5],'pairTerminals':renamed[1:5],
                          'unchangedModelAndDimensions':c[5:]})
    output.append('.ends '+top)
    return '\n'.join(output)+'\n',proof


def read_ref(ref):
    if not isinstance(ref,dict) or set(ref)!={'path','sha256'} or not re.fullmatch('[0-9a-f]{64}',str(ref['sha256'])):
        raise ValueError('frozen input reference required')
    p=Path(ref['path'])
    if not p.is_absolute() or p.is_symlink() or not p.is_file() or not 0<p.stat().st_size<=32*1024*1024:
        raise ValueError('bounded absolute regular input required')
    b=p.read_bytes()
    if hashlib.sha256(b).hexdigest()!=ref['sha256']:
        raise ValueError('source hash mismatch')
    return p,b


def validate_normalization(proof, req, boundary):
    if (proof.get('schemaVersion')!='acg.gds.source-frame.evidence.v1' or
        proof.get('normalizedGdsSha256')!=req['sourceGds']['sha256'] or
        proof.get('sourceGdsSha256')!=boundary.get('sourceGdsSha256') or
        proof.get('topcell')!=boundary.get('topcell') or
        proof.get('sizeDbu')!=boundary.get('sizeDbu') or
        proof.get('sourceOriginDbu')!=boundary.get('sourceOriginDbu') or
        proof.get('inverseSignatureExact') is not True or
        proof.get('inputs',{}).get('lef')!=req['sourceLef'] or
        proof.get('inputs',{}).get('compositeBoundary')!=req['boundary'] or
        not proof.get('mappedUnions') or
        any(v.get('exact') is not True for v in proof['mappedUnions'].values())):
        raise ValueError('normalization evidence does not bind exact GDS/LEF/source frame')


def layout_records(layout):
    records=[]
    for cell in layout.each_cell():
        shapes=[]
        for li in layout.layer_indexes():
            info=layout.get_info(li)
            for shape in cell.shapes(li).each():
                shapes.append([info.layer,info.datatype,shape.to_s(),sorted((repr(k),repr(v)) for k,v in shape.properties().items())])
        instances=sorted([i.cell.name,i.trans.to_s()] for i in cell.each_inst())
        records.append([cell.name,sorted(shapes),instances,sorted((repr(k),repr(v)) for k,v in cell.properties().items())])
    return [str(layout.dbu),sorted(records),sorted((repr(k),repr(v)) for k,v in layout.properties().items())]


def polygon_region(cell, layer):
    import pya
    iterator=cell.begin_shapes_rec(layer)
    iterator.shape_flags=pya.Shapes.SBoxes|pya.Shapes.SPolygons|pya.Shapes.SPaths
    return pya.Region(iterator)


def build(req):
    import pya
    expected={'schemaVersion','sourceGds','originalGds','sourceLef','normalizationEvidence','sourceReference','boundary','outputDirectory'}
    if not isinstance(req,dict) or set(req)!=expected or req['schemaVersion']!='acg.latch-row-pair.request.v1':
        raise ValueError('invalid pair request')
    frozen={k:read_ref(req[k]) for k in ('sourceGds','originalGds','sourceLef','normalizationEvidence','sourceReference','boundary')}
    boundary=json.loads(frozen['boundary'][1]);width,height=boundary['sizeDbu']
    if min(width,height)<=0 or boundary['dbuUm']!='0.001':
        raise ValueError('unsupported source geometry units')
    source=pya.Layout();source.read(str(frozen['sourceGds'][0]))
    if source.cells()!=1 or len(source.top_cells())!=1 or source.top_cells()[0].name!=boundary['topcell'] or source.dbu!=0.001:
        raise ValueError('normalized source cell/DBU mismatch')
    parent=source.top_cells()[0]
    norm=json.loads(frozen['normalizationEvidence'][1])
    validate_normalization(norm,req,boundary)
    if req['sourceReference']['sha256']!='b3b473b27468b2c5579af4b7500c3116f69b7da6a2af725b4fdab8505ea613dc':
        raise ValueError('exact frozen original latch reference required')
    if req['originalGds']['sha256']!=boundary['sourceGdsSha256'] or norm['inputs']['sourceGds']!=req['originalGds']:
        raise ValueError('original GDS identity mismatch')
    original=pya.Layout();original.read(str(frozen['originalGds'][0]))
    inverse=pya.Layout();inverse.read(str(frozen['sourceGds'][0]))
    inverse.top_cells()[0].transform(pya.Trans(*boundary['sourceOriginDbu']))
    if layout_records(original)!=layout_records(inverse):
        raise ValueError('independent normalized-to-original geometry/text inverse mismatch')
    # Producer inverse-signature and mapped-union proof is hash-bound, not inferred.
    target=pya.Layout();target.dbu=source.dbu
    top=target.create_cell('research_latch_r0_mx_pair')
    transforms=[pya.Trans(),pya.Trans(0,True,0,2*height)]
    clones=[]; text_audit=[]; geometry=[]
    original_regions={}
    for li in source.layer_indexes():
        original_regions[source.get_info(li).to_s()]=polygon_region(parent,li)
    for index in range(2):
        clone=target.create_cell('latch_copy_'+str(index))
        clone.copy_tree(parent)
        clone.flatten(True)
        counts={p:0 for p in PINS}
        for li in target.layer_indexes():
            info=target.get_info(li)
            source_index=source.find_layer(info)
            actual=polygon_region(clone,li)
            expected_region=pya.Region() if source_index is None else original_regions[info.to_s()]
            if not (actual^expected_region).is_empty():
                raise ValueError('copy geometry changed before signal relabel')
            geometry.append({'copy':index,'layer':info.to_s(),'sourceAreaDbu2':expected_region.area(),'exact':True})
            for shape in list(clone.shapes(li).each()):
                if not shape.is_text():
                    continue
                text=shape.text;old=text.string
                if old in counts:
                    counts[old]+=1
                new=old+str(index) if old in ('D','GATE_N','Q') else old
                text_audit.append({'copy':index,'layer':info.to_s(),'before':old,'after':new,
                    'pointDbu':[text.trans.disp.x,text.trans.disp.y]})
                if new!=old:
                    text.string=new;shape.text=text
        if any(counts[p]<1 for p in PINS):
            raise ValueError('missing exact original top signal/supply text')
        top.insert(pya.CellInstArray(clone.cell_index(),transforms[index]))
        clones.append(clone)
    # Recheck every mapped layer in the assembled affine union; no polygon additions.
    union=[]
    for li in target.layer_indexes():
        info=target.get_info(li);src=source.find_layer(info)
        original=pya.Region() if src is None else original_regions[info.to_s()]
        expected_union=original.transformed(transforms[0])|original.transformed(transforms[1])
        actual=polygon_region(top,li)
        if not (actual^expected_union).is_empty():
            raise ValueError('assembled affine union mismatch: '+json.dumps({'layer':info.to_s(),'actualArea':actual.area(),'expectedArea':expected_union.area(),'xorArea':(actual^expected_union).area(),'xorBBox':str((actual^expected_union).bbox()),'actualInstances':[[i.cell.name,i.trans.to_s()] for i in top.each_inst()],'expectedTransforms':[t.to_s() for t in transforms]}))
        union.append({'layer':info.to_s(),'exact':True,'areaDbu2':actual.area()})
    met1=source.find_layer(68,20)
    if met1 is None:
        raise ValueError('required pinned met1 drawing layer absent')
    metal=polygon_region(parent,met1).merged()
    upper=metal.interacting(pya.Region(pya.Box(0,height-1,width,height+1)))
    lower=metal.interacting(pya.Region(pya.Box(0,-1,width,1)))
    vdd0=upper.transformed(transforms[0]);vdd1=upper.transformed(transforms[1])
    vss0=lower.transformed(transforms[0]);vss1=lower.transformed(transforms[1])
    shared=vdd0&vdd1
    if shared.is_empty() or not (vss0&vss1).is_empty() or not ((vdd0|vdd1)&(vss0|vss1)).is_empty():
        raise ValueError('unexpected PG seam geometry')
    out=Path(req['outputDirectory'])
    if not out.is_absolute() or out.exists():
        raise ValueError('new absolute output directory required')
    out.mkdir(parents=True)
    candidate=out/'pair.gds';target.write(str(candidate))
    written=pya.Layout();written.read(str(candidate))
    if len(written.top_cells())!=1 or written.top_cells()[0].name!=top.name:
        raise ValueError('serialized pair has unexpected top cells')
    if layout_records(target)!=layout_records(written):
        raise ValueError('serialized pair shape/text/instance transform mismatch')
    for li in target.layer_indexes():
        info=target.get_info(li);wi=written.find_layer(info)
        if wi is None or not (polygon_region(top,li)^polygon_region(written.top_cells()[0],wi)).is_empty():
            raise ValueError('serialized pair geometry mismatch')
    reference,device_proof=paired_reference(frozen['sourceReference'][1].decode())
    (out/'pair.sp').write_text(reference)
    proof={'schemaVersion':'acg.latch-row-pair.geometry.v1','diagnosticOnly':True,'eligibleForFlow':False,
        'sourceRefs':{k:req[k] for k in frozen},'topcell':top.name,'ports':list(PAIR_PINS),
        'parentSizeDbu':[width,height],'transforms':[{'orientation':'R0','matrix':[1,0,0,1],'translationDbu':[0,0]},
            {'orientation':'MX','matrix':[1,0,0,-1],'translationDbu':[0,2*height]}],
        'independentSourceInverseExact':True,'serializedShapeTextAndInstanceTransformsExact':True,'serializedGeometryExact':True,'copyGeometry':geometry,'affineUnion':union,'textChanges':text_audit,'deviceProof':device_proof,
        'pg':{'sharedVddMet1AreaDbu2':shared.area(),'outerVssMet1Disjoint':True,'oppositeSuppliesMet1Disjoint':True,
              'globalVssMetalContinuity':'NOT_PROVEN: outer rails remain separate; substrate/global LVS is not a metal-connection proof'},
        'candidateGdsSha256':hashlib.sha256(candidate.read_bytes()).hexdigest(),
        'referenceSha256':hashlib.sha256((out/'pair.sp').read_bytes()).hexdigest(),
        'scope':'Exact two-copy R0/MX orientation/abutment fixture only; no added straps or X-symmetry; PV and signal separation pending.'}
    for k,(path,data) in frozen.items():
        if path.read_bytes()!=data:
            raise ValueError('input changed during pair build')
    (out/'geometry.json').write_text(json.dumps(proof,indent=2)+'\n')
    print(json.dumps({'outputDirectory':str(out),'topcell':top.name,'eligibleForFlow':False}))


if __name__=='__main__':
    if 'request' not in globals():
        raise ValueError('KLayout -rd request=absolute-request.json required')
    build(json.loads(Path(request).read_text()))
