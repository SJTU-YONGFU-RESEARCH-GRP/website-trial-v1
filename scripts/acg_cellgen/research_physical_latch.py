"""Pinned read-only KLayout checker, actual latch only. No DRC/LVS execution."""
import sys,json,hashlib
from pathlib import Path
from decimal import Decimal
sys.path.insert(0,str(Path(__file__).resolve().parent))
import pya
from research_admission import checked,read_json
from research_physical_registry import load_request,key_for,host_facts,MASTER,PAIR,canonical
from gds_source_frame import signature,layer_regions,lef_geometry
from latch_row_pair_flatten import world_records

def get(obj,name):
    value=getattr(obj,name)
    return value() if callable(value) else value

def layout(ref,top):
    obj=pya.Layout();obj.read(str(checked(ref,64*1024*1024)))
    if len(obj.top_cells())!=1 or obj.top_cells()[0].name!=top or obj.cells()!=1 or obj.top_cells()[0].child_instances():
        raise ValueError('one exact flat cell required')
    if str(obj.dbu)!='0.001':raise ValueError('actual latch DBU required')
    return obj,obj.top_cells()[0]

def pins_from_db(ref,wanted,expected_devices):
    db=pya.LayoutVsSchematic();db.read(str(checked(ref,64*1024*1024)))
    xref=get(db,'xref');pairs=[];circuits=0;device_pairs=0
    for circuit in xref.each_circuit_pair():
        first=get(circuit,'first');second=get(circuit,'second')
        if not first or not second or get(first,'name').casefold()!=PAIR.casefold() or get(second,'name').casefold()!=PAIR.casefold():continue
        circuits+=1
        if str(get(circuit,'status'))!='Match':raise ValueError('actual LVSDB circuit comparison mismatch')
        for device in xref.each_device_pair(circuit):
            if not get(device,'first') or not get(device,'second') or str(get(device,'status'))!='Match':raise ValueError('actual LVSDB device comparison mismatch')
            device_pairs+=1
        for pair in xref.each_pin_pair(circuit):
            a=get(pair,'first');b=get(pair,'second')
            pairs.append([get(a,'name') if a else None,get(b,'name') if b else None,str(get(pair,'status'))])
    if circuits!=1 or device_pairs!=expected_devices or len(pairs)!=8 or {str(p[0]).casefold() for p in pairs}!={p.casefold() for p in wanted}:
        raise ValueError('actual LVSDB circuit/pin closure differs')
    if any(p[0] is None or p[1] is None or p[0].casefold()!=p[1].casefold() or p[2]!='Match' for p in pairs):
        raise ValueError('actual LVSDB pin identity does not match')
    return sorted(pairs),device_pairs

