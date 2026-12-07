"""Installed floorplan-only API fixture, two exact selected-library contexts.
Synthetic signal chain/rows only; no GPL/DPL, optimizer, CTS, RC or activity.
"""
import json,sys,time,os
from pathlib import Path
import repaired_area_floorplan_stage_v1 as stage
physical=stage.physical
ref,checked=stage.ref,stage.checked
SCHEMA='acg.repaired-area-floorplan-tiny.v1'

def recheck(plan):
    from measured_characterization_v1 import references
    if (plan.get('schemaVersion')!=SCHEMA or plan.get('sources')!=stage.closure()+[ref(__file__)]
        or plan.get('policy')!=physical.POLICY or plan.get('tracks')!=ref(stage.TRACK_SOURCE)
        or plan.get('maximumNativeSeconds')!=30 or plan.get('cleanupSeconds')!=3):raise ValueError('fixture closure/policy/bounds differs')
    for r in references(plan):checked(r)
    if [c['branch'] for c in plan['cases']]!=['reference','treatment']:raise ValueError('fixture contexts differ')
    return plan

def native(plan_ref):
    from openroad import Tech,Design
    import odb
    import common_eda_units_v1 as units
    import checked_tcl_eval_v1 as tcl
    plan=recheck(json.loads(checked(plan_ref).read_text()));work=Path(plan['nativeOutput']);work.mkdir(exist_ok=False);results={}
    for case in plan['cases']:
        out=work/case['branch'];out.mkdir();tech=Tech();tech.readLef(str(checked(case['technology'])))
        for r in case['lefs']:tech.readLef(str(checked(r)))
        design=Design(tech);design.readLiberty(str(checked(case['library'])));design.readDef(str(checked(case['def'])))
        block=design.getBlock();db=block.getDb()
        tcl.evaluate(design,'set_thread_count 1\n'+units.normalize_tcl('ACG_TINY_'+case['branch'].upper()),out/'units.json')
        for inst in block.getInsts():
            for term in inst.getITerms():
                kind=str(term.getMTerm().getSigType())
                if kind in ('POWER','GROUND'):term.connect(block.findNet('VDD' if kind=='POWER' else 'VSS'))
        catalog=json.loads(checked(plan['contactCatalog']).read_text());selected=[case['master']]
        old=physical.taps.prepare_native(block,db,catalog,selected,case['tapMaster'])
        # Deliberately seed stale old-die track objects before initialize_floorplan.
        tcl.evaluate(design,'source {'+str(checked(plan['tracks']))+'}',out/'old-tracks.json')
        if not physical.track_inventory(block,db.getTech()):raise ValueError('fixture did not seed old grids')
        before=stage.insertion.base.snapshot(block)
        report=physical.apply_floorplan(design,db,old,catalog,selected,case['tapMaster'],plan['tracks'],out/'floorplan-evaluation.json')
        after=stage.insertion.base.snapshot(block)
        if not report['trackReplacement']['before'] or report['trackReplacement']['afterReset']!={}:raise ValueError('replacement witness missing')
        checkpoint=out/'floorplanned.odb';design.writeDb(str(checkpoint));design.writeDef(str(out/'floorplanned.def'))
        fresh=odb.dbDatabase.create();odb.read_db(fresh,str(checkpoint));loaded=fresh.getChip().getBlock()
        if stage.insertion.base.snapshot(loaded)!=after:raise ValueError('fresh fixture graph/master/PG/seed identity differs')
        if stage.canonical(stage.geometry(loaded))!=stage.canonical(stage.geometry(block)):raise ValueError('fresh fixture rows differ')
        if report['reservation']['plan'] is not None:physical.taps.audit_reservation(loaded,report['reservation']['plan'])
        if stage.canonical(physical.physical_grid(loaded,fresh.getTech()))!=stage.canonical({k:v for k,v in report['physicalGrid'].items() if k!='tracks'}):raise ValueError('fresh fixture grids/pins differ')
        document=dict(status='PASS',branch=case['branch'],checkpoint=ref(checkpoint),report=report,before=before,after=after)
        target=out/'audit.json';target.write_text(json.dumps(document,indent=2)+'\n');results[case['branch']]=ref(target)
    receipt=dict(schemaVersion=SCHEMA,status='PASS',plan=plan_ref,branches=results,syntheticRows=True,mechanismOnly=True,eligibleForFlow=False,eligibleForPpa=False)
    (work/'receipt.json').write_text(json.dumps(receipt,indent=2)+'\n');print('ACG_REPAIRED_AREA_FLOORPLAN_TINY_PASS',flush=True)

def verify_lease(plan_ref,lease_ref,output,affinity):
    l=json.loads(checked(lease_ref).read_text())
    expected=dict(schemaVersion='acg.scheduler.allocation.v1',task='repaired-area-floorplan-tiny-v1',plan=plan_ref,planSha256=plan_ref['sha256'],output=str(Path(output).resolve()),threads=1,serialCalls=1,nativeSecondsPerCall=[30],cleanupSecondsPerCall=3,wallSeconds=90,maxSeconds=90,noRetry=True)
    if any(type(l.get(k)) is not type(v) or l.get(k)!=v for k,v in expected.items()) or type(l.get('cpu')) is not int or set(affinity)!={l['cpu']}:raise ValueError('fixture lease/affinity differs')

def execute(plan_ref,lease_ref,output):
    from cts_checkpoint_v2 import run_native
    started=time.monotonic();plan=recheck(json.loads(checked(plan_ref).read_text()));verify_lease(plan_ref,lease_ref,output,os.sched_getaffinity(0))
    work=Path(output);work.mkdir(exist_ok=False);r=dict(status='FAILED',plan=plan_ref,lease=lease_ref,process={})
    try:
        command=[plan['openroad']['path'],'-no_init','-exit','-python',str(Path(__file__).resolve()),'native',plan_ref['path'],plan_ref['sha256']]
        run_native(command,work/'native.log',30,r['process'])
        actual=json.loads((Path(plan['nativeOutput'])/'receipt.json').read_text())
        p=r['process']
        if p.get('exitCode')!=0 or p.get('groupAbsent') is not True or p.get('liveMembers')!=[] or p.get('argv')!=command or p.get('elapsedSeconds',999)>33 or actual.get('status')!='PASS' or actual.get('plan')!=plan_ref:raise ValueError('fixture actual process/readback differs')
        r.update(status='PASS',nativeReceipt=ref(Path(plan['nativeOutput'])/'receipt.json'),branches=actual['branches'],nativeLog=ref(work/'native.log'))
    except BaseException as error:r['error']=type(error).__name__+': '+str(error);raise
    finally:
        try:checked(plan_ref);checked(lease_ref);recheck(plan);r['inputsUnchanged']=True
        except BaseException as error:r.update(status='FAILED',inputsUnchanged=False,rehashError=str(error))
        r.update(elapsedSeconds=time.monotonic()-started,eligibleForFlow=False,eligibleForPpa=False)
        if r['elapsedSeconds']>90:r.update(status='FAILED',deadlineExceeded=True)
        (work/'receipt.json').write_text(json.dumps(r,indent=2)+'\n')
    if r['status']!='PASS':raise ValueError('fixture postflight failed')
    return r

if __name__=='__main__':
    action,path,sha,*extra=sys.argv[1:];r=dict(path=path,sha256=sha)
    if action=='native' and not extra:native(r)
    elif action=='execute' and len(extra)==3:execute(r,dict(path=extra[0],sha256=extra[1]),extra[2])
    else:raise ValueError('invalid fixture invocation')
