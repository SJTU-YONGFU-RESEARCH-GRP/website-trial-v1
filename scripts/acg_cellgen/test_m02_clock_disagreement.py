import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from m02_clock_state_delivery import next_clock_width
from m02_selected_clock_state_windows import refine_clock, ref


class ClockDisagreementTest(unittest.TestCase):
    def scan(self, thresholds, *, unstable=False):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            def sample(width, repeat):
                rows = {}
                for side,threshold in zip(('direct','independent'),thresholds):
                    path = root/f'{width}-{repeat}-{side}'
                    path.mkdir(exist_ok=True)
                    deck = path/'test.cir'
                    deck.write_text('* endpoint test\n.end\n')
                    receipt = path/'trial.json'
                    receipt.write_text(json.dumps(dict(deck=ref(deck))))
                    passed = width>=threshold and not (unstable and repeat and side=='direct')
                    rows[side] = dict(status='pass' if passed else 'fail',trial=ref(receipt))
                return rows
            probes = {w:sample(w,0) for w in (2200,2300)}
            return refine_clock(probes,sample,dict(resolutionSeconds=20e-12,repeats=2))

    def test_selected_diagnostic_uses_only_selected_widths_and_preserves_failures(self):
        from unittest.mock import patch
        from m02_clock_state_delivery import selected_short_capture_message
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            args = (work/'qualification.json', work, 'set', 1021, dict(sha256='template'), 'selected')
            self.assertEqual(selected_short_capture_message(*args), '')
            folder = work/'template'/'low'
            folder.mkdir(parents=True)
            for name in ('selected-495', 'selected-495-503', 'other-499', 'selected-1021', 'selected-index'):
                (folder/(name+'.json')).touch()
            bounds = dict(heldLowPs=495, capturedPs=503)
            with patch('m02_short_clock_capture.summarize_existing') as replay:
                replay.return_value = dict(diagnosticBounds=dict(direct=bounds, independent=bounds))
                message = selected_short_capture_message(*args)
                self.assertIn('direct 495/503 ps, independent 495/503 ps', message)
                replay.assert_called_once_with(args[0], work, 'set', 495, 503, [495, 503])
                replay.side_effect = ValueError('waveform digest mismatch')
                self.assertIn('could not be verified: waveform digest mismatch', selected_short_capture_message(*args))

    def test_short_pulse_retains_formal_result_for_both_capture_outcomes(self):
        from m02_selected_clock_state_windows import inspect
        before = dict(Q=0, C=1, D=1, S=1)
        meta = dict(arc=dict(level=0), before=before, after=dict(before,Q=1),
                    observationPhases=[dict(id='hold',state=dict(before,C=0))],
                    condition=dict(vddV=1.8,vssV=0),
                    windowPolicy=dict(minimumDurationSeconds=1e-9,maximumSampleGapSeconds=5e-12))
        with TemporaryDirectory() as tmp:
            wave = Path(tmp)/'wave.dat'
            for captured in (False,True):
                lines = []
                for t in range(0,5010,2):
                    clock = .9 if t in (2000,2500) else 1.8*int(t<2000 or t>2500)
                    q = 1.8*int(captured and t>=3000)
                    lines.append(f'{t*1e-12} {q} {clock} 1.8 1.8')
                wave.write_text('\n'.join(lines))
                windows = {}
                formal = inspect(wave,meta,2000,500,5000,diagnostics=windows)
                self.assertEqual(formal,inspect(wave,meta,2000,500,5000))
                self.assertEqual(formal,dict(status='inconclusive',reason='hold window does not fit'))
                self.assertEqual(set(windows),{'before','after'})
                self.assertEqual(windows['after']['pins']['Q'],captured)
                # A second clock pulse before the final observation can mask the initial capture.
                bad = lines.copy()
                for t in range(3500,3520,2):
                    fields = bad[t//2].split()
                    fields[2] = '0'
                    bad[t//2] = ' '.join(fields)
                wave.write_text('\n'.join(bad))
                with self.assertRaisesRegex(ValueError,'Measured clock edge'):
                    inspect(wave,meta,2000,500,5000)
                for column,pin in ((3,'S'),(4,'D')):
                    bad = lines.copy()
                    fields = bad[1250].split()  # Data or async pulse at the capture edge.
                    fields[column] = '0'
                    bad[1250] = ' '.join(fields)
                    wave.write_text('\n'.join(bad))
                    with self.assertRaisesRegex(ValueError,'Low clock stimulus changed on '+pin):
                        inspect(wave,meta,2000,500,5000)


    def test_low_pulse_requires_one_output_transition_after_capture(self):
        from m02_selected_clock_state_windows import inspect
        before = dict(Q=0, C=1, D=1, S=1)
        meta = dict(arc=dict(level=0), before=before, after=dict(before,Q=1),
                    observationPhases=[dict(id='hold',state=dict(before,C=0))],
                    condition=dict(vddV=1.8,vssV=0),
                    windowPolicy=dict(minimumDurationSeconds=1e-9,maximumSampleGapSeconds=5e-12))
        with TemporaryDirectory() as tmp:
            wave = Path(tmp)/'wave.dat'
            for variant in ('normal','early','glitch'):
                rows = []
                for t in range(0,5010,2):
                    clock = .9 if t in (2000,3200) else 1.8*int(t<2000 or t>3200)
                    q = t >= (3198 if variant=='early' else 3300)
                    if variant=='glitch' and 3510<=t<3550:
                        q = False
                    rows.append(f'{t*1e-12} {1.8*q} {clock} 1.8 1.8')
                wave.write_text('\n'.join(rows))
                result = inspect(wave,meta,2000,1200,5000)
                self.assertTrue(all(all(w['pins'].values()) for w in result['windows'].values()))
                self.assertEqual(result['status'],'pass' if variant=='normal' else 'inconclusive')

    def test_short_capture_checks_the_entire_low_plateau(self):
        from unittest.mock import patch
        from m02_short_clock_capture import classify
        with TemporaryDirectory() as tmp:
            wave = Path(tmp)/'wave.dat'
            windows = dict(before=dict(pins=dict(Q=True, C=True, D=True, S=True)),
                           after=dict(pins=dict(Q=True, C=True, D=True, S=True), rangesVolts=dict(Q=[1.7,1.8])))
            path = dict(formalStatus='inconclusive', reason='clock_low_hold window does not fit', windows=windows)
            for glitch in ('none', 'data', 'edge-data', 'repeated', 'early', 'missing-edge'):
                def output(t):
                    if glitch=='early' and t>=2496 or glitch=='repeated' and 2600<=t<2650:
                        return 1.8
                    return 1.8 if t>=3000 else 0
                def sample(t):
                    clock = 0 if glitch == 'missing-edge' else max(0, min(1.8, (t-2498)*0.45))
                    data = 0 if (glitch, t) in (('data', 2250), ('edge-data', 2500)) else 1.8
                    return f'{t*1e-12} {output(t)} {clock} 1.8 {data}\n'
                wave.write_text(''.join(sample(t) for t in range(2000,5003,2)))
                path['waveform'] = ref(wave)
                with patch('m02_short_clock_capture.clock_times',return_value=(2000,5000)):
                    if glitch=="data":
                        with self.assertRaisesRegex(ValueError,'Unexpected low plateau'):
                            classify(path,500,'set','direct',1.8,0,5e-12)
                    elif glitch in ('edge-data', 'missing-edge'):
                        error = 'Data changed' if glitch == 'edge-data' else 'missing clock edge'
                        with self.assertRaisesRegex(ValueError,error):
                            classify(path,500,'set','direct',1.8,0,5e-12)
                    else:
                        self.assertEqual(classify(path,500,'set','direct',1.8,0,5e-12)['outcome'],
                                         'captured' if glitch=='none' else 'unresolved')

    def test_short_capture_uses_measured_clock_edge_for_event_order(self):
        from unittest.mock import patch
        import m02_short_clock_capture as probe
        with TemporaryDirectory() as tmp:
            wave = Path(tmp)/'wave.dat'
            path = dict(formalStatus='inconclusive',reason='clock_low_hold window does not fit',
                        windows=dict(before=dict(pins=dict(Q=True)),
                                     after=dict(pins=dict(D=True),rangesVolts=dict(Q=[1.8,1.8]))))
            def voltage(t, midpoint):
                return max(0., min(1.8, .9 + .2*(t-midpoint)))
            for clock, output, outcome in [(2500.015,2500.005,'unresolved'),(2499.985,2499.995,'captured')]:
                wave.write_text(''.join(f'{t*1e-12} {voltage(t,output)} {voltage(t,clock)} 1.8 1.8\n'
                                        for t in range(2000,5003,2)))
                path['waveform'] = ref(wave)
                with patch.object(probe,'clock_times',return_value=(2000,5000)):
                    result = probe.classify(path,500,'set','direct',1.8,0,5e-12)
                    self.assertEqual(result['outcome'],outcome)
                    self.assertAlmostEqual(result['observedAfterClockPs'],5000-clock)
                    if outcome=='captured':
                        self.assertAlmostEqual(result['clockToQPs'],output-clock)
                    else:
                        self.assertIsNone(result['clockToQPs'])

    def test_scan_checks_widths_chosen_by_the_other_path(self):
        from unittest.mock import patch
        import m02_short_clock_capture as clock
        from contextlib import ExitStack
        with TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            qualification = root/'qualification.json'
            qualification.write_text('{}')
            def measure(_qual,_archive,_role,_level,widths,*args):
                width, = widths
                path = root/f'{width}.json'
                path.write_text(json.dumps(dict(request='request',windowPolicy=dict(maximumSampleGapSeconds=5e-12))))
                return path
            def windows(path,_role):
                width = int(path.stem)
                return dict(widths={path.stem:{side:dict(outcome='captured' if passed else 'held-low')
                    for side,passed in [('direct',width>=125),('independent',width==125 or width>=175)]}})
            stack.enter_context(patch.object(clock,'measure',side_effect=measure))
            stack.enter_context(patch.object(clock,'load',return_value=dict(conditions=dict(vddV=1.8))))
            stack.enter_context(patch.object(clock,'report_clock_windows',side_effect=windows))
            stack.enter_context(patch.object(clock,'classify',side_effect=lambda row,*_:row))
            with self.assertRaisesRegex(ValueError,'nonmonotonic'):
                clock.scan(qualification,root,'set',100,200,8,False)

    def test_resume_uses_verified_widths_to_refine_only_the_missing_midpoint(self):
        from unittest.mock import patch
        from contextlib import ExitStack
        import m02_short_clock_capture as clock
        with TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            qualification = root/'qualification.json'
            qualification.write_text('{}')
            calls = []
            def measure(_qual, _archive, _role, _level, widths, _refine, replay):
                width, = widths
                calls.append((width,replay))
                trial = root/f'{width}.json'
                trial.write_text(json.dumps(dict(request='request',windowPolicy=dict(maximumSampleGapSeconds=5e-12))))
                return trial
            def windows(path, _role):
                outcome = 'captured' if int(path.stem)>=147 else 'held-low'
                return dict(widths={path.stem:{side:dict(outcome=outcome) for side in ('direct','independent')}})
            stack.enter_context(patch.object(clock,'measure',side_effect=measure))
            stack.enter_context(patch.object(clock,'load',return_value=dict(conditions=dict(vddV=1.8))))
            stack.enter_context(patch.object(clock,'report_clock_windows',side_effect=windows))
            stack.enter_context(patch.object(clock,'classify',side_effect=lambda row,*_:row))
            result = clock.scan(qualification,root,'set',100,200,4,False,
                                archived_widths=[100,143,151,200])
            self.assertEqual(calls,[(100,True),(143,True),(151,True),(200,True),(147,False)])
            for bound in result['diagnosticBounds'].values():
                self.assertEqual(bound,dict(heldLowPs=143,capturedPs=147,withinTolerance=True))

    def test_explicit_scan_respects_role_observation_floor_before_measuring(self):
        from unittest.mock import patch
        from m02_short_clock_capture import scan
        with patch('m02_clock_state_delivery.clock_observation_floor', return_value=180) as floor:
            with self.assertRaisesRegex(ValueError, 'Invalid sub-floor scan bounds'):
                scan(None, None, 'reset', 100, 180, 5, False)
            floor.assert_called_once_with('reset', 'low')

    def test_discovery_expands_only_missing_endpoints_and_respects_floor(self):
        from m02_short_clock_capture import expand_endpoints
        seen = []
        def sample(w):
            seen.append(w)
            return {side:dict(outcome='captured' if w >= limit else 'held-low')
                    for side,limit in [('direct',180),('independent',220)]}
        self.assertEqual(expand_endpoints(sample,100,120,1020),(100,260))
        self.assertEqual(seen,[100,120,140,180,260])
        seen.clear()
        self.assertEqual(expand_endpoints(sample,100,120,200),(100,200))
        self.assertEqual(seen[-1],200)
        seen.clear()
        self.assertEqual(expand_endpoints(sample,240,260,1020),(100,260))
        self.assertEqual(seen,[240,220,180,100,260])

    def test_close_transitions_share_repeated_endpoints(self):
        result = self.scan((2252,2248))
        self.assertEqual(result['status'],'verified')
        self.assertIn(2250,result['disagreementWidthsPs'])
        self.assertLessEqual(result['passPs']-result['failPs'],20)
        self.assertEqual(result['distinctRuns'],8)

    def test_widely_separated_transitions_stay_unresolved(self):
        result = self.scan((2275,2225))
        self.assertEqual(result['reason'],'Common clock bracket exceeds resolution')

    def test_endpoint_repeat_disagreement_stays_unresolved(self):
        result = self.scan((2252,2248),unstable=True)
        self.assertEqual(result['reason'],'endpoint repeat differs')

    def test_capture_direction_requires_continuous_sample_coverage(self):
        from m02_clock_state_delivery import capture_transition
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            wave = root/'wave.dat'
            def classify(times):
                lines = []
                for t in times:
                    clock = int(200 <= t < 300 or 500 <= t < 600 or t >= 800)
                    lines.append(f"{t*1e-12} {1.8*int(t>=530)} {1.8*clock}")
                wave.write_text('\n'.join(lines))
                trial = root/'trial.json'
                trial.write_text(json.dumps(dict(waveform=ref(wave))))
                bounds = root/'bounds.json'
                bounds.write_text(json.dumps(dict(endpointRepeats={
                    '200':[dict(direct=ref(trial), independent=ref(trial))]})))
                return capture_transition(dict(failPassPs=[198,200],source=ref(bounds)), 5e-12)
            times = range(0,901,2)
            self.assertEqual(classify(times), [0,1])
            # Plenty of samples remain on both sides of this gap inside the Q window.
            with self.assertRaisesRegex(ValueError, 'gap'):
                classify(t for t in times if not 408 <= t <= 420)

    def test_delivery_uses_clock_bounds_from_selected_candidate(self):
        from unittest.mock import patch
        from m02_async_state_campaign import deliver_through
        from m02_clock_state_delivery import UnresolvedClockScan
        for replay in (False, True):
            with patch('m02_async_state_campaign.async_ibex_qualification',return_value='selected'), \
                 patch('m02_clock_state_delivery.measure_high_pair',side_effect=UnresolvedClockScan('low')) as scan, \
                 patch('m02_clock_state_delivery.prepare') as prepare:
                with self.assertRaises(UnresolvedClockScan):
                    deliver_through('release','binding','release-ibex-inputs',available_only=replay)
                scan.assert_called_once_with('release','selected',[1600,2700],replay=replay,selected_low=True)
                prepare.assert_not_called()

    def test_low_width_search_extends_only_monotone_disagreements(self):
        def choose(*samples):
            probes = {width: dict(direct=dict(status=a), independent=dict(status=b))
                      for width, a, b in samples}
            return next_clock_width(dict(bracket=dict(status='unresolved', reason='disagreement'),
                                         probes=probes), 1021, (2900,))
        fail = (1500, 'fail', 'fail')
        mixed = (1800, 'fail', 'pass')
        self.assertEqual(choose(fail, mixed), 2900)
        self.assertEqual(choose(mixed, (2000, 'pass', 'pass')), 1021)
        self.assertIsNone(choose((1021, 'fail', 'pass'), mixed))
        self.assertIsNone(choose(mixed, (2000, 'fail', 'fail')))
        self.assertIsNone(choose(fail, mixed, (2900, 'fail', 'pass')))
        self.assertIsNone(choose(fail, (1800, 'inconclusive', 'pass')))
