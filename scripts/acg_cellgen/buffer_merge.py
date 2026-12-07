"""Read-only routed DEF + immutable two-parent GDS composition on .25nm grid.
New output only; no physical verification waiver. KLayout embedded Python.
"""
import json,re,hashlib
from collections import Counter
from pathlib import Path
import pya
from buffer_compose import ORIGINS,MASTER,TOP,PINS,verify_parent
from buffer_native_run import checked,read,ref
from latch_row_pair import polygon_region
from buffer_frame import FRAME_NM,PG_EXTENSIONS_NM,validate_signal_bounds

def physical(layout,cell):
    out={}
    for li in layout.layer_indexes():
        info=layout.get_info(li);region=polygon_region(cell,li)
        if not region.is_empty():out[(info.layer,info.datatype)]=region
    return out

def texts(layout,cell):
    values=[]
    for li in layout.layer_indexes():
        info=layout.get_info(li)
        for sh in cell.shapes(li).each():
            if sh.is_text():values.append((info.layer,info.datatype,sh.text.to_s(),tuple(sorted((repr(k),repr(v)) for k,v in sh.properties().items()))))
    return Counter(values)

def insert_world(source,cell,target,top,scale,offset=(0,0),strip_pin_labels=False):
    removed=[]
    for li in source.layer_indexes():
        info=source.get_info(li);dest=target.layer(info.layer,info.datatype)
        iterator=cell.begin_shapes_rec(li)
        while not iterator.at_end():
            sh=iterator.shape();transform=pya.ICplxTrans(scale,0,False,*offset)*pya.ICplxTrans(iterator.itrans())
            if strip_pin_labels and sh.is_text() and (info.layer,info.datatype)==(68,5):
                if sh.text.string not in ('A','Y','VDD','VSS'):raise ValueError('unexpected parent port label')
                removed.append({'string':sh.text.string,'transformed':sh.text.transformed(transform).to_s()})
            else:
                new=top.shapes(dest).insert(sh);new.transform(transform);new.set_properties(sh.properties())
            iterator.next()
    return removed

