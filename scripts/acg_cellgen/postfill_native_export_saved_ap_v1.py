"""Export a bound post-fill ODB and its actual inventory, for later GDS merge.

This is a non-authorizing native primitive, not a routed-chip or PG proof.
Run with ACG_POSTFILL_EXPORT_REQUEST and ACG_POSTFILL_EXPORT_SHA256.
"""
import collections,hashlib,json,os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from checked_tcl_eval_v1 import evaluate as tcl
import physical_fill_provenance_saved_ap_v1 as fill_proof

def sha(path):
 h=hashlib.sha256()
 with open(path,'rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def ref(path):return {'path':str(path),'sha256':sha(path)}
def snapshot(block):
 instances=[];counts=collections.Counter();terms=[];master_origins={}
 for i in block.getInsts():
  master=i.getMaster();m=master.getName();counts[m]+=1
  origin=list(master.getOrigin())
  if m in master_origins and master_origins[m]!=origin:raise ValueError('ambiguous master origin')
  master_origins[m]=origin
  box=i.getBBox()
  instances.append([i.getName(),m,list(i.getLocation()),str(i.getOrient()),str(i.getPlacementStatus()),[box.xMin(),box.yMin(),box.xMax(),box.yMax()]])
  for t in i.getITerms():
   n=t.getNet();terms.append([i.getName(),t.getMTerm().getName(),str(t.getMTerm().getSigType()),n.getName() if n else None])
 if not instances or not terms:raise ValueError('empty final instance or ITerm inventory')
 if any(x[4] not in ('PLACED','LOCKED','FIRM','COVER') for x in instances):raise ValueError('unplaced final instance')
 ports=[]
 for t in block.getBTerms():
  n=t.getNet();boxes=[]
  for p in t.getBPins():
   for b in p.getBoxes():
    l=b.getTechLayer()
    if l is None:raise ValueError('unsupported final BPin geometry')
    boxes.append([l.getName(),b.xMin(),b.yMin(),b.xMax(),b.yMax()])
  ports.append([t.getName(),str(t.getSigType()),n.getName() if n else None,sorted(boxes)])
 return {'dbuPerMicron':block.getDbUnitsPerMicron(),'top':block.getName(),'instances':sorted(instances),'masterCounts':dict(sorted(counts.items())),'masterOrigins':dict(sorted(master_origins.items())),'iterms':sorted(terms,key=lambda x:(x[0],x[1])),'bterms':sorted(ports)}

def typed_pg_shapes(block,odb):
 shapes=[];seen=set()
 for inst in block.getInsts():
  if str(inst.getOrient())!='R0':raise ValueError('unsupported typed PG orientation')
  transform=inst.getTransform()
  for it in inst.getITerms():
   term=it.getMTerm();typ=str(term.getSigType())
   if typ not in ('POWER','GROUND'):continue
   net=it.getNet();expected='VDD' if typ=='POWER' else 'VSS'
   if net is None or net.getName()!=expected or str(net.getSigType())!=typ:raise ValueError('unbound/wrong typed PG')
   seen.add(typ)
   for pin in term.getMPins():
    for box in pin.getGeometry():
     layer=box.getTechLayer()
     if layer is None:raise ValueError('unclassified typed PG geometry')
     a=odb.Point(box.xMin(),box.yMin());b=odb.Point(box.xMax(),box.yMax());transform.apply(a);transform.apply(b)
     shapes.append([inst.getName(),term.getName(),typ,expected,layer.getName(),[a.getX(),a.getY(),b.getX(),b.getY()]])
 if seen!={'POWER','GROUND'} or not shapes:raise ValueError('typed PG geometry incomplete')
 return sorted(shapes)
def run(request_path,request_sha):
 if sha(request_path)!=request_sha:raise ValueError('request hash mismatch')
 q=json.loads(Path(request_path).read_text())
 if q.get('schema')!='acg.postfill-native-export-request.v2' or q.get('eligibleForFlow') is not False:raise ValueError('invalid request')
 if q.get('branch') not in ('reference','treatment'):raise ValueError('invalid branch')
 for p,h in q['bindings'].items():
  if not Path(p).is_absolute() or sha(p)!=h:raise ValueError('binding mismatch '+p)
 proof=fill_proof.verify(**q['fillEvidence'])
 if proof['candidate']['path']!=q['inputOdb']:raise ValueError('export input not authenticated fill')
 inp=Path(q['inputOdb']);out=Path(q['outputDir'])
 if not inp.is_absolute() or q['bindings'].get(str(inp))!=sha(inp) or q['bindings'].get(str(Path(__file__).resolve()))!=sha(__file__):raise ValueError('missing input/source binding')
 if not out.is_absolute() or out.exists():raise ValueError('fresh absolute output directory required')
 from openroad import Tech,Design
 import odb
 tech=Tech();d=Design(tech);tcl(d,'read_db {'+str(inp)+'}');a=snapshot(d.getBlock());a['typedPgShapes']=typed_pg_shapes(d.getBlock(),odb)
 out.mkdir(mode=0o700);dest=out/'final.def';tcl(d,'write_def {'+str(dest)+'}')
 if not dest.is_file() or not dest.stat().st_size:raise ValueError('DEF export missing')
 b=snapshot(d.getBlock());b['typedPgShapes']=typed_pg_shapes(d.getBlock(),odb)
 if a!=b:raise ValueError('export changed database inventory')
 inv=out/'inventory.json';inv.write_text(json.dumps(a,sort_keys=True,separators=(',',':'))+'\n')
 for p,h in q['bindings'].items():
  if sha(p)!=h:raise ValueError('post-binding mismatch '+p)
 if sha(request_path)!=request_sha:raise ValueError('request changed')
 (out/'result.json').write_text(json.dumps({'schema':'acg.postfill-native-export-result.v1','status':'PASS','eligibleForFlow':False,'requestSha256':request_sha,'branch':q['branch'],'inputOdb':ref(inp),'def':ref(dest),'inventory':ref(inv),'limitations':['export only; final route lineage, PG, DRC and GDS closure remain unverified']},indent=2)+'\n')
if __name__=='__main__':run(os.environ['ACG_POSTFILL_EXPORT_REQUEST'],os.environ['ACG_POSTFILL_EXPORT_SHA256'])
