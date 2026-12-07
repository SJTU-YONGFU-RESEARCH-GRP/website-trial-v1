#!/usr/bin/env python3
"""Expose verified new M3 access only; protect retained lower signal metal as OBS."""
import argparse,collections,fcntl,json,os,re,signal
from pathlib import Path
import m02_7t_sequential_assembly_v1 as s
a=s.a

def inventory(text):
 layer=None;rows=[]
 for line in text.splitlines():
  if line.strip().startswith('LAYER '):layer=line.strip()
  elif line.strip().startswith(('POLYGON ','RECT ')):rows.append((layer,line.strip()))
 return collections.Counter(rows)

def make(w):
 parent=json.loads((w/'report.json').read_text());refs={str(Path(__file__).resolve()):a.sha(Path(__file__).resolve()),str(w/'report.json'):a.sha(w/'report.json')}
 for kind,row in parent['cards'].items():
  d=w/kind;v=json.loads((d/'pv-receipt.json').read_text())
  if v['status']!='PASS':raise ValueError('independent primitive PV required')
  a.check_refs(v['inputs']);refs[str(d/'pv-receipt.json')]=a.sha(d/'pv-receipt.json')
  pins={'A':'INPUT','Y':'OUTPUT','VDD':'POWER','VSS':'GROUND'}
  if kind=='nand':pins['B']='INPUT'
  manifest={'technology':'sky130','schema_version':1,'mode':'routed','topcell':row['topcell'],'sourceGdsSha256':a.sha(d/'candidate.gds'),'terminals':[{'expected_net':n} for n in pins]};a.put(d/'manifest.json',manifest)
  boundary=json.loads((s.CARDS/kind/'boundary.json').read_text());boundary['sourceGdsSha256']=a.sha(d/'candidate.gds');boundary['topcell']=row['topcell'];a.put(d/'boundary.json',boundary)
  req={'gds':str(d/'candidate.gds'),'manifest':str(d/'manifest.json'),'netlist':str(d/'reference.sp'),'subckt':row['topcell'],'layerMap':str(s.CARDS/'layer-map.json'),'lef':str(d/'full.lef'),'evidence':str(d/'full-lef-evidence.json'),'siteWidthNm':30,'siteHeightNm':2100,'rowCount':1,'pins':pins,'compositeBoundary':str(d/'boundary.json')};a.put(d/'lef-request.json',req)
  a.run(d,'lef',['/usr/bin/klayout','-b','-r',str(a.HERE/'lef_writer.py'),'-rd','request='+str(d/'lef-request.json')],30,4)
  original=(d/'full.lef').read_text();moved=[];text=original
  for pin in sorted(set(pins)-{'VDD','VSS'}):
   match=re.search(r'  PIN '+pin+r'\n.*?  END '+pin+r'\n',text,re.S);block=match.group(0);new=block
   parts=list(re.finditer(r'      LAYER (\w+) ;\n.*?(?=      LAYER |    END\n)',block,re.S))
   if not any(m[1]=='met3' for m in parts):raise ValueError('no physical M3 access')
   for m in parts:
    if m[1]!='met3':new=new.replace(m[0],'');moved.append(m[0].replace('      LAYER ','    LAYER ').replace('      POLYGON ','    POLYGON '))
   text=text.replace(block,new)
  obs=re.search(r'  OBS\n.*?  END\n',text,re.S)
  if obs:text=text[:obs.end()-len('  END\n')]+''.join(moved)+text[obs.end()-len('  END\n'):]
  else:text=text.replace('END '+row['topcell']+'\n','  OBS\n'+''.join(moved)+'  END\nEND '+row['topcell']+'\n')
  if inventory(original)!=inventory(text):raise ValueError('abstract geometry partition changed')
  (d/'access.lef').write_text(text);a.put(d/'access-lef-evidence.json',{'schemaVersion':'acg.m02.7t-access.lef.v1','fullLef':a.ref(d/'full.lef'),'accessLef':a.ref(d/'access.lef'),'writerEvidence':a.ref(d/'full-lef-evidence.json'),'primitivePv':a.ref(d/'pv-receipt.json'),'signalAccessLayers':['met3'],'allGeometryRecordsPreservedExactly':True,'lowerSignalMetalAndCutsProtectedAsObs':True});refs[str(d/'access.lef')]=a.sha(d/'access.lef')
 a.put(w/'access-lef-receipt.json',{'schemaVersion':'acg.m02.7t-access.lef-receipt.v1','status':'PASS','inputs':refs,'dffRouting':'NOT_CHECKED'});a.check_refs(refs)

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cards',required=True);p.add_argument('--cpu',type=int,default=41);v=p.parse_args()
 if v.cpu not in os.sched_getaffinity(0):raise ValueError('CPU outside affinity')
 os.sched_setaffinity(0,{v.cpu})
 for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,a.stop)
 with open('/tmp/acg-m02-7t-cpu'+str(v.cpu)+'.lock','a') as f:
  fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);make(Path(v.cards).resolve())
if __name__=='__main__':main()
