import sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts/acg_cellgen'))
import repaired_area_placement_v1 as p

class HandoffTest(unittest.TestCase):
    def paired(self):
        return {'schemaVersion':p.floor.SCHEMA,'status':'PAIRED_FLOORPLAN_ONLY_SERIALIZED','request':'floor','inputsUnchanged':True,'eligibleForFlow':False,'eligibleForPpa':False,'branches':{'reference':{},'treatment':{}}}
    def test_failed_or_partial_floorplan_rejected(self):
        for status in ('FAILED','FLOORPLAN_ONLY_SERIALIZED'):
            r=self.paired();r['status']=status
            with patch.object(p,'read',side_effect=[{},r]),patch.object(p.floor,'recheck',return_value={}):
                with self.assertRaisesRegex(ValueError,'paired floorplan'):p.floor_evidence('floor',{'path':'receipt'})
    def test_missing_branch_rejected(self):
        r=self.paired();del r['branches']['treatment']
        with patch.object(p,'read',side_effect=[{},r]),patch.object(p.floor,'recheck',return_value={}):
            with self.assertRaisesRegex(ValueError,'paired floorplan'):p.floor_evidence('floor',{'path':'receipt'})
    def test_stale_or_wrong_request_rejected(self):
        r=self.paired();r['request']='different'
        with patch.object(p,'read',side_effect=[{},r]),patch.object(p.floor,'recheck',return_value={}):
            with self.assertRaisesRegex(ValueError,'paired floorplan'):p.floor_evidence('floor',{'path':'receipt'})
    def test_modified_floorplan_seal_rejected(self):
        r=self.paired();r.update(lease={'path':'lease'},retainedFiles=[])
        r['branches']['reference']={'status':'FLOORPLAN_ONLY_SERIALIZED','seal':{'path':'seal'},'checkpoint':{'path':'x'}}
        def read(ref):
            if ref=='floor': return {}
            if ref=={'path':'receipt'}: return r
            if ref=={'path':'lease'}: return {'cpu':7}
            if ref=={'path':'seal'}: return {'status':'FAILED'}
            raise AssertionError(ref)
        with patch.object(p,'read',side_effect=read),patch.object(p.floor,'recheck',return_value={}),patch.object(p.floor,'verify_lease'):
            with self.assertRaisesRegex(ValueError,'seal differs'):p.floor_evidence('floor',{'path':'receipt'})
    def test_changed_source_snapshot_rejected(self):
        with patch.object(p,'closure',return_value=[]):
            req=dict(schemaVersion=p.SCHEMA,status='PREPARED_STRUCTURAL_PLACEMENT',policy=p.POLICY,policyDigest=p.digest(p.POLICY),bounds=p.BOUNDS,sources=['stale'],eligibleForFlow=False,eligibleForPpa=False)
            with self.assertRaisesRegex(ValueError,'policy/source'):p.recheck(req)
    def test_candidate_reservation_must_match_new_floorplan(self):
        floor_request={'path':'request'};floor_receipt={'path':'receipt'}
        actual={b:dict(checkpoint={'path':b},reservation={'path':b+'-new'}) for b in ('reference','treatment')}
        pair={'branches':{b:dict(seal={'path':b+'-seal'},result={'path':b+'-result'}) for b in actual}}
        req=dict(schemaVersion=p.SCHEMA,status='PREPARED_STRUCTURAL_PLACEMENT',policy=p.POLICY,policyDigest=p.digest(p.POLICY),bounds=p.BOUNDS,sources=[],eligibleForFlow=False,eligibleForPpa=False,floorplanRequest=floor_request,floorplanReceipt=floor_receipt,openroad='openroad',branches={})
        for b in actual:req['branches'][b]=dict(floorplanSeal=pair['branches'][b]['seal'],floorplanResult=pair['branches'][b]['result'],checkpoint=actual[b]['checkpoint'],reservation=actual[b]['reservation'])
        req['branches']['treatment']['reservation']={'path':'old-reservation'}
        with patch.object(p,'closure',return_value=[]),patch.object(p,'floor_evidence',return_value=({'openroad':'openroad'},actual)),patch.object(p,'read',return_value=pair):
            with self.assertRaisesRegex(ValueError,'branch or runtime'):p.recheck(req)
    def test_completed_receipt_rejects_wrong_process(self):
        request={'path':'request','sha256':'a'};rr={'path':'receipt'};lease={'path':'lease'}
        item={'status':'SCOPED_STRUCTURAL_REPAIR','request':request,'branch':'reference','stage':'place',
              'result':{'path':'/tmp/reference-place/result.json'},'seal':{'path':'seal'},'process':{'argv':['wrong'],'exitCode':0,'groupAbsent':True,'liveMembers':[],'elapsedSeconds':1}}
        receipt=dict(schemaVersion=p.SCHEMA,status='PAIRED_REFLOORPLANNED_STRUCTURAL_PLACEMENT',request=request,lease=lease,
            inputsUnchanged=True,activity=p.POLICY['activity'],power=p.POLICY['power'],eligibleForFlow=False,eligibleForPpa=False,
            elapsedSeconds=5,retainedFiles=[],branches={'reference':item,'treatment':{}})
        def read(ref):
            if ref==request:return {}
            if ref==rr:return receipt
            if ref==lease:return {'cpu':7}
            if ref=={'path':'seal'}:return {k:v for k,v in item.items() if k!='seal'}
            raise AssertionError(ref)
        with patch.object(p,'read',side_effect=read),patch.object(p,'recheck',return_value=({},{})),patch.object(p,'verify_lease'),patch.object(p,'stage_argv',return_value=['expected']):
            with self.assertRaisesRegex(ValueError,'process/branch/seal'):p.verify(request,rr)
    def test_limits_and_common_500ps_policy(self):
        self.assertEqual(p.BOUNDS['nativeSecondsPerCall'],[900,900]);self.assertEqual(p.BOUNDS['wallSeconds'],2100)
        self.assertEqual((p.POLICY['maxTransitionNs'],p.POLICY['maxCapacitancePf'],p.POLICY['maxFanout']),(0.5,0.04,20))

if __name__=='__main__':unittest.main()
