"""Source-bound experimental post-CTS PG reconnect; not flow authorization.

OpenROAD Python entry: ACG_RECONNECT_REQUEST / ACG_RECONNECT_REQUEST_SHA256.
This deliberately rejects pre-existing wires, block obstructions and special
wire geometry until exact immutable comparison of those forms is implemented.
"""
import hashlib,json,os,re
from pathlib import Path
from paired_split_pdn_handoff_v6 import sha,validate_reconnect,validate_lineage
from checked_tcl_eval_v1 import evaluate as tcl

def canonical(x):return json.dumps(x,sort_keys=True,separators=(',',':'))
def digest(x):return hashlib.sha256(canonical(x).encode()).hexdigest()
def coords(r):return [r.xMin(),r.yMin(),r.xMax(),r.yMax()]
def ref(p):return {'path':str(p),'sha256':sha(p)}

def capture(block,odb_ref):
 if list(block.getObstructions()):raise ValueError('block obstructions unsupported by reconnect capture')
 for method in ('getBlockages','getFills','getRegions'):
  if not hasattr(block,method):raise ValueError('unavailable physical inventory API '+method)
  if list(getattr(block,method)()):raise ValueError('unsupported nonempty physical class '+method)
 placements=[];terms=[];masters={};bt=[];nets=[];actual_types=[]
 for n in block.getNets():
  if n.getWire() is not None or list(n.getSWires()):raise ValueError('existing routing unsupported by reconnect capture')
  nets.append([n.getName(),str(n.getSigType()),bool(n.isSpecial())])
 for inst in block.getInsts():
  m=inst.getMaster();name=m.getName();bbox=inst.getBBox();loc=inst.getLocation()
  placements.append([inst.getName(),name,list(loc),str(inst.getOrient()),str(inst.getPlacementStatus()),coords(bbox)])
  if name not in masters:
   pins=[]
   for mt in m.getMTerms():
    shapes=[]
    for pin in mt.getMPins():
     for b in pin.getGeometry():
      l=b.getTechLayer()
      if not l:raise ValueError('pin geometry missing layer')
      shapes.append([l.getName(),coords(b)])
    pins.append([mt.getName(),str(mt.getSigType()),sorted(shapes)])
   obs=[]
   for b in m.getObstructions():
    l=b.getTechLayer()
    if not l:raise ValueError('obstruction missing layer')
    obs.append([l.getName(),coords(b)])
   masters[name]={'origin':list(m.getOrigin()),'pins':sorted(pins),'obstructions':sorted(obs)}
  for it in inst.getITerms():
   mt=it.getMTerm();typ=str(mt.getSigType());net=it.getNet()
   actual_types.append([inst.getName(),mt.getName(),typ])
   terms.append({'instance':inst.getName(),'pin':mt.getName(),'type':typ if typ in ('POWER','GROUND') else 'OTHER','net':net.getName() if net else None,'netType':str(net.getSigType()) if net else None,'special':bool(net.isSpecial()) if net else False})
 for t in block.getBTerms():
  n=t.getNet();boxes=[]
  for pin in t.getBPins():
   for b in pin.getBoxes():
    l=b.getTechLayer()
    if not l:raise ValueError('BPin missing layer')
    boxes.append([l.getName(),coords(b)])
  bt.append([t.getName(),str(t.getSigType()),n.getName() if n else None,sorted(boxes)])
 if not placements or not terms:raise ValueError('empty database')
 # Supply special-net status may legitimately change; names and types may not.
 rows=[]
 for row in block.getRows():
  site=row.getSite();rows.append([row.getName(),list(row.getOrigin()),str(row.getDirection()),row.getSiteCount(),row.getSpacing(),coords(row.getBBox()),site.getName(),site.getWidth(),site.getHeight(),str(row.getOrient())])
 geometry={'instances':sorted(placements),'masters':masters,'bterms':sorted(bt),'rows':sorted(rows),'die':coords(block.getDieArea()),'core':coords(block.getCoreArea())}
 signal_nets=sorted([n for n in nets if n[0] not in ('VDD','VSS')])
 return {'schema':'acg.pg-reconnect-inventory.v1','odb':odb_ref,'geometryDigest':digest(geometry),'signalNetlistDigest':digest([signal_nets,sorted(actual_types)]),'terminals':sorted(terms,key=lambda x:(x['instance'],x['pin']))}

def rules(terms):
 pins={}
 for t in terms:
  if t['type'] not in ('POWER','GROUND'):continue
  old=pins.setdefault(t['pin'],t['type'])
  if old!=t['type']:raise ValueError('ambiguous typed pin name')
  expected='VDD' if old=='POWER' else 'VSS'
  if t['net'] not in (None,expected):raise ValueError('preexisting incompatible supply')
 if set(pins.values())!={'POWER','GROUND'}:raise ValueError('incomplete typed supply names')
 return pins

def connect(design,terms):
 for name,typ in sorted(rules(terms).items()):
  pattern='^'+re.escape(name)+'$';net='VDD' if typ=='POWER' else 'VSS';flag='-power' if typ=='POWER' else '-ground'
  tcl(design,'add_global_connection -net {'+net+'} -inst_pattern {.*} -pin_pattern {'+pattern+'} '+flag)
 tcl(design,'global_connect')

def run(request_path,request_sha):
 if sha(request_path)!=request_sha:raise ValueError('request changed')
 q=json.loads(Path(request_path).read_text())
 if q.get('schema')!='acg.postcts-pg-reconnect-request.v1' or q.get('eligibleForFlow') is not False:raise ValueError('invalid request')
 for p,h in q['bindings'].items():
  if not Path(p).is_absolute() or sha(p)!=h:raise ValueError('binding mismatch '+p)
 if q['bindings'].get(q['inputOdb'])!=sha(q['inputOdb']) or q['bindings'].get(str(Path(__file__).resolve()))!=sha(__file__):raise ValueError('missing source binding')
 validate_lineage(q['ctsHandoff'],q['branch'],ref(q['inputOdb']))
 from openroad import Tech,Design
 tech=Tech();d=Design(tech);tcl(d,'read_db {'+q['inputOdb']+'}')
 out=Path(q['outputDir']);out.mkdir(parents=True,exist_ok=False)
 before=capture(d.getBlock(),ref(q['inputOdb']));connect(d,before['terminals'])
 candidate=out/'reconnected.odb';tcl(d,'write_db {'+str(candidate)+'}')
 tech2=Tech();d2=Design(tech2);tcl(d2,'read_db {'+str(candidate)+'}')
 after=capture(d2.getBlock(),ref(candidate));counts=validate_reconnect(before,after)
 for name,value in [('before.json',before),('after.json',after)]: (out/name).write_text(json.dumps(value,sort_keys=True)+'\n')
 for p,h in q['bindings'].items():
  if sha(p)!=h:raise ValueError('post-binding mismatch')
 if sha(request_path)!=request_sha:raise ValueError('request changed after reconnect')
 (out/'result.json').write_text(json.dumps({'schema':'acg.postcts-pg-reconnect-result.v1','status':'PASS','eligibleForFlow':False,'requestSha256':request_sha,'input':ref(q['inputOdb']),'output':ref(candidate),'before':ref(out/'before.json'),'after':ref(out/'after.json'),'counts':counts,'limitations':['not body coverage','not DRC/LVS','not flow qualification']},indent=2)+'\n')
if __name__=='__main__':run(os.environ['ACG_RECONNECT_REQUEST'],os.environ['ACG_RECONNECT_REQUEST_SHA256'])
