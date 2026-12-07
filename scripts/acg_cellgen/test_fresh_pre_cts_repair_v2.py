import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch
import fresh_pre_cts_repair_v2 as repair

class StubPath:
    def read_text(self): return 'source'

class RepairPolicyTests(unittest.TestCase):
    def setUp(self):
        self.before={'instances':{'a':{'pg':{'P':{'type':'POWER','net':'VDD'},'G':{'type':'GROUND','net':'VSS'}}}}}
        self.after={'instances':{}}
        self.branch={'lefs':[{'path':'selected.lef'}], 'additionalLefs':[], 'library':{'path':'selected.lib'}, 'allowedMasters':['m']}
        self.cap={'rowAreaDbu2':9000000,'dbuPerUm':1000,'originalAreaDbu2':1000000,'instanceAreaDbu2':4500000,'addedAreaDbu2':3500000}
        self.proof={'resizeAreaDeltaUm2':'1.5','insertedByMaster':{'m':{'totalAreaUm2':'2.0'}},'unboundInsertedPgPins':4}
    def invoke(self,cap=None,before=None):
        with patch.object(repair,'checked',return_value=StubPath()), patch.object(repair.semantics,'library_cells',return_value={'m':'cell'}), patch.object(repair,'lef_blocks',return_value={'m':'lef'}), patch.object(repair.semantics,'audit_repair',return_value=self.proof.copy()) as audit:
            out=repair.audited_policy(before or self.before,self.after,self.branch,cap or self.cap)
            self.assertEqual(audit.call_args.args[-1],{'POWER':'VDD','GROUND':'VSS'})
            return out
    def test_area_and_pg_pending(self):
        out=self.invoke();self.assertEqual(out['actualAreaIncreaseDbu2'],3500000)
        self.assertTrue(out['downstreamPgBindingRequired']);self.assertFalse(out['eligibleForFlow']);self.assertFalse(out['eligibleForPpa'])
    def test_mismatched_capacity_rejected(self):
        cap=dict(self.cap,addedAreaDbu2=3500001)
        with self.assertRaises(ValueError):self.invoke(cap=cap)
        cap=dict(self.cap,dbuPerUm=True)
        with self.assertRaises(ValueError):self.invoke(cap=cap)
    def test_capacity_boundary_and_invalid_values(self):
        for n in (4500000, 4499999, 0, float('nan'), True):
            with self.subTest(row=n), self.assertRaises(ValueError): self.invoke(cap=dict(self.cap,rowAreaDbu2=n))
        self.assertEqual(self.invoke(cap=dict(self.cap,rowAreaDbu2=4500001))['actualAreaIncreaseDbu2'],3500000)
    def test_validate_stage_binds_distinct_branches_and_sources(self):
        branches={            'reference':dict(self.branch,placedCheckpoint={'path':'ref.odb'}),
            'treatment':dict(self.branch,library={'path':'treat.lib'},placedCheckpoint={'path':'treat.odb'}),
        }
        req={'policyDigest':'policy','effective':{'branches':branches}}
        request={'path':'request'}; calls=[]
        def audit(before,after,branch,capacity):
            calls.append(branch['library']['path']);return {'proof':'same policy'}
        def read(ref):return {'capacity':self.cap,'constraints':{},'before':self.before,'after':self.after}[ref['id']]
        with patch.object(repair,'read',side_effect=read), patch.object(repair,'checked',return_value=StubPath()), patch.object(repair,'constraints_readback',return_value={}), patch.object(repair,'audited_policy',side_effect=audit), patch.object(repair,'preserve_original_pg'),patch.object(repair.proof,'owned'):
            for name in ('reference','treatment'):
                work=Path('/run')/name
                actual=dict(schemaVersion=repair.SCHEMA,status='COMPLETED_INSERTION_ONLY',request=request,branch=name,stage='insert',policyDigest='policy',activity=repair.POLICY['activity'],power=repair.POLICY['power'],legalPlacement=False,eligibleForFlow=False,eligibleForPpa=False,insertionSeal=None,constraints={},constraintExport={},constraintReadback={'id':'constraints'},capacity=self.cap,capacityReport={'id':'capacity'},checkpoint={'path':str(work/'repair-design.odb')},sourceCheckpoint=branches[name]['placedCheckpoint'],before={'id':'before'},after={'id':'after'},topology={'proof':'same policy'})
                repair.validate_stage(req,request,name,work,'ACG_REPAIR_INSERTION_SERIALIZED',actual)
                if name=='treatment':
                    actual['sourceCheckpoint']=branches['reference']['placedCheckpoint']
                    with self.assertRaises(ValueError):repair.validate_stage(req,request,name,work,'ACG_REPAIR_INSERTION_SERIALIZED',actual)
        self.assertEqual(calls,['selected.lib','treat.lib'])
    def test_initial_reservation_is_exact_branch_and_not_future_floorplan(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            for stage in ('initial-placement','floorplan'):
                for branch in ('reference','treatment'):
                    p=repair.flow.stage_path(root,stage)/'native'/branch/'reservation.json'
                    p.parent.mkdir(parents=True);p.write_text('{}')
            for branch in ('reference','treatment'):
                current=repair.flow.stage_path(root,'initial-placement')/'native'/branch/'reservation.json'
                future=repair.flow.stage_path(root,'floorplan')/'native'/branch/'reservation.json'
                repair.checked_initial_reservation(root,branch,repair.ref(current))
                with self.assertRaises(ValueError):repair.checked_initial_reservation(root,branch,repair.ref(future))
                other='reference' if branch=='treatment' else 'treatment'
                with self.assertRaises(ValueError):repair.checked_initial_reservation(root,other,repair.ref(current))
    def test_missing_or_crossed_rails_rejected(self):
        before={'instances':{'a':{'pg':{'P':{'type':'POWER','net':'VDD'}}}}}
        with self.assertRaises(ValueError):self.invoke(before=before)
        before={'instances':{'a':{'pg':{'P':{'type':'POWER','net':'VDD'},'G':{'type':'GROUND','net':'VDD'}}}}}
        with self.assertRaises(ValueError):self.invoke(before=before)

if __name__=='__main__': unittest.main()
