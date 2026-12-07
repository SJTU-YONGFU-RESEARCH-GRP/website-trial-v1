"""Read-only exact GDS-vs-actual-LEF frame audit; KLayout Python macro.

Input inventory must itself come from authenticated native export. This audit
checks typed PG conductor coverage and the full boundary marker, not OBS, DRC,
substrate connectivity or chip qualification.
"""
import hashlib,json,sys,re
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import pya
from postfill_source_frame_geometry_v1 import master_observations,exact_straight_path_box

def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for chunk in iter(lambda:f.read(1048576),b''):h.update(chunk)
 return h.hexdigest()
def checked(ref):
 if set(ref)!={'path','sha256'} or not Path(ref['path']).is_absolute() or sha(ref['path'])!=ref['sha256']:raise ValueError('bad input reference')
 return ref['path']
def region(layout,cell,pair):
 li=layout.find_layer(*pair)
 if li is None or li < 0:return pya.Region()
 it=cell.begin_shapes_rec(li);it.shape_flags=pya.Shapes.SPaths
 paths=[]
 while not it.at_end():
  if cell.child_instances()!=0:raise ValueError('hierarchical PATH expansion unsupported')
  path=it.shape().path
  points=[(p.x,p.y) for p in path.each_point()]
  paths.append(exact_straight_path_box(path.width,points,path.bgn_ext,path.end_ext,path.round))
  it.next()
 it=cell.begin_shapes_rec(li);it.shape_flags=pya.Shapes.SBoxes|pya.Shapes.SPolygons
 result=pya.Region(it)
 for box in paths:result.insert(pya.Box(*box))
 return result

def ref(p):return {'path':str(p),'sha256':sha(p)}
def partition(actual,legacy,new):
 if set(legacy)&set(new) or set(legacy)|set(new)!=set(actual):raise ValueError('legacy/new proof partition mismatch')

def selected_sources(branch,plan,mapping,filler,load):
 if branch not in ('reference','treatment') or branch not in plan['value']['branches'] or branch not in mapping['gdsSources'] or branch not in filler['branches'] or filler['plan']!=plan['reference']:raise ValueError('unbound branch or filler policy')
 b=plan['value']['branches'][branch]
 lefs=b['lefs']+b['additionalLefs']+[b['tapLef']]
 gds=list(mapping['gdsSources'][branch])
 if b.get('tapGds'):gds.append(b['tapGds'])
 for entry in filler['branches'][branch].values():
  lefs.append(entry['lef']);gds.append(entry['gds'])
 return lefs,gds

def unique_lef_owners(names,lefs,load):
 owners={name:[] for name in names};seen=set()
 for item in lefs:
  key=(item['path'],item['sha256'])
  if key in seen:continue
  seen.add(key)
  text=re.sub(r'#[^\n]*','',Path(load(item)).read_text())
  definitions=re.findall(r'(?m)^\s*MACRO\s+(\S+)\s*$',text)
  if len(definitions)!=len(set(definitions)):raise ValueError('duplicate macro definition in selected LEF')
  for name in names:
   if name in definitions:owners[name].append(item)
 return owners

def authorize_sources(masters,branch,plan,mapping,filler,load,legacy=()):
 lefs,gds=selected_sources(branch,plan,mapping,filler,load)
 owners=unique_lef_owners(masters,lefs,load)
 for name,m in masters.items():
  if owners[name]!=[m['lef']]:raise ValueError('actual master has missing or ambiguous selected LEF '+name)
  if name not in legacy and m['gds'] not in gds:raise ValueError('source not selected by authenticated branch: '+name)
  if name in filler['branches'][branch] and (m['gds']!=filler['branches'][branch][name]['gds'] or m['lef']!=filler['branches'][branch][name]['lef']):raise ValueError('filler source mismatch '+name)

