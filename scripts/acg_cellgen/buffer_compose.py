"""Exact two-INV research buffer preparation. No native tool invocation."""
import hashlib,json,re,struct
from pathlib import Path
from common_gds_assembly import records,parse
from latch_row_pair import read_ref

TOP='research_buf_2inv_v1'
MASTER='sky130_inverter_w5_0_disp3'
WIDTH=9390
HEIGHT=2700
ORIGINS=((4600,3400),(15340,3400))
DIE=(30000,15000)
PINS={'A':(2070,4830),'Y':(26910,4830)}

def digest(path):return {'path':str(Path(path).resolve()),'sha256':hashlib.sha256(Path(path).read_bytes()).hexdigest()}

def reference(source):
    lines=[x.strip() for x in source.splitlines() if x.strip() and not x.lstrip().startswith('*')]
    if len(lines)!=4 or lines[0].split()!=['.subckt','sky130_inverter','A','Y','VDD','VSS'] or lines[-1]!='.ends sky130_inverter':
        raise ValueError('exact two-device parent interface required')
    cards=[x.split() for x in lines[1:-1]]
    expected=[['XMP0','Y','A','VDD','VDD','sky130_fd_pr__pfet_01v8_hvt','w=1u','l=0.15u'],['XMN0','Y','A','VSS','VSS','sky130_fd_pr__nfet_01v8','w=0.65u','l=0.15u']]
    if cards!=expected:raise ValueError('parent ordered devices/model/dimensions differ')
    out=['.subckt '+TOP+' A Y VDD VSS','*.PININFO A:I Y:O VDD:B VSS:B'];proof=[]
    for index,mapping in enumerate(({'A':'A','Y':'n1'},{'A':'n1','Y':'Y'})):
        for card in cards:
            renamed=['Xc'+str(index)+'_'+card[0][1:],*[mapping.get(n,n) for n in card[1:5]],*card[5:]]
            out.append(' '.join(renamed));proof.append({'copy':index,'original':card,'derived':renamed})
    out.append('.ends '+TOP)
    return '\n'.join(out)+'\n',proof

