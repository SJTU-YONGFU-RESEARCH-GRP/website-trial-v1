#!/usr/bin/env python3
"""M02 7T INV/NAND assembly: latch and async reset/set DFF. No Autocell solve.
DFF prepare/preflight is not physical/PV/characterization qualification.
"""
import argparse,fcntl,importlib.util,json,os,signal
from pathlib import Path
import m02_7t_latch_assembly_v1 as a
CARDS=Path('/home/duhaochen/dtco-m2-inputs/m02-7t-latch-assembly-20261129-v1/cards-v4')
SOURCES={
 'dff-reset':(a.HERE.parent.parent/'evidence/acg-m02-dff-official-reset-v1/fallback/hierarchical/research_nand_dff_reset_v1.sp','0512ceb008484b16d476a4b336d8efdb4edfd5d5c1f7bcc2bb5b2821575521fa'),
 'dff-set':(a.HERE.parent.parent/'work/scratch/dff/fallback-set-v1/hierarchical/research_nand_dff_set_v1.sp','c43de8a17aa754e21d2bb9599d80b92402c26ede8c9146d5d1f5f2bce39db78c')}

def definition(kind):
 cell={'latch':'research_7t_latch_n_v1','dff-reset':'research_7t_dff_reset_v1','dff-set':'research_7t_dff_set_v1'}[kind]
 if kind=='latch':return cell,['D','GATE_N','Q','VDD','VSS'],list(a.GATES),{}
 source,h=SOURCES[kind];a.check_refs({str(source):h});gates=[];ports=None
 for line in source.read_text().splitlines():
  t=line.split()
  if not t:continue
  if t[0].lower()=='.subckt':ports=t[2:]
  if not t[0].startswith('X'):continue
  name=t[0][1:]
  if t[-1]=='sky130_inverter':k='inv';pins=('A','Y','VDD','VSS')
  elif t[-1]=='sky130_fd_pr__nand2_1':k='nand';pins=('A','B','VSS','VDD','Y')
  else:raise ValueError('unsupported logical master')
  if len(t[1:-1])!=len(pins):raise ValueError('logical port count')
  gates.append((name,k,dict(zip(pins,t[1:-1]))))
 if len(gates)!=21 or ports!=['D','CLK','RN' if kind=='dff-reset' else 'SN','Q','VDD','VSS']:raise ValueError('frozen logical topology changed')
 return cell,ports,gates,{str(source):h}

def flat(cell,ports,gates):
 lines=['.subckt '+cell+' '+' '.join(ports)]
 for name,kind,bindings in gates:
  for line in (a.INV_SP if kind=='inv' else a.NAND_SP).read_text().splitlines():
   if not line.startswith('X'):continue
   t=line.split();lines.append('X'+name+'_'+t[0][1:]+' '+' '.join([bindings.get(n,name+'_'+n) for n in t[1:5]]+t[5:]))
 return '\n'.join(lines+['.ends '+cell])+'\n'