def normalized_metadata(name,m,e,r,b):
 from decimal import Decimal
 inputs=e.get('inputs',{})
 if (name!='research_buf_2inv_v1' or m['top']!=name or m['sourceFrameNm']!=[0,0]
     or e.get('schemaVersion')!='acg.gds.source-frame.evidence.v1'
     or r.get('schemaVersion')!='acg.gds.source-frame.request.v1'
     or e.get('topcell')!=name or b.get('topcell')!=name
     or e.get('normalizedGdsSha256')!=m['gds']['sha256']
     or inputs.get('lef')!=m['lef'] or e.get('requestSha256')!=m['normalizationRequest']['sha256']
     or r.get('outputGds')!=m['gds']['path'] or r.get('evidence')!=m['frameEvidence']['path']
     or any(inputs.get(k)!=r.get(k) for k in ('sourceGds','compositeBoundary','lef','lefEvidence','layerMap'))
     or b.get('schemaVersion')!='acg.lef.composite-boundary.v1'
     or b.get('sourceGdsSha256')!=inputs.get('sourceGds',{}).get('sha256')
     or e.get('sourceGdsSha256')!=inputs.get('sourceGds',{}).get('sha256')
     or e.get('sourceOriginDbu')!=b.get('sourceOriginDbu') or e.get('sizeDbu')!=b.get('sizeDbu')
     or Decimal(e['dbuUm'])!=Decimal(b['dbuUm'])):raise ValueError('normalized source association mismatch')
 origin=b['sourceOriginDbu'];size=b['sizeDbu']
 if len(origin)!=2 or any(type(x)!=int for x in origin) or len(size)!=2 or any(type(x)!=int or x<=0 for x in size):raise ValueError('invalid normalization frame')
 return origin

def cell_signature(layout,cell):
 from gds_source_frame import properties
 layers=[]
 for index in layout.layer_indexes():
  shapes=sorted((s.to_s(),properties(s)) for s in cell.shapes(index).each())
  if shapes:
   info=layout.get_info(index);layers.append((info.layer,info.datatype,shapes))
 return (cell.name,properties(cell),sorted(layers))

def verify_normalized(name,m,plan,observed,load):
 # The admin-selected catalog binds the prior bundle. Recompute exact source
 # identity inside both prior and selected bundles; membership alone is insufficient.
 from gds_source_frame import signature,lef_geometry,layer_regions
 from decimal import Decimal
 e=json.loads(Path(load(m['frameEvidence'])).read_text());r=json.loads(Path(load(m['normalizationRequest'])).read_text())
 for item in e['inputs'].values():load(item)
 b=json.loads(Path(load(e['inputs']['compositeBoundary'])).read_text());origin=normalized_metadata(name,m,e,r,b)
 catalog=json.loads(Path(load(plan['commonSupportCatalog'])).read_text())
 receipt=json.loads(Path(load(m['assemblyReceipt'])).read_text())
 rr=receipt['refs']
 if (catalog.get('schema')!='acg.selected-support-catalog.v1' or receipt.get('schemaVersion')!='acg.common-gds-buf-addition.receipt.v1'
     or receipt.get('commonBundleBothBranches')!=catalog.get('priorBundle')
     or rr.get('source-frame/evidence.json')!=m['frameEvidence'] or rr.get('source-frame/request.json')!=m['normalizationRequest']
     or rr.get('source-frame/normalized.gds')!=m['gds']):raise ValueError('normalization not bound to selected assembly lineage')
 source=pya.Layout();source.read(load(e['inputs']['sourceGds']))
 normalized=pya.Layout();normalized.read(load(m['gds']))
 for layout in (source,normalized):
  if layout.cells()!=1 or layout.cell(name) is None or layout.cell(name).child_instances()!=0 or Decimal(str(layout.dbu))!=Decimal(e['dbuUm']):raise ValueError('one flat normalized master and exact DBU required')
 before=signature(normalized)
 normalized.cell(name).transform(pya.Trans(*origin))
 if signature(normalized)!=signature(source):raise ValueError('inverse normalization changed geometry/text/properties')
 normalized.cell(name).transform(pya.Trans(-origin[0],-origin[1]))
 if signature(normalized)!=before:raise ValueError('normalization round-trip differs')
 for bundle in (catalog['priorBundle'],plan['commonGds']):
  layout=pya.Layout();layout.read(load(bundle));cell=layout.cell(name)
  if cell is None or cell.child_instances()!=0 or layout.dbu!=normalized.dbu:raise ValueError('selected normalized master absent or nonflat')
  # Compare exact all-layer cell records, including all text and properties.
  selected=cell_signature(layout,cell)
  if selected!=before['cells'][0]:raise ValueError('selected bundle normalized master differs')
 producer=json.loads(Path(load(e['inputs']['lefEvidence'])).read_text());lm=json.loads(Path(load(e['inputs']['layerMap'])).read_text())
 if producer.get('gdsSha256')!=e['inputs']['sourceGds']['sha256'] or producer.get('lefSha256')!=m['lef']['sha256'] or producer.get('topcell')!=name:raise ValueError('LEF producer identity mismatch')
 pairs={x['lef']:x.get('drawing',x.get('cut')) for x in lm['routing']+lm['connectivity']}
 actual,_=lef_geometry(Path(load(m['lef'])).read_text(),name,producer['pinDirections'],pairs,Decimal(e['dbuUm']),b['sizeDbu'])
 original=layer_regions(source,source.cell(name),pairs)
 for layer,reg in original.items():
  if not (reg.transformed(pya.Trans(-origin[0],-origin[1]))^actual[layer]).is_empty():raise ValueError('normalized LEF/source union mismatch '+layer)
 target=observed['boundary'];size=[Decimal(v)*Decimal(e['dbuUm'])*4000 for v in b['sizeDbu']]
 if any(v!=v.to_integral_value() for v in size) or list(target)!=[0,0,int(size[0]),int(size[1])]:raise ValueError('normalized actual boundary mismatch')
 counts={'POWER':0,'GROUND':0};body={}
 factor=round(normalized.dbu/.00025)
 if factor<1 or abs(normalized.dbu-factor*.00025)>1e-15:raise ValueError('unsupported normalized DBU')
 for pin,typ,net,layer,box in observed['pins']:
  if layer in ('nwell','pwell'):body[layer]=body.get(layer,0)+1;continue
  if layer not in pairs:raise ValueError('unsupported normalized PG layer')
  conductor=region(normalized,normalized.cell(name),pairs[layer]).transformed(pya.ICplxTrans(factor,0,False,0,0))
  if not (pya.Region(pya.Box(*box))-conductor).is_empty():raise ValueError('missing normalized PG conductor '+pin+'/'+layer)
  counts[typ]+=1
 if not all(counts.values()):raise ValueError('missing normalized PG conductor classes')
 return {'typedPgShapeCounts':counts,'excludedBodyMetadataCounts':body,'kind':'normalized-inverse-exact-v1','gds':m['gds'],'lef':m['lef'],'frameEvidence':m['frameEvidence'],'normalizationRequest':m['normalizationRequest'],'assemblyReceipt':m['assemblyReceipt'],'sourceGds':e['inputs']['sourceGds'],'sourceOriginDbu':origin,'boundaryQuarterNm':list(target),'allShapesTextPropertiesExact':True}

