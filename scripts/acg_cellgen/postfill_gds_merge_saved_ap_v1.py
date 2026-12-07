"""Fail-closed R0-only post-fill DEF/source GDS geometry composer.

KLayout macro entry uses request/request_sha256 globals. Output is diagnostic;
independent native exporter and process provenance must be checked separately.
"""
import hashlib,json
from collections import Counter
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from decimal import Decimal
import pya

def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def checked(r):
 if set(r)!={'path','sha256'} or not Path(r['path']).is_absolute() or sha(r['path'])!=r['sha256']:raise ValueError('bad input reference')
 return r['path']
def ref(p):return {'path':str(p),'sha256':sha(p)}
def phys(layout,cell):
 result={}
 for li in layout.layer_indexes():
  info=layout.get_info(li);it=cell.begin_shapes_rec(li);it.shape_flags=pya.Shapes.SBoxes|pya.Shapes.SPolygons|pya.Shapes.SPaths
  reg=pya.Region(it)
  if not reg.is_empty():result[(info.layer,info.datatype)]=reg
 return result
def texts(layout,cell):
 result=Counter()
 for li in layout.layer_indexes():
  info=layout.get_info(li)
  for s in cell.shapes(li).each():
   if s.is_text():result[(info.layer,info.datatype,s.text.to_s(),tuple(sorted((repr(k),repr(v)) for k,v in s.properties().items())))]+=1
 return result
def append(src,cell,dst,top,transform):
 for li in src.layer_indexes():
  info=src.get_info(li);out=dst.layer(info.layer,info.datatype);it=cell.begin_shapes_rec(li)
  while not it.at_end():
   shape=it.shape();new=top.shapes(out).insert(shape);new.transform(transform*pya.ICplxTrans(it.itrans()));new.set_properties(shape.properties());it.next()
def check_inventory(inv,masters):
 counts=inv['masterCounts'];instances=inv['instances'];origins=inv['masterOrigins']
 if not counts or set(masters)!=set(counts) or set(origins)!=set(counts):raise ValueError('actual master set mismatch')
 if any(type(n)!=int or n<=0 for n in counts.values()) or Counter(x[1] for x in instances)!=Counter(counts):raise ValueError('actual master counts mismatch')
 if len({x[0] for x in instances})!=len(instances):raise ValueError('duplicate instance name')
 if inv['dbuPerMicron']!=1000:raise ValueError('unsupported DEF grid')
 for x in instances:
  if len(x)!=6 or x[3]!='R0':raise ValueError('only R0 transforms supported')
  if len(x[2])!=2 or any(type(v)!=int for v in x[2]):raise ValueError('invalid instance coordinate')
 for name in counts:
  if len(origins[name])!=2 or any(type(v)!=int for v in origins[name]):raise ValueError('invalid master origin')
 return counts
def verified_frame(name,master,allowed_lefs):
 lef=master['lef'];gds=master['gds'];evidence=master['frameEvidence']
 checked(lef);checked(gds);data=json.loads(Path(checked(evidence)).read_text())
 if lef not in allowed_lefs:raise ValueError('master LEF outside bound set')
 schema=data.get('schemaVersion')
 if schema=='acg.lef.evidence.v1':
  if data.get('gdsSha256')!=gds['sha256'] or data.get('lefSha256')!=lef['sha256'] or data.get('topcell')!=master['top']:raise ValueError('LEF evidence source mismatch')
  proof=master['frameProvenance']; ar=json.loads(Path(checked(proof['request'])).read_text()); ex=json.loads(Path(checked(proof['execution'])).read_text()); pins=json.loads(Path(checked(proof['bindings'])).read_text())
  if data.get('requestSha256')!=proof['request']['sha256'] or ar.get('gds')!=gds['path'] or ar.get('lef')!=lef['path'] or ar.get('evidence')!=evidence['path'] or ar.get('subckt')!=master['top']:raise ValueError('frame producer request mismatch')
  if ex.get('exitCode')!=0 or ex.get('argv')!=pins.get('argv') or 'request='+proof['request']['path'] not in ex.get('argv',[]):raise ValueError('frame producer execution mismatch')
  if pins.get('bindings',{}).get(proof['request']['path'])!=proof['request']['sha256'] or data.get('writerSha256') not in pins.get('bindings',{}).values():raise ValueError('frame producer bindings mismatch')
  box=data['boundaryDbu'];dbu=Decimal(data['dbuUm']);offset=[Decimal(box[0])*dbu*1000,Decimal(box[1])*dbu*1000]
 elif schema=='acg.gds.source-frame.evidence.v1':
  if data.get('normalizedGdsSha256')!=gds['sha256'] or data.get('inputs',{}).get('lef')!=lef or data.get('topcell')!=master['top'] or data.get('inverseSignatureExact') is not True:raise ValueError('normalized source evidence mismatch')
  if not data.get('mappedUnions') or any(v.get('exact') is not True for v in data['mappedUnions'].values()):raise ValueError('missing frame union proof')
  offset=[Decimal(0),Decimal(0)]
 else:raise ValueError('unsupported source-frame evidence')
 if any(v!=v.to_integral_value() for v in offset):raise ValueError('fractional nanometre source frame unsupported')
 return [int(v) for v in offset]
