#!/usr/bin/env python3
"""Bounded M02-only 7T latch LEF / RC handoff; no cell solve or repeated PV."""
import argparse, fcntl, json, os, signal
from pathlib import Path
import m02_7t_latch_assembly_v1 as a
import dff_official_physical as tools
PORTS={"D":"INPUT","GATE_N":"INPUT","Q":"OUTPUT","VDD":"POWER","VSS":"GROUND"}
GDS_SHA="a579dd06b8d6571873e321c06afcf56c677d87364ff4db5d94d1d720f4829065"
REF_SHA="4acb0ad267f08ebe164c141f171199568314dd3df80ac8a40e7736e242ab8201"
PV_SHA="66903af22fcbb0ff20b1b702970e4166b2deb992d50e91950b7df633c856d470"

def prerequisite(w):
 a.checked_work(w)
 a.check_refs({str(w/'candidate.gds'):GDS_SHA,str(w/'reference.sp'):REF_SHA,str(w/'pv-output/pv_summary.json'):PV_SHA})
 pv=json.loads((w/'pv-receipt.json').read_text())
 if pv['status']!='PASS' or pv['candidate']['sha256']!=GDS_SHA or pv['reference']['sha256']!=REF_SHA:raise ValueError('PV does not bind this GDS/reference')
 p=json.loads((w/'plan.json').read_text())
 if p['mosCount']!=18 or p['rowHeightNm']!=2100 or p['externalPorts']!=list(PORTS):raise ValueError('not pinned 7T latch')
 return p

def boundary(p):
 x0,y0,x1,y1=p['parentBoundsNm']; left=x0-2710;right=x1+1970
 if y1-y0!=2100 or (right-left)%30:raise ValueError('invalid row/grid')
 return {'schemaVersion':'acg.lef.composite-boundary.v1','sourceGdsSha256':GDS_SHA,'topcell':a.CELL,'dbuUm':'0.001',
 'sourceOriginDbu':[left,y0],'sizeDbu':[right-left,y1-y0],
 'provenance':'External research composite frame around unchanged 7T parent cards and actual routed external pins; no physical geometry added.'}

def abstract(w):
 p=prerequisite(w);d=w/'abstract';d.mkdir()
 refs={str(q):a.sha(q) for q in (Path(__file__),a.HERE/'lef_writer.py',w/'candidate.gds',w/'reference.sp',w/'plan.json',w/'layer-map.json',w/'pv-receipt.json',a.OR,a.PLATFORM/'lef/sky130_fd_sc_hd.tlef')}
 a.put(d/'boundary.json',boundary(p))
 a.put(d/'manifest.json',{'technology':'sky130','schema_version':1,'mode':'routed','topcell':a.CELL,
 'sourceGdsSha256':GDS_SHA,'terminals':[{'expected_net':n} for n in PORTS],
 'scope':'Diagnostic GDS-bound abstraction; independent retained full LVS is connectivity authority.'})
 req={'netlist':str(w/'reference.sp'),'subckt':a.CELL,'gds':str(w/'candidate.gds'),'manifest':str(d/'manifest.json'),
 'layerMap':str(w/'layer-map.json'),'lef':str(d/'research_7t_latch_n_v1.lef'),'evidence':str(d/'lef-evidence.json'),
 'siteWidthNm':30,'siteHeightNm':2100,'rowCount':1,'pins':PORTS,'compositeBoundary':str(d/'boundary.json')}
 a.put(d/'request.json',req)
 a.run(d,'lef',['/usr/bin/klayout','-b','-r',str(a.HERE/'lef_writer.py'),'-rd','request='+str(d/'request.json')],30)
 (d/'parse.tcl').write_text(f'read_lef {a.PLATFORM/"lef/sky130_fd_sc_hd.tlef"}\nread_lef {d/"research_7t_latch_n_v1.lef"}\nset_thread_count 1\nexit\n')
 a.run(d,'openroad-parse',[str(a.OR),'-no_init','-exit',str(d/'parse.tcl')],30,16)
 a.check_refs(refs);prerequisite(w)
 a.put(d/'receipt.json',{'schemaVersion':'acg.m02.7t-latch.lef.v1','status':'PASS','inputs':refs,
 'gds':a.ref(w/'candidate.gds'),'lef':a.ref(d/'research_7t_latch_n_v1.lef'),'evidence':a.ref(d/'lef-evidence.json'),
 'frameNm':boundary(p),'rowAbutmentQualified':False,'foundrySignoff':False})

def pex(w):
 prerequisite(w);d=w/'pex';d.mkdir()
 lef=json.loads((w/'abstract/receipt.json').read_text())
 if lef['status']!='PASS' or lef['gds']['sha256']!=GDS_SHA:raise ValueError('LEF prerequisite mismatch')
 a.check_refs(lef['inputs']);a.check_refs({lef['lef']['path']:lef['lef']['sha256'],lef['evidence']['path']:lef['evidence']['sha256']})
 refs={str(tools.PEX_DRIVER):tools.PEX_DRIVER_SHA,str(tools.PEX_TEMPLATE):tools.PEX_TEMPLATE_SHA}
 a.check_refs(refs)
 req={**json.loads(tools.PEX_TEMPLATE.read_text()),'gds':a.ref(w/'candidate.gds'),'cell':a.CELL,'ports':list(PORTS),'substrateNet':'VSS'}
 a.put(d/'request.json',req)
 status='TOOL_ERROR';error=None
 try:
  a.run(d,'extraction',[tools.PEX_INTERPRETER,str(tools.PEX_DRIVER),'--input',str(d/'request.json'),'--output',str(d/'output'),'--timeout','300'],330,16)
  ev=json.loads((d/'output/extraction-evidence.json').read_text())
  if ev.get('status')!='PASS':raise ValueError('extraction evidence not PASS')
  if not (d/'output/extracted.rc.spice').is_file():raise ValueError('RC netlist missing')
  status='PASS'
 except Exception as e:error=str(e)
 a.check_refs(refs);prerequisite(w)
 a.put(d/'receipt.json',{'schemaVersion':'acg.m02.7t-latch.pex.v1','status':status,'error':error,'gds':a.ref(w/'candidate.gds'),
 'inputs':refs,'adapter':a.ref(Path(__file__)),'request':a.ref(d/'request.json'),
 'outputs':{str(q.relative_to(d)):a.sha(q) for q in d.rglob('*') if q.is_file()},
 'scope':'Real pinned KPEX analytical 2.5D RC; no characterization, full 3D extraction or foundry signoff claim.'})
 if status!='PASS':raise RuntimeError(error)

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('stage',choices=('abstract','pex'));p.add_argument('--work',required=True);p.add_argument('--cpu',type=int,default=41);v=p.parse_args()
 if v.cpu not in os.sched_getaffinity(0):raise ValueError('CPU outside allowed affinity')
 os.sched_setaffinity(0,{v.cpu})
 for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,a.stop)
 with open('/tmp/acg-m02-7t-cpu'+str(v.cpu)+'.lock','a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  (abstract if v.stage=='abstract' else pex)(Path(v.work).resolve())
if __name__=='__main__':main()