def export_verifier(q):
 # Protocol is chosen by the pinned request, never by a caller-supplied module.
 if q.get('eligibleForFlow') is not False:raise ValueError('wrong request')
 if q.get('schema')=='acg.postfill-source-frame-audit-request.v1' and 'exportProtocol' not in q:
  import postfill_export_provenance_v8 as provenance
  return provenance,'acg.postfill-source-frame-audit-result.v1'
 if q.get('schema')=='acg.postfill-source-frame-audit-request.v2' and q.get('exportProtocol')=='acg.saved-ap-fill.v1':
  import postfill_export_provenance_saved_ap_v1 as provenance
  return provenance,'acg.postfill-source-frame-audit-result.v2'
 raise ValueError('unsupported frame export protocol')

def verify_export_lineage(q,export,fill):
 if export.get('branch') not in ('reference','treatment') or fill.get('branch')!=export['branch']:raise ValueError('cross-branch fill')
 if q.get('schema')=='acg.postfill-source-frame-audit-request.v2':
  if (q.get('exportProtocol')!='acg.saved-ap-fill.v1' or export.get('schema')!='acg.postfill-native-export-request.v2'
      or export.get('fillProtocol')!='acg.saved-ap-fill.v1' or fill.get('detailProtocol')!='acg.saved-ap-detail.v1'):
   raise ValueError('saved-AP export/fill protocol mismatch')
 elif 'fillProtocol' in export or 'detailProtocol' in fill:raise ValueError('legacy frame cannot accept versioned saved-AP lineage')
 # The selected provenance verifier authenticates candidate, saved-AP detail,
 # baseRequest->previousRequest->splitEvidence.cts and replay equality first.
 return fill['replay']['plan']

