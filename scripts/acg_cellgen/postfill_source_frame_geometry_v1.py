"""Exact source-frame predicates for read-only post-fill GDS/LEF audit.

Coordinates are integral on the common 0.25 nm grid. This module makes no
claim about OBS coverage, physical verification, or electrical body ties.
"""
from collections import Counter

def master_observations(inventory):
 if inventory.get('dbuPerMicron')!=1000:raise ValueError('unsupported OpenDB grid')
 inst={};counts=Counter()
 for name,master,loc,orient,status,box in inventory['instances']:
  if name in inst or orient!='R0' or status not in ('PLACED','LOCKED','FIRM','COVER'):raise ValueError('invalid actual instance')
  if len(loc)!=2 or len(box)!=4 or any(type(x)!=int for x in loc+box):raise ValueError('invalid instance geometry')
  inst[name]=(master,loc,box);counts[master]+=1
 if not counts or dict(counts)!=inventory['masterCounts'] or set(counts)!=set(inventory['masterOrigins']):raise ValueError('master inventory mismatch')
 result={m:{'boundary':None,'pins':set()} for m in counts}
 per_instance={name:set() for name in inst}
 for name,(master,loc,box) in inst.items():
  origin=inventory['masterOrigins'][master]
  if len(origin)!=2 or any(type(x)!=int for x in origin):raise ValueError('invalid origin')
  # Merger uses location minus master origin to map source-frame zero.
  offset=[loc[i]-origin[i] for i in range(2)]
  boundary=tuple(4*(box[i]-offset[i%2]) for i in range(4))
  if boundary[2]<=boundary[0] or boundary[3]<=boundary[1]:raise ValueError('empty master boundary')
  old=result[master]['boundary']
  if old is not None and old!=boundary:raise ValueError('inconsistent master boundary')
  result[master]['boundary']=boundary
 for name,pin,typ,net,layer,box in inventory['typedPgShapes']:
  if name not in inst or (typ,net) not in (('POWER','VDD'),('GROUND','VSS')):raise ValueError('wrong typed terminal owner')
  master,loc,_=inst[name];origin=inventory['masterOrigins'][master];offset=[loc[i]-origin[i] for i in range(2)]
  if len(box)!=4 or any(type(x)!=int for x in box):raise ValueError('invalid terminal box')
  local=tuple(4*(box[i]-offset[i%2]) for i in range(4))
  if local[2]<=local[0] or local[3]<=local[1]:raise ValueError('empty terminal')
  per_instance[name].add((pin,typ,net,layer,local))
  result[master]['pins'].add((pin,typ,net,layer,local))
 for name,(master,_,_) in inst.items():
  if per_instance[name]!=result[master]['pins']:raise ValueError('inconsistent or missing instance PG geometry '+name)
 for m,x in result.items():
  if {p[1] for p in x['pins']}!={'POWER','GROUND'}:raise ValueError('missing typed PG geometry '+m)
  x['pins']=sorted(x['pins'])
 return result

def check_boundary(observed,expected):
 if tuple(observed)!=tuple(expected):raise ValueError('source boundary mismatch')

def check_pin_coverage(region,rectangle):
 if not (rectangle-region).is_empty():raise ValueError('terminal conductor absent from source GDS')


def exact_straight_path_box(width,points,begin_extension,end_extension,rounded=False):
 """Exact source-grid rectangle for a flat two-point Manhattan square PATH.

 Even width is required: odd-width half-grid boundaries are deliberately not
 rounded by this narrow checker. Negative extensions and round/diagonal/bent
 paths remain unsupported, rather than silently polygonized.
 """
 if (type(width)!=int or width<=0 or width%2 or rounded
     or len(points)!=2 or any(len(p)!=2 or any(type(v)!=int for v in p) for p in points)
     or any(type(v)!=int or v<0 for v in (begin_extension,end_extension))):raise ValueError('unsupported exact PATH geometry')
 (x0,y0),(x1,y1)=points;half=width//2
 if x0==x1 and y0!=y1:
  direction=1 if y1>y0 else -1;a=y0-direction*begin_extension;b=y1+direction*end_extension
  return (x0-half,min(a,b),x0+half,max(a,b))
 if y0==y1 and x0!=x1:
  direction=1 if x1>x0 else -1;a=x0-direction*begin_extension;b=x1+direction*end_extension
  return (min(a,b),y0-half,max(a,b),y0+half)
 raise ValueError('only nonzero straight Manhattan PATH supported')
