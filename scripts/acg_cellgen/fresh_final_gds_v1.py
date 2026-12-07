"""Current-run final GDS composition from exact shared superset and routed DEF.

No historical checkpoint, static master count, native dispatch permission or
signoff claim. Hierarchy, transformed physical unions, text/property semantics
and actual typed metal PG coverage are rechecked after serialization.
"""
import json,math,re
from collections import Counter
from decimal import Decimal
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow
import physical_continuation_closure_v1 as closure_helper
import fresh_fill_export_v1 as filling
import fresh_repaired_area_placement_v1 as placement
from support_role_resolver import lef_blocks
from fresh_initial_placement_v1 import macro_signature

SCHEMA='acg.fresh-final-gds.v1'
STAGE='final-gds'
STATUS='AUTHENTICATED_FRESH_FINAL_GDS_PAIR'
BOUNDS=dict(serialCalls=2,nativeSecondsPerCall=[1200,1200],cleanupSecondsPerCall=4,wallSeconds=2700,threads=1,noRetry=True)
POLICY=dict(orientation='R0',dbuUm='0.00025',commonGds='identical-both-branches',densityMetalFill=False,signoff=False)
ref,checked,read=proof.reference,proof.checked,proof.read
HERE=Path(__file__).resolve().parent


def closure():
    return [dict(path=p,sha256=h) for p,h in sorted(closure_helper.closure([Path(__file__),HERE/'fresh_fill_export_v1.py',HERE/'postfill_gds_merge_v8.py']).items())]


def runtime(manifest):
    r=manifest['runtime']
    if not isinstance(r,dict) or set(r)!={'klayout','runtimeRefs'} or not isinstance(r['runtimeRefs'],list) or not r['runtimeRefs']:raise ValueError('pinned export runtime closure required')
    placement.direct_refs(r);checked(manifest['technology']);checked(manifest['layerMap'])
    return r


def selected_sources(selected_lef,counts,manifest):
    """Exact macro geometry/ports, not a master-name identity assertion."""
    macros=lef_blocks(checked(selected_lef).read_text(),'MACRO');sources={}
    if not counts or any(type(n) is not int or n<=0 for n in counts.values()):raise ValueError('actual nonempty selected master counts required')
    for name in sorted(counts):
        if name not in macros:raise ValueError('actual master outside selected merged LEF: '+name)
        if name not in manifest['masters']:raise NotImplementedError('actual master source frame unavailable: '+name)
        entry=manifest['masters'][name];placement.direct_refs(entry)
        if set(entry)-{'lef','gds','top','frameEvidence','frameProvenance'} or not {'lef','gds','top','frameEvidence'}<=set(entry) or entry['top']!=name:raise ValueError('exact named source frame required: '+name)
        original=lef_blocks(checked(entry['lef']).read_text(),'MACRO')
        if name not in original or macro_signature(original[name])!=macro_signature(macros[name]):raise ValueError('selected/source macro geometry or ports differ: '+name)
        sources[name]=entry
    return sources


