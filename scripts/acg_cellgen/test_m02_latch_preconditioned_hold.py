"""Regression cases for classifying a measured pulse endpoint."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import m02_latch_preconditioned_hold as probe
import m02_selected_latch_width_scan as selected

from m02_latch_preconditioned_hold import check_challenge_separation, endpoint_status


class PulseEndpointTests(unittest.TestCase):

    def test_refined_process_rejects_other_control_waveform(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name in ('bench.sp', 'sample.dat', 'simulator.log', 'simulator', 'startup', 'other.dat'):
                (work/name).write_text(name)
            raw = {key: selected.ref(work/name) for key, name in
                   [('deck', 'bench.sp'), ('wave', 'sample.dat'), ('log', 'simulator.log')]}
            req = dict(bindings=dict(simulator=selected.ref(work/'simulator')), ngspiceStartup=selected.ref(work/'startup'))
            process = dict(runId='capture-run', simulatorExitCode=0, timedOut=False,
                           simulator=req['bindings']['simulator'], startup=req['ngspiceStartup'],
                           deck=raw['deck'], waveform=raw['wave'], log=raw['log'])
            selected.save(work/'capture-process.json', process)
            probe.verify_refined_process(work, raw, req)
            process['waveform'] = selected.ref(work/'other.dat')
            selected.save(work/'capture-process.json', process)
            with self.assertRaisesRegex(ValueError, 'waveform'):
                probe.verify_refined_process(work, raw, req)

    def test_interior_probe_requires_observation_to_end_before_reopening_on_both_paths(self):
        windows = {
            '1200': dict(widthPs=1200, endpointByPath=dict(direct='inconclusive', independent='inconclusive')),
            '1220': dict(widthPs=1220, endpointByPath=dict(direct='held', independent='held'),
                         minimumDurationSeconds=1e-9,
                         paths=dict(direct=dict(availableSampledSeconds=1014e-12),
                                    independent=dict(availableSampledSeconds=1001e-12)))}
        for options, expected in [((), (101, None)), ((76, 50), (76, 50))]:
            with self.subTest(options=options), patch.object(
                    selected, 'replay_selected_windows', return_value=dict(windows=windows)) as replay:
                with self.assertRaisesRegex(ValueError, 'No interior integer width'):
                    selected.probe_sampled_floor(None, None, 'h7-v095', None, 2000, *options)
                replay.assert_called_once_with(None, None, 'h7-v095', None, 2000, *expected)


    def test_sampled_floor_links_the_refined_probe_and_reuses_existing_capture(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            anchor = root/'anchor.json'
            selected.save(anchor,{})
            binding = selected.ref(anchor)
            probe_file = root/'long-probe.json'
            selected.save(probe_file,dict(reopeningReference=binding))
            wide = root/'wide-phase.json'
            selected.save(wide,dict(probe=selected.ref(probe_file),publication=binding))
            paths = {path:dict(availableSampledSeconds=1004.2e-12) for path in ('direct','independent')}
            windows = {'1140':dict(widthPs=1140,endpointByPath=dict(direct='inconclusive',independent='inconclusive'),
                                   phase=binding),
                       '1160':dict(widthPs=1160,endpointByPath=dict(direct='held',independent='held'),
                                   minimumDurationSeconds=1e-9,paths=paths,phase=selected.ref(wide))}
            folder=root/'interior-1156ps'
            folder.mkdir()
            measured=folder/'verification.json'
            selected.save(measured,dict(widthPs=1156,reopeningReference=binding))
            refined=folder/'window-refinement'/'opaque-phase.json'
            refined.parent.mkdir()
            selected.save(refined,{})
            def verify(release, web, coordinate, phase):
                self.assertEqual(phase,refined)
                selected.save(phase.parent/'selected-challenge-probe.json',dict(phase=selected.ref(phase)))
            with patch.object(selected,'replay_selected_windows',return_value=dict(windows=windows)), patch.object(
                    probe,'compare_reopening'), patch.object(probe,'scan_phase',return_value=refined) as scan, patch.object(
                    probe,'run') as acquire, patch.object(selected,'verify_challenge_probe',side_effect=verify):
                report=selected.load(selected.probe_sampled_floor(root,wide,'h7-v095',root,2000,76,50))
            scan.assert_called_once_with(anchor,measured,folder/'opaque-phase.json')
            acquire.assert_not_called()
            self.assertEqual(selected.load(report['verifiedProbe'])['phase'],selected.ref(refined))

    def test_interior_scan_can_start_from_original_passing_reference(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            anchor = root/'probe.json'
            selected.save(anchor,dict(widthPs=2400))
            phase = root/'phase.json'
            selected.save(phase,dict(publication=selected.ref(anchor),probe=selected.ref(anchor)))
            paths = {p: dict(availableSampledSeconds=1100e-12) for p in ('direct','independent')}
            windows = {'2200':dict(widthPs=2200,endpointByPath=dict.fromkeys(paths,'inconclusive'),phase=selected.ref(phase)),
                       '2400':dict(widthPs=2400,endpointByPath=dict.fromkeys(paths,'held'),phase=selected.ref(phase),
                                   paths=paths,minimumDurationSeconds=1e-9)}
            with patch.object(selected,'replay_selected_windows',return_value=dict(windows=windows)), patch.object(
                    probe,'run',side_effect=RuntimeError('launch observed')) as run:
                with self.assertRaisesRegex(RuntimeError,'launch observed'):
                    selected.probe_sampled_floor(root,phase,'h9-v095',root,2000)
                self.assertEqual(run.call_args.args[2:],(2301,False,2000,anchor))

    def test_family_diagnosis_rejects_selection_change_before_publication(self):
        import json
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'web-selected-event-power-v1').mkdir()
            manifest = root/'delivered-web-qualifications.json'
            destination = root/'diagnosis.json'
            entries = {}
            for coordinate in selected.COORDINATES:
                web = root/(coordinate+'.json')
                web.write_text('{}')
                entries[coordinate] = dict(path=web.name,sha256=selected.ref(web)['sha256'],candidate=coordinate)
            manifest.write_text(json.dumps(entries))
            destination.write_text('previous diagnosis')
            def change_selection(release, web, coordinate, output, margin):
                if coordinate==selected.COORDINATES[-1]:
                    manifest.write_text('{}')
                return dict(candidate=coordinate)
            with patch.object(selected,'diagnose_window_limit',side_effect=change_selection):
                with self.assertRaisesRegex(ValueError,'Input changed'):
                    selected.diagnose_delivered_windows(root,destination,2000)
            self.assertEqual(destination.read_text(),'previous diagnosis')

    def test_family_comparison_rejects_stimulus_changes_between_widths(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            web=root/'web.json'
            selected.save(web, {})
            entries={c:dict(path=web.name,sha256=selected.ref(web)['sha256'],candidate=c) for c in selected.COORDINATES}
            selected.save(root/'delivered-web-qualifications.json',entries)
            anchor=root/'anchor.json'
            selected.save(anchor,dict(challengeSlewPs=50,challengeDelayPs=76,setupMarginPs=2000))
            other=root/'other.json'
            selected.save(other,dict(other=True))
            selected.save(root/'wide.json',dict(widthPs=1160,probe=selected.ref(anchor)))
            index=root/'index.json'
            selected.save(index,{c:['wide.json','short.json'] for c in selected.COORDINATES})
            def verify(release,web,coordinate,phase,*,persist):
                paths={path:dict(endpoint='held',availableSampledSeconds=1e-9,continuousSlackSeconds=0.,
                                 fixedStimulusPulseFloorSeconds=1e-9) for path in ('direct','independent')}
                return dict(candidate=coordinate,measurement=dict(paths=paths,minimumDurationSeconds=1e-9),
                            condition={},gridCoordinates=[],nextGridPrediction={})
            with patch.object(selected,'verify_challenge_probe',side_effect=verify):
                for reference,delay in [(other,76),(anchor,101)]:
                    probe=root/'probe.json'
                    selected.save(probe,dict(selected.read(anchor),reopeningReference=selected.ref(reference),challengeDelayPs=delay))
                    selected.save(root/'short.json',dict(widthPs=1140,probe=selected.ref(probe)))
                    with self.assertRaisesRegex(ValueError,'same stimulus and reopening reference'):
                        selected.compare_delivered_probes(root,index,root/'output.json',require_common_stimulus=True)
                    self.assertFalse((root/'output.json').exists())

    def test_family_floor_keeps_an_inconclusive_path_and_checks_candidate_identity(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'web-selected-event-power-v1').mkdir()
            entries={}
            for coordinate in selected.COORDINATES:
                web=root/(coordinate+'.json')
                selected.save(web,dict(candidate=coordinate))
                entries[coordinate]=dict(path=web.name,candidate=coordinate,sha256=selected.ref(web)['sha256'])
            selected.save(root/'delivered-web-qualifications.json',entries)
            output=root/'family.json'
            def probe(release,web,coordinate,scan,margin):
                self.assertEqual(scan.parent.name,coordinate)
                record=root/(coordinate+'-probe.json')
                selected.save(record,dict(candidate=selected.read(web)['candidate'],
                    measurement=dict(widthPs=1206,paths=dict(direct=dict(endpoint='held'),
                        independent=dict(endpoint='inconclusive'))),qualifiedMinimumHighPulseSeconds=None))
                plan=root/(coordinate+'-plan.json')
                selected.save(plan,dict(verifiedProbe=selected.ref(record)))
                return selected.ref(plan)
            with patch.object(selected,'probe_sampled_floor',side_effect=probe):
                selected.diagnose_delivered_windows(root,output,2000,probe_floor=True)
                previous=output.read_bytes()
                rows=selected.read(output)['coordinates']
                self.assertEqual(set(rows),set(selected.COORDINATES))
                for row in rows.values():
                    self.assertEqual(row['paths']['independent'],'inconclusive')
                    self.assertIsNone(row['qualifiedMinimumHighPulseSeconds'])
                entries['h9-v105']['candidate']='changed'
                selected.save(root/'delivered-web-qualifications.json',entries)
                with self.assertRaisesRegex(ValueError,'candidate differs'):
                    selected.diagnose_delivered_windows(root,output,2000,probe_floor=True)
                self.assertEqual(output.read_bytes(),previous)

    def test_fault_control_must_reach_high_by_end_of_same_hold_window(self):
        for held, expected in [(True, 'held'), (False, 'failed to hold')]:
            outcomes = dict(fault=dict(held=False), writeOnly=dict(held=True), capture=dict(held=held))
            self.assertEqual(probe.opaque_phase_status(outcomes, 0.9, 1.44), 'inconclusive controls')
            self.assertEqual(probe.opaque_phase_status(outcomes, 1.44, 1.44), expected)

    def test_resume_completed_process_before_raw_capture_was_saved(self):
        import m02_latch_narrow_response as capture
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name in ('source.sp','bench.sp','simulator.log','sample.dat','spinit'):
                (work/name).write_text(name)
            req = dict(bindings=dict(simulator=probe.ref(Path('/bin/true'))), ngspiceStartup=probe.ref(work/'spinit'))
            process = dict(runId='completed', simulatorExitCode=0, timedOut=False, simulator=req['bindings']['simulator'],
                           startup=req['ngspiceStartup'], deck=probe.ref(work/'bench.sp'), waveform=probe.ref(work/'sample.dat'),
                           log=probe.ref(work/'simulator.log'))
            probe.save(work/'capture-process.json',process)
            with patch.object(capture,'stimulus',return_value='bench.sp'), patch.object(capture,'execute_capture') as run:
                args = (dict(deck=probe.ref(work/'source.sp')),'direct',req,1e-9,1e-9,work)
                result = capture.capture(*args,raw_wave=True)
                self.assertEqual(result['wave'],process['waveform'])
                (work/'raw-capture.json').unlink()
                (work/'sample.dat').write_text('changed')
                with self.assertRaisesRegex(ValueError,'waveform'):
                    capture.capture(*args,raw_wave=True)
                run.assert_not_called()
                self.assertFalse((work/'raw-capture.json').exists())

    def test_success_exit_with_stale_wave_does_not_produce_a_process_receipt(self):
        import m02_latch_narrow_response as capture
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            deck = directory/'bench.sp'
            deck.write_text('* test fixture')
            startup = directory/'spinit'
            startup.touch()
            req = dict(bindings={'simulator':probe.ref(Path('/bin/true'))},ngspiceStartup=probe.ref(startup))
            (directory/'sample.dat').write_text('old wave')
            with self.assertRaisesRegex(ValueError,'fresh waveform'):
                capture.execute_capture(req,deck)
            self.assertFalse((directory/'capture-process.json').exists())

    def test_bridge_bracket_requires_two_independent_repeats_at_both_ends(self):
        from test_sequential_bridge_contract import fixture,contract,metric_key
        from sequential_bridge_contract import expected_metrics
        c,_,direct,independent = fixture(contract('negative_latch'))
        key = metric_key(c,'constraint',lambda m:m.get('identity')=='pulse_G_high')
        metric = expected_metrics(c)[key]
        bounds = {p:dict(failedPs=937500000000,passedPs=1000000000000,resolved=True)
                  for p in ('direct','independent')}
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        records = []
        for label,width in [('fail',937500000000),('pass',1000000000000)]:
            for i in (0,1):
                paths = {}
                for path,source in [('direct',direct),('independent',independent)]:
                    t = source['metrics'][key]['bracket'][label+'Trials'][i]
                    native = {k:t[k] for k in ('runId','simulatorExitCode','timedOut')}
                    trial = dict(t)
                    directory = root/path/label/str(i)
                    directory.mkdir(parents=True)
                    for name in ('deck','waveform','log','simulator','startup'):
                        artifact = directory/name
                        artifact.write_text(name)
                        native[name] = probe.ref(artifact)
                    for field,source_name in [('deck','deck'),('waveform','waveform'),('rawMeasurement','log')]:
                        trial[field] = native[source_name]
                    process_file = directory/'capture-process.json'
                    probe.save(process_file,native)
                    paths[path] = dict(trial,nativeProcess=probe.ref(process_file))
                records.append((width,i+1,{'paths':paths}))
        check = lambda rows:selected.pulse_bracket_report(metric,bounds,rows)
        self.assertEqual(check(records)['qualifiedMinimumHighPulseSeconds'],1)
        self.assertIsNone(check(records[:-1])['qualifiedMinimumHighPulseSeconds'])
        records[-1][2]['paths']['independent']['runId']=records[-1][2]['paths']['direct']['runId']
        with self.assertRaisesRegex(ValueError,'differs from native process: runId'):
            check(records)
        last = records[-1][2]['paths']
        last['independent'] = dict(last['direct'])
        with self.assertRaisesRegex(ValueError,'reuse a run'):
            check(records)

    def test_short_challenge_changes_only_the_second_data_edge(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path, gate, data in [('direct','VIN_G','VIN_D'),('independent','VGATE_N','VD')]:
                src = root/(path+'.sp')
                src.write_text(f'{gate} g 0 PWL(0 0 4e-9 0 4.2e-9 1.8 6e-9 1.8 6.2e-9 0 12e-9 0)\n'
                               f'{data} d 0 PWL(0 0 3e-9 0 3.2e-9 1.8 12e-9 1.8)\nwrdata original.dat v(q)\n')
                decks = []
                for slew in [None,50]:
                    dst = root/f'{path}-{slew}.sp'
                    probe.prepared_deck(dict(deck=probe.ref(src)),path,2e-9,1.2e-9,2e-9,160e-12,
                                        dst,challenge_slew_ps=slew)
                    decks.append(dst.read_text().splitlines())
                original, short = decks
                self.assertEqual(original[::2],short[::2])
                def values(deck):
                    return list(map(float,deck[1].split('PWL(')[1].rstrip(')').split()))
                a,b = map(values,decks)
                self.assertEqual(a[:6],b[:6])
                self.assertEqual(a[1::2],b[1::2])
                self.assertEqual(a[-2:],b[-2:])
                self.assertAlmostEqual((b[8]-b[6])*0.6e12,50)
                self.assertAlmostEqual((b[8]+b[6]-a[8]-a[6])*1e12,0)

    def test_independent_pulse_boundaries_share_simulations(self):
        from m02_latch_preconditioned_hold import refine_width_grid
        calls=[]
        def measure(width):
            self.assertNotIn(width,calls)
            calls.append(width)
            return {path:'held' if width>=boundary else 'failed to hold'
                    for path,boundary in [('direct',160),('independent',200)]}
        result=refine_width_grid(100,240,20,measure)
        self.assertEqual(result['direct'],dict(failedPs=140,passedPs=160,resolved=True))
        self.assertEqual(result['independent'],dict(failedPs=180,passedPs=200,resolved=True))

    def test_unobservable_low_endpoint_does_not_hide_a_measurable_failure(self):
        def measure(width):
            if width <= 120:
                return dict(direct='inconclusive', independent='inconclusive')
            return dict(direct='held' if width >= 180 else 'failed to hold',
                        independent='held')

        bounds = probe.refine_width_grid(100, 240, 20, measure)
        self.assertEqual(bounds['direct'], dict(failedPs=160, passedPs=180, resolved=True))
        self.assertEqual(bounds['independent'], dict(failedPs=None, passedPs=140, resolved=False))

    def test_single_path_failure_preserves_other_paths_evidence(self):
        from m02_latch_preconditioned_hold import refine_width_grid
        for other_low in ('held', 'inconclusive'):
            def measure(width):
                return dict(direct='held' if width >= 140 else 'failed post-state',
                            independent=other_low if width == 100 else 'held')
            bounds = refine_width_grid(100, 180, 20, measure)
            self.assertEqual(bounds['direct'], dict(failedPs=120, passedPs=140, resolved=True))
            self.assertEqual(bounds['independent'], dict(failedPs=None,
                             passedPs=100 if other_low == 'held' else 120, resolved=False))

    def test_other_paths_midpoint_can_reveal_an_initially_missing_failure(self):
        from m02_latch_preconditioned_hold import refine_width_grid
        def measure(width):
            return dict(direct='inconclusive' if width == 100 else
                        ('held' if width >= 180 else 'failed to hold'),
                        independent='held' if width >= 140 else 'failed post-state')
        bounds = refine_width_grid(100, 220, 20, measure)
        self.assertEqual(bounds['direct'], dict(failedPs=160, passedPs=180, resolved=True))
        self.assertEqual(bounds['independent'], dict(failedPs=120, passedPs=140, resolved=True))

    def test_disagreeing_midpoint_exposes_nonmonotonic_response(self):
        from m02_latch_preconditioned_hold import refine_width_grid
        def measure(width):
            return dict(direct='held' if width>=140 and width!=200 else 'failed to hold',
                        independent='held' if width>=220 else 'failed to hold')
        with self.assertRaisesRegex(ValueError,'contradicts increasing pass direction: direct'):
            refine_width_grid(100,240,20,measure)

    def test_inconclusive_midpoint_allows_adjacent_grid_points(self):
        calls = []
        def measure(width):
            self.assertNotIn(width, calls)
            calls.append(width)
            if width == 140:
                return dict(direct='inconclusive', independent='inconclusive')
            return dict(direct='held' if width >= 120 else 'failed to hold',
                        independent='held' if width >= 180 else 'failed post-state')
        bounds = probe.refine_width_grid(100, 180, 20, measure)
        self.assertEqual(bounds['direct'], dict(failedPs=100, passedPs=120, resolved=True))
        self.assertEqual(bounds['independent'], dict(failedPs=160, passedPs=180, resolved=True))
        self.assertCountEqual(calls, [100, 120, 140, 160, 180])

    def test_inconclusive_low_and_midpoint_do_not_hide_shorter_failure(self):
        observed = []
        def measure(width):
            self.assertNotIn(width, observed)
            observed.append(width)
            state = {100:'inconclusive',120:'failed to hold',140:'inconclusive',
                     160:'held',180:'held'}[width]
            return dict(direct=state, independent=state)
        bounds = probe.refine_width_grid(100,180,20,measure)
        for bound in bounds.values():
            self.assertEqual(bound, dict(failedPs=120, passedPs=160, resolved=False))
        self.assertCountEqual(observed, [100,120,140,160,180])

    def test_inconclusive_midpoint_preserves_observed_bounds(self):
        from m02_latch_preconditioned_hold import refine_width_grid
        def measure(width):
            state={100:'failed post-state',120:'inconclusive',140:'held'}[width]
            return dict(direct=state,independent=state)
        result=refine_width_grid(100,140,20,measure)
        self.assertEqual(result['direct'],dict(failedPs=100,passedPs=140,resolved=False))

    def test_scan_refines_only_when_the_continuous_window_fits(self):
        with TemporaryDirectory() as tmp:
            phase = Path(tmp)/'opaque-phase.json'
            probe.save(phase,dict(refinedPath='auto',paths={
                'direct':dict(status='insufficient observation time',refinedSampling=False),
                'independent':dict(status='held',refinedSampling=True)}))
            refined = phase.parent/'window-refinement'/phase.name
            def check(pub,source,destination,mode,verify_only):
                if destination==refined and not verify_only:
                    probe.save(destination,dict(refinedPath=mode,paths={'direct':dict(status='held',refinedSampling=True)}))
            with patch.object(probe,'check_opaque_phase',side_effect=check) as verify, patch.object(
                    probe,'phase_window_budget') as budget:
                for slack in (-1e-12,0,1e-12,1e-12):
                    existed = refined.exists()
                    budget.return_value = dict(paths={'direct':dict(continuousSlackSeconds=slack)})
                    chosen = probe.scan_phase('publication','verification',phase)
                    self.assertEqual(chosen,refined if slack>0 else phase)
                    if slack>0:
                        self.assertEqual(verify.call_args.args[-1],'window')
                        self.assertEqual(verify.call_args.kwargs['verify_only'],existed)

    def test_scan_skips_unrecoverable_second_path(self):
        with TemporaryDirectory() as tmp:
            phase = Path(tmp)/'opaque-phase.json'
            short = dict(status='insufficient observation time', refinedSampling=True)
            for second in [short, dict(status='inconclusive controls'),
                           dict(short, outerStates={'before': {'Q': False}})]:
                with self.subTest(second=second):
                    probe.save(phase, dict(paths=dict(direct=short, independent=second)))
                    budget = dict(paths=dict(direct=dict(continuousSlackSeconds=1e-12),
                                             independent=dict(continuousSlackSeconds=-1e-12)))
                    with patch.object(probe, 'check_opaque_phase') as verify, patch.object(
                            probe, 'phase_window_budget', return_value=budget):
                        self.assertEqual(probe.scan_phase('publication', 'verification', phase,
                                                          required_paths=('direct', 'independent')), phase)
                        verify.assert_called_once()
                        single = probe.scan_phase('publication', 'verification', phase, required_paths=('direct',))
                        self.assertEqual(single.parent.name, 'quarter-window')

    def test_half_step_with_positive_slack_gets_one_quarter_step_retry(self):
        with TemporaryDirectory() as tmp:
            phase = Path(tmp)/'opaque-phase.json'
            missed = dict(paths={'direct':dict(status='insufficient observation time',refinedSampling=True)})
            probe.save(phase, missed)
            with patch.object(probe,'check_opaque_phase') as verify, patch.object(
                    probe,'phase_window_budget',return_value=dict(paths={'direct':dict(continuousSlackSeconds=1e-12)})):
                chosen = probe.scan_phase('publication','verification',phase)
                self.assertEqual(chosen, phase.parent/'quarter-window'/phase.name)
                self.assertEqual(verify.call_args.args[-1], 'quarter-window')
                self.assertEqual(verify.call_count, 2)

    def test_measured_slack_drives_descent_with_fixed_anchor(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            request, publication, anchor, phase = (root/name for name in ('request','publication','anchor','phase'))
            probe.save(request, dict(contract=dict(bracketPolicies=dict(pulse_G_high=dict(resolutionSeconds=20e-12)))))
            probe.save(publication, dict(request=probe.ref(request)))
            probe.save(anchor, dict(publication=probe.ref(publication),widthPs=400,holdSeconds=100e-12))
            def paths(slack, status):
                return {path:dict(status=status,outerStates=dict(after=dict(Q=True)),
                                  reopeningSeconds=slack*1e-12,endSeconds=0.)
                        for path in ('direct','independent')}
            probe.save(phase, dict(publication=probe.ref(publication),probe=probe.ref(anchor),
                                   widthPs=400,paths=paths(91,'held')))
            for last, expected in [('failed to hold','failing endpoint below passing reference'),
                                   ('inconclusive controls','inconclusive'),('held','passed at observation floor')]:
                output = root/last
                def run(pub,target,width,high,margin,reference):
                    self.assertEqual(reference,anchor)
                    probe.save(target/'verification.json',dict(widthPs=width))
                def check(pub,verification,result,refine,verify_only=False):
                    if not verify_only:
                        width = probe.read(verification)['widthPs']
                        is_last = width == 280
                        probe.save(result,dict(paths=paths(10 if is_last else 30,last if is_last else 'held')))
                with patch.object(probe,'run',side_effect=run), patch.object(probe,'compare_reopening'), patch.object(
                        probe,'check_opaque_phase',side_effect=check):
                    probe.first_observable_contract_width(publication,phase,output)
                    with patch.object(probe,'run',side_effect=AssertionError('Repeated an archived simulation')):
                        probe.first_observable_contract_width(publication,phase,output)
                        probe.save(output/'verification.json',dict(widthPs=321))
                        with self.assertRaisesRegex(ValueError,'different pulse width'):
                            probe.first_observable_contract_width(publication,phase,output)
                record = probe.read(output/'width-selection.json')
                self.assertEqual(record['verdict'],expected)
                self.assertEqual([r['testedPs'] for r in record['gridTrials']],[320,300,280])
                self.assertEqual(probe.checked(record['result']),output/'grid-280ps/opaque-phase.json')
                self.assertIsNone(record['qualifiedMinimumHighPulseSeconds'])

    def test_reference_at_observation_floor_measures_adjacent_width(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            publication, request, anchor, phase = (root/name for name in ('publication','request','anchor','phase'))
            probe.save(request,dict(contract=dict(bracketPolicies=dict(pulse_G_high=dict(resolutionSeconds=20e-12)))))
            probe.save(publication,dict(request=probe.ref(request)))
            probe.save(anchor,dict(publication=probe.ref(publication),widthPs=400,holdSeconds=100e-12))
            def paths(status):
                return {p:dict(status=status,outerStates=dict(after=dict(Q=True)),reopeningSeconds=5e-12,
                               endSeconds=0.) for p in ('direct','independent')}
            probe.save(phase,dict(publication=probe.ref(publication),probe=probe.ref(anchor),
                                  widthPs=400,paths=paths('held')))
            def classify(pub,trial,target):
                probe.save(target,dict(paths=paths('failed to hold')))
                return target
            with patch.object(probe,'check_opaque_phase'),patch.object(probe,'compare_reopening'),patch.object(
                    probe,'run') as acquire,patch.object(probe,'scan_phase',side_effect=classify):
                probe.first_observable_contract_width(publication,phase,root,report_at_floor=True)
            acquire.assert_called_once_with(publication,root,380,False,0,anchor)
            row=probe.read(root/'width-selection.json')
            self.assertEqual(row['verdict'],'failing endpoint below passing reference')
            self.assertIsNone(row['qualifiedMinimumHighPulseSeconds'])

    def test_scan_uses_measured_failure_below_predicted_observation_floor(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            request = root/'request.json'
            publication = root/'published.json'
            probe.save(request,dict(contract=dict(bracketPolicies=dict(pulse_G_high=dict(passDirection='increasing',repeats=2)))))
            probe.save(publication,dict(request=probe.ref(request)))
            def acquire(pub,folder,width,*args,**kwargs):
                probe.save(folder/'verification.json',dict(widthPs=width,holdSeconds=101e-12))
            def classify(pub,trial,phase,refine):
                width = probe.read(trial)['widthPs']
                paths = {name:dict(status='held' if width>=300 else 'failed to hold',
                                   outerStates=dict(after=dict(Q=True))) for name in ('direct','independent')}
                probe.save(phase,dict(paths=paths))
            def floor(pub,wide,folder,report_at_floor):
                acquire(pub,folder,300)
                classify(pub,folder/'verification.json',folder/'opaque-phase.json','auto')
                probe.save(folder/'width-selection.json',dict(verdict='passed at observation floor',
                        testedPs=300,nextLowerPs=280,stepPs=20,result=probe.ref(folder/'opaque-phase.json')))
            with patch.object(probe,'run',side_effect=acquire), patch.object(probe,'compare_reopening'), patch.object(
                    probe,'check_opaque_phase',side_effect=lambda *args,**kwargs: classify(*args)), patch.object(
                    probe,'first_observable_contract_width',side_effect=floor), patch.object(
                    probe,'unobservable_reopening',return_value=None):
                probe.scan_contract_width(publication,root,400,0,101)
            report = probe.read(root/'scan-400-margin0.json')
            self.assertEqual(report['lowerGridMeasurements'][0]['widthPs'],280)
            for path in ('direct','independent'):
                self.assertEqual(report['measuredBrackets']['paths'][path],
                                 dict(failedPs=280,passedPs=300,resolved=True))
            repeated = report['measuredBrackets']['repeatVerification']
            self.assertTrue(repeated['confirmed'])
            self.assertEqual([(t['widthPs'],t['repeat']) for t in repeated['trials']],
                             [(280,1),(280,2),(300,1),(300,2)])
            self.assertIsNone(report['qualifiedMinimumHighPulseSeconds'])

    def test_reopening_exclusion_requires_two_insufficient_continuous_windows(self):
        with TemporaryDirectory() as tmp:
            phase = Path(tmp)/'phase.json'
            probe.save(phase,{})
            for second, excluded in [(1018e-12,True),(1020e-12,False),(1021e-12,False)]:
                rows = {path:dict(simultaneousHighSeconds=t,availableSampledSeconds=990e-12)
                        for path,t in [('direct',1015e-12),('independent',second)]}
                with patch.object(probe,'phase_window_budget',return_value=dict(
                        widthPs=1200,minimumDurationSeconds=1e-9,paths=rows)):
                    decision=probe.unobservable_reopening(phase,1180)
                    self.assertEqual(decision is not None,excluded)
                    if excluded:
                        self.assertEqual(decision['reference'],probe.ref(phase))

    def test_scan_searches_between_inconclusive_selection_and_held_reference(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            request, publication = root/'request', root/'publication'
            probe.save(request,dict(contract=dict(bracketPolicies=dict(pulse_G_high=dict(passDirection='increasing',repeats=2)))))
            probe.save(publication,dict(request=probe.ref(request)))
            def acquire(pub,folder,width,*args,**kwargs):
                probe.save(folder/'verification.json',dict(widthPs=width))
            def classify(pub,source,dest,*args,required_paths=()):
                width = probe.read(source)['widthPs']
                status = 'held' if width>=360 else 'insufficient observation time' if width<=320 else 'failed to hold'
                probe.save(dest,dict(paths={p:dict(status=status,outerStates=dict(after=dict(Q=True)))
                                            for p in ('direct','independent')}))
                return dest
            def select(pub,phase,folder,report_at_floor):
                acquire(pub,folder,320)
                result = classify(pub,folder/'verification.json',folder/'opaque-phase.json')
                probe.save(folder/'width-selection.json',dict(verdict='inconclusive',stepPs=20,testedPs=320,
                           result=probe.ref(result),endpointByPath={p:'inconclusive' for p in ('direct','independent')}))
            with patch.object(probe,'run',side_effect=acquire), patch.object(probe,'compare_reopening'), patch.object(
                    probe,'scan_phase',side_effect=classify), patch.object(probe,'first_observable_contract_width',side_effect=select):
                probe.scan_contract_width(publication,root,400,0,101)
            report = probe.read(root/'scan-400-margin0.json')
            self.assertEqual(report['verdict'],'measured failure above inconclusive endpoint')
            self.assertTrue(report['measuredBrackets']['repeatVerification']['confirmed'])
            for bound in report['measuredBrackets']['paths'].values():
                self.assertEqual(bound,dict(failedPs=340,passedPs=360,resolved=True))

    def test_inconclusive_repeat_does_not_confirm_bracket(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            anchor = root/'anchor.json'
            probe.save(anchor,dict(widthPs=300,challengeSlewPs=50))
            bounds = {path:dict(resolved=True,failedPs=280,passedPs=300) for path in ('direct','independent')}
            def observe(pub,source,phase,*args,**kwargs):
                width = phase.parent.name.split('ps')[0]
                state = 'held' if width=='300' else 'failed to hold'
                paths = {path:dict(status=state,outerStates=dict(after=dict(Q=True))) for path in bounds}
                if phase.parent.name=='300ps-2':
                    paths['independent']['status']='inconclusive controls'
                probe.save(phase,dict(paths=paths))
            with patch.object(probe,'run') as acquire, patch.object(probe,'compare_reopening'), patch.object(
                    probe,'check_opaque_phase',side_effect=observe):
                result = probe.repeat_width_bounds(root/'pub',root,anchor,bounds,2,2000,101)
            self.assertEqual([(c.args[5],c.kwargs['challenge_slew_ps']) for c in acquire.call_args_list],
                             [(anchor,50),(anchor,50),(None,50),(None,50)])
            self.assertFalse(result['confirmed'])
            self.assertEqual([row['matched'] for row in result['trials']], [True,True,True,False])

    def test_opposing_edge_must_follow_gate_closure(self):
        gate = 170e-12
        data = 150e-12
        boundary = .3*(gate+data)
        for delay in (boundary, boundary-1e-12):
            with self.assertRaisesRegex(ValueError, 'overlaps'):
                check_challenge_separation(delay, gate, data)
        check_challenge_separation(boundary+1e-12, gate, data)

    def test_capture_can_report_a_post_reopen_failure_while_control_must_settle(self):
        # Edges cross half supply midway between adjacent points.
        rows=[(t*1e-12,1.8 if t<1000 or t>=3200 else 0.,
               1.8 if 3000<=t<5000 else 0.,1.8 if t<1000 else 0.)
              for t in range(0,8500,5)]
        with patch.object(probe,'waveform',return_value=rows):
            args=(None,'direct',2000e-12,2000e-12,200e-12)
            self.assertEqual(probe.observe(*args,capture_output=True)['closedEndState'],'low')
            with self.assertRaisesRegex(ValueError,'Control post-reopen state'):
                probe.observe(*args)

    def test_output_and_stimulus_failures(self):
        for phase, role, expected in (
            ('before', 'Q', 'inconclusive'),
            ('after', 'D', 'inconclusive'),
            ('after', 'G', 'inconclusive'),
            ('after', 'Q', 'failed post-state'),
        ):
            with self.subTest(phase=phase, role=role):
                windows = {name: dict(D=True, G=True, Q=True) for name in ('before', 'after')}
                row = dict(status='held', outerStates=windows)
                self.assertEqual(endpoint_status(row), 'held')
                windows[phase][role] = False
                self.assertEqual(endpoint_status(row), expected)

    def test_unobservable_or_invalid_controls(self):
        for status in ('insufficient observation time', 'inconclusive controls'):
            with self.subTest(status=status):
                self.assertEqual(endpoint_status(dict(status=status)), 'inconclusive')


class SelectedWidthTests(unittest.TestCase):
    def test_shortest_observable_width_uses_limiting_path(self):
        self.assertEqual(selected.shortest_observable_width(1132,1e-9,[1005.5e-12,1006e-12]),1127)
        self.assertEqual(selected.shortest_observable_width(1132,1e-9,[1005e-12,1006e-12]),1128)
        with self.assertRaises(ValueError):
            selected.shortest_observable_width(1127,1e-9,[1000.5e-12,1000.5e-12])


    def test_retimed_preflight_uses_both_gate_slopes_and_rejects_invalid_challenge(self):
        row = dict(gateSlewSeconds=100e-12, reopeningSlewSeconds=80e-12)
        result = selected.retimed_input_window(row, 1132, 64, 25, 60e-12)
        self.assertAlmostEqual(result['maximumObservationSeconds'] * 1e12, 1015.5)
        self.assertAlmostEqual(result['gateToChallengeSeparationSeconds'] * 1e12, 1.5)
        for delay, slew, hold in [(63, 26, 0.), (64, 25, 65e-12), (64, 0, 0.)]:
            with self.subTest(delay=delay, slew=slew, hold=hold), self.assertRaises(ValueError):
                selected.retimed_input_window(row, 1132, delay, slew, hold)

    def test_sampling_retry_is_bound_to_stimulus_and_remaining_precision(self):
        def row(stimulus, sample, limit='sampling', mode='window', state='inconclusive'):
            path = dict(endpoint=state, windowLimit=limit, availableSampledSeconds=sample,
                        issues=['insufficient observation time'])
            return dict(probe={'sha256':stimulus}, widthPs=1152, phase=str(sample),
                        refinedPath=mode, paths={'direct':path, 'independent':path})
        rows = [row('ready', 1), row('ready', 2), row('other', 3, state='held'),
                row('exhausted', 1), row('exhausted', 3, mode='quarter-window'),
                row('stimulus-limited', 1, limit='stimulus'),
                row('finished', 1), row('finished', 3, state='held')]
        self.assertEqual(selected.pending_sampling_retries(rows),
                         [dict(probe={'sha256':'ready'}, widthPs=1152, phase='2')])

    def test_archived_observations_keep_mixed_endpoints_separate(self):
        def probe(width, direct, independent):
            return dict(widthPs=width, phase=f'{width}.json',
                        paths=dict(direct=dict(endpoint=direct), independent=dict(endpoint=independent)))

        short = probe(1120, 'inconclusive', 'failed post-state')
        summary = selected.summarize_archived_probes([short, probe(1140, 'held', 'held')])
        self.assertEqual(summary['bothPathsHeldCount'], 1)
        self.assertEqual(summary['shortestBothPathsHeldPs'], 1140)
        self.assertEqual(summary['phasesWithInconclusivePath'], 1)
        self.assertEqual(summary['observedFailureEndpoints'], [
            dict(widthPs=1120, path='independent', endpoint='failed post-state', phase='1120.json')])
        self.assertIsNone(selected.summarize_archived_probes([short])['shortestBothPathsHeldPs'])

    def test_single_coordinate_preserves_full_matrix(self):
        with TemporaryDirectory() as tmp:
            release = Path(tmp)
            root = release/'latch-reopen-delay-v1'
            root.mkdir()
            matrix = root/'selected-contract-widths-challenge-101ps.json'
            matrix.write_text('previous matrix')
            def scan(publication, output, width, margin, delay, slew=None):
                self.assertEqual((publication.parent.name, width, margin, delay), ('h7-v095', 2400, 2000, 101))
                selected.save(output/'scan-2400-margin2000.json', dict(
                    verdict='inconclusive', qualifiedMinimumHighPulseSeconds=None))
            with patch.object(selected, 'selected_inputs', return_value=dict(selected='workflow')), \
                    patch.object(selected, 'scan_contract_width', side_effect=scan) as measure:
                selected.replay(release, 101, 'h7-v095')
            measure.assert_called_once()
            receipt = selected.read(root/'h7-v095/preconditioned-hold-challenge-101ps/selected-contract-width.json')
            self.assertEqual(selected.load(receipt['scan'])['verdict'], 'inconclusive')
            self.assertEqual(matrix.read_text(), 'previous matrix')

    def test_measured_stimulus_checks_data_and_gate_edges(self):
        def rising(time, midpoint, slew):
            return min(1.,max(0.,.5+(time-midpoint)*.6/slew))
        wave = [(t*1e-12,1-rising(t,75,50)+rising(t,276,50),rising(t,200,100)-rising(t,2600,100))
                for t in range(2900)]
        metric = dict(condition=dict(vssV=0,vddV=1),coordinates=[100e-12])
        probe = dict(widthPs=2400,setupSeconds=125e-12,holdSeconds=76e-12,challengeDelayPs=76)
        result = selected.measured_stimulus(wave,'direct',metric,probe,50e-12)
        self.assertAlmostEqual(result['gateToChallengeSeparationSeconds']*1e12,1.)
        for change,slew,reason in [({},75,'Measured slew'),({'widthPs':2390},50,'gate width'),
                                    ({'setupSeconds':115e-12},50,'write setup'),
                                    ({'challengeDelayPs':86},50,'Declared challenge delay')]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError,reason):
                selected.measured_stimulus(wave,'direct',metric,dict(probe,**change),slew*1e-12)

        glitched = [(t, .7 if 800e-12<t<810e-12 else d,g) for t,d,g in wave]
        with self.assertRaisesRegex(ValueError,'single low write'):
            selected.measured_stimulus(glitched,'direct',metric,probe,50e-12)

    def test_selected_data_slew_isolated_and_rechecked(self):
        with TemporaryDirectory() as tmp:
            release = Path(tmp)
            def scan(publication, output, width, margin, delay, slew):
                self.assertEqual((delay, slew), (76, 50))
                selected.save(output/f'scan-{width}-margin{margin}.json',
                              dict(verdict='inconclusive',qualifiedMinimumHighPulseSeconds=None))
            with patch.object(selected,'selected_inputs',return_value={}), patch.object(
                    selected,'scan_contract_width',side_effect=scan):
                selected.replay(release,76,'h7-v105',challenge_slew_ps=50)
            folder = release/'latch-reopen-delay-v1/h7-v105/preconditioned-hold-challenge-76ps-slew-50ps'
            self.assertEqual(selected.read(folder/'selected-contract-width.json')['challengeSlewPs'],50)
            pub = folder.parent/'published-response.json'
            probe.save(pub,{})
            wide = folder/'2400-full-setup-margin2000'
            wide.mkdir()
            probe.save(wide/'opaque-phase.json',{})
            probe.save(wide/'verification.json',dict(publication=probe.ref(pub), widthPs=2400,
                       setupMarginPs=2000,challengeDelayPs=76,challengeSlewPs=100))
            with self.assertRaisesRegex(ValueError,'Stored reference differs'):
                probe.scan_contract_width(pub,folder,2400,2000,76,50)

    def test_selected_reopening_rejects_cached_measurement_of_another_width(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            pub, anchor = root/'pub.json',root/'anchor.json'
            probe.save(pub,{})
            probe.save(anchor,dict(publication=probe.ref(pub), widthPs=2400))
            out = root/'short'
            out.mkdir()
            cached = dict(publication=probe.ref(pub),widthPs=1140,reopeningReference=probe.ref(anchor))
            probe.save(out/'verification.json',cached)
            with patch.object(probe,'run',side_effect=AssertionError('unexpected simulator call')):
                with self.assertRaisesRegex(ValueError,'Existing probe differs'):
                    selected.measure_reopening(pub,probe.ref(anchor),1139,out)
                with self.assertRaisesRegex(ValueError,'shorter pulse'):
                    selected.measure_reopening(pub,probe.ref(anchor),2400,out)
            self.assertEqual(probe.read(out/'verification.json'),cached)

    def test_interrupted_scan_preserves_acquired_waveforms(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            pub = folder/'pub.json'
            probe.save(pub,{})
            wide = folder/'2400-full-setup-margin2000'
            wide.mkdir()
            record = dict(publication=probe.ref(pub),widthPs=2400,setupMarginPs=2000,
                          challengeDelayPs=64,challengeSlewPs=25)
            probe.save(wide/'verification.json',record)
            with patch.object(probe,'run',side_effect=AssertionError('reacquired existing waveforms')):
                with self.assertRaisesRegex(ValueError,'Stored reference differs'):
                    probe.scan_contract_width(pub,folder,2400,2000,76,50)
                with patch.object(probe,'scan_phase',side_effect=RuntimeError('resumed phase')):
                    with self.assertRaisesRegex(RuntimeError,'resumed phase'):
                        probe.scan_contract_width(pub,folder,2400,2000,64,25)
            self.assertEqual(probe.read(wide/'verification.json'),record)

    def test_setup_sweep_keeps_previous_measurement_separate(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            def scan(publication, output, width, margin, delay, slew=None):
                selected.save(output/f'scan-{width}-margin{margin}.json',
                              dict(verdict='test',qualifiedMinimumHighPulseSeconds=None))
            with patch.object(selected,'selected_inputs',side_effect=lambda *args: {}), patch.object(
                    selected,'scan_contract_width',side_effect=scan):
                for margin in (2000,1340):
                    selected.replay(root,101,'h7-v095',margin)
                with self.assertRaisesRegex(ValueError,'nonnegative'):
                    selected.replay(root,101,'h7-v095',-1)
            folder=root/'latch-reopen-delay-v1/h7-v095'
            for suffix, margin in [('',2000),('-setup-1340ps',1340)]:
                record=selected.read(folder/('preconditioned-hold-challenge-101ps'+suffix)/'selected-contract-width.json')
                self.assertEqual(record.get('setupMarginPs',2000),margin)
                self.assertEqual(Path(record['scan']['path']).name,f'scan-2400-margin{margin}.json')

    def test_existing_reference_binds_the_comparison_in_both_directions(self):
        with TemporaryDirectory() as tmp:
            release = Path(tmp)
            def scan(publication, output, width, margin, delay, slew=None):
                (output/f'{width}-full-setup-margin{margin}').mkdir()
                selected.save(output/f'{width}-full-setup-margin{margin}/verification.json', {'margin': margin})
                selected.save(output/f'scan-{width}-margin{margin}.json',
                              dict(verdict='test', qualifiedMinimumHighPulseSeconds=None))
            def compare(first, second, path):
                margins = [selected.read(probe)['margin'] for probe in (first, second)]
                self.assertLess(*margins)
                selected.save(path, {'margins': margins})
            with patch.object(selected, 'selected_inputs', side_effect=lambda *args: {}), \
                    patch.object(selected, 'scan_contract_width', side_effect=scan), \
                    patch.object(selected, 'compare_setup', side_effect=compare):
                for margin in (2000, 1340, 2100):
                    selected.replay(release, 101, 'h7-v095', margin)
            directory = release/'latch-reopen-delay-v1/h7-v095'
            for margin in (1340, 2100):
                output = directory/f'preconditioned-hold-challenge-101ps-setup-{margin}ps'
                record = selected.read(output/'selected-contract-width.json')
                self.assertEqual(selected.load(record['initialWriteComparison'])['margins'], sorted([2000, margin]))