def prepare(w,kind):
 if not w.is_absolute() or w.exists():raise ValueError('new absolute work required')
 a.checked_work(CARDS);cell,ports,gates,refs=definition(kind);w.mkdir()
 cs=json.loads((CARDS/'cards.json').read_text());instances=[];nets={};x=4600
 for name,k,bindings in gates:
  c=cs[k];instances.append({'instance':name,'kind':k,'master':c['master'],'widthNm':c['widthNm'],'railStartNm':c['railStartNm'],
   'originNm':[x,3400],'orientation':'R0','ports':bindings})
  for pin,net in bindings.items():nets.setdefault(net,[]).append({'instance':name,'pin':pin,'direction':'out' if pin=='Y' else 'pg' if pin in ('VDD','VSS') else 'in'})
  x+=c['widthNm']+1350
 end=x-1350;signals=sorted(set(nets)-{'VDD','VSS'});inputs=set(ports)-{'Q','VDD','VSS'}
 for net,terms in nets.items():
  if net in ('VDD','VSS'):continue
  if sum(t['direction']=='out' for t in terms)!=(0 if net in inputs else 1):raise ValueError('bad driver '+net)
 text=flat(cell,ports,gates);mos=sum(l.startswith('X') for l in text.splitlines());assert mos==(18 if kind=='latch' else 70)
 plan={'schemaVersion':'acg.m02.7t-sequential.plan.v1','kind':kind,'cell':cell,'externalPorts':ports,'mosCount':mos,
 'instances':instances,'nets':nets,'signalNetCount':len(signals),'totalNetCount':len(nets),'parentBoundsNm':[4600,3400,end,5500],
 'rowHeightNm':2100,'status':'PREPARED_NOT_QUALIFIED','primitiveCards':str(CARDS),'nativeAutocellStarted':False}
 a.put(w/'plan.json',plan);(w/'reference.sp').write_text(text)
 xp={n:2070+460*i for i,n in enumerate(p for p in ports if p not in ('Q','VDD','VSS'))};xp['Q']=230+460*((end+1000-230+459)//460);die=end+6000
 lines=['VERSION 5.8 ;','DIVIDERCHAR "/" ;','BUSBITCHARS "[]" ;','DESIGN '+cell+' ;','UNITS DISTANCE MICRONS 1000 ;',
 f'DIEAREA ( 0 0 ) ( {die} 20000 ) ;',f'ROW row0 acg_sky130_research_w30_h2100 4600 3400 N DO {(end-4600)//30} BY 1 STEP 30 0 ;',f'COMPONENTS {len(instances)} ;']
 for i in instances:lines.append(f'- {i["instance"]} {i["master"]} + PLACED ( {i["originNm"][0]} 3400 ) N ;')
 lines+=['END COMPONENTS',f'PINS {len(xp)} ;']
 for n,pos in xp.items():lines.append(f'- {n} + NET {n} + DIRECTION {"OUTPUT" if n=="Q" else "INPUT"} + USE SIGNAL + LAYER met2 ( -130 -160 ) ( 130 160 ) + FIXED ( {pos} 4830 ) N ;')
 lines+=['END PINS','SPECIALNETS 2 ;']
 for net,y,use in (('VDD',5500,'POWER'),('VSS',3400,'GROUND')):
  lines.append(f'- {net} '+' '.join(f'( {i["instance"]} {net} )' for i in instances)+f' + USE {use}')
  for k,(i,j) in enumerate(zip(instances,instances[1:])):
   left=i['originNm'][0]+i['widthNm'];right=j['originNm'][0]+j['railStartNm']
   lines.append(f'  {"+ ROUTED" if k==0 else "NEW"} met1 140 ( {left} {y} ) ( {right} * )'+(' ;' if k==len(instances)-2 else ''))
 lines+=['END SPECIALNETS',f'NETS {len(signals)} ;']
 for net in signals:
  terms=' '.join(f'( {t["instance"]} {t["pin"]} )' for t in nets[net])+(' ( PIN '+net+' )' if net in xp else '')
  lines.append(f'- {net} {terms} ;')
 lines+=['END NETS','END DESIGN'];(w/'cell.def').write_text('\n'.join(lines)+'\n')
 read=[f'read_lef {a.PLATFORM/"lef/sky130_fd_sc_hd.tlef"}',f'read_lef {CARDS/"inv/inv.lef"}',f'read_lef {CARDS/"nand/nand.lef"}',f'read_def {w/"cell.def"}',f'source {a.PLATFORM/"make_tracks.tcl"}','set_thread_count 1','set_routing_layers -signal met1-met4']
 obs=[]
 for layer in ('met1','met2','met3','met4'):obs += [f'create_obstruction -layer {layer} -region {{0 0 {die/1000} 3.4}}',f'create_obstruction -layer {layer} -region {{0 5.5 {die/1000} 20}}']
 (w/'preflight.tcl').write_text('\n'.join(read+['pin_access -min_access_points 1',f'write_db {w/"preflight.odb"}','exit'])+'\n')
 (w/'route.tcl').write_text('\n'.join(read+obs+['pin_access -min_access_points 1',f'global_route -allow_congestion -guide_file {w/"route.guide"}',f'detailed_route -no_pin_access -droute_end_iter 30 -output_drc {w/"route-drc.rpt"}',f'write_def {w/"routed.def"}',f'write_db {w/"routed.odb"}','exit'])+'\n')
 for p in (Path(__file__),a.HERE/'m02_7t_latch_assembly_v1.py',a.HERE/'dff_official_assembly.py',CARDS/'inputs.json',CARDS/'prepared.json',CARDS/'inv/candidate.gds',CARDS/'nand/candidate.gds',CARDS/'inv/inv.lef',CARDS/'nand/nand.lef',a.INV_SP,a.NAND_SP,a.OR,a.PLATFORM/'lef/sky130_fd_sc_hd.tlef',a.PLATFORM/'make_tracks.tcl',w/'plan.json',w/'reference.sp',w/'cell.def',w/'preflight.tcl',w/'route.tcl'):refs[str(p)]=a.sha(p)
 a.put(w/'prepared.json',{'schemaVersion':'acg.m02.7t-sequential.prepared.v1','refs':refs,'physicalPV':'NOT_CHECKED','characterization':'NOT_CHECKED','no9TPhysicalInputs':True})
 checked(w)

def checked(w):
 a.checked_work(CARDS);a.check_refs(json.loads((w/'prepared.json').read_text())['refs'])

def merge(w):
 checked(w);p=json.loads((w/'plan.json').read_text());spec=importlib.util.spec_from_file_location('merge_template',a.HERE/'dff_official_assembly.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
 text=m.MERGE_TEMPLATE
 if p['kind']=='latch':text=a.merge_template(text)
 else:
  if '6100' not in text:raise ValueError('merge template changed')
  text=text.replace('6100','5500').replace('acg.fallback-dff.exact-union.v1','acg.m02.7t-dff.exact-union.v1')
 cfg={'plan':str(w/'plan.json'),'routed':str(w/'routed.def'),'inv_gds':str(CARDS/'inv/candidate.gds'),'nand_gds':str(CARDS/'nand/candidate.gds'),
 'inv_lef':str(CARDS/'inv/inv.lef'),'nand_lef':str(CARDS/'nand/nand.lef'),'tlef':str(a.PLATFORM/'lef/sky130_fd_sc_hd.tlef'),
 'topcell':p['cell'],'target':str(w/'candidate.gds'),'report':str(w/'merge-audit.json'),'control':'GATE_N' if p['kind']=='latch' else 'RN' if p['kind']=='dff-reset' else 'SN','nwell_bridge':False}
 (w/'merge.py').write_text(text.replace('__CONFIG__',json.dumps(cfg)));a.run(w,'merge',['/usr/bin/klayout','-b','-r',str(w/'merge.py')],60);checked(w)

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('stage',choices=('prepare','preflight','route','merge'));p.add_argument('--cell',choices=('latch','dff-reset','dff-set'),required=True);p.add_argument('--work',required=True);p.add_argument('--cpu',type=int,default=41);v=p.parse_args()
 if v.cpu not in os.sched_getaffinity(0):raise ValueError('CPU outside affinity')
 os.sched_setaffinity(0,{v.cpu})
 for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,a.stop)
 with open('/tmp/acg-m02-7t-cpu'+str(v.cpu)+'.lock','a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);w=Path(v.work).resolve()
  if v.stage=='prepare':prepare(w,v.cell)
  else:
   checked(w)
   if json.loads((w/'plan.json').read_text())['kind']!=v.cell:raise ValueError('cell differs from prepared request')
   if v.stage=='merge':merge(w)
   else:a.run(w,v.stage,[str(a.OR),'-no_init','-exit',str(w/(v.stage+'.tcl'))],60 if v.stage=='preflight' else 180,16);checked(w)
if __name__=='__main__':main()