def derived(stage_input):
    intent=read(stage_input);run,recipe,root=flow.context(intent['run']);previous=flow.predecessor(intent['run'],STAGE)
    if previous is None or intent!=flow.identity(intent['run'],STAGE,previous) or checked(stage_input)!=flow.stage_path(root,STAGE)/'stage-input.json':raise ValueError('fresh final GDS identity/path differs')
    prior=flow.verify_stage(intent['run'],'fill-export')
    if prior!=read(previous):raise ValueError('fresh fill predecessor differs')
    request=read(prior['producerRequest']);pair=filling.verify(request['stageInput'],prior['producerReceipt'])
    if pair.get('status')!=filling.STATUS:raise ValueError('actual current-run fill/export required')
    manifest_ref,manifest=filling.export_manifest(recipe['common']);runtime(manifest);branches={}
    for b in proof.BRANCHES:
        item=pair['branches'][b]
        for k in ('checkpoint','routeDef','inventory'):proof.owned(item[k],flow.stage_path(root,'fill-export')/'native'/b)
        inv=read(item['inventory']);sources=selected_sources(recipe['branches'][b]['lef'],inv['masterCounts'],manifest)
        branches[b]={k:item[k] for k in ('checkpoint','routeDef','inventory','sdc','reservation')};branches[b]['masters']=sources
    return dict(schemaVersion=SCHEMA,stageInput=stage_input,run=intent['run'],runId=run['runId'],recipe=run['recipe'],commonLockSha256=run['commonLockSha256'],predecessor=previous,upstreamRequest=pair['request'],upstreamReceipt=pair['receipt'],effective=pair['effective'],common=recipe['common'],exportManifest=manifest_ref,branches=branches,source=ref(__file__),sources=closure(),policy=POLICY,bounds=BOUNDS,nativeRoot=str(flow.stage_path(root,STAGE)/'native'),eligibleForFlow=False,eligibleForPpa=False)


def prepare(stage_input,output):
    q=derived(stage_input)
    if Path(output)!=Path(q['nativeRoot']).parent/'prepared'/'request.json':raise ValueError('exclusive GDS prepared path differs')
    Path(output).parent.mkdir(exist_ok=False);flow.write_new(output,q);return ref(output)


def recheck(r,deep=True):
    q=read(r)
    if deep:
        if q!=derived(q['stageInput']):raise ValueError('final GDS predecessor/source/policy differs')
    else:
        if q.get('schemaVersion')!=SCHEMA or q.get('source')!=ref(__file__) or q.get('sources')!=closure() or q.get('policy')!=POLICY or q.get('bounds')!=BOUNDS or any(q.get(k) is not False for k in ('eligibleForFlow','eligibleForPpa')):raise ValueError('sealed GDS source/policy differs')
        placement.direct_refs(q)
    return q


def native_argv(q,r,b,out):
    manifest=read(q['exportManifest']);tool=runtime(manifest)['klayout']
    return [tool['path'],'-b','-r',q['source']['path'],'-rd','request_path='+r['path'],'-rd','request_sha='+r['sha256'],'-rd','branch='+b,'-rd','output='+str(out)]


def integer_scale(dbu):
    ratio=Decimal(str(dbu))/Decimal(POLICY['dbuUm'])
    if ratio<=0 or ratio!=ratio.to_integral_value():raise ValueError('source grid is not integral on common GDS grid')
    return int(ratio)


def transform_nm(location,origin,frame):
    if any(not isinstance(p,(list,tuple)) or len(p)!=2 for p in (location,origin,frame)) or any(type(x) is not int for p in (location,origin,frame) for x in p):raise ValueError('integer source-frame coordinates required')
    return [(location[i]-origin[i]-frame[i])*4 for i in range(2)]


def cell_semantics(layout,cell,pya):
    """Semantic serialization signature: all properties, text multiplicity,
    child-instance multiplicity/transforms and immediate physical union.
    Polygon vertex encoding/order is deliberately not an equality claim.
    """
    physical={};texts=Counter();instances=Counter()
    for li in layout.layer_indexes():
        info=layout.get_info(li);layer=(info.layer,info.datatype)
        for s in cell.shapes(li).each():
            props=tuple(sorted((repr(k),repr(v)) for k,v in s.properties().items()))
            if s.is_text():texts[(layer,s.text.to_s(),props)]+=1
            elif s.is_box() or s.is_polygon() or s.is_path():
                key=(layer,props);reg=pya.Region();reg.insert(s.polygon if s.is_polygon() else s.path.polygon() if s.is_path() else s.box)
                physical[key]=physical.get(key,pya.Region())+reg
            else:raise ValueError('unsupported source/serialized shape kind: '+cell.name)
    for i in cell.each_inst():
        if i.is_regular_array():
            key=(i.cell.name,i.cplx_trans.to_s(),i.a.to_s(),i.b.to_s(),i.na,i.nb,tuple(sorted((repr(k),repr(v)) for k,v in i.properties().items())))
        else:key=(i.cell.name,i.cplx_trans.to_s(),tuple(sorted((repr(k),repr(v)) for k,v in i.properties().items())))
        instances[key]+=1
    return physical,texts,instances