def verify_parent(gds):
    _,cells,grid,_=parse(gds)
    if grid.as_tuple()!=__import__('decimal').Decimal('.00025').as_tuple() or set(cells)!={MASTER}:raise ValueError('exact quarter-nm parent required')
    layer=datatype=None;xy=[]
    for kind,dtype,raw in records(cells[MASTER]):
        if kind==13:layer=struct.unpack('>h',raw[4:])[0]
        if kind==14:datatype=struct.unpack('>h',raw[4:])[0]
        if kind==16 and (layer,datatype)==(81,12):xy.append(struct.unpack('>'+'i'*((len(raw)-4)//4),raw[4:]))
    if xy!=[(0,0,0,10800,37560,10800,37560,0,0,0)]:raise ValueError('parent body boundary differs')

def definition():
    terms={'A':'( inv0 A ) ( PIN A )','n1':'( inv0 Y ) ( inv1 A )','Y':'( inv1 Y ) ( PIN Y )'}
    lines=['VERSION 5.8 ;','DIVIDERCHAR "/" ;','BUSBITCHARS "[]" ;','DESIGN '+TOP+' ;','UNITS DISTANCE MICRONS 1000 ;','DIEAREA ( 0 0 ) ( 30000 15000 ) ;','ROW row0 acg_sky130_research_w30_h2700 4600 3400 N DO 671 BY 1 STEP 30 0 ;','COMPONENTS 2 ;']
    for i,(x,y) in enumerate(ORIGINS):lines.append(f'- inv{i} {MASTER} + PLACED ( {x} {y} ) N ;')
    lines+=['END COMPONENTS','PINS 2 ;']
    for name,(x,y) in PINS.items():
        if (x-230)%460:raise ValueError('external pin must lie on met2 track')
        lines.append(f'- {name} + NET {name} + DIRECTION {"INPUT" if name=="A" else "OUTPUT"} + USE SIGNAL + LAYER met2 ( -130 -160 ) ( 130 160 ) + FIXED ( {x} {y} ) N ;')
    lines+=['END PINS','SPECIALNETS 2 ;']
    for net,y,use in [('VDD',6100,'POWER'),('VSS',3400,'GROUND')]:
        lines += [f'- {net} ( inv0 {net} ) ( inv1 {net} ) + USE {use}',f'  + ROUTED met1 140 ( 1890 {y} ) ( 27060 * ) ;']
    lines+=['END SPECIALNETS','NETS 3 ;']
    lines += [f'- {n} {t} ;' for n,t in terms.items()]
    return '\n'.join(lines+['END NETS','END DESIGN'])+'\n'

def routing_tcl(inputs,output):
    p=Path(output);text=[f'read_lef {inputs["techLef"]["path"]}',f'read_lef {inputs["cutLef"]["path"]}',f'read_def {p/"candidate.def"}',f'source {inputs["tracks"]["path"]}','set_thread_count 1','set_routing_layers -signal met1-met5']
    # Same spacing-aware exterior OBS as the physically routed FF, shortened in X.
    for layer,lo,hi in [('met1',3.20,6.30),('met2',3.40,6.10),('met3',3.15,6.35),('met4',3.40,6.10),('met5',1.79,7.61)]:
        text += [f'create_obstruction -layer {layer} -region {{0 0 30 {lo}}}',f'create_obstruction -layer {layer} -region {{0 {hi} 30 15}}']
    text += ['pin_access -min_access_points 1',f'write_db {p/"pin-access.odb"}',f'global_route -allow_congestion -guide_file {p/"route.guide"} -congestion_report_file {p/"congestion.rpt"} -verbose',f'set route_error [catch {{detailed_route -no_pin_access -drc_report_iter_step 1 -output_drc {p/"route-drc.rpt"}}} route_message]','puts "BUFFER_DETAILED_ROUTE_STATUS $route_error $route_message"',f'write_def {p/"routed.def"}',f'write_db {p/"routed.odb"}','if {$route_error != 0} { exit 1 }','exit']
    return '\n'.join(text)+'\n'

def prepare(inputs,output):
    required={'parentGds','parentSource','cutLef','techLef','tracks','technology','openroad','klayout','layerMap','lefWriter'}
    if set(inputs)!=required:raise ValueError('complete pinned buffer inputs required')
    raw={k:read_ref(v)[1] if k not in ('openroad','klayout') else Path(v['path']).read_bytes() for k,v in inputs.items()}
    for key in ('openroad','klayout'):
        if hashlib.sha256(raw[key]).hexdigest()!=inputs[key]['sha256']:raise ValueError('tool hash mismatch')
    verify_parent(raw['parentGds']);source,proof=reference(raw['parentSource'].decode())
    lef=raw['cutLef'].decode()
    if 'MACRO '+MASTER not in lef or 'SIZE 9.39 BY 2.7' not in lef or 'LAYER via' not in lef:raise ValueError('actual cut-aware parent LEF required')
    p=Path(output)
    if not p.is_absolute() or p.exists():raise ValueError('new absolute preparation directory required')
    p.mkdir(mode=0o700)
    for name,text in [('source.sp',source),('candidate.def',definition()),('route.tcl',routing_tcl(inputs,p))]:(p/name).write_text(text)
    record={'schemaVersion':'acg.research-buffer.preparation.v1','inputs':inputs,'files':[digest(p/n) for n in ('source.sp','candidate.def','route.tcl')],'sourceProof':proof,'parentBodySpanNm':[20130,2700],'compositeOriginNm':[1890,3400],'bodySizeNm':[25170,2700],'originsNm':ORIGINS,'rowSiteNm':[30,2700],'mosCount':4,'externalPorts':['A','Y','VDD','VSS'],'status':'PREPARED_NOT_ROUTED','notProven':['native route','PG physical continuity','dualDRC/sourceLVS','PEX','measured clock load/cell timing/Liberty']}
    (p/'preparation.json').write_text(json.dumps(record,indent=2)+'\n')
    return record
