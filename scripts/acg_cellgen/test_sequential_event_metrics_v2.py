import copy
import hashlib
import unittest

import sequential_event_metrics_v2 as m


class SequentialEventMetricsTest(unittest.TestCase):
    def setUp(self):
        self.event = next(e for e in m.power_events('negative_latch') if e['input']=='D' and e['before']=={'D':0,'G':0,'Q':0})
        self.context = {'schemaVersion': m.SCHEMA, 'references': {k: 'a'*64 for k in
                        ('source','gds','physicalPv','pex','models','configuration','simulator','producer','waveform','quietBaselines')},
                        'origin': 'measured', 'currentDirection': 'into-dut',
                        'sourceCurrentCalibration': {'input': -1, 'supply': -1},
                        'startSeconds': 0, 'inputT50Seconds': 1, 'endSeconds': 2,
                        'vddVolts': 3, 'vssVolts': 1, 'loadFarads': .5,
                        'plateauVerified': True, 'initializationOutsideWindow': True,
                        'maxSampleGapSeconds': 1, 'inputQuietBeforeAmps': .25,
                        'inputQuietAfterAmps': .25, 'supplyQuietBeforeWatts': 1,
                        'supplyQuietAfterWatts': 1, 'kind':'negative_latch', 'activeLevel':None, 'pvt': {'vddVolts':3,'vssVolts':1,'temperatureC':25,'corner':'tt'}, 'slewSeconds': 1}
        self.context['quietBaselinePolicy'] = {
            'schemaVersion':'acg.sequential-event-baseline-policy.v1',
            'estimator':'clipped-linear-trapezoid-mean','baselineSplit':'input-t50',
            'beforeWindowSeconds':[-3,-1], 'afterWindowSeconds':[3,5],
            'maximumSampleGapSeconds':1,'minimumDurationSeconds':1,
            'absoluteCurrentToleranceAmps':0,'relativeCurrentTolerance':.05}
        self.trace = {'timeSeconds': [0., .5, 1., 1.5, 2.],
                      'signalsVolts': {'D': [1,1.5,2,2.5,3], 'G': [1]*5,
                                       'Q': [1,1.5,2,2.5,3]},
                      'inputSourceAmps': [-1.25]*5, 'supplySourceAmps': [-2]*5}

    def stamp(self, event, context, run='run-a'):
        context=copy.deepcopy(context)
        context.pop('execution',None)
        rec={'runId':run, 'producerSha256':context['references']['producer'],
             'waveformSha256':context['references']['waveform'],
             'contextSha256':m._digest({'event':event,'context':context})}
        rec['recordSha256']=m._digest(rec)
        context['execution']=rec
        return context

    def measure(self, event, context, trace):
        return m.measure(event, self.stamp(event,context), trace)

    def test_analytic_nonzero_vss_and_load(self):
        r = self.measure(self.event, self.context, self.trace)
        self.assertEqual(r['capacitanceFarads'], 1)
        self.assertEqual(r['correctedInputChargeCoulombs'], 2)
        self.assertEqual(r['supplyEnergyJoules'], 8)
        self.assertEqual(r['eventEnergyJoules'], 4)
        self.assertFalse(r['eligibleForFlow'])
        shifted=copy.deepcopy(self.context); shifted['vddVolts'] += 7; shifted['vssVolts'] += 7; shifted['pvt']['vddVolts'] += 7; shifted['pvt']['vssVolts'] += 7
        t=copy.deepcopy(self.trace); t['signalsVolts']={k:[x+7 for x in v] for k,v in t['signalsVolts'].items()}
        self.assertEqual(self.measure(self.event, shifted, t)['eventEnergyJoules'], r['eventEnergyJoules'])
        self.assertEqual(self.measure(self.event, shifted, t)['capacitanceFarads'], r['capacitanceFarads'])

    def test_falling_charge_is_signed_and_no_load_subtraction(self):
        e = next(x for x in m.power_events('negative_latch') if x['input']=='D' and x['before']=={'D':1,'G':0,'Q':1})
        t = copy.deepcopy(self.trace)
        t['signalsVolts']['D'].reverse(); t['signalsVolts']['Q'].reverse()
        t['inputSourceAmps'] = [.75]*5
        r = self.measure(e, self.context, t)
        self.assertEqual(r['capacitanceFarads'], 1)
        self.assertEqual(r['conventionalLoadEnergyJoules'], 0)
        self.assertEqual(r['eventEnergyJoules'], 6)

    def test_wrong_sign_preserved_and_publication_rejected(self):
        t = copy.deepcopy(self.trace); t['inputSourceAmps'] = [1]*5
        r = self.measure(self.event, self.context, t)
        self.assertLess(r['capacitanceFarads'], 0)
        self.assertFalse(r['positiveCapacitanceEligible'])

    def test_negative_energy_preserved(self):
        t = copy.deepcopy(self.trace); t['supplySourceAmps'] = [0]*5
        self.assertLess(self.measure(self.event, self.context, t)['eventEnergyJoules'], 0)

    def test_time_coverage_order_gap_and_t50_fail(self):
        for mutate in ('coverage', 'order', 'gap', 'mid'):
            t = copy.deepcopy(self.trace); c = copy.deepcopy(self.context)
            if mutate == 'coverage': t['timeSeconds'][-1] = 1.9
            if mutate == 'order': t['timeSeconds'][2] = .5
            if mutate == 'gap': c['maxSampleGapSeconds'] = .4
            if mutate == 'mid': c['inputT50Seconds'] = .5
            with self.subTest(mutate=mutate), self.assertRaises(ValueError): self.measure(self.event, c, t)

    def test_wrong_states_glitch_extra_input_and_origin(self):
        for mutate in ('after', 'glitch', 'other', 'origin', 'calibration', 'hash'):
            e=copy.deepcopy(self.event); t=copy.deepcopy(self.trace); c=copy.deepcopy(self.context)
            if mutate == 'after': e['after']['Q'] = 0; e['outputToggle'] = False
            if mutate == 'glitch': t['signalsVolts']['Q'] = [1,2.5,1.5,2.5,3]
            if mutate == 'other': t['signalsVolts']['G'][2] = 3
            if mutate == 'origin': c['origin'] = 'estimated'
            if mutate == 'calibration': c['sourceCurrentCalibration']['input'] = 0
            if mutate == 'hash': c['references']['pex'] = 'x'
            with self.subTest(mutate=mutate), self.assertRaises(ValueError): self.measure(e,c,t)

    def test_wrong_pvt_event_and_domain_hash(self):
        c=copy.deepcopy(self.context); c['pvt']['vssVolts']=0
        with self.assertRaises(ValueError): self.measure(self.event,c,self.trace)
        e=copy.deepcopy(self.event); e['id']='forged-event'
        with self.assertRaises(ValueError): self.measure(e,self.context,self.trace)
        domain={'kind':'negative_latch','activeLevel':None,'pvts':[self.context['pvt']],'slewsSeconds':[1],'loadsFarads':[.5]}
        with self.assertRaises(ValueError): m.compare_and_project(domain,'0'*64,{}, {})
        with self.assertRaises(ValueError): m.expected_points('negative_latch',None,[{'corner':'tt'}],[1],[.5])

    def test_explicit_ulp_sampling_policy_preserves_legacy_and_rejects_real_gaps(self):
        a,b=7.899583333334343e-8,7.900083333334343e-8
        t=[a-5e-12,a,b,b+5e-12]
        with self.assertRaisesRegex(ValueError,'sample gap'):m._trace(t,[1.]*4,a,b,5e-12)
        m._trace(t,[1.]*4,a,b,5e-12,'binary64-half-ulp-v1')
        for policy in ('unknown',):
            with self.assertRaisesRegex(ValueError,'policy'):m._trace(t,[1.]*4,a,b,5e-12,policy)
        with self.assertRaisesRegex(ValueError,'sample gap'):
            m._trace([a,b+5e-15],[1.,1.],a,b,5e-12,'binary64-half-ulp-v1')
        context=copy.deepcopy(self.context);context['timestampGapPolicy']='binary64-half-ulp-v1'
        result=self.measure(self.event,context,self.trace)
        self.assertEqual(result['samplingPolicy']['timestampGapPolicy'],'binary64-half-ulp-v1')


    def test_linear_large_trace_integral(self):
        n=100000; t=[float(i) for i in range(n)]; v=[2.0]*n
        self.assertEqual(m._integral(t,v,.5,n-1.5),2*(n-2))
        self.assertEqual(m._crossings(t,v,.5,n-1.5,1),0)

    def test_versioned_crossing_policy_allows_subthreshold_wiggles(self):
        c=copy.deepcopy(self.context); c['transitionPolicy']='unique-20-50-80-v1'
        # Each threshold is crossed once; .1 -> .08 is a real analog reversal.
        fractions=[0,.1,.08,.3,.5,.7,.9,1]
        t={'timeSeconds':[0,.2,.4,.6,1,1.4,1.8,2],
           'signalsVolts':{'D':[1+2*x for x in fractions],
                           'Q':[1+2*x for x in fractions], 'G':[1]*8},
           'inputSourceAmps':[-1.25]*8,'supplySourceAmps':[-2]*8}
        r=self.measure(self.event,c,t)
        self.assertEqual(r['samplingPolicy']['transitionPolicy'],'unique-20-50-80-v1')
        with self.assertRaisesRegex(ValueError,'nonmonotonic'):
            self.measure(self.event,self.context,t)
        # Native overshoot is retained, not clamped, inside existing endpoint band.
        overshoot=copy.deepcopy(t); overshoot['signalsVolts']['Q'][-2:]=[3.1,3.05]
        self.measure(self.event,c,overshoot)
        for label, fractions_bad in (
                ('20-recross',[0,.3,.1,.3,.5,.7,.9,1]),
                ('50-recross',[0,.1,.6,.4,.5,.7,.9,1]),
                ('80-recross',[0,.1,.08,.3,.5,.9,.7,1]),
                ('wrong-end',[0,.1,.08,.3,.5,.7,.9,0]),
                ('touch',[0,.2,.1,.3,.5,.7,.9,1])):
            bad=copy.deepcopy(t); bad['signalsVolts']['Q']=[1+2*x for x in fractions_bad]
            with self.subTest(label=label),self.assertRaises(ValueError):
                self.measure(self.event,c,bad)
        bad=copy.deepcopy(t); bad['signalsVolts']['G'][2]=1.21
        with self.assertRaisesRegex(ValueError,'static signal'):
            self.measure(self.event,c,bad)
        c['transitionPolicy']='unversioned-relaxed'
        with self.assertRaisesRegex(ValueError,'transition policy'):
            self.measure(self.event,c,t)

    def test_convergence_and_fine_resolution(self):
        coarse = copy.deepcopy(self.trace)
        for k in ('timeSeconds','inputSourceAmps','supplySourceAmps'): coarse[k] = coarse[k][::2]
        coarse['signalsVolts'] = {k:v[::2] for k,v in coarse['signalsVolts'].items()}
        cc=copy.deepcopy(self.context); cc['references']['waveform']='c'*64; cc['references']['quietBaselines']='e'*64
        cc=self.stamp(self.event,cc,'coarse'); fc=self.stamp(self.event,self.context,'fine')
        self.assertEqual(m.measure_converged(self.event,cc,coarse,fc,self.trace,.01)['capacitanceFarads'],1)
        bad=copy.deepcopy(self.trace); bad['inputSourceAmps']=[-2]*5
        with self.assertRaises(ValueError): m.measure_converged(self.event,cc,coarse,fc,bad,.01)
        with self.assertRaises(ValueError): m.measure_converged(self.event,cc,coarse,fc,coarse,.01)
        outside=copy.deepcopy(self.trace); outside['timeSeconds'].insert(0,-100)
        for k in ('inputSourceAmps','supplySourceAmps'): outside[k].insert(0,outside[k][0])
        for values in outside['signalsVolts'].values(): values.insert(0,values[0])
        with self.assertRaisesRegex(ValueError, 'measurement window'): m.measure_converged(self.event,cc,outside,fc,self.trace,.01)

    def test_distinct_actual_baselines_and_fixed_policy_convergence(self):
        coarse=copy.deepcopy(self.trace)
        for key in ('timeSeconds','inputSourceAmps','supplySourceAmps'):
            coarse[key]=coarse[key][::2]
        coarse['signalsVolts']={k:v[::2] for k,v in coarse['signalsVolts'].items()}
        cc=copy.deepcopy(self.context)
        cc['references']['waveform']='c'*64
        cc['references']['quietBaselines']='e'*64
        cc['inputQuietBeforeAmps'] += .001
        cc['inputQuietAfterAmps'] += .001
        cc['supplyQuietBeforeWatts'] += .001
        cc['supplyQuietAfterWatts'] += .001
        cc=self.stamp(self.event,cc,'coarse')
        fc=self.stamp(self.event,self.context,'fine')
        measured=m.measure_converged(self.event,cc,coarse,fc,self.trace,.05)
        self.assertTrue(measured['convergenceVerified'])
        ev=measured['convergenceEvidence']
        self.assertEqual(ev['coarseQuietBaselinesSha256'],'e'*64)
        self.assertEqual(ev['fineQuietBaselinesSha256'],'a'*64)
        self.assertEqual(ev['baselinePolicySha256'],m._digest(self.context['quietBaselinePolicy']))
        for change in ('method','window','conditions','identity','same_baseline','missing_policy','tolerance'):
            bad=copy.deepcopy(self.context)
            if change == 'method': bad['quietBaselinePolicy']['estimator']='mean-of-endpoints'
            if change == 'window': bad['quietBaselinePolicy']['beforeWindowSeconds']=[-3,-2]
            if change == 'conditions': bad['pvt']['temperatureC']+=1
            if change == 'identity': bad['references']['gds']='f'*64
            if change == 'same_baseline': bad['references']['quietBaselines']='e'*64
            if change == 'missing_policy': del bad['quietBaselinePolicy']
            if change == 'tolerance': bad['quietBaselinePolicy']['absoluteCurrentToleranceAmps']=True
            bad=self.stamp(self.event,bad,'fine')
            with self.subTest(change=change),self.assertRaises(ValueError):
                m.measure_converged(self.event,cc,coarse,bad,self.trace,.05)

    def test_coverage_identity_gate_and_projection(self):
        pvt=self.context['pvt']; domain={'kind':'negative_latch','activeLevel':None,'pvts':[pvt],'slewsSeconds':[1],'loadsFarads':[.5]}
        dh=hashlib.sha256(m._canonical(domain).encode()).hexdigest()
        expected=m.expected_points('negative_latch',None,[pvt],[1],[.5])
        self.assertGreater(len(expected), 1)
        direct={}; other={}
        for key,(e,p,s,l) in expected.items():
            refs={k:'a'*64 for k in ('source','gds','physicalPv','pex','models','configuration','simulator','producer','waveform','quietBaselines')}
            r={'schemaVersion':m.SCHEMA, 'origin':'measured', 'convergenceVerified':True, 'references':refs,
               'pointIdentity': key,'sharedReferences': {k:refs[k] for k in ('source','gds','physicalPv','pex','models','configuration','simulator')},
               'window':[0,1,2], 'supplyRails':[3,1], 'samplingPolicy':{}, 'convergenceEvidence':{'coarseWaveformSha256':'c'*64,'fineWaveformSha256':'a'*64,'relativeTolerance':.01,'coarseQuietBaselinesSha256':'e'*64,'fineQuietBaselinesSha256':'a'*64,'baselinePolicySha256':'f'*64}, 'capacitanceFarads':2.,'eventEnergyJoules':-1.}
            def rec(run, producer, wave):
                x={'runId':run,'producerSha256':producer,'waveformSha256':wave,'contextSha256':'d'*64}
                x['recordSha256']=m._digest(x)
                return x
            r['execution']=rec('direct-fine','a'*64,'a'*64)
            r['convergenceEvidence'].update(fineExecution=r['execution'],coarseExecution=rec('direct-coarse','a'*64,'c'*64))
            direct[key]=r; other[key]=copy.deepcopy(r)
            other[key]['references']['producer']='b'*64
            other[key]['execution']=rec('independent-fine','b'*64,'a'*64)
            other[key]['convergenceEvidence'].update(fineExecution=other[key]['execution'],coarseExecution=rec('independent-coarse','b'*64,'c'*64))
        result=m.compare_and_project(domain,dh,direct,other)
        self.assertFalse(result['eligibleForFlow'])
        self.assertEqual(len(result['capacitanceFarads']),4)
        key=next(iter(expected)); bad=copy.deepcopy(other); del bad[key]
        with self.assertRaises(ValueError): m.compare_and_project(domain,dh,direct,bad)
        bad=copy.deepcopy(other); bad[key]['capacitanceFarads']=2.2
        with self.assertRaises(ValueError): m.compare_and_project(domain,dh,direct,bad)
        bad=copy.deepcopy(other); bad[key]['pointIdentity']='wrong-state'
        with self.assertRaises(ValueError): m.compare_and_project(domain,dh,direct,bad)
        bad=copy.deepcopy(other); bad[key]['sharedReferences']={'source':'b'*64}
        with self.assertRaises(ValueError): m.compare_and_project(domain,dh,direct,bad)
        bad=copy.deepcopy(other); bad[key]['execution']['runId']='direct-fine'
        bad[key]['execution']['recordSha256']=m._digest({k:v for k,v in bad[key]['execution'].items() if k != 'recordSha256'})
        bad[key]['convergenceEvidence']['fineExecution']=bad[key]['execution']
        with self.assertRaisesRegex(ValueError, 'execution not independent'): m.compare_and_project(domain,dh,direct,bad)
        wronga=copy.deepcopy(direct); wrongb=copy.deepcopy(other); wronga[key]['supplyRails']=[4,2]; wrongb[key]['supplyRails']=[4,2]
        with self.assertRaises(ValueError): m.compare_and_project(domain,dh,wronga,wrongb)
        bad=copy.deepcopy(other); bad[key]['eventEnergyJoules']=float('nan')
        with self.assertRaises(ValueError): m.compare_and_project(domain,dh,direct,bad)


if __name__ == '__main__':
    unittest.main()
