import copy, unittest
from pathlib import Path
from unittest.mock import patch
import fresh_post_cts_pg_v2 as pg

class PgDischargeTests(unittest.TestCase):
    def setUp(self):
        self.top={'policySchema':'acg.repair-equivalent-replacement-policy.v1','expectedRails':{'POWER':'VDD','GROUND':'VSS'},'insertedCount':1,'unboundInsertedPgPins':2,'insertedInstances':[{'instance':'buf','master':'m','pg':{'VPWR':{'type':'POWER','net':None},'VGND':{'type':'GROUND','net':None}}}]}
        self.before={'terminals':[{'instance':'buf','pin':p,'type':t,'net':None,'netType':None,'special':False} for p,t in [('VPWR','POWER'),('VGND','GROUND')]]}
        self.after=copy.deepcopy(self.before)
        for x in self.after['terminals']:
            x.update(net='VDD' if x['type']=='POWER' else 'VSS',netType=x['type'],special=True)
    def runcheck(self): return pg.verify_repair_pg_discharge(self.top,self.before,self.after)
    def test_actual_pending_pins_discharged(self):
        self.assertEqual(self.runcheck(),dict(status='ALL_INSERTED_PG_BOUND',instances=1,terminals=2,formerlyUnbound=2))
    def test_missing_crossed_wrong_type_or_nonspecial_rejected(self):
        for change in ('missing','crossed','wrongtype','nonspecial','wrongpending'):
            with self.subTest(change=change):
                before=copy.deepcopy(self.before); after=copy.deepcopy(self.after); top=copy.deepcopy(self.top)
                if change=='missing':after['terminals'].pop()
                if change=='crossed':after['terminals'][0]['net']='VSS'
                if change=='wrongtype':after['terminals'][0]['netType']='GROUND'
                if change=='nonspecial':after['terminals'][0]['special']=False
                if change=='wrongpending':top['unboundInsertedPgPins']=1
                with self.assertRaises(ValueError):pg.verify_repair_pg_discharge(top,before,after)
    def test_validate_phase_checks_both_branch_ledgers(self):
        request={'path':'request'}
        for branch in ('reference','treatment'):
            work=Path('/run')/branch/'reconnect'; origin={'path':branch+'.odb'}
            before=copy.deepcopy(self.before);after=copy.deepcopy(self.after)
            before['odb']=origin;after['odb']={'path':str(work/'reconnected.odb')}
            actual=dict(schemaVersion=pg.SCHEMA,status='RECONNECTED_ONLY',request=request,branch=branch,phase='reconnect',eligibleForFlow=False,eligibleForPpa=False,input=origin,checkpoint=after['odb'],before={'path':str(work/'before.json')},after={'path':str(work/'after.json')},physical={'path':str(work/'physical.json')},counts={},repairPgDischarge=self.runcheck())
            values={str(work/'phase-result.json'):actual,str(work/'before.json'):before,str(work/'after.json'):after,branch+'-repair':{'topology':self.top}}
            req={'branches':{branch:{'checkpoint':origin,'repairResult':{'path':branch+'-repair'}}}}
            def fake_read(r):return values[r['path']]
            with patch.object(pg,'ref',side_effect=lambda p:{'path':str(p)}),patch.object(pg,'read',side_effect=fake_read),patch.object(pg.placement,'direct_refs'),patch.object(pg.invariant,'validate_reconnect',return_value={}):
                pg.validate_phase(req,request,branch,'reconnect',work)
                after['terminals'][0]['net']='VSS'
                with self.assertRaises(ValueError):pg.validate_phase(req,request,branch,'reconnect',work)
    def test_pair_verifier_runs_actual_reconnect_gate_for_each_branch(self):
        request={'path':'/run/prepared/request.json'}; receipt_ref={'path':'/run/native/receipt.json'}; stage={'path':'stage'}; lease={'cpu':11}; lease_ref={'path':'lease'}
        req={'nativeRoot':'/run/native','stageInput':stage,'runId':'id','recipe':{},'commonLockSha256':'lock','predecessor':{},'branches':{},'effective':{},'common':{}}
        receipt=dict(schemaVersion=pg.SCHEMA,status='GEOMETRY_ONLY_PG_PAIR',request=request,lease=lease_ref,stageInput=stage,runId='id',recipe={},commonLockSha256='lock',predecessor={},branches={},inputsUnchanged=True,elapsedSeconds=1,eligibleForFlow=False,eligibleForPpa=False)
        values={'lease':lease};called=[];orig=pg.validate_phase
        for branch in ('reference','treatment'):
            root=Path('/run/native')/branch;origin={'path':branch+'.odb'};req['branches'][branch]={'checkpoint':origin,'reservation':{},'repairResult':{'path':branch+'-repair'}};values[branch+'-repair']={'topology':self.top};receipt['branches'][branch]={}
            for phase in pg.PHASES:
                work=root/phase;process=dict(pid=100,pgid=100,argv=['native'],exitCode=0,groupAbsent=True,liveMembers=[],elapsedSeconds=1)
                receipt['branches'][branch][phase]=dict(process=process,nativeLog={'path':str(root/(phase+'.log'))},result={'path':str(work/'phase-result.json')})
                if phase=='reconnect':
                    before=copy.deepcopy(self.before);after=copy.deepcopy(self.after);before['odb']=origin;after['odb']={'path':str(work/'reconnected.odb')}
                    values[str(work/'before.json')]=before;values[str(work/'after.json')]=after
                    values[str(work/'phase-result.json')]=dict(schemaVersion=pg.SCHEMA,status='RECONNECTED_ONLY',request=request,branch=branch,phase=phase,eligibleForFlow=False,eligibleForPpa=False,input=origin,checkpoint=after['odb'],before={'path':str(work/'before.json')},after={'path':str(work/'after.json')},physical={'path':str(work/'physical.json')},counts={},repairPgDischarge=self.runcheck())
        values['receipt']=receipt
        def read(r):return values['receipt' if r==receipt_ref else r['path']]
        def phase(req,r,b,phase,work):
            if phase=='reconnect':
                called.append(b);return orig(req,r,b,phase,work)
            return {'checkpoint':{},'readback':{},'physical':{}}
        with patch.object(pg,'read',side_effect=read),patch.object(pg,'recheck',return_value=req),patch.object(pg,'checked',side_effect=lambda r:Path(r['path'])),patch.object(pg,'lease_shape',return_value=lease),patch.object(pg,'native_argv',return_value=['native']),patch.object(pg,'ref',side_effect=lambda p:{'path':str(p)}),patch.object(pg.proof,'live_group_members',return_value=[]),patch.object(pg.placement,'direct_refs'),patch.object(pg.invariant,'validate_reconnect',return_value={}),patch.object(pg,'validate_phase',side_effect=phase):
            pg.verify(stage,receipt_ref);self.assertEqual(called,['reference','treatment'])
            values['/run/native/treatment/reconnect/after.json']['terminals'][0]['net']='VSS'
            with self.assertRaises(ValueError):pg.verify(stage,receipt_ref)

    def test_missing_ledger_or_duplicate_rejected(self):
        self.top['insertedInstances'].append(copy.deepcopy(self.top['insertedInstances'][0]));self.top['insertedCount']=2
        with self.assertRaises(ValueError):self.runcheck()

if __name__=='__main__':unittest.main()
