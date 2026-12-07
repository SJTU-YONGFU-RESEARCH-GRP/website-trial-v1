"""Read-only bounded KLayout audit of an exact common-GDS assembly."""
import sys,json,hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import pya
from common_gds_assembly import prepare_inputs,parse,scale_structure,sha
from physical_bringup_prepare import checked
from latch_row_pair import polygon_region

def text_positions(layout,cell,factor):
    return sorted((shape.text.string,shape.text.trans.disp.x*factor,shape.text.trans.disp.y*factor)
        for li in layout.layer_indexes() for shape in cell.shapes(li).each() if shape.is_text())

def run(request_ref,evidence_ref):
    request=json.loads(checked(request_ref));evidence=json.loads(checked(evidence_ref))
    data=checked(evidence["bundle"]);_,cells,grid,_=parse(data)
    if str(grid)!="0.00025" or len(cells)!=evidence["cellCount"]:raise ValueError("bundle inventory differs")
    combined=pya.Layout();combined.read(evidence["bundle"]["path"])
    if abs(combined.dbu-.00025)>1e-15:raise ValueError("KLayout common DBU differs")
    inputs,required=prepare_inputs(request);selected=set(sum(required.values(),[]))
    expected={};unions={};bounds={};source_names=set()
    for item in inputs:
        raw=checked(item["gds"]);_,source_cells,unit,_=parse(raw);factor=int(unit/grid)
        source_names.update(source_cells)
        for name,record in source_cells.items():
            if cells.get(name)!=scale_structure(record,factor):raise ValueError("source record conversion differs: "+name)
        original=pya.Layout();original.read(item["gds"]["path"])
        for name in source_cells:
            if text_positions(original,original.cell(name),factor)!=text_positions(combined,combined.cell(name),1):raise ValueError("source text positions differ: "+name)
        roots=set(source_cells)&selected
        if item["role"]!="selected":roots=set(source_cells)
        for name in roots:
            old=original.cell(name);new=combined.cell(name)
            if old is None or new is None:raise ValueError("selected cell absent: "+name)
            b=old.bbox();actual=new.bbox()
            expected_box=[b.left*factor,b.bottom*factor,b.right*factor,b.top*factor]
            if [actual.left,actual.bottom,actual.right,actual.top]!=expected_box:raise ValueError("selected bounds differ: "+name)
            bounds[name]=expected_box;unions[name]={}
            for index in original.layer_indexes():
                info=original.get_info(index);target=combined.find_layer(info.layer,info.datatype)
                if target is None:raise ValueError("source layer missing")
                before=polygon_region(old,index).transformed(pya.ICplxTrans(factor,0,False,0,0))
                after=polygon_region(new,target)
                if not (before^after).is_empty():raise ValueError("source layer XOR differs: "+name+"/"+info.to_s())
                if not after.is_empty():unions[name][str(info.layer)+"/"+str(info.datatype)]=after.area()
    if source_names!=set(cells) or source_names!={c.name for c in combined.each_cell()}:raise ValueError("unexpected bundle cells")
    for ref in (request_ref,evidence_ref,evidence["bundle"]):checked(ref)
    print("ACG_COMMON_GDS_AUDIT="+json.dumps({"schemaVersion":"acg.common-gds-audit.v1","bundle":evidence["bundle"],
        "dbuUm":"0.00025","allStructureRecordCount":len(cells),"allCellTextPositionsExact":True,"physicalShapeFilter":"SBoxes|SPolygons|SPaths","selectedMasterClosure":required,
        "auditedBoundsDbu":bounds,"auditedLayerUnionAreasDbu2":unions,"missingRoles":request["missingRoles"],
        "scope":"Exact source records for all masters; bounds and all-layer XOR for selected/current support roots only. Geometry superset, no physical or PPA admission."},sort_keys=True))
if __name__=="__main__":
    run({"path":request,"sha256":request_sha256},{"path":evidence,"sha256":evidence_sha256})
