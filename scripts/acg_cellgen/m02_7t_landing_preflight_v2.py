#!/usr/bin/env python3
"""Native AP probe only, not a functional or routed INV+NAND circuit."""
import argparse,fcntl,json,os,re,signal,shutil
from pathlib import Path
import m02_7t_latch_assembly_v1 as a

def run(cards,w):
 if w.exists():raise ValueError('new work required')
 receipt=json.loads((cards/'access-lef-receipt.json').read_text());a.check_refs(receipt['inputs']);w.mkdir()
 masters={k:json.loads((cards/'report.json').read_text())['cards'][k]['topcell'] for k in ('inv','nand')}
 text='VERSION 5.8 ;\nDESIGN m02_access_probe ;\nUNITS DISTANCE MICRONS 1000 ;\nDIEAREA ( 0 0 ) ( 50000 20000 ) ;\nCOMPONENTS 2 ;\n- i '+masters['inv']+' + PLACED ( 4600 3400 ) N ;\n- n '+masters['nand']+' + PLACED ( 20240 3400 ) N ;\nEND COMPONENTS\nPINS 1 ;\n- B + NET B + DIRECTION INPUT + USE SIGNAL + LAYER met3 ( -150 -150 ) ( 150 150 ) + FIXED ( 1380 4420 ) N ;\nEND PINS\nSPECIALNETS 2 ;\n- VDD ( i VDD ) ( n VDD ) + USE POWER ;\n- VSS ( i VSS ) ( n VSS ) + USE GROUND ;\nEND SPECIALNETS\nNETS 3 ;\n- n1 ( i A ) ( n Y ) ;\n- n2 ( i Y ) ( n A ) ;\n- B ( PIN B ) ( n B ) ;\nEND NETS\nEND DESIGN\n';(w/'probe.def').write_text(text)
 for k in ('inv','nand'):shutil.copyfile(cards/k/'access.lef',w/(k+'-access.lef'))
 lines=[f'read_lef {a.PLATFORM/"lef/sky130_fd_sc_hd.tlef"}',f'read_lef {w/"inv-access.lef"}',f'read_lef {w/"nand-access.lef"}',f'read_def {w/"probe.def"}',f'source {a.PLATFORM/"make_tracks.tcl"}','set_thread_count 1','set_routing_layers -signal met3-met4','pin_access -min_access_points 1',f'write_db {w/"probe.odb"}','exit'];(w/'probe.tcl').write_text('\n'.join(lines)+'\n')
 refs={str(p):a.sha(p) for p in (Path(__file__).resolve(),cards/'access-lef-receipt.json',cards/'inv/access.lef',cards/'nand/access.lef',w/'inv-access.lef',w/'nand-access.lef',w/'probe.def',w/'probe.tcl',a.OR,a.PLATFORM/'make_tracks.tcl')};a.put(w/'inputs.json',{'refs':refs});a.run(w,'probe',[str(a.OR),'-no_init','-exit',str(w/'probe.tcl')],30,4)
 if not re.search(r'stdCellPinNoAp\s*=\s*0',(w/'probe.log').read_text()):raise ValueError('native AP missing')
 dump=w/'dump.py';dump.write_text('import odb\ndb=odb.dbDatabase.create()\nodb.read_db(db,'+repr(str(w/'probe.odb'))+')\nodb.dumpAPs(db.getChip().getBlock(),'+repr(str(w/'all-access.txt'))+')\n');a.run(w,'dump',[str(a.OR),'-no_init','-exit','-python',str(dump)],30,4)
 rows=[]
 for line in (w/'all-access.txt').read_text().splitlines():
  if 'iterm: ' in line:rows.append({'pin':line.split('iterm: ')[1],'points':[]})
  elif 'ap (' in line:rows[-1]['points'].append({'layer':re.search(r'layer=(\w+)',line)[1],'up':' UP' in line,'raw':line.strip()})
 if len(rows)!=5 or any(not any(p['layer']=='met3' and p['up'] for p in row['points']) for row in rows):raise ValueError('every signal requires genuine M3 UP access')
 a.check_refs(refs);a.check_refs(receipt['inputs']);a.put(w/'receipt.json',{'schemaVersion':'acg.m02.7t-access.preflight.v1','status':'PASS','inputs':refs,'signalPinCount':len(rows),'stdCellPinNoAp':0,'everySignalHasM3UpAccess':True,'nativePoints':rows,'nativeDump':a.ref(w/'all-access.txt'),'dffRouting':'NOT_CHECKED'});print('PASS all5signalpins have M3 UP access')

def main():
 q=argparse.ArgumentParser(description=__doc__);q.add_argument('--cards',required=True);q.add_argument('--work',required=True);q.add_argument('--cpu',type=int,default=41);v=q.parse_args()
 if v.cpu not in os.sched_getaffinity(0):raise ValueError('CPU outside affinity')
 os.sched_setaffinity(0,{v.cpu})
 for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,a.stop)
 with open('/tmp/acg-m02-7t-cpu'+str(v.cpu)+'.lock','a') as f:
  fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);run(Path(v.cards).resolve(),Path(v.work).resolve())
if __name__=='__main__':main()
