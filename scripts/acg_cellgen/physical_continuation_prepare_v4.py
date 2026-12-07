"""Prepare reconnect and explicit staged prerequisites from completed tap/CTS.

No native work or flow authorization. Later request files can only be created
from real, checked stage receipts and produced checkpoints, never placeholders.
"""
import argparse,json
from pathlib import Path
from paired_split_pdn_handoff_v6 import sha,checked
import tap_replay_provenance_v5 as replay
import physical_continuation_closure_v1 as closure
HERE=Path(__file__).resolve().parent
SUP=Path('/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1/supervisor.py')
MODULES=['postcts_pg_reconnect_v6.py','postcts_pg_reconnect_runner_v6.py','paired_reconnect_provenance_v5.py','paired_split_pdn_handoff_v6.py','tap_replay_provenance_v5.py','tap_reserved_cts_v4.py','tap_reservation_v2.py','tap_scoped_activity_v1.py','checked_tcl_eval_v1.py','scoped_async_snapshot_v1.py','scoped_async_runtime_v1.py','common_eda_units_v1.py','measured_characterization_v1.py','physical_bringup_placement.py','cts_checkpoint_v2.py','paired_physical_flow_v1.py','physical_continuation_prepare_v3.py']

def ref(path):
 p=Path(path).resolve();return {'path':str(p),'sha256':sha(p)}

def prepare(plan_ref,receipt_ref,branch,openroad,work):
 proof=replay.verify(plan_ref,receipt_ref,branch)
 root=Path(work);tool=Path(openroad)
 if not root.is_absolute() or root.exists() or not tool.is_absolute() or not tool.is_file():raise ValueError('fresh absolute work and tool required')
 root.mkdir(parents=True)
 paths=[HERE/x for x in MODULES]+[SUP,tool,Path(proof['checkpoint']['path']),Path(plan_ref['path']),Path(receipt_ref['path'])]
 bindings=closure.closure([HERE/'postcts_pg_reconnect_runner_v6.py',HERE/'postcts_pg_reconnect_v6.py',Path(__file__)])
 bindings.update({str(p.resolve()):sha(p) for p in paths})
 q={'schema':'acg.postcts-pg-reconnect-request.v1','eligibleForFlow':False,'branch':branch,'ctsHandoff':{'plan':plan_ref,'receipt':receipt_ref},'inputOdb':proof['checkpoint']['path'],'outputDir':str(root/'reconnect-native'),'openroad':str(tool),'timeoutSeconds':240,'cleanupSeconds':4,'bindings':dict(sorted(bindings.items()))}
 req=root/'reconnect-request.json';req.write_text(json.dumps(q,indent=2,sort_keys=True)+'\n')
 checklist={'schema':'acg.physical-continuation-preparation.v1','branch':branch,'replay':proof,'reconnectRequest':ref(req),'eligibleForFlow':False,'eligibleForPpa':False,
 'stageOrder':['reconnect','split-pdn-generation','split-pdn-readback','global-route','detailed-route','dynamic-fill','actual-gds-export','typed-pg-final-audit'],
 'stageBudgetsSeconds':{'reconnect':240,'split-pdn-generation':1200,'split-pdn-readback':1200},
 'stageReceiptPrerequisites':{'split-pdn-generation':['authenticated reconnect result','exact technology and selected LEF/source bindings'], 'split-pdn-readback':['completed generation checkpoint and ledger'], 'global-route':['authenticated split-PG result','normalized SDC restore','checked script and platform source trees','exact environment lock and selected Liberty/LEFs'], 'detailed-route':['authenticated actual global-route output'], 'dynamic-fill':['authenticated actual detailed-route output','selected branch support role catalog and filler LEFs'], 'actual-gds-export':['authenticated actual filled ODB','exact per-master selected GDS/LEF/frame evidence'], 'typed-pg-final-audit':['actual export+merge receipts','authenticated filler roles','actual final ODB and source-derived whitelist']},
 'environmentClosure':['all pinned ORFS scripts tree files','all selected platform tree files','OpenROAD executable','selected Liberty and extra LEFs','normalized SDC/RC source closure','exact non-inherited subprocess environment','one-thread and fixed seed settings','no repair/resize or antenna insertion'],
 'limitations':['not a full-flow authorization','route and fill producers require native proof','tap/body coverage and independent chip PV not established']}
 f=root/'preparation.json';f.write_text(json.dumps(checklist,indent=2,sort_keys=True)+'\n');return ref(f)

def main():
 p=argparse.ArgumentParser()
 for k in ('plan','receipt','branch','openroad','work'):p.add_argument('--'+k,required=True)
 a=p.parse_args();print(json.dumps(prepare(ref(a.plan),ref(a.receipt),a.branch,a.openroad,a.work),sort_keys=True))
if __name__=='__main__':main()
