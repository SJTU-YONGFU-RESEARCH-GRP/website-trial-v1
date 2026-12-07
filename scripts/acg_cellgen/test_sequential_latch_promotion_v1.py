"""Focused parser regressions; synthetic records are not native evidence."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sequential_latch_promotion_v1 as m


class PromotionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)

    def save(self,name,value):
        p=self.root/name;p.write_text(json.dumps(value))
        return dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest())

    def trial(self,path,coordinate,outcome,index):
        run=f'{path}-{coordinate}-{index}'
        ref=self.save(run+'.json',dict(runId=run,passed=outcome))
        return dict(path=path,coordinateSeconds=coordinate,passed=outcome,
                    runId=run,measurement=ref)

    def bracket(self):
        return dict(arc='hold_D_rise',bracket=dict(passedSeconds=dict(direct=-2e-10,independent=-2e-10),
            failedSeconds=dict(direct=-1.95e-10,independent=-1.95e-10),
            crossPath=dict(limit=.05,status='PASS',worstRelativeDifference=.025)),
            trials=[self.trial(p,c,o,n) for p in ('direct','independent')
                    for c,o in [(-2e-10,True),(-1.95e-10,False)] for n in range(2)])

    def test_signed_constraint_preserved(self):
        value,_=m.bracket_value(self.save('bracket.json',self.bracket()),'hold_D_rise','decreasing')
        self.assertEqual(value,-2e-10)

    def unequal_bracket(self,passed,failed):
        r=self.bracket();r['bracket']['passedSeconds']=dict(zip(('direct','independent'),passed))
        r['bracket']['failedSeconds']=dict(zip(('direct','independent'),failed))
        r['trials']=[self.trial(p,c,o,n) for p,a,b in zip(('direct','independent'),passed,failed)
                     for c,o in ((a,True),(b,False)) for n in range(2)]
        return self.save('unequal.json',r)

    def test_unequal_increasing_selects_larger_signed_pass(self):
        for passes,fails in [((2e-10,2.04e-10),(1.98e-10,2e-10)),
                              ((-2e-10,-1.96e-10),(-2.04e-10,-2e-10))]:
            value,_=m.bracket_value(self.unequal_bracket(passes,fails),'hold_D_rise','increasing')
            self.assertEqual(value,max(passes))

    def test_unequal_decreasing_selects_smaller_signed_pass(self):
        for passes,fails in [((2e-10,1.96e-10),(2.04e-10,2e-10)),
                              ((-2e-10,-2.04e-10),(-1.98e-10,-2e-10))]:
            value,_=m.bracket_value(self.unequal_bracket(passes,fails),'hold_D_rise','decreasing')
            self.assertEqual(value,min(passes))

    def test_bracket_cannot_contradict_or_omit_declared_direction(self):
        ref=self.save('bracket.json',self.bracket())
        for direction in ('increasing',None,'unknown',True):
            with self.assertRaisesRegex(ValueError,'direction'):
                m.bracket_value(ref,'hold_D_rise',direction)

    def test_missing_endpoint_repeat_rejected(self):
        r=self.bracket();r['trials'].pop()
        with self.assertRaisesRegex(ValueError,'repeated'):
            m.bracket_value(self.save('bracket.json',r),'hold_D_rise','decreasing')

    def test_same_run_repeated_is_not_independent_repeat(self):
        r=self.bracket();r['trials'][1]=copy.deepcopy(r['trials'][0])
        with self.assertRaisesRegex(ValueError,'repeated'):
            m.bracket_value(self.save('bracket.json',r),'hold_D_rise','decreasing')

    def test_changed_actual_measurement_rejected(self):
        r=self.bracket();Path(r['trials'][0]['measurement']['path']).write_text('{}')
        with self.assertRaisesRegex(ValueError,'hash mismatch'):
            m.bracket_value(self.save('bracket.json',r),'hold_D_rise','decreasing')

    def test_wrong_arc_rejected(self):
        with self.assertRaisesRegex(ValueError,'identity'):
            m.bracket_value(self.save('bracket.json',self.bracket()),'hold_D_fall','decreasing')

    def test_constraint_comparison_cannot_be_replaced_by_stimulus_equality(self):
        r=self.bracket();r['bracket']['crossPath']['status']='UNAVAILABLE'
        with self.assertRaisesRegex(ValueError,'5%'):
            m.bracket_value(self.save('bracket.json',r),'hold_D_rise','decreasing')

    def high(self):
        r=dict(criterion='opaque-high-isolation-at-most-20-percent-and-postcapture-at-least-80-percent-v2',
            boundary='UNKNOWN',thresholdAgreement='UNAVAILABLE',widthSeconds=4e-10,trials=[])
        for path in ('direct','independent'):
            for n in range(2):
                t=self.trial(path,4e-10,True,n)
                folder=self.root/t['runId']
                folder.mkdir()
                process=dict(cwd=str(folder),exitCode=0)
                wave=self.save(folder/'wave.dat',[0,1])
                if path=='direct':
                    t['measurement']=self.save(folder/'measurement.json',dict(runId=t['runId'],passed=True,
                        nativeProcess=process,waveform=wave))
                else:
                    del t['measurement']
                    t.update(workDir=str(folder),waveSha256=wave['sha256'],
                             processSha256=self.save(folder/'process.json',process)['sha256'],
                             deckSha256=self.save(folder/'bench.sp','pulse')['sha256'])
                t['pulseCheck']=dict(status='PASS',measuredWidthSeconds=4e-10)
                r['trials'].append(t)
        return r

    def test_censored_width_never_becomes_boundary_pass(self):
        value,meta=m.tested_high_width(self.save('pulse.json',self.high()))
        self.assertEqual(value,4e-10)
        self.assertFalse(meta['thresholdBoundaryKnown'])
        self.assertEqual(meta['thresholdCrossPath5Percent'],'UNAVAILABLE')

    def test_new_identifier_cannot_reuse_independent_waveform(self):
        r=self.high()
        r['trials'][3]=dict(r['trials'][2],runId='new-id')
        with self.assertRaisesRegex(ValueError,'reused a run or waveform'):
            m.tested_high_width(self.save('pulse.json',r))

    def test_pretend_measured_boundary_rejected(self):
        r=self.high();r['thresholdAgreement']='PASS'
        with self.assertRaisesRegex(ValueError,'censored'):
            m.tested_high_width(self.save('pulse.json',r))

    def test_actual_pulse_observation_required(self):
        r=self.high();r['trials'][0]['pulseCheck']['status']='UNAVAILABLE'
        with self.assertRaisesRegex(ValueError,'observation'):
            m.tested_high_width(self.save('pulse.json',r))

    def test_forged_cached_capacitance_rejected_after_waveform_replay(self):
        c={'kind':'negative_latch'}
        capreq=dict(contract=c,pairedEvents={},bindingReferences=[])
        request=dict(capacitanceRequest=self.save('caprequest.json',capreq),
                     capacitanceResult=self.save('caps.json',dict(records={'fake':1})))
        with patch.object(m,'replay_caps',return_value=dict(records={'fake':2})):
            with self.assertRaisesRegex(ValueError,'waveform replay'):
                m.complete_records(request,c,{}, {},{},[])

    def test_boolean_and_nonfinite_are_not_measurements(self):
        for value in (True,float('nan'),float('inf')):
            with self.assertRaises(ValueError):m.numeric(value)

    def test_missing_data_never_emits_liberty(self):
        r=m.emit({},dict(conditions=[],grids={}),{}, {},{},['G1D1Q1'])
        self.assertEqual(r['status'],'MISSING_ACTUAL_MEASUREMENTS')
        self.assertNotIn('liberty',r)
        self.assertFalse(r['eligibleForFlow'])
        self.assertFalse(r['fullCharacterizationSatisfied'])


if __name__=='__main__':unittest.main()
