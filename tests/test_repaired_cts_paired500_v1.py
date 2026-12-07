import sys, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts/acg_cellgen'))
import repaired_cts_paired500_lineage_v1 as subject

class Paired500LineageTest(unittest.TestCase):
    def run_case(self, receipt, policy=None):
        request={'insertionReceipt': {'path':'prior','sha256':'p'}}
        def read(ref):
            return request if ref == 'request' else receipt
        with patch.object(subject,'read',side_effect=read), patch.object(subject.repair,'recheck',return_value={}), patch.object(subject.repair,'POLICY',policy or subject.repair.POLICY):
            return subject.verify('request','receipt')
    def receipt(self):
        return dict(schemaVersion=subject.repair.SCHEMA,status='PAIRED_SCOPED_STRUCTURAL_REPAIR_V4_INSERTIONS',
            request='request',inputsUnchanged=True,activity=subject.repair.POLICY['activity'],power=subject.repair.POLICY['power'],
            eligibleForFlow=False,eligibleForPpa=False,elapsedSeconds=1,branches={'reference':{},'treatment':{}})
    def test_insertion_only_is_not_legalized_pair(self):
        r=self.receipt();r['status']='PAIRED_INSERTION_ONLY'
        with self.assertRaisesRegex(ValueError,'completed paired'):self.run_case(r)
    def test_failed_pair_rejected(self):
        r=self.receipt();r['status']='FAILED'
        with self.assertRaisesRegex(ValueError,'completed paired'):self.run_case(r)
    def test_one_branch_rejected(self):
        r=self.receipt();del r['branches']['treatment']
        with self.assertRaisesRegex(ValueError,'completed paired'):self.run_case(r)
    def test_bad_branch_identity_rejected_after_paired_receipt(self):
        from unittest.mock import MagicMock
        r=self.receipt(); r.update(lease={'path':'lease'},retainedFiles=[])
        r['branches']['reference']={'status':'SCOPED_STRUCTURAL_REPAIR','request':'other','branch':'reference','stage':'place'}
        request={'insertionReceipt':{'path':'prior'}}
        def read(ref):
            if ref=='request': return request
            if ref=={'path':'receipt'}: return r
            if ref=={'path':'lease'}: return {'cpu':7}
            if ref=={'path':'prior'}: return {'branches':{}}
            raise AssertionError(ref)
        with patch.object(subject,'read',side_effect=read), patch.object(subject.repair,'recheck',return_value={'branches':{'reference':{}}}), patch.object(subject.repair,'verify_lease'):
            with self.assertRaisesRegex(ValueError,'branch identity'):
                subject.verify('request',{'path':'receipt'})
    def test_mutated_stage_seal_rejected(self):
        r=self.receipt(); r.update(lease={'path':'lease'},retainedFiles=[])
        r['branches']['reference']={'status':'SCOPED_STRUCTURAL_REPAIR','request':'request','branch':'reference','stage':'place','seal':{'path':'seal'}}
        request={'insertionReceipt':{'path':'prior'}}
        def read(ref):
            if ref=='request': return request
            if ref=={'path':'receipt'}: return r
            if ref=={'path':'lease'}: return {'cpu':7}
            if ref=={'path':'prior'}: return {'branches':{}}
            if ref=={'path':'seal'}: return {'status':'FAILED'}
            raise AssertionError(ref)
        with patch.object(subject,'read',side_effect=read), patch.object(subject.repair,'recheck',return_value={'branches':{'reference':{}}}), patch.object(subject.repair,'verify_lease'):
            with self.assertRaisesRegex(ValueError,'seal differs'):
                subject.verify('request',{'path':'receipt'})
    def test_wrong_transition_rejected(self):
        policy=dict(subject.repair.POLICY,maxTransitionNs=0.1)
        with self.assertRaisesRegex(ValueError,'500 ps'):self.run_case(self.receipt(),policy)
    def test_changed_request_identity_rejected(self):
        r=self.receipt();r['request']='other'
        with self.assertRaisesRegex(ValueError,'completed paired'):self.run_case(r)
    def test_lost_input_integrity_rejected(self):
        r=self.receipt();r['inputsUnchanged']=False
        with self.assertRaisesRegex(ValueError,'completed paired'):self.run_case(r)

if __name__=='__main__':unittest.main()