def run(ref):
    req=load_request(ref);a=req['artifacts'];facts=host_facts(req)
    source,source_top=layout(a['sourceGds'],MASTER)
    normalized,norm_top=layout(a['normalizedGds'],MASTER)
    original_signature=signature(source)
    inverse=pya.Layout();inverse.read(str(checked(a['normalizedGds'])))
    inverse.top_cells()[0].transform(pya.Trans(1890,3400))
    if signature(inverse)!=original_signature:raise ValueError('all-layer geometry/text/property inverse differs')
    mapping=read_json(a['layerMap']);meta=read_json(a['lefEvidence']);pairs={}
    if mapping.get('schemaVersion')!='acg.lef.layer-map.v3' or mapping.get('boundaryPolicy')!='external-composite-v1':
        raise ValueError('exact composite routing/CUT map required')
    for rule in mapping['routing']+mapping['connectivity']:
        name=rule['lef'];pair=rule.get('drawing',rule.get('cut'))
        if name in pairs or not isinstance(pair,list) or len(pair)!=2:raise ValueError('invalid mapped layer')
        pairs[name]=pair
    if set(pairs)!={'met1','met2','met3','via','via2'}:raise ValueError('actual mapped layer coverage differs')
    if meta.get('gdsSha256')!=a['sourceGds']['sha256'] or meta.get('lefSha256')!=a['sourceLef']['sha256']:
        raise ValueError('LEF producer input identity differs')
    pins={'D','GATE_N','Q','VDD','VSS'}
    lef,ports=lef_geometry(checked(a['sourceLef']).read_text(),MASTER,pins,pairs,Decimal('.001'),[54630,2700])
    regions=layer_regions(normalized,norm_top,pairs);areas={}
    for name in pairs:
        if not (regions[name]^lef[name]).is_empty():raise ValueError('LEF/GDS mapped XOR nonzero: '+name)
        areas[name]=regions[name].area()
    labels=[]
    for rule in mapping['routing']:
        for pair in rule['labels']:
            li=normalized.find_layer(*pair)
            if li is None:continue
            for shape in norm_top.shapes(li).each():
                if not shape.is_text() or shape.text.string not in pins:continue
                name=shape.text.string;x=shape.text.trans.disp.x;y=shape.text.trans.disp.y
                if (ports[name].get(rule['lef'],pya.Region())&pya.Region(pya.Box(x,y,x+1,y+1))).is_empty():
                    raise ValueError('actual signal/PG label outside same-name PORT')
                labels.append(name)
    if set(labels)!=pins:raise ValueError('actual LEF label coverage incomplete')
    expected=pya.Layout();expected.dbu=.001;top=expected.create_cell(PAIR)
    for i,transform in enumerate((pya.Trans(),pya.Trans(0,True,0,5400))):
        child=expected.create_cell('copy'+str(i));child.copy_tree(norm_top);child.flatten(True)
        counts={name:0 for name in pins}
        for li in expected.layer_indexes():
            for shape in child.shapes(li).each():
                if not shape.is_text():continue
                text=shape.text;name=text.string
                if name in counts:counts[name]+=1
                if name in ('D','GATE_N','Q'):text.string=name+str(i);shape.text=text
        if any(counts[name]!=1 for name in pins):raise ValueError('actual source pin labels not unique')
        top.insert(pya.CellInstArray(child.cell_index(),transform))
    expected_records=world_records(expected,top)
    actual,actual_top=layout(a['pairGds'],PAIR)
    if world_records(actual,actual_top)!=expected_records:raise ValueError('actual R0/MX pair all-layer/text/property records differ')
    # Check the physical PORT interactions at the actual shared row seam.
    reflected=pya.Trans(0,True,0,5400)
    vdd=ports['VDD'].get('met1',pya.Region());vss=ports['VSS'].get('met1',pya.Region())
    vdd_overlap=(vdd & vdd.transformed(reflected)).area()
    vss_overlap=(vss & vss.transformed(reflected)).area()
    if vdd_overlap<=0 or vss_overlap!=0:raise ValueError('actual PG seam relation differs')
    port_copies={}
    for name,layers in ports.items():
        for i,transform in enumerate((pya.Trans(),reflected)):
            net=name if name in ('VDD','VSS') else name+str(i)
            for layer,region in layers.items():
                port_copies.setdefault(net,{}).setdefault(layer,pya.Region())
                port_copies[net][layer]+=region.transformed(transform)
    names=sorted(port_copies)
    for index,name in enumerate(names):
        for other in names[index+1:]:
            for layer in set(port_copies[name]) & set(port_copies[other]):
                if not (port_copies[name][layer]&port_copies[other][layer]).is_empty():
                    raise ValueError('distinct named PORTs overlap: '+name+'/'+other+'/'+layer)
    pairs_actual,device_pairs=pins_from_db(a['lvsdb'],facts['namedPorts'],facts['sourceMosCount'])
    witness={'schemaVersion':'acg.latch-physical-witness.v1','requestKey':key_for(req),'master':MASTER,
        'observed':{'rowHeightDbu':2700,'widthDbu':54630,'dbuUm':'0.001','sourceOriginDbu':[1890,3400],
                    'orientations':['R0','MX'],'pairOriginsDbu':[[0,0],[0,5400]],'nominalHeightTracks':9},
        'facts':facts,'geometry':{'sourceRecordHash':hashlib.sha256(canonical(original_signature)).hexdigest(),
            'normalizedRecordHash':hashlib.sha256(canonical(signature(normalized))).hexdigest(),
            'pairRecordHash':hashlib.sha256(canonical(expected_records)).hexdigest(),
            'mappedAreasDbu2':areas,'labelCoverage':sorted(set(labels)),
            'pgInteraction':{'vddOverlapAreaDbu2':vdd_overlap,'vssOverlapAreaDbu2':vss_overlap,'distinctPortOverlapCount':0},'lvsDevicePairCount':device_pairs},'pinPairs':pairs_actual,
        'limitations':['Nominal 9T identity; geometry does not establish vth or PVT.',
            'Exact two-copy R0/MX context only; no general symmetry, placement or pin-access admission.',
            'Reference parallel-device normalization deck retained.',
            'Shared VDD seam; separate outer VSS metal, global substrate convention is not metal continuity.',
            'No combined-library GDS membership or full PDN qualification.']}
    load_request(ref)
    print('ACG_PHYSICAL_WITNESS='+json.dumps(witness,allow_nan=False,sort_keys=True))
    return witness

if __name__=='__main__':
    if 'request' not in globals() or 'request_sha256' not in globals():raise ValueError('pinned request arguments required')
    run({'path':request,'sha256':request_sha256})