def run(path,expected):
 if sha(path)!=expected:raise ValueError('request mismatch')
 q=json.loads(Path(path).read_text())
 loaded=[]
 def load(item):
  value=checked(item);loaded.append(dict(item));return value
 provenance,result_schema=export_verifier(q)
 verify=provenance.verify
 proof=verify(**q['exportEvidence'])
 if proof['inventory']!=q['inventory']:raise ValueError('inventory is not authenticated export')
 import physical_continuation_closure_v1 as closure
 import postfill_source_frame_geometry_v1 as geometry
 required=closure.closure([Path(__file__),Path(provenance.__file__),Path(geometry.__file__)])
 if q['sourceBindings']!=required:raise ValueError('incomplete or changed transitive source closure')
 export=json.loads(Path(load(q['exportEvidence']['request'])).read_text())
 fill=json.loads(Path(load(export['fillEvidence']['request'])).read_text())
 branch=export['branch']
 planref=verify_export_lineage(q,export,fill);plan=json.loads(Path(load(planref)).read_text())
 mapping=json.loads(Path(load(plan['sourceMapping'])).read_text())
 from physical_filler_policy_v1 import verify as verify_filler
 filler=verify_filler(fill['fillerPolicy'])
 legacy=q.get('legacyMasters',{})
 allmasters={**q['masters'],**legacy}
 authorize_sources(allmasters,branch,{'reference':planref,'value':plan},mapping,filler,load,legacy)
 inventory=json.loads(Path(load(q['inventory'])).read_text());observed=master_observations(inventory)
 partition(observed,legacy,q['masters'])
 lm=json.loads(Path(load(q['layerMap'])).read_text());layers={x['lef']:tuple(x['drawing']) for x in lm['routing']};layers.update({x['lef']:tuple(x['cut']) for x in lm['connectivity']})
 # Resolve each actual master against authenticated source files; reject ambiguity.
 _,source_refs=selected_sources(branch,{'reference':planref,'value':plan},mapping,filler,load)
 unique={(x['path'],x['sha256']):x for x in source_refs}; owners={name:[] for name in q['masters']}
 for source_ref in unique.values():
  probe=pya.Layout();probe.read(load(source_ref))
  for name in owners:
   if probe.cell(name) is not None:owners[name].append(source_ref)
 for name,m in q['masters'].items():
  if len(owners[name])!=1 or owners[name][0]!=m['gds']:raise ValueError('actual master has missing or ambiguous selected source '+name)
 results={name:verify_normalized(name,m,plan,observed[name],load) for name,m in sorted(legacy.items())}
 for name,m in sorted(q['masters'].items()):
  source=pya.Layout();source.read(load(m['gds']));load(m['lef']);cell=source.cell(m['top'])
  if cell is None or m['top']!=name:raise ValueError('source master mismatch '+name)
  factor=round(source.dbu/.00025)
  if factor<1 or abs(source.dbu-factor*.00025)>1e-15:raise ValueError('unsupported source DBU')
  frame=m['sourceFrameNm'];pair=m['boundaryLayer']
  if len(frame)!=2 or any(type(v)!=int for v in frame) or len(pair)!=2 or any(type(v)!=int or v<0 for v in pair):raise ValueError('invalid source frame/marker')
  scale=pya.ICplxTrans(factor,0,False,0,0);dx,dy=(v*4 for v in frame)
  target=observed[name]['boundary'];box=pya.Box(target[0]+dx,target[1]+dy,target[2]+dx,target[3]+dy)
  marker=region(source,cell,pair).transformed(scale)
  if not (marker ^ pya.Region(box)).is_empty():raise ValueError('exact boundary mismatch '+name)
  counts={'POWER':0,'GROUND':0};body={}
  for pin,typ,net,layer,r in observed[name]['pins']:
   if layer in ('nwell','pwell'):body[layer]=body.get(layer,0)+1;continue
   if layer not in layers:raise ValueError('unsupported terminal layer '+layer)
   conductor=region(source,cell,layers[layer]).transformed(scale)
   actual=pya.Region(pya.Box(r[0]+dx,r[1]+dy,r[2]+dx,r[3]+dy))
   if not (actual-conductor).is_empty():raise ValueError('missing conductor '+name+'/'+pin+'/'+layer)
   counts[typ]+=1
  if not all(counts.values()):raise ValueError('missing both PG conductor classes')
  results[name]={'gds':m['gds'],'lef':m['lef'],'top':m['top'],'sourceFrameNm':frame,'boundaryLayer':pair,'boundaryQuarterNm':list(target),'typedPgShapeCounts':counts,'excludedBodyMetadataCounts':body}
  load(m['gds']);load(m['lef'])
 load(q['inventory']);load(q['layerMap'])
 if closure.closure([Path(__file__),Path(provenance.__file__),Path(geometry.__file__)])!=q['sourceBindings']:raise ValueError('source closure changed')
 if verify(**q['exportEvidence'])['inventory']!=q['inventory']:raise ValueError('export changed')
 for item in loaded:checked(item)
 if sha(path)!=expected:raise ValueError('request changed')
 out=Path(q['output'])
 if not out.is_absolute() or out.exists():raise ValueError('fresh output required')
 result={'schema':result_schema,'status':'PASS','request':ref(path),'inventory':q['inventory'],'masters':results,'eligibleForFlow':False,'limitations':['typed PG and boundary only; no OBS, body connectivity, DRC or final PG qualification']}
 if result_schema=='acg.postfill-source-frame-audit-result.v2':result['exportProtocol']=q['exportProtocol']
 out.write_text(json.dumps(result,sort_keys=True,indent=2)+'\n')
if __name__=='__main__':run(request,request_sha256)