def compare_semantics(expected,actual):
    a,t,i=expected;b,u,j=actual
    if t!=u or i!=j or set(a)!=set(b) or any(not (a[k]^b[k]).is_empty() for k in a):raise ValueError('serialized geometry/text/property/hierarchy differs')


def frame_offset(name,entry,source,cell,selected,pya):
    evidence=read(entry['frameEvidence'])
    if evidence.get('schemaVersion')=='acg.source-zero-boundary-union-frame.v1':
        if set(evidence)!={'schemaVersion','gds','lef','top','boundaryLayer'} or evidence['gds']!=entry['gds'] or evidence['lef']!=entry['lef'] or evidence['top']!=name:raise ValueError('zero-frame source binding differs: '+name)
        layer=evidence['boundaryLayer']
        if not isinstance(layer,list) or len(layer)!=2 or any(type(v) is not int or v<0 for v in layer):raise ValueError('source boundary layer required')
        li=source.find_layer(*layer)
        if li is None:raise ValueError('source boundary layer absent: '+name)
        shapes=list(cell.shapes(li).each())
        if not shapes or any(not s.is_box() and not s.is_polygon() for s in shapes):raise ValueError('physical polygon/box boundary union required: '+name)
        body=lef_blocks(checked(selected).read_text(),'MACRO')[name]
        dims=re.findall(r'(?im)^\s*SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;',body)
        origins=re.findall(r'(?im)^\s*ORIGIN\s+([^;]+);',body)
        if len(dims)!=1 or origins and any(Decimal(v)!=0 for v in origins[0].split()):raise ValueError('unsupported source LEF origin/size: '+name)
        sizes=[Decimal(v)/Decimal(str(source.dbu)) for v in dims[0]]
        if any(v<=0 or v!=v.to_integral_value() for v in sizes):raise ValueError('nonintegral source boundary size: '+name)
        expected=pya.Box(0,0,*[int(v) for v in sizes])
        region=pya.Region()
        for s in shapes:region.insert(s.polygon if s.is_polygon() else s.box)
        if not (region^pya.Region(expected)).is_empty():raise ValueError('physical source boundary/selected size differs: '+name)
        return [0,0]
    from postfill_gds_merge_v8 import verified_frame
    return verified_frame(name,entry,[entry['lef']])


