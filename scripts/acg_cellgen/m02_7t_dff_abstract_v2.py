#!/usr/bin/env python3
"""M02-only exact retained reset/set 7T DFF LEF and native parser receipt."""
import argparse,fcntl,json,os,signal,shutil
from pathlib import Path
import m02_7t_latch_assembly_v1 as a
MAP=a.HERE.parent.parent/'../dtco-m2-inputs/m02-7t-latch-assembly-20261129-v1/cards-v4/layer-map.json'
# Fixed admitted physical samples, not arbitrary GDS input.
SAMPLES={'dff-reset':('ca67babd95697c1328aa355c485e19425f84e18c9b9eef3c264217b2cf3e8a5b','01691cfcd09c00ea8537f982d14a6deb93770928ac90030b993a2bd2585a638f'),'dff-set':('ad2e0949c6e5e5bcb14847b8f0bfe0ca8c7d289b191123307da12eb273066cf9','09b61e419d256f02ca1bef921d9b71110239cc3ae655d56ce9c8b15fbc17885e')}
def checked(w,kind):
 gds,ref=SAMPLES[kind];a.check_refs({str(w/'candidate.gds'):gds,str(w/'reference.sp'):ref})
 assembly=json.loads((w/'assembly-receipt.json').read_text());pv=json.loads((w/'pv-receipt.json').read_text());summary=json.loads((w/'pv-output/pv_summary.json').read_text())
 for receipt in (assembly,pv):a.check_refs(receipt['inputs'])
 if assembly['candidateSha256']!=gds or assembly['referenceSha256']!=ref or assembly['mosCount']!=70 or not assembly['exactCandidateGeometryUnion']:raise ValueError('physical sample mismatch')
 if pv['status']!='PASS' or pv['summary']!=a.ref(w/'pv-output/pv_summary.json'):raise ValueError('PV receipt mismatch')
 if summary['gds_hash']!='sha256:'+gds or summary['source_netlist_hash']!='sha256:'+ref or not summary['pass'] or summary['drc']['marker_count']!=0 or not summary['lvs']['named_ports']['pass'] or not summary['lvs']['pin_bindings']['pass']:raise ValueError('strict bound PV required')
 return assembly

def abstract(w,kind):
 assembly=checked(w,kind);d=w/'abstract-v2';d.mkdir();control='RN' if kind=='dff-reset' else 'SN';ports={'D':'INPUT','CLK':'INPUT',control:'INPUT','Q':'OUTPUT','VDD':'POWER','VSS':'GROUND'};top=assembly['topcell']
 cfg=json.loads((w/'merge-request.json').read_text());report=json.loads(Path(cfg['report']).read_text());xs=[v['originNm'][0] for v in report['instances']]+[v['originNm'][0]+v['widthNm'] for v in report['instances']]
 for row in report['results']:
  for path in row['paths']:
   for pt in path:xs += [pt['pointNm'][0]-190,pt['pointNm'][0]+190]
 left=min(xs)//30*30;right=(max(xs)+29)//30*30
 frame={'schemaVersion':'acg.lef.composite-boundary.v1','sourceGdsSha256':SAMPLES[kind][0],'topcell':top,'dbuUm':'0.00025','sourceOriginDbu':[left*4,3400*4],'sizeDbu':[(right-left)*4,2100*4],'provenance':'Declared grid-aligned frame containing unchanged retained parent boundaries and actual explicit routes; source geometry unchanged.'}
 refs={str(p):a.sha(p) for p in (Path(__file__).resolve(),a.HERE/'lef_writer.py',w/'candidate.gds',w/'reference.sp',w/'assembly-receipt.json',w/'merge-request.json',w/'pv-receipt.json',w/'pv-output/pv_summary.json',Path(cfg['report']),MAP.resolve(),a.OR,a.PLATFORM/'lef/sky130_fd_sc_hd.tlef')}
 shutil.copyfile(MAP.resolve(),d/'layer-map.json');a.put(d/'boundary.json',frame)
 a.put(d/'manifest.json',{'technology':'sky130','schema_version':1,'mode':'routed','topcell':top,'sourceGdsSha256':SAMPLES[kind][0],'terminals':[{'expected_net':n} for n in ports],'scope':'Diagnostic source-bound abstraction; retained full LVS remains connectivity authority.'})
 original=(w/'reference.sp').read_bytes();first,rest=original.split(b'\n',1);pininfo=('*.PININFO '+' '.join(n+':'+('I' if v=='INPUT' else 'O' if v=='OUTPUT' else 'B') for n,v in ports.items())+'\n').encode();derived=first+b'\n'+pininfo+rest
 assert derived.replace(pininfo,b'',1)==original and b'*.PININFO' not in original
 (d/'reference-pininfo.sp').write_bytes(derived)
 req={'netlist':str(d/'reference-pininfo.sp'),'subckt':top,'gds':str(w/'candidate.gds'),'manifest':str(d/'manifest.json'),'layerMap':str(d/'layer-map.json'),'lef':str(d/(top+'.lef')),'evidence':str(d/'lef-evidence.json'),'siteWidthNm':30,'siteHeightNm':2100,'rowCount':1,'pins':ports,'compositeBoundary':str(d/'boundary.json')}
 a.put(d/'request.json',req)
 a.run(d,'lef',['/usr/bin/klayout','-b','-r',str(a.HERE/'lef_writer.py'),'-rd','request='+str(d/'request.json')],30,4)
 (d/'parse.tcl').write_text(f'read_lef {a.PLATFORM/"lef/sky130_fd_sc_hd.tlef"}\nread_lef {d/(top+".lef")}\nset_thread_count 1\nexit\n')
 a.run(d,'openroad-parse',[str(a.OR),'-no_init','-exit',str(d/'parse.tcl')],30,16)
 a.check_refs(refs);checked(w,kind)
 a.put(d/'receipt.json',{'schemaVersion':'acg.m02.7t-dff.lef.v2','status':'PASS','kind':kind,'inputs':refs,'gds':a.ref(w/'candidate.gds'),'lef':a.ref(d/(top+'.lef')),'evidence':a.ref(d/'lef-evidence.json'),'frame':frame,'sizeNm':[right-left,2100],'directionDeclaration':{'originalReference':a.ref(w/'reference.sp'),'derivedReference':a.ref(d/'reference-pininfo.sp'),'onlyAddedOnePininfoComment':True},'nativeParser':'OpenROAD read_lef exits0; no place/route/STA started','rowAbutmentQualified':False,'foundrySignoff':False,'eligibleForFlow':False})
 print(kind,'LEF_PARSE_PASS',right-left,2100)

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cell',choices=tuple(SAMPLES),required=True);p.add_argument('--work',required=True);p.add_argument('--cpu',type=int,default=41);v=p.parse_args()
 if v.cpu not in os.sched_getaffinity(0):raise ValueError('CPU outside allowed affinity')
 os.sched_setaffinity(0,{v.cpu})
 for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,a.stop)
 with open('/tmp/acg-m02-7t-cpu'+str(v.cpu)+'.lock','a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);abstract(Path(v.work).resolve(),v.cell)
if __name__=='__main__':main()
