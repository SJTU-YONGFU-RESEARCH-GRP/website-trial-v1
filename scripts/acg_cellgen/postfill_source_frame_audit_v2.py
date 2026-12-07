"""Read-only exact GDS-vs-actual-LEF frame audit; KLayout Python macro.

Input inventory must itself come from authenticated native export. This audit
checks typed PG conductor coverage and the full boundary marker, not OBS, DRC,
substrate connectivity or chip qualification.
"""
import hashlib,json,sys,re
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import pya
from postfill_source_frame_geometry_v1 import master_observations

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
 if not it.at_end():raise ValueError('PATH requires exact fine-grid expansion before audit')
 it=cell.begin_shapes_rec(li);it.shape_flags=pya.Shapes.SBoxes|pya.Shapes.SPolygons
 return pya.Region(it)
def ref(p):return {'path':str(p),'sha256':sha(p)}
def partition(actual,legacy,new):
 a,l,n=set(actual),set(legacy),set(new)
 if l & n or l | n != a:raise ValueError('legacy/new proof partition mismatch')
 return True

def unique_lef_owners(names,lefs,load):
 owners={name:[] for name in names}
 seen=set()
 for item in lefs:
  k=(item['path'],item['sha256'])
  if k in seen:continue
  seen.add(k); text=Path(load(item)).read_text()
  for name in names:
   if re.search(r'(?m)^\s*MACRO\s+'+re.escape(name)+r'\s*$',text):owners[name].append(item)
 return owners

def authorize_sources(masters,branch,plan,mapping,filler,load):
 if branch not in ('reference','treatment') or branch not in plan['value']['branches'] or branch not in mapping['gdsSources'] or branch not in filler['branches'] or filler['plan']!=plan['reference']:raise ValueError('unbound branch or filler policy')
 b=plan['value']['branches'][branch]
 lefs=b['lefs']+b['additionalLefs']+[b['tapLef']]
 gds=mapping['gdsSources'][branch]+[b['tapGds']]
 for entry in filler['branches'][branch].values():
  lefs.append(entry['lef']);gds.append(entry['gds'])
 def key(r):return (r['path'],r['sha256'])
 lefset={key(r) for r in lefs};gdsset={key(r) for r in gds}
 owners=unique_lef_owners(masters,lefs,load)
 for name,m in masters.items():
  if len(owners[name])!=1 or owners[name][0]!=m['lef']:raise ValueError('actual master has missing or ambiguous selected LEF '+name)
  if key(m['lef']) not in lefset or key(m['gds']) not in gdsset:raise ValueError('source not selected by authenticated branch: '+name)
  text=Path(load(m['lef'])).read_text()
  if not re.search(r'(?m)^\s*MACRO\s+'+re.escape(name)+r'\s*$',text):raise ValueError('selected LEF lacks actual macro '+name)
  if name in filler['branches'][branch] and (m['gds']!=filler['branches'][branch][name]['gds'] or m['lef']!=filler['branches'][branch][name]['lef']):raise ValueError('filler source mismatch '+name)

def run(path,expected):
 if sha(path)!=expected:raise ValueError('request mismatch')
 q=json.loads(Path(path).read_text())
 if q.get('schema')!='acg.postfill-source-frame-audit-request.v1' or q.get('eligibleForFlow') is not False:raise ValueError('wrong request')
 from postfill_export_provenance_v8 import verify
 proof=verify(**q['exportEvidence'])
 if proof['inventory']!=q['inventory']:raise ValueError('inventory is not authenticated export')
 import physical_continuation_closure_v1 as closure
 import postfill_export_provenance_v8 as provenance
 import postfill_source_frame_geometry_v1 as geometry
 required=closure.closure([Path(__file__),Path(provenance.__file__),Path(geometry.__file__)])
 if q['sourceBindings']!=required:raise ValueError('incomplete or changed transitive source closure')
 export=json.loads(Path(checked(q['exportEvidence']['request'])).read_text())
 fill=json.loads(Path(checked(export['fillEvidence']['request'])).read_text())
 branch=export['branch']
 if fill['branch']!=branch:raise ValueError('cross-branch fill')
 planref=fill['replay']['plan'];plan=json.loads(Path(checked(planref)).read_text())
 mapping=json.loads(Path(checked(plan['sourceMapping'])).read_text())
 from physical_filler_policy_v1 import verify as verify_filler
 filler=verify_filler(fill['fillerPolicy'])
 authorize_sources(q['masters'],branch,{'reference':planref,'value':plan},mapping,filler,checked)
 inventory=json.loads(Path(checked(q['inventory'])).read_text());observed=master_observations(inventory)
 if set(observed)!=set(q['masters']):raise ValueError('actual master closure mismatch')
 lm=json.loads(Path(checked(q['layerMap'])).read_text());layers={x['lef']:tuple(x['drawing']) for x in lm['routing']};layers.update({x['lef']:tuple(x['cut']) for x in lm['connectivity']})
 # Resolve each actual master against authenticated source files; reject ambiguity.
 source_refs=mapping['gdsSources'][branch]+[plan['branches'][branch]['tapGds']]+[e['gds'] for e in filler['branches'][branch].values()]
 unique={(x['path'],x['sha256']):x for x in source_refs}; owners={name:[] for name in q['masters']}
 for source_ref in unique.values():
  probe=pya.Layout();probe.read(checked(source_ref))
  for name in owners:
   if probe.cell(name) is not None:owners[name].append(source_ref)
 for name,m in q['masters'].items():
  if len(owners[name])!=1 or owners[name][0]!=m['gds']:raise ValueError('actual master has missing or ambiguous selected source '+name)
 results={}
 for name,m in sorted(q['masters'].items()):
  source=pya.Layout();source.read(checked(m['gds']));checked(m['lef']);cell=source.cell(m['top'])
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
  checked(m['gds']);checked(m['lef'])
 checked(q['inventory']);checked(q['layerMap'])
 if closure.closure([Path(__file__),Path(provenance.__file__),Path(geometry.__file__)])!=q['sourceBindings']:raise ValueError('source closure changed')
 if verify(**q['exportEvidence'])['inventory']!=q['inventory']:raise ValueError('export changed')
 if sha(path)!=expected:raise ValueError('request changed')
 out=Path(q['output'])
 if not out.is_absolute() or out.exists():raise ValueError('fresh output required')
 out.write_text(json.dumps({'schema':'acg.postfill-source-frame-audit-result.v1','status':'PASS','request':ref(path),'inventory':q['inventory'],'masters':results,'eligibleForFlow':False,'limitations':['typed PG and boundary only; no OBS, body connectivity, DRC or final PG qualification']},sort_keys=True,indent=2)+'\n')
if __name__=='__main__':run(request,request_sha256)
