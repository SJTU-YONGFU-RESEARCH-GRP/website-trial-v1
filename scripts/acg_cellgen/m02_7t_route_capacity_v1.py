#!/usr/bin/env python3
"""M02 7T DFF stage cutwidth and native access audit. No route/search.
Capacity is a necessary bound, never physical qualification.
"""
import argparse,json,re,os,fcntl
from pathlib import Path
import m02_7t_sequential_assembly_v1 as s
a=s.a

def cuts(order,nets):
 left=set();rows=[]
 for inst in order[:-1]:
  left.add(inst);active=[n for n,terms in nets.items() if n not in ('VDD','VSS') and any(t['instance'] in left for t in terms) and any(t['instance'] not in left for t in terms)]
  rows.append({'after':inst,'requiredInterGateNets':active,'cutwidth':len(active)})
 return rows

def optimize(p):
 nets={n:{t['instance'] for t in ts} for n,ts in p['nets'].items() if n not in ('VDD','VSS')};by={i['instance']:i for i in p['instances']};order=[]
 for prefix in ('clk_','m_','s_'):
  stage=[n for n in by if n.startswith(prefix)];before=set(order);count=1<<len(stage);dp={0:((0,0),[])}
  for mask in range(1,count):
   selected={stage[i] for i in range(len(stage)) if mask&(1<<i)};left=before|selected
   active=sum(bool(v&left) and bool(v-left) for v in nets.values());best=None
   for i,name in enumerate(stage):
    if not mask&(1<<i):continue
    cost,seq=dp[mask^(1<<i)];candidate=((max(cost[0],active),cost[1]+active*by[name]['widthNm']),seq+[name])
    if best is None or candidate<best:best=candidate
   dp[mask]=best
  order+=dp[count-1][1]
 if len(order)!=21:raise ValueError('unsupported stage topology')
 return order

def access(path):
 rows=[];inst=pin=None
 for line in path.read_text().splitlines():
  if line.startswith('Inst: '):inst=line[6:]
  elif 'iterm: ' in line:
   pin=line.split('iterm: ')[1];rows.append({'instance':inst,'pin':pin,'points':[]})
  elif 'ap (' in line:
   m=re.search(r'ap \((-?\d+), (-?\d+)\) layer=(\w+) .*? (NORTH|SOUTH|EAST|WEST|UP|DOWN|$)',line)
   if not m:raise ValueError('unrecognized native AP')
   rows[-1]['points'].append({'localNm':[int(m[1]),int(m[2])],'layer':m[3],'up':' UP' in line})
 for row in rows:
  row['m2PointCount']=sum(x['layer']=='met2' for x in row['points']);row['m1UpCount']=sum(x['layer']=='met1' and x['up'] for x in row['points'])
 return rows

def main():
 q=argparse.ArgumentParser(description=__doc__);q.add_argument('--work',required=True);q.add_argument('--native-access',required=True);q.add_argument('--output',required=True);v=q.parse_args();w=Path(v.work).resolve();out=Path(v.output).resolve();ap=Path(v.native_access).resolve()
 if out.exists():raise ValueError('new output required')
 s.checked(w);p=json.loads((w/'plan.json').read_text());order=[i['instance'] for i in p['instances']];optimized=optimize(p);original=cuts(order,p['nets']);derived=cuts(optimized,p['nets']);aps=access(ap)
 if len(aps)!=56:raise ValueError('native signal-terminal coverage changed')
 ylo,yhi=3400,5500;tracks={}
 for name,width,offset,pitch in [('met1',140,170,340),('met2',140,230,460),('met3',300,340,680),('met4',300,460,920),('met5',1600,1700,3400)]:
  tracks[name]={'widthNm':width,'centersNm':[y for y in range(offset,yhi+pitch,pitch) if y-width//2>=ylo and y+width//2<=yhi],'preferredHorizontal':name in ('met1','met3','met5')}
 refs={str(w/'plan.json'):a.sha(w/'plan.json'),str(ap):a.sha(ap),str(Path(__file__).resolve()):a.sha(Path(__file__).resolve()),str(a.PLATFORM/'make_tracks.tcl'):a.sha(a.PLATFORM/'make_tracks.tcl'),str(a.PLATFORM/'lef/sky130_fd_sc_hd.tlef'):a.sha(a.PLATFORM/'lef/sky130_fd_sc_hd.tlef')}
 out.mkdir();report={'schemaVersion':'acg.m02.7t-route-capacity.v1','status':'ACCESS_REPAIR_REQUIRED','inputs':refs,'rowBoundsYNm':[ylo,yhi],'originalOrder':order,'optimizedStageOrder':optimized,'originalCuts':original,'optimizedCuts':derived,'originalMaximumCutwidth':max(x['cutwidth'] for x in original),'optimizedMaximumCutwidth':max(x['cutwidth'] for x in derived),'tracksInsideRow':tracks,'unobstructedUpperLayerHorizontalCapacity':len(tracks['met3']['centersNm'])+len(tracks['met4']['centersNm']),'capacityCaveat':'M4 requires explicit nonpreferred horizontal segments/guides. This is an optimistic cross-section bound; endpoint vias, spacing and actual route still require proof. M1/M2 existing card metal was not counted as free capacity.','nativeAccess':aps,'terminalsWithoutM2':[x['instance']+'/'+x['pin'] for x in aps if not x['m2PointCount']],'proposedGridPeriodNm':15640,'proposedGridOriginXNm':4600,'nativeRoutingAllowed':False,'nextGate':'Derive real M3 access landings; static geometry + independent primitive public PV + native pin-access; only then a bounded reset route.'};a.put(out/'report.json',report);a.check_refs(refs);print(json.dumps({k:report[k] for k in ('status','originalMaximumCutwidth','optimizedMaximumCutwidth','unobstructedUpperLayerHorizontalCapacity','terminalsWithoutM2','optimizedStageOrder')},indent=2))
if __name__=='__main__':main()
