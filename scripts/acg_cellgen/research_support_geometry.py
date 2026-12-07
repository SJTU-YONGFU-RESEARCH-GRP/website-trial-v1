# Experimental zero-device support GDS from hash-locked native plans and reference.
# KLayout invocation: -rd profile=/path/profile.json. Not a qualification tool.
import pya,json,hashlib,re,subprocess
from pathlib import Path
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def run(profile):
 q=json.loads(Path(profile).read_text())
 if q.get('schemaVersion')!='acg.research-tap-profile.v1' or q.get('role') not in ('tap','filler') or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',q.get('top','')): raise ValueError('invalid tap profile')
 if set(q.get('lockedInputs',{}))!={'referenceGds','tapPlan','nativeHeader','nativeGeometry','nativeContact','config','rules','planner','plannerBinary'}: raise ValueError('incomplete source bindings')
 for x in q['lockedInputs'].values():
  if not Path(x['path']).is_absolute() or sha(x['path'])!=x['sha256']: raise ValueError('source hash mismatch')
 ref=pya.Layout();ref.read(q['lockedInputs']['referenceGds']['path']); tops=ref.top_cells()
 if len(tops)!=1 or tops[0].child_instances()!=0 or str(ref.dbu)!='0.00025': raise ValueError('unsupported frozen reference')
 c=tops[0];boundary=pya.Region(c.begin_shapes_rec(ref.find_layer(81,12))).merged();bb=boundary.bbox()
 if bb.left!=0 or bb.bottom!=0 or bb.height()!=10800 or boundary.area()!=bb.area(): raise ValueError('unsupported frozen boundary')
 well=pya.Region(c.begin_shapes_rec(ref.find_layer(64,20))).merged();wb=well.bbox()
 if well.area()!=wb.area() or wb.left!=0 or wb.right!=bb.right: raise ValueError('unsupported frozen common well')
 metal=pya.Region(c.begin_shapes_rec(ref.find_layer(68,20)));strip=metal & pya.Region(pya.Box(0,-2000,1,12800));rails=sorted([x.bbox() for x in strip.merged().each()], key=lambda b:b.bottom)
 if len(rails)!=2 or [(x.bottom,x.top) for x in rails]!=[(-280,280),(10520,11080)]: raise ValueError('unsupported frozen rails')
 width=q['widthNm'];height=2700
 if type(width)!=int or width<=0 or width%30 or width%10 or (q['role']=='tap' and width<=660): raise ValueError('width must tile site and accommodate its role')
 plan_text=Path(q['lockedInputs']['tapPlan']['path']).read_text()
 rows=[]
 if q['role']=='tap':
  generated=subprocess.run([q['lockedInputs']['plannerBinary']['path'],str(width//2),str(height)],check=True,capture_output=True,text=True,timeout=5)
  if generated.stdout!=plan_text: raise ValueError('tap plan differs from locked native planner output')
 plan=plan_text.splitlines() if q['role']=='tap' else []
 for line in plan:
  v=line.split();
  if len(v)!=7 or v[6] not in ('VDD','VSS'): raise ValueError('bad tap plan')
  l,d,x1,y1,x2,y2=map(int,v[:6]);
  if x1<0 or x2>width or x1>=x2 or y1>=y2 or any(n%5 for n in (x1,y1,x2,y2)): raise ValueError('tap violates boundary/grid')
  rows.append((l,d,x1,y1,x2,y2,v[6]))
 if len(rows)!=(12 if q['role']=='tap' else 0): raise ValueError('incomplete native tap plan')
 out=Path(q['outputGds']);
 if out.exists(): raise ValueError('output exists')
 l=pya.Layout();l.dbu=.00025;cell=l.create_cell(q['top']);
 def rect(layer,box): cell.shapes(l.layer(*layer)).insert(pya.Box(*box))
 rect((81,12),(0,0,width*4,10800));rect((64,20),(0,wb.bottom,width*4,wb.top))
 for layer,d,x1,y1,x2,y2,net in rows:rect((layer,d),(x1*4,y1*4,x2*4,y2*4))
 for b in rails:rect((68,20),(0,b.bottom,width*4,b.top))
 for net,y in [('VSS',0),('VDD',10800)]:cell.shapes(l.layer(68,5)).insert(pya.Text(net,pya.Trans(20,y)))
 l.write(str(out))
if 'profile' in globals():run(profile)