def run(path,expected_sha):
 if sha(path)!=expected_sha:raise ValueError('request mismatch')
 q=json.loads(Path(path).read_text())
 if q.get('schema')!='acg.postfill-gds-merge-saved-ap-request.v1' or q.get('eligibleForFlow') is not False or q.get('exportProtocol')!='acg.saved-ap-fill.v1':raise ValueError('invalid request')
 for r in [q['exportRequest'],q['exportResult'],q['exportInvocation'],q['exportExecution'],q['exportLease'],q['frameAuditRequest'],q['technology'],q['layerMap']]+q['lefFiles']+[r for x in q['masters'].values() for r in (x['gds'],x['lef'])]+[x['frameEvidence'] for x in q['masters'].values() if 'frameEvidence' in x]+[r for x in q['masters'].values() for r in x.get('frameProvenance',{}).values()]:checked(r)
 from postfill_export_provenance_saved_ap_v1 import verify
 bound=verify(q['exportRequest'],q['exportResult'],q['exportInvocation'],q['exportExecution'],q['exportLease'])
 e=json.loads(Path(checked(q['exportResult'])).read_text())
 if bound['inputOdb']!=e['inputOdb'] or bound['def']!=e['def'] or bound['inventory']!=e['inventory']:raise ValueError('export provenance mismatch')
 if e.get('schema')!='acg.postfill-native-export-result.v1' or e.get('status')!='PASS' or e.get('eligibleForFlow') is not False:raise ValueError('invalid native export')
 inv=json.loads(Path(checked(e['inventory'])).read_text());route=checked(e['def']);checked(e['inputOdb'])
 counts=check_inventory(inv,q['masters'])
 # Execute the authenticated geometry audit inside this very KLayout process.
 import postfill_source_frame_audit_saved_ap_v1 as frame_audit
 import postfill_merge_frame_binding_saved_ap_v1 as frame_binding
 bindings=json.loads(Path(checked(q['exportRequest'])).read_text())['bindings']
 for module in (frame_audit,frame_binding):
  source=str(Path(module.__file__).resolve())
  if bindings.get(source)!=sha(source):raise ValueError('unbound frame audit source')
 audit_request=json.loads(Path(checked(q['frameAuditRequest'])).read_text())
 frame_audit.run(q['frameAuditRequest']['path'],q['frameAuditRequest']['sha256'])
 audit_path=Path(audit_request['output']);audit_result=json.loads(audit_path.read_text())
 frames=frame_binding.validate(q,audit_request,audit_result,bound['inventory'])
 if any(m['lef'] not in q['lefFiles'] for m in q['masters'].values()):raise ValueError('master LEF outside bound set')
 audit_ref={'path':str(audit_path),'sha256':sha(audit_path)}
 tech=pya.Technology();tech.load(checked(q['technology']));opts=tech.load_layout_options;config=opts.lefdef_config;config.lef_files=[checked(r) for r in q['lefFiles']];config.produce_blockages=False;opts.lefdef_config=config
 imported=pya.Layout();imported.read(route,opts);rt=imported.cell(inv['top'])
 if rt is None or abs(imported.dbu-.001)>1e-15:raise ValueError('DEF top/grid mismatch')
 actual=Counter((i.cell.name,i.trans.to_s()) for i in rt.each_inst() if i.cell.name in counts)
 wanted=Counter((x[1],pya.Trans(x[2][0],x[2][1]).to_s()) for x in inv['instances'])
 if actual!=wanted:raise ValueError('DEF/ODB instance transforms differ')
 for i in rt.each_inst():
  if i.cell.name not in counts and not i.cell.name.startswith('VIA_') and not i.cell.name.endswith('_DEF_FILL'):raise ValueError('unclassified DEF instance '+i.cell.name)
 for name in counts:
  c=imported.cell(name)
  if c is None:raise ValueError('missing abstract master')
  c.clear()
 fine=pya.Layout();fine.dbu=.00025;top=fine.create_cell(inv['top']);append(imported,rt,fine,top,pya.ICplxTrans(4,0,False,0,0));expected=phys(fine,top)
 sources={}
 for name,r in q['masters'].items():
  source=pya.Layout();source.read(checked(r['gds']));cell=source.cell(r['top'])
  factor=round(source.dbu/.00025)
  if cell is None or factor<1 or abs(source.dbu-factor*.00025)>1e-15:raise ValueError('source master/grid unsupported '+name)
  sources[name]=(source,cell,phys(source,cell),factor)
 for inst in inv['instances']:
  _,name,loc,_,_,_=inst;source,cell,regions,factor=sources[name];origin=inv['masterOrigins'][name];frame=frames[name];x=(loc[0]-origin[0]-frame[0])*4;y=(loc[1]-origin[1]-frame[1])*4
  transform=pya.ICplxTrans(factor,0,False,x,y);append(source,cell,fine,top,transform)
  for key,region in regions.items():expected[key]=expected.get(key,pya.Region())+region.transformed(transform)
 labels=texts(fine,top);output=Path(q['outputDir'])
 if not output.is_absolute() or output.exists():raise ValueError('fresh absolute output required')
 output.mkdir(mode=0o700);target=output/'candidate.gds';fine.write(str(target))
 actual_layout=pya.Layout();actual_layout.read(str(target));actual_top=actual_layout.cell(inv['top'])
 if actual_top is None or abs(actual_layout.dbu-.00025)>1e-15 or texts(actual_layout,actual_top)!=labels:raise ValueError('serialized text/top mismatch')
 observed=phys(actual_layout,actual_top)
 for key in set(expected)|set(observed):
  if not (expected.get(key,pya.Region())^observed.get(key,pya.Region())).is_empty():raise ValueError('serialized geometry mismatch '+str(key))
 layer_map=json.loads(Path(checked(q['layerMap'])).read_text())
 layers={x['lef']:tuple(x['drawing']) for x in layer_map['routing']}
 layers.update({x['lef']:tuple(x['cut']) for x in layer_map['connectivity']})
 pg_counts=Counter();body_counts=Counter()
 for instance,pin,typ,net,layer,box in inv['typedPgShapes']:
  if (typ,net) not in (('POWER','VDD'),('GROUND','VSS')):raise ValueError('wrong typed PG ownership')
  if layer in ('nwell','pwell'):
   body_counts[layer]+=1;continue
  if layer not in layers:raise ValueError('unsupported typed PG layer '+layer)
  rect=pya.Region(pya.Box(*(v*4 for v in box)))
  if not (rect-observed.get(layers[layer],pya.Region())).is_empty():raise ValueError('typed PG shape missing from GDS '+instance+'/'+pin+'/'+layer)
  pg_counts[typ]+=1
 if not pg_counts['POWER'] or not pg_counts['GROUND']:raise ValueError('both typed PG metal classes required')
 for r in [q['exportRequest'],q['exportResult'],q['exportInvocation'],q['exportExecution'],q['exportLease'],q['frameAuditRequest'],q['technology'],q['layerMap']]+q['lefFiles']+[r for x in q['masters'].values() for r in (x['gds'],x['lef'])]+[x['frameEvidence'] for x in q['masters'].values() if 'frameEvidence' in x]+[r for x in q['masters'].values() for r in x.get('frameProvenance',{}).values()]:checked(r)
 checked(e['inventory']);checked(e['def']);checked(e['inputOdb']);checked(audit_ref)
 if sha(path)!=expected_sha:raise ValueError('request changed')
 result={'schema':'acg.postfill-gds-merge-result.v1','status':'PASS','eligibleForFlow':False,'requestSha256':expected_sha,'frameAudit':audit_ref,'inputOdb':e['inputOdb'],'exportResult':q['exportResult'],'candidate':ref(target),'masterCounts':counts,'physicalLayerCount':len(expected),'typedPgShapeCounts':dict(pg_counts),'bodyMetadataExcludedCounts':dict(body_counts),'limitations':['no flow authorization; native provenance, source-frame proof, DRC/LVS and PG remain separate']}
 (output/'result.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
if __name__=='__main__':run(request,request_sha256)