def merge(req):
    if set(req)!={'schemaVersion','preparation','routedDef','outputDirectory'} or req['schemaVersion']!='acg.buffer.merge-request.v1':raise ValueError('exact merge request required')
    prep=read(req['preparation']);inputs=prep['inputs']
    for value in inputs.values():checked(value)
    for value in prep['files']:checked(value)
    route=checked(req['routedDef']);verify_parent(checked(inputs['parentGds']).read_bytes())
    output=Path(req['outputDirectory'])
    if not output.is_absolute() or output.exists():raise ValueError('new absolute merge output required')
    output.mkdir(mode=0o700)
    technology=pya.Technology();technology.load(inputs['technology']['path'])
    opts=technology.load_layout_options;config=opts.lefdef_config
    config.lef_files=[inputs[k]['path'] for k in ('techLef','cutLef')];config.produce_blockages=False;opts.lefdef_config=config
    imported=pya.Layout();imported.read(str(route),opts);rt=imported.cell(TOP)
    if rt is None or abs(imported.dbu-.001)>1e-15:raise ValueError('routed DEF DBU/top differs')
    observed=sorted((i.cell.name,i.trans.to_s()) for i in rt.each_inst() if i.cell.name==MASTER)
    expected=sorted((MASTER,pya.Trans(x,y).to_s()) for x,y in ORIGINS)
    if observed!=expected:raise ValueError('actual parent transforms differ')
    for inst in rt.each_inst():
        if inst.cell.name!=MASTER and not inst.cell.name.startswith('VIA_') and not inst.cell.name.endswith('_DEF_FILL'):raise ValueError('unexpected routed instance')
    for cell in imported.each_cell():
        if cell.name==MASTER:cell.clear()
    fine=pya.Layout();fine.dbu=.00025;top=fine.create_cell(TOP)
    insert_world(imported,rt,fine,top,4)
    # DEF labels are abstract importer annotations: preserve real ports explicitly below.
    for li in fine.layer_indexes():
        for sh in list(top.shapes(li).each()):
            if sh.is_text():sh.delete()
    expected_union=physical(fine,top);removed=[]
    # Explicit metal extends the actual routed PG by 30nm to the corrected frame.
    added_pg=[]
    for coords in PG_EXTENSIONS_NM:
        box=pya.Box(*(v*4 for v in coords));top.shapes(fine.layer(68,20)).insert(box)
        expected_union[(68,20)]=expected_union.get((68,20),pya.Region())+pya.Region(box)
        added_pg.append({'layer':[68,20],'bboxNm':list(coords)})
    parent=pya.Layout();parent.read(inputs['parentGds']['path']);pc=parent.cell(MASTER)
    if parent.dbu!=.00025 or pc is None or list(pc.each_inst()):raise ValueError('flat quarter-nm parent required')
    for index,(x,y) in enumerate(ORIGINS):
        removed += [dict(item,copy=index) for item in insert_world(parent,pc,fine,top,1,(x*4,y*4),True)]
        for key,region in physical(parent,pc).items():
            translated=region.transformed(pya.Trans(x*4,y*4))
            expected_union[key]=expected_union.get(key,pya.Region())+translated
    # Check the actual serialized DEF port landings, not just their intended centers.
    section=route.read_text().split('PINS 2 ;',1)[1].split('END PINS',1)[0]
    pattern=r'-\s+(\w+)\s+\+ NET\s+(\w+).*?\+ LAYER\s+(\w+)\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+\(\s*(-?\d+)\s+(-?\d+)\s*\).*?\+ FIXED\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+(\w+)\s*;'
    ports={}
    for match in re.finditer(pattern,section,re.S):
        name,net,layer,x1,y1,x2,y2,x,y,orientation=match.groups();x1,y1,x2,y2,x,y=map(int,(x1,y1,x2,y2,x,y))
        if name in ports or name!=net or layer!='met2' or orientation!='N' or (x1,y1,x2,y2)!=(-130,-160,130,160) or PINS.get(name)!=(x,y):raise ValueError('actual BTerm landing differs')
        ports[name]=[x,y];box=pya.Box((x+x1)*4,(y+y1)*4,(x+x2)*4,(y+y2)*4)
        top.shapes(fine.layer(69,20)).insert(box);expected_union[(69,20)]=expected_union.get((69,20),pya.Region())+pya.Region(box)
        top.shapes(fine.layer(69,5)).insert(pya.Text(name,pya.Trans(x*4,y*4)))
    if set(ports)!={'A','Y'} or len(removed)!=8:raise ValueError('exact source port relabeling required')
    for name,y in [('VDD',6100),('VSS',3400)]:top.shapes(fine.layer(68,5)).insert(pya.Text(name,pya.Trans(8000*4,y*4)))
    expected_texts=texts(fine,top);target=output/'candidate.gds';fine.write(str(target))
    observed_layout=pya.Layout();observed_layout.read(str(target));actual_top=observed_layout.cell(TOP)
    if observed_layout.dbu!=.00025 or observed_layout.cells()!=1 or texts(observed_layout,actual_top)!=expected_texts:raise ValueError('serialized text/grid/hierarchy differs')
    actual_union=physical(observed_layout,actual_top);mismatch=[]
    for key in sorted(set(expected_union)|set(actual_union)):
        expected=expected_union.get(key,pya.Region());actual=actual_union.get(key,pya.Region())
        xor=expected^actual
        if not xor.is_empty():mismatch.append({'layer':key,'xorQuarterDbu2':xor.area(),'bbox':str(xor.bbox())})
    if mismatch:raise ValueError('parent plus route union differs '+json.dumps(mismatch))
    rails={}
    for name,y in [('VDD',6100),('VSS',3400)]:
        matches=[]
        for polygon in actual_union[(68,20)].merged().each():
            region=pya.Region(polygon)
            if all(not (region&pya.Region(pya.Box(x*4,y*4,x*4+1,y*4+1))).is_empty() for x in (2000,8000,14500,20000,26900,27089)):matches.append(region)
        if len(matches)!=1:raise ValueError('continuous full-span '+name+' metal not established')
        rails[name]=matches[0]
    if not (rails['VDD']&rails['VSS']).is_empty():raise ValueError('PG rails overlap')
    # Only intended parent PG overhang may remain outside the nominal Y band.
    for key,region in actual_union.items():
        if key not in ((68,20),(69,20),(70,20),(71,20),(72,20),(68,44),(69,44),(70,44),(71,44)):continue
        if key==(68,20):region=region-(rails['VDD']+rails['VSS'])
        if not region.is_empty():
            bbox=region.bbox();validate_signal_bounds([v/4 for v in (bbox.left,bbox.bottom,bbox.right,bbox.top)])
    for value in inputs.values():checked(value)
    checked(req['preparation']);checked(req['routedDef'])
    result={'schemaVersion':'acg.buffer.merge-evidence.v1','inputs':req,'candidate':ref(target),'dbuUm':'0.00025','instances':2,'sourceMosCount':4,'addedPgPolygons':added_pg,'ports':ports,'supplyPorts':['VDD','VSS'],'layersCompared':len(expected_union),'parentPlusRouteUnionExact':True,'serializedTextExact':True,'removedParentPinLabels':removed,'actualM1SupplyContinuous':True,'sourceOriginDbu':[7560,13600],'sizeDbu':[100800,10800],'scope':'Actual two-parent plus route geometry and PG M1 continuity only. No sourceLVS, DRC, legal row adjacency, PEX or timing qualification.'}
    # Reuse reviewed cut-aware LEF writer; it independently checks ownership/PG overhang.
    manifest={'technology':'sky130','schema_version':1,'mode':'routed','topcell':TOP,'terminals':[{'expected_net':name} for name in ('A','Y','VDD','VSS')],'sourceGdsSha256':result['candidate']['sha256']}
    boundary={'schemaVersion':'acg.lef.composite-boundary.v1','sourceGdsSha256':result['candidate']['sha256'],'topcell':TOP,'dbuUm':'0.00025','sourceOriginDbu':[7560,13600],'sizeDbu':[100800,10800],'provenance':'Actual 2x9390nm source parents plus explicit PG and signal route/port frame X1890..27090nm Y3400..6100nm; explicit 30nm M1 PG extensions; preserve quarter-nm source and PG overhang. Research geometry only.'}
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n');(output/'boundary.json').write_text(json.dumps(boundary,indent=2)+'\n')
    source=next(value for value in prep['files'] if value['path'].endswith('/source.sp'))
    lef_request={'gds':str(target),'manifest':str(output/'manifest.json'),'netlist':source['path'],'subckt':TOP,'layerMap':inputs['layerMap']['path'],'compositeBoundary':str(output/'boundary.json'),'lef':str(output/'candidate.lef'),'evidence':str(output/'lef-evidence.json'),'siteWidthNm':30,'siteHeightNm':2700,'rowCount':1,'pins':{'A':'INPUT','Y':'OUTPUT','VDD':'POWER','VSS':'GROUND'}}
    (output/'lef-request.json').write_text(json.dumps(lef_request,indent=2)+'\n')
    import lef_writer
    if str(Path(lef_writer.__file__).resolve())!=inputs['lefWriter']['path']:raise ValueError('pinned LEF writer path differs')
    lef_writer.run(str(output/'lef-request.json'))
    result['cutAwareLef']=ref(output/'candidate.lef');result['lefEvidence']=ref(output/'lef-evidence.json')
    for value in inputs.values():checked(value)
    (output/'geometry.json').write_text(json.dumps(result,indent=2)+'\n')
    print('ACG_BUFFER_MERGE='+json.dumps(result))
    return result

if __name__=='__main__':merge(read({'path':request,'sha256':request_sha256}))