def native(r,b,output):
    import pya
    from postfill_gds_merge_v8 import phys,append,check_inventory
    q=recheck(r,deep=False);out=Path(output)
    if b not in proof.BRANCHES or out!=Path(q['nativeRoot'])/b:raise ValueError('GDS native branch/output differs')
    out.mkdir(exist_ok=False);manifest=read(q['exportManifest']);item=q['branches'][b];inv=read(item['inventory']);counts=check_inventory(inv,item['masters']);selected=q['effective']['branches'][b]['lefs'][0]
    tech=pya.Technology();tech.load(str(checked(manifest['technology'])));opts=tech.load_layout_options;cfg=opts.lefdef_config
    cfg.lef_files=[str(checked(q['common']['technologyLef'])),str(checked(selected))];cfg.produce_blockages=False;opts.lefdef_config=cfg
    imported=pya.Layout();imported.read(str(checked(item['routeDef'])),opts);route=imported.cell(inv['top'])
    if route is None or abs(imported.dbu-.001)>1e-15:raise ValueError('actual DEF top/grid differs')
    actual=Counter((i.cell.name,i.trans.to_s()) for i in route.each_inst() if i.cell.name in counts)
    expected=Counter((i[1],pya.Trans(*i[2]).to_s()) for i in inv['instances'])
    if actual!=expected:raise ValueError('actual DEF/ODB master transforms differ')
    for i in route.each_inst():
        if i.cell.name not in counts and not i.cell.name.startswith('VIA_') and not i.cell.name.endswith('_DEF_FILL'):raise ValueError('unclassified DEF child: '+i.cell.name)
    for name in counts:imported.cell(name).clear()
    bundle=pya.Layout();bundle.read(str(checked(q['common']['commonGds'])))
    if Decimal(str(bundle.dbu))!=Decimal(POLICY['dbuUm']):raise ValueError('common GDS physical unit differs')
    final=pya.Layout();final.dbu=.00025;top=final.create_cell(inv['top']);append(imported,route,final,top,pya.ICplxTrans(4,0,False,0,0));expected_union=phys(final,top);frames={};master_cells={}
    for name,entry in item['masters'].items():
        source=pya.Layout();source.read(str(checked(entry['gds'])));cell=source.cell(entry['top']);common=bundle.cell(name)
        if name==inv['top']:raise ValueError('design/master name collision')
        if cell is None or common is None:raise ValueError('actual source/common master missing: '+name)
        factor=integer_scale(source.dbu);offset=frame_offset(name,entry,source,cell,selected,pya);frames[name]=offset
        old=phys(source,cell);shared=phys(bundle,common);shift=pya.ICplxTrans(factor,0,False,-offset[0]*4,-offset[1]*4)
        if set(old)!=set(shared) or any(not(old[k].transformed(shift)^shared[k]).is_empty() for k in old):raise ValueError('common/source master physical union differs: '+name)
        # Copy common hierarchy, preserving cells/transforms/properties. No GDS
        # fabrication or source-boundary rewriting occurs.
        if final.cell(name) is None:final.create_cell(name).copy_tree(common)
        master_cells[name]=final.cell(name)
    for inst in inv['instances']:
        name,master,loc,orient,status,box=inst;xy=transform_nm(loc,inv['masterOrigins'][master],[0,0]);tr=pya.Trans(*xy)
        top.insert(pya.CellInstArray(master_cells[master].cell_index(),tr))
        for k,reg in phys(bundle,bundle.cell(master)).items():expected_union[k]=expected_union.get(k,pya.Region())+reg.transformed(pya.ICplxTrans(tr))
    before={c.name:cell_semantics(final,c,pya) for c in final.each_cell()};candidate=out/'final.gds';final.write(str(candidate));fresh=pya.Layout();fresh.read(str(candidate));observed=fresh.cell(inv['top'])
    if observed is None or Decimal(str(fresh.dbu))!=Decimal(POLICY['dbuUm']) or {c.name for c in fresh.each_cell()}!=set(before):raise ValueError('serialized GDS top/unit/cell inventory differs')
    for c in fresh.each_cell():compare_semantics(before[c.name],cell_semantics(fresh,c,pya))
    unions=phys(fresh,observed)
    if set(unions)!=set(expected_union) or any(not(unions[k]^expected_union[k]).is_empty() for k in unions):raise ValueError('serialized transformed physical union differs')
    lm=read(manifest['layerMap']);mapped={x['lef']:tuple(x['drawing']) for x in lm['routing']};covered=Counter();body=Counter()
    for instance,pin,typ,net,layer,box in inv['typedPgShapes']:
        if (typ,net) not in (('POWER','VDD'),('GROUND','VSS')):raise ValueError('wrong actual typed PG owner')
        if layer in ('nwell','pwell'):body[layer]+=1;continue
        if layer not in mapped:raise NotImplementedError('unmapped actual PG layer: '+layer)
        key=mapped[layer];rect=pya.Region(pya.Box(*[v*4 for v in box]))
        if key not in unions or not(rect-unions[key]).is_empty():raise ValueError('actual PG terminal absent from final GDS')
        covered[typ]+=1
    if not all(covered[k]>0 for k in ('POWER','GROUND')):raise ValueError('both PG metal supplies required')
    proof_data=dict(schemaVersion=SCHEMA,status='EXACT_SERIALIZED_GDS_GEOMETRY',input=item['checkpoint'],routeDef=item['routeDef'],inventory=item['inventory'],commonGds=q['common']['commonGds'],candidate=ref(candidate),top=inv['top'],dbuUm=POLICY['dbuUm'],masterCounts=counts,sourceOffsetsNm=frames,cellCount=len(before),layerCount=len(unions),typedPgMetalCoverage=dict(covered),preservedBodyMetadataCounts=dict(body),hierarchyTextPropertiesExact=True,physicalUnionExact=True,scope='geometry only; no DRC/LVS/antenna/density/timing/PPA qualification')
    flow.write_new(out/'geometry.json',proof_data);placement.direct_refs(q)
    flow.write_new(out/'result.json',dict(schemaVersion=SCHEMA,status='ACTUAL_GDS_EXPORTED',request=r,branch=b,input=item['checkpoint'],checkpoint=item['checkpoint'],routeDef=item['routeDef'],sdc=item['sdc'],reservation=item['reservation'],gds=ref(candidate),geometry=ref(out/'geometry.json'),inventory=item['inventory'],commonGds=q['common']['commonGds'],eligibleForFlow=False,eligibleForPpa=False))


