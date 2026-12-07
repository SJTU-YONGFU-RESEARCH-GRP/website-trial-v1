import copy,json,sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts/acg_cellgen'))
import repaired_cts_refloorplan_lineage_v1 as m

class RepairedCtsRefloorplanTest(unittest.TestCase):
    def fixture(self):
        effective={'branches':{b:{'reservation':'old','library':b+'-lib'} for b in ('reference','treatment')}}
        actual={b:dict(legalPlacement=True,electricalObservation='UNAVAILABLE_UNTIL_FRESH_CTS_CASE_ACTIVITY_RESTORE',reservation=b+'-new-taps',checkpoint=b+'-placed',sourceCheckpoint=b+'-floor',after=b+'-after') for b in effective['branches']}
        receipt={'branches':{b:{'result':b+'-result'} for b in effective['branches']}}
        def read(ref):
            if ref=='receipt': return receipt
            if ref=='request': return {'floorplanRequest':'floor'}
            if ref=='floor': return {'branches':{b:{'reservation':b+'-original','tapMaster':b+'-master'} for b in ('reference','treatment')}}
            if ref.endswith('-original'): return {'dbu':1000}
            if ref.endswith('-new-taps'): return {'plan':None}
            return {'instances':[1,2]}
        return effective,actual,read
    def test_uses_authenticated_new_reservations(self):
        effective,actual,read=self.fixture()
        with patch.object(m.placement,'verify',return_value=(effective,actual)),patch.object(m.placement,'read',side_effect=read):
            out,derived=m.verify('request','receipt')
        self.assertEqual(derived['branches']['reference']['reservation'],'reference-new-taps')
        self.assertEqual(effective['branches']['reference']['reservation'],'old')
        self.assertEqual(out['branches']['treatment']['sourceCheckpoint'],'treatment-floor')
    def test_actual_new_and_prior_reservation_shapes(self):
        base=Path('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/tap-reservation-preparation-v1/actual-plan-v5/common-prects-data-repair-preparation-v1/actual-drive-model-v5/timing-model-v4/prospective-500ps-insertion-v4/repaired-area-floorplan-executable-v1/actual-preparation-v4')
        floor=json.loads((base/'request.json').read_text())
        for branch in ('reference','treatment'):
            actual=json.loads((base/'actual'/branch/'result.json').read_text())
            current=json.loads(Path(actual['reservation']['path']).read_text())
            old=json.loads(Path(floor['branches'][branch]['reservation']['path']).read_text())
            derived=m.render_reservation(current,old,floor['branches'][branch]['tapMaster'])
            self.assertEqual(derived['dbu'],old['dbu'])
            if branch=='reference':
                self.assertEqual(derived['actualTapMaster'],old['actualTapMaster'])
                bad=copy.deepcopy(current);bad['plan']['insertions'][0]['master']='wrong'
                with self.assertRaises(ValueError):m.render_reservation(bad,old,floor['branches'][branch]['tapMaster'])
            else:self.assertIsNone(derived['plan'])
    def test_unlegalized_branch_rejected(self):
        effective,actual,read=self.fixture();actual['treatment']['legalPlacement']=False
        with patch.object(m.placement,'verify',return_value=(effective,actual)),patch.object(m.placement,'read',side_effect=read):
            with self.assertRaises(ValueError):m.verify('request','receipt')
    def test_failed_or_floorplan_only_receipt_propagates(self):
        with patch.object(m.placement,'verify',side_effect=ValueError('completed paired placement required')):
            with self.assertRaisesRegex(ValueError,'completed paired placement'):m.verify('request','receipt')
    def test_old_activity_claim_rejected(self):
        effective,actual,read=self.fixture();actual['reference']['electricalObservation']='PASS'
        with patch.object(m.placement,'verify',return_value=(effective,actual)),patch.object(m.placement,'read',side_effect=read):
            with self.assertRaises(ValueError):m.verify('request','receipt')
if __name__=='__main__':unittest.main()
