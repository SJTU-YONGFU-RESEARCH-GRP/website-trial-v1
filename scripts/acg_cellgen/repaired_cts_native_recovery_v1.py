"""Fresh CTS on authenticated repaired geometry; not a scheduler/lease runner."""
import json
from pathlib import Path
import repaired_cts_prepare_recovery_v1 as prep
import repaired_cts_refloorplan_lineage_v1 as lineage
import checked_tcl_eval_v1 as tcl
import common_eda_units_v1 as units
import cts_checkpoint_v2 as cts
import tap_reservation_v2 as taps
from physical_bringup_placement import geometry,audit_geometry
from paired_physical_flow_v1 import checked,reference

def native(request_ref,receipt_ref,failed_request,failed_receipt,failed_log,branch,output):
    from openroad import Tech,Design
    import odb
    out=Path(output)
    # prep itself creates out only after completed-pair verification.
    prepared=prep.prepare_recovery(request_ref,receipt_ref,failed_request,failed_receipt,failed_log,branch,out)
    verified,effective=lineage.verify(request_ref,receipt_ref)
    b=effective['branches'][branch]
    if prepared['repairedCheckpoint']!=verified['branches'][branch]['checkpoint'] or prepared['library']!=b['library']:
        raise ValueError('fresh CTS input changed after preparation')
    tech=Tech();design=Design(tech);design.readDb(str(checked(prepared['repairedCheckpoint'])))
    for lef in b['additionalLefs']: tech.readLef(str(checked(lef)))
    tcl.evaluate(design,'set_thread_count 1\nread_liberty '+cts.quote(checked(b['library'])),out/'load-evaluation.json')
    tcl.evaluate(design,units.normalize_tcl('ACG_REPAIRED_CTS_BEFORE'),out/'units-evaluation.json')
    block=design.getBlock(); before=taps.signal_identity(block)
    reservation=json.loads(checked(b['reservation']).read_text())
    if reservation['plan'] is not None:
        taps.audit_reservation(block,reservation['plan'])
        rendered=b['renderReservation']; master=rendered['actualTapMaster']
        if taps.native_master(block.getDb(),master['name'])!=master or block.getDb().getTech().getDbUnitsPerMicron()!=rendered['dbu']:
            raise ValueError('fresh CTS actual tap master or DBU differs')
    tcl.evaluate(design,checked(prepared['renderedScript']).read_text(),out/'cts-evaluation.json')
    after=taps.signal_identity(block);physical=audit_geometry(*geometry(block))
    if reservation['plan'] is not None: taps.audit_reservation(block,reservation['plan'])
    for name in ('4_cts.odb','4_cts.def','4_cts.v','pins.tsv'):
        p=out/name
        if not p.is_file() or p.stat().st_size==0: raise ValueError('missing actual CTS artifact: '+name)
    fresh=odb.dbDatabase.create();odb.read_db(fresh,str(out/'4_cts.odb'));reopened=fresh.getChip().getBlock()
    if taps.signal_identity(reopened)!=after or audit_geometry(*geometry(reopened))!=physical:
        raise ValueError('serialized CTS identity or geometry differs')
    if reservation['plan'] is not None: taps.audit_reservation(reopened,reservation['plan'])
    result=dict(schemaVersion='acg.repaired-cts-lineage.v3',status='STRUCTURAL_CTS_ONLY',branch=branch,
        repairRequest=request_ref,repairReceipt=receipt_ref,preparation=reference(out/'preparation.json'),
        sourceCheckpoint=prepared['repairedCheckpoint'],library=prepared['library'],reservation=b['reservation'],
        sourceSignalIdentity=before,finalSignalIdentity=after,finalGeometryAudit=physical,
        checkpoint=reference(out/'4_cts.odb'),finalDef=reference(out/'4_cts.def'),
        finalVerilog=reference(out/'4_cts.v'),observation=reference(out/'pins.tsv'),
        script=prepared['renderedScript'],scopedReport=prepared['scopedReport'],
        inputCapInventory=prepared['inputCapInventory'],eligibleForFlow=False,eligibleForPpa=False)
    (out/'lineage.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print('ACG_REPAIRED_CTS_SERIALIZED',flush=True)
    return result

if __name__=='__main__':
    import sys
    if len(sys.argv)!=14 or sys.argv[1]!='native':
        raise SystemExit('native REQUEST_PATH REQUEST_SHA RECEIPT_PATH RECEIPT_SHA BRANCH OUTPUT')
    native(dict(path=sys.argv[2],sha256=sys.argv[3]),dict(path=sys.argv[4],sha256=sys.argv[5]),dict(path=sys.argv[6],sha256=sys.argv[7]),dict(path=sys.argv[8],sha256=sys.argv[9]),dict(path=sys.argv[10],sha256=sys.argv[11]),sys.argv[12],sys.argv[13])
