import json, math, tempfile, unittest
from pathlib import Path
import fresh_ppa_v1 as p

class TestFreshPpa(unittest.TestCase):
    def test_extraction_and_power_grid_order(self):
        s=p.measurement_tcl(Path('/tmp/ppa'))
        terms=['define_process_corner','extract_parasitics','write_spef','read_spef','set_pdnsim_net_voltage -net VDD -voltage 1.8','analyze_power_grid -net VDD','set_pdnsim_net_voltage -net VSS -voltage 0.0','analyze_power_grid -net VSS','report_power_metric']
        self.assertEqual(sorted(s.index(x) for x in terms),[s.index(x) for x in terms])
    def test_native_metrics_are_required_and_finite(self):
        v={'scan__timing__setup__wns':-0.2,'scan__timing__setup__tns':-1.,'scan__power__total':0.,'scan__design__instance__area':1.}
        log=('ACG_PDN_VDD_BEGIN\nWorstcase IR drop: 0.01 V\nACG_PDN_VDD_END\n'
             'ACG_PDN_VSS_BEGIN\nWorstcase IR drop: 0.0 V\nACG_PDN_VSS_END\n'
             'ACG_PPA_CLOCK 636f72655f636c6b 636c6b5f69\nACG_PPA_TIMING 100 5 95\n')
        x=p.metrics(v,log)
        self.assertEqual(x['irDropVDDV'],0.01); self.assertEqual(x['irDropVSSV'],0.)
        self.assertEqual(x['worstSetupSlackNs'],5.); self.assertAlmostEqual(x['estimatedFmaxMHz'],1000/95)
        p.metrics(v,log,{'name':'core_clk','source':'clk_i','periodNs':100.})
        with self.assertRaises(ValueError):p.metrics(v,log,{'name':'core_clk','source':'wrong','periodNs':100.})
        late=p.metrics(v,log.replace('ACG_PPA_TIMING 100 5 95','ACG_PPA_TIMING 100 -5 105'))
        self.assertEqual(late['worstSetupSlackNs'],-5.); self.assertAlmostEqual(late['estimatedFmaxMHz'],1000/105)
        with self.assertRaises(ValueError):p.metrics(v,log.replace('ACG_PDN_VSS_BEGIN','ACG_PDN_VDD_BEGIN'))
        for bad in (float('nan'),True,None):
            w=dict(v);w['scan__power__total']=bad
            with self.assertRaises(ValueError):p.metrics(w,log)
        for malformed in ('',log.replace('ACG_PDN_VSS_END',''),log.replace('ACG_PPA_TIMING 100 5 95','ACG_PPA_TIMING 100 nan 95'),log.replace('ACG_PPA_TIMING 100 5 95','ACG_PPA_TIMING 100 100 95')):
            with self.assertRaises(ValueError):p.metrics(v,malformed)
    def test_final_sdc_replaces_common_source(self):
        from unittest.mock import patch
        with patch.object(p.placement.base,'render_restore',return_value='read_sdc {base}\nset_rc x\n'), patch.object(p,'checked',side_effect=lambda x:x):
            with patch.object(p,'quote',side_effect=lambda x:'{'+x+'}'):
                effective={'branches':{'reference':{'manifest':{'renderedSdc':'base'}}}}
                self.assertEqual(p.restore_tcl(effective,'reference','final'),'read_sdc {final}\nset_rc x\n')
                with self.assertRaises(ValueError):p.restore_tcl({'branches':{'reference':{'manifest':{'renderedSdc':'wrong'}}}},'reference','final')
    def test_voltage_policy_is_shared_and_finite(self):
        self.assertEqual(p.POLICY['voltages'],{'VDD':1.8,'VSS':0.0})
        self.assertFalse(p.POLICY['signoff'])
    def test_missing_ppa_support_fails_closed(self):
        from unittest.mock import patch
        with patch.object(p,'read',return_value={'schemaVersion':'acg.fresh-physical-support.v1'}):
            with self.assertRaises(NotImplementedError):p.support({'physicalSupport':{}})
    def test_current_raw_tap_ledger_is_enriched_without_mutation(self):
        from unittest.mock import patch
        raw={'plan':{'insertions':[{'name':'acg_reserved_tap_1','master':'tap','pg':{'VPWR':'POWER'}}]}}
        master={'name':'tap','pg':{'VPWR':'POWER'}}
        with patch.object(p.taps,'native_master',return_value=master):
            result=p.reservation_for_activity(raw,object())
        self.assertNotIn('actualTapMaster',raw);self.assertEqual(result['actualTapMaster'],master)
        with patch.object(p.taps,'native_master',return_value={'name':'tap','pg':{}}):
            with self.assertRaises(ValueError):p.reservation_for_activity(raw,object())
        self.assertEqual(p.reservation_for_activity({'plan':None},object()),{'plan':None})
    def test_bound_and_single_thread(self):
        shape=p.lease_shape({'path':'/q','sha256':'0'*64},Path('/tmp/out'),3)
        self.assertEqual(shape['threads'],1);self.assertTrue(shape['noRetry'])
        self.assertEqual(shape['nativeSecondsPerCall'],[600,600])

if __name__=='__main__':unittest.main()