def validate_result(q,r,b):
    root=Path(q['nativeRoot'])/b;x=read(ref(root/'result.json'));item=q['branches'][b]
    if x.get('schemaVersion')!=SCHEMA or x.get('status')!='ACTUAL_GDS_EXPORTED' or x.get('request')!=r or x.get('branch')!=b or any(x.get(k) is not False for k in ('eligibleForFlow','eligibleForPpa')):raise ValueError('actual GDS result differs')
    for key in ('checkpoint','routeDef','inventory','sdc','reservation'):
        if x.get(key)!=item[key]:raise ValueError('GDS input binding differs: '+key)
    if x.get('input')!=item['checkpoint'] or x.get('gds')!=ref(root/'final.gds') or x.get('geometry')!=ref(root/'geometry.json') or x.get('commonGds')!=q['common']['commonGds']:raise ValueError('actual GDS artifact binding differs')
    g=read(x['geometry']);inv=read(item['inventory'])
    expected=dict(input=item['checkpoint'],routeDef=item['routeDef'],inventory=item['inventory'],commonGds=q['common']['commonGds'],candidate=x['gds'],top=inv['top'],masterCounts=inv['masterCounts'],dbuUm=POLICY['dbuUm'])
    if any(g.get(k)!=v for k,v in expected.items()) or g.get('schemaVersion')!=SCHEMA or g.get('status')!='EXACT_SERIALIZED_GDS_GEOMETRY' or g.get('physicalUnionExact') is not True or g.get('hierarchyTextPropertiesExact') is not True or set(g.get('typedPgMetalCoverage',{}))!={'POWER','GROUND'} or any(type(v) is not int or v<=0 for v in g['typedPgMetalCoverage'].values()):raise ValueError('serialized geometry proof differs')
    return x


def lease_shape(r,out,cpu):
    return dict(filling.lease_shape(r,out,cpu),task=SCHEMA,nativeSecondsPerCall=BOUNDS['nativeSecondsPerCall'],outerWallSeconds=BOUNDS['wallSeconds'])


def execute(r,l,out):return filling.execute_pair(__import__(__name__,fromlist=['']),r,l,out)

def verify(stage_input,receipt_ref):return filling.verify_pair(__import__(__name__,fromlist=['']),stage_input,receipt_ref)

if __name__=='__main__':
    # KLayout -rd binds these globals; only the authenticated macro entry runs.
    native(dict(path=request_path,sha256=request_sha),branch,output)
