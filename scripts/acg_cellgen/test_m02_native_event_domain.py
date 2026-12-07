import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import m02_native_dff_event as worker


class NativeEventDomainTest(unittest.TestCase):
    def test_single_measurement_visible_before_domain_summary(self):
        import m02_selected_dff_domain as selected
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            def artifact(path, data):
                path = root/path
                path.parent.mkdir(parents=True,exist_ok=True)
                worker.save(path,data)
                return worker.ref(path)
            events = sorted(e['id'] for e in selected.power_events('rising_reset_dff',0))
            web = artifact('candidate/web/web-qualification.json',dict(coordinate='h9-v105',candidate='candidate'))
            delivery = artifact('selected-power-delivery.json',dict(qualification=web))
            capture = artifact('capture.json',dict(role='reset'))
            evidence = artifact('energy.json',dict(source='measurement'))
            inventory = {event:dict(sources=dict(eventEnergy=evidence)) for event in events}
            loads = artifact('loads.json',dict(cells={'cell':dict(events=inventory)}))
            artifact('reset-release/request.json',dict(master='cell',fullEventLoadEvidence=loads))
            source = 'selected-reset-event-refinement/event-09/'
            target = 'native-libcharx-reset-event-09/'
            selection = artifact(source+'selection.json',dict(capture=capture,event=events[9],source='measurement'))
            artifact(source+'independent-bridge-convergence.json',{})
            artifact(target+'coarse-acquisition/result.json',{})
            artifact(target+'verification.json',dict(delivery=delivery,event=events[9],selection=selection))
            paired = artifact(target+'native-convergence.json',{})
            pair = dict(acquisition=paired,event=events[9])
            energy = dict(withinFivePercent=1)
            with patch.object(selected,'published_capture',return_value=Path(capture['path'])), patch.object(
                selected,'run_event') as refined, patch.object(selected,'single') as native, patch.object(
                selected,'compare_selected_energy',return_value=energy):
                empty = selected.measure_selected(root,'h9-v105','reset',False,None,None)
                self.assertEqual(empty['verified'],0)
                native.assert_not_called()
                artifact(target+'bridge-event-pair.json',pair)
                measured = selected.measure_selected(root,'h9-v105','reset',False,None,None)
                self.assertEqual((measured['status'],measured['verified'],measured['pending']),('partial-event-domain',1,35))
                self.assertEqual(measured['partialEventEnergyComparison'],energy)
                self.assertNotIn('selectedEventReadback',measured)
                self.assertNotIn('reportPath',measured)
                self.assertFalse(native.call_args.kwargs['acquire'])
                self.assertFalse(refined.call_args.kwargs['acquire'])
                artifact(target+'bridge-event-pair.json',dict(pair,event=events[8]))
                with self.assertRaisesRegex(ValueError,'Different native event pair'):
                    selected.measure_selected(root,'h9-v105','reset',False,None,None)

    def test_isolated_charge_recovery_requires_matching_delivery_capture_and_event(self):
        import m02_retry_selected_event as retry
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            def artifact(name, value):
                path = root/name
                worker.save(path,value)
                return worker.ref(path)
            capture = artifact('capture.json',{'role':'reset'})
            selection = artifact('selection.json',{'capture':capture})
            delivery = artifact('delivery.json',{'candidate':'selected'})
            case = artifact('case.json',{})
            fine = artifact('verification.json',dict(delivery=delivery,selection=selection,event='clock',case=case))
            rejection = artifact('coarse-rejection.json',dict(fine=fine,case=case))
            args = [root,'clock',rejection,Path(delivery['path']),Path(capture['path'])]
            with patch.object(retry,'rejection_inputs',return_value=dict(fine=fine,case=case)):
                event,directory,stages = retry.recovery_commands(*args)
                self.assertEqual((event,directory),('clock',root/'native-local-resolution-v1'))
                self.assertEqual(list(stages),['physical-step','locate-edge','local-sampling','native-pair'])
                for index,value in [(1,'other'),(3,root/'case.json'),(4,root/'case.json')]:
                    with self.subTest(index=index), self.assertRaisesRegex(ValueError,'differs from selected event'):
                        changed = args.copy()
                        changed[index] = value
                        retry.recovery_commands(*changed)

    def test_single_event_and_whole_cell_share_batch_recovery_lock(self):
        import fcntl
        import m02_selected_dff_domain as selected
        with TemporaryDirectory() as tmp, patch.object(selected, 'measure_selected') as worker:
            root = Path(tmp)
            directory = root/'web-selected-event-power-v1/h7-v095'
            directory.mkdir(parents=True)
            with (directory/'native-libcharx-reset-paired-domain.retry.lock').open('a') as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                for event in (1, None):
                    with self.assertRaises(selected.CellInUse):
                        selected.run(root,'h7-v095','reset',True,event_index=event,wait_for_cell=False)
                worker.assert_not_called()
                selected.run(root,'h7-v095','reset',False,event_index=1)
                selected.run(root,'h7-v095','set',True,event_index=1,wait_for_cell=False)
            selected.run(root,'h7-v095','reset',True,event_index=1,wait_for_cell=False)
            self.assertEqual(worker.call_count,3)

    def test_whole_cell_resume_reuses_only_a_passed_selected_library_readback(self):
        import m02_selected_dff_domain as selected
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root/'web-selected-event-power-v1/h9-v095'
            directory.mkdir(parents=True)
            (directory/'native-libcharx-reset-paired-domain.json').touch()
            for passed in (True, False):
                current = dict(selectedEventReadback=dict(passed=passed))
                with patch.object(selected,'measure_selected',side_effect=[current, 'acquired']) as measure:
                    result = selected.run(root,'h9-v095','reset',True)
                    self.assertEqual(result,current if passed else 'acquired')
                    self.assertEqual([call.args[3] for call in measure.call_args_list],
                                     [False] if passed else [False, True])

    def test_matrix_inspects_all_cells_and_prioritizes_unstarted_measurements(self):
        import m02_selected_dff_domain as selected
        attempted = []
        def measure(root,coordinate,role,execute,*,wait_for_cell=True):
            cell = (coordinate,role)
            if execute:
                attempted.append(cell)
                if cell==('h9-v105','reset') and not wait_for_cell:
                    raise selected.CellInUse()
                if cell==('h9-v105','set'):
                    raise ValueError('measured rejection')
                return dict(status='all-paired-events-verified')
            return dict(status='awaiting-acquisition' if coordinate=='h9-v105' else 'checking')
        with patch.object(selected,'run',side_effect=measure), patch('builtins.print'):
            self.assertEqual(selected.matrix(Path('.'),False)['complete'],0)
            self.assertEqual(attempted,[])
            result = selected.matrix(Path('.'),True)
        self.assertEqual(attempted[:2],[('h9-v105','reset'),('h9-v105','set')])
        self.assertEqual(attempted[-1],('h9-v105','reset'))
        self.assertEqual(len(attempted),9)
        self.assertEqual(len(set(attempted)),8)
        self.assertEqual((result['complete'],result['expected']),(7,8))
        self.assertEqual(result['cells'][-1]['executionError'],'measured rejection')

    def test_late_recovery_does_not_change_unmeasured_or_unrecovered_events(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            events = ['first', 'second', 'third']
            progress = dict(verified={}, rejected={'first':'original', 'second':'other'}, pending=['third'])
            local = root/'set-event-00/native-local-resolution-v1/extended-tail-v1'
            local.mkdir(parents=True)
            (local/'paired.json').touch()
            with patch('m02_native_edge_pair.replay_recovered_event', return_value='verified') as replay:
                worker.reconcile_recovered_events(progress, root/'delivery', root/'source', root, 'set', events)
                worker.reconcile_recovered_events(progress, root/'delivery', root/'source', root, 'set', events)
                replay.assert_called_once_with(root/'set-event-00','original',root/'delivery',root/'source/event-00','first')
            self.assertEqual(progress,dict(verified={'first':'verified'},rejected={'second':'other'},
                                           recoveredFrom={'first':'original'},pending=['third']))

    def test_selected_domain_completion_requires_whole_domain_readback(self):
        from m02_selected_dff_domain import selected_domain_status
        rows = [dict(event=str(i),stage='pending') for i in range(36)]
        progress = dict(checkedEvents=36,events=rows)
        self.assertEqual(selected_domain_status(progress)['status'],'incomplete')
        rows[0]['stage']='native-rejected'
        self.assertEqual(selected_domain_status(progress)['rejectedEvents'],{'0':'native-rejected'})
        for row in rows:
            row['stage']='native-compared'
        events = {row['event']:{} for row in rows}
        progress['selectedEnergyComparison']=dict(events=events,failedEvents=[])
        with self.assertRaisesRegex(ValueError,'Missing or premature'):
            selected_domain_status(progress)
        progress['selectedDomain']=dict(events=events,readback=dict(passed=False))
        self.assertEqual(selected_domain_status(progress)['status'],'failed')
        progress['selectedDomain']['readback']['passed']=True
        self.assertEqual(selected_domain_status(progress)['status'],'passed')

    def test_partial_pin_maximum_rejects_only_proven_mismatches(self):
        from m02_selected_dff_domain import partial_pin_maxima
        def status(*values):
            events={str(i):'D' for i in range(2)}
            measured={str(i):dict(directFarads=v*1e-12,independentFarads=v*1e-12) for i,v in enumerate(values)}
            return partial_pin_maxima({'D':1.},events,measured)['D']['status']
        self.assertEqual(status(.5),'pending')
        self.assertEqual(status(1.1),'failed')
        self.assertEqual(status(.5,.9),'failed')
        self.assertEqual(status(.5,1.01),'verified')

    def test_partial_energy_failure_uses_the_full_domain_threshold(self):
        from m02_selected_dff_domain import failed_energy_events
        events = {event:dict(maxRelativeDifference=error) for event,error in
                  [('clock',.05),('set',.050001),('invalid',float('nan'))]}
        self.assertEqual(failed_energy_events(events),['set','invalid'])

    def test_selected_table_comparison_identifies_failing_pin_and_event(self):
        from m02_selected_dff_domain import selected_event_readback
        pins = {pin:dict(openstaPf=1.,directPf=1.,independentPf=1.) for pin in ('CLK','D','RN')}
        caps = dict(liberty='library',pins=pins)
        energies = dict(liberty='library',events={i:dict(maxRelativeDifference=.05) for i in range(36)})
        self.assertTrue(selected_event_readback(caps,energies)['passed'])
        pins['D']['independentPf'] = 1.1
        energies['events'][7]['maxRelativeDifference'] = .051
        report = selected_event_readback(caps,energies)
        self.assertFalse(report['passed'])
        self.assertEqual(report['failedPins'],['D'])
        self.assertEqual(report['failedEvents'],[7])
        with self.assertRaisesRegex(ValueError,'different libraries'):
            selected_event_readback(caps,dict(energies,liberty='another'))

    def test_functional_failure_legacy_readback_requires_matching_measurement(self):
        import m02_selected_dff_domain as selected
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root/'event-00'
            work.mkdir()
            window = root/'window.json'
            worker.save(window,dict(source='wave'))
            measured = dict(events={'fall':dict(sources=dict(eventEnergy=worker.ref(window)))})
            identity = dict(events=['fall'],capture='capture')
            status = dict(error='static signal excursion Q',failedEvent='fall',pending=['fall'])
            selection = work/'selection.json'
            worker.save(selection,dict(event='fall',capture='capture',source='wave'))
            self.assertEqual(selected.functional_failures(status,root,identity,measured),{})
            proof = work/'static-q-excursion.json'
            worker.save(proof,dict(selection=worker.ref(selection),eligibleForFlow=False,
                                   measurements={'fine-direct':dict(outsideTolerance=True)}))
            self.assertEqual(selected.functional_failures(status,root,identity,measured),{'fall':worker.ref(proof)})
            with self.assertRaisesRegex(ValueError,'overlaps'):
                selected.functional_failures(dict(status,pending=[]),root,identity,measured)
            with self.assertRaisesRegex(ValueError,'another event or capture'):
                selected.functional_failures(status,root,dict(identity,capture='other'),measured)

    def test_selected_retry_reuses_only_intact_completed_refinements(self):
        import m02_selected_dff_domain as selected
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/'event-00'
            folder.mkdir()
            identity=dict(events=['a'],capture='selected')
            for name in ('convergence','bridge-baselines','direct-bridge-convergence','independent-bridge-convergence'):
                worker.save(folder/(name+'.json'),{'source':name})
            selection=root/'selection.json'
            worker.save(selection,identity)
            rejection=folder/'rejection.json'
            worker.save(rejection,{'event':'a'})
            report=root/'report.json'
            worker.save(report,dict(selection=worker.ref(selection),state='measured-events-rejected',
                                    pending=[],verified={},rejected={'a':worker.ref(rejection)}))
            worker.save(root/'domain.json',dict(capture='selected',events={'a':worker.refinement_receipt(folder)}))
            with patch.object(selected,'remaining',side_effect=[[(0,'a')],[]]), patch.object(
                    selected,'domain') as full, patch.object(selected,'retry_remaining') as retry:
                selected.acquire_selected(root/'delivery',root/'request',root,root,report,identity)
                retry.assert_called_once_with(report,True,None)
                full.assert_not_called()
            worker.save(folder/'bridge-baselines.json',{})
            with patch.object(selected,'remaining',return_value=[(0,'a')]), self.assertRaisesRegex(
                    ValueError,'refinement domain differs'):
                selected.measured_rejections(report,root,identity)

    def test_selected_domain_recovers_only_a_scientific_rejection(self):
        import m02_selected_dff_domain as selected
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            request, delivery = folder/'request',folder/'delivery'
            identity = dict(request='selected')
            selection = folder/'selection.json'
            worker.save(selection,identity)
            report = folder/'report.json'
            worker.save(report,dict(selection=worker.ref(selection)))
            def run():
                selected.acquire_selected(delivery,request,folder/'refine',folder,report,identity)
            with patch.object(selected,'domain',side_effect=worker.DomainEventsRejected('charge')), patch.object(
                    selected,'remaining',return_value=[]), patch.object(selected,'retry_remaining') as retry:
                run()
                retry.assert_called_once_with(report,True,None)
                worker.save(selection,dict(request='different'))
                with self.assertRaises(ValueError):
                    run()
                retry.assert_called_once()
            with patch.object(selected,'domain',side_effect=ValueError('simulator failed')), patch.object(
                    selected,'retry_remaining') as retry:
                with self.assertRaisesRegex(ValueError,'simulator failed'):
                    run()
                retry.assert_not_called()
            with patch.object(selected,'domain',return_value=True), patch.object(
                    selected,'remaining',return_value=[(0,'unresolved')]):
                with self.assertRaisesRegex(ValueError,'still contains rejected'):
                    run()

    def test_published_fine_deck_restores_only_the_two_transient_steps(self):
        from m02_mixed_event_refinement import coarse_independent_deck
        fine = 'set numdgt=17\ntran 2.5p 54.01n 0 2.5p\nwrdata waveform.dat v(q)\n'
        coarse = coarse_independent_deck(fine)
        self.assertEqual(coarse, fine.replace('2.5p', '5p'))
        self.assertEqual(worker.refinement.finer_deck(coarse), fine)
        self.assertIsNone(coarse_independent_deck(coarse))
        self.assertIsNone(coarse_independent_deck(fine.replace('0 2.5p', '0 5p')))
        self.assertIsNone(coarse_independent_deck(fine + fine))

    def test_interrupted_simulations_follow_untried_events_on_resume(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            refined = root/'refined'
            for folder in ('event-00/independent-attempt-old','event-01/mixed-coarse/direct-attempt-old',
                           'event-02/direct-attempt-old','event-02/direct'):
                (refined/folder).mkdir(parents=True)
            saved = root/'native-event-04/coarse-acquisition/result.json'
            saved.parent.mkdir(parents=True)
            saved.touch()
            order = worker.ordered_events(list('abcde'),refined,root,'native',True)
            self.assertEqual([index for index,_ in order],[4,2,3,0,1])

    def test_interrupted_event_retries_same_deck_with_longer_deadline(self):
        from m02_mixed_event_refinement import acquire_side
        import subprocess
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            simulator = folder/'ngspice'
            simulator.touch()
            spec = dict(ngspice=worker.ref(simulator),spinit=worker.ref(simulator))
            def simulate(command, *, timeout, cwd, **kwargs):
                self.assertEqual(Path(command[-1]).read_text(),'same deck')
                if timeout==600:
                    (cwd/'waveform.dat').write_text('partial')
                    raise subprocess.TimeoutExpired(command,timeout)
                self.assertEqual(timeout,1200)
                (cwd/'waveform.dat').write_text('complete')
            with patch('subprocess.run',side_effect=simulate) as run:
                with self.assertRaises(subprocess.TimeoutExpired):
                    acquire_side(folder,'independent','same deck',spec,True)
                self.assertFalse((folder/'independent').exists())
                acquire_side(folder,'independent','same deck',spec,True)
                acquire_side(folder,'independent','same deck',spec,True)
                self.assertEqual(run.call_count,2)
                self.assertEqual((folder/'independent/waveform.dat').read_text(),'complete')

    def test_mixed_replay_leaves_missing_simulations_unexecuted(self):
        from m02_mixed_event_refinement import acquire_side
        with TemporaryDirectory() as tmp, patch('subprocess.run') as simulate:
            folder=Path(tmp)
            (folder/'independent.cir').write_text('deck')
            with self.assertRaisesRegex(ValueError,'Missing archived simulation'):
                acquire_side(folder,'independent','deck',{},False)
            simulate.assert_not_called()

    def test_completed_projection_binds_each_verified_acquisition(self):
        from m02_retry_selected_event import remaining
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            events = sorted(e['id'] for e in worker.power_events('rising_reset_dff',0))
            worker.save(root/'selection.json', dict(events=events))
            selection = worker.ref(root/'selection.json')
            receipts, pairs = {}, {}
            for i,event in enumerate(events):
                folder = root/str(i)
                folder.mkdir()
                worker.save(folder/'native-convergence.json',dict(index=i))
                receipts[event] = worker.ref(folder/'native-convergence.json')
                worker.save(folder/'bridge-event-pair.json',dict(event=event,acquisition=receipts[event]))
                pairs[event] = worker.ref(folder/'bridge-event-pair.json')
            worker.save(root/'projection.json',dict(selection=selection,events=pairs))
            report = root/'domain.json'
            row = dict(selection=selection,verified=receipts,rejected={},pending=[],
                       state='all-paired-events-verified',projection=worker.ref(root/'projection.json'))
            worker.save(report,row)
            self.assertEqual(remaining(report),[])
            receipts[events[0]] = receipts[events[1]]
            worker.save(report,row)
            with self.assertRaisesRegex(ValueError,'another event directory'):
                remaining(report)

    def test_batch_recovery_resumes_only_rejections_and_stops_on_failure(self):
        import m02_retry_selected_event as retry
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            events = sorted(e['id'] for e in worker.power_events('rising_set_dff',0))
            selection = folder/'selection.json'
            worker.save(selection,dict(events=events))
            report = folder/'domain.json'
            data = dict(selection=worker.ref(selection),verified=dict.fromkeys(events[3:]),
                        rejected=dict.fromkeys(events[:3]),pending=[],state='measured-events-rejected')
            worker.save(report,data)
            def recover(path,index,execute):
                self.assertTrue(execute)
                if index==1:
                    raise ValueError('physical failure')
                event=events[index]
                data['verified'][event]=data['rejected'].pop(event)
                worker.save(path,data)
            with patch.object(retry,'retry',side_effect=recover) as run, patch('builtins.print'):
                retry.retry_remaining(report,False,None)
                run.assert_not_called()
                retry.retry_remaining(report,True,1)
                with self.assertRaisesRegex(ValueError,'physical failure'):
                    retry.retry_remaining(report,True,None)
                self.assertEqual([call.args[1] for call in run.call_args_list],[0,1])
            self.assertEqual(retry.remaining(report),list(enumerate(events))[1:3])
            data['pending']=[events[1]]
            worker.save(report,data)
            with self.assertRaisesRegex(ValueError,'completed measurement'):
                retry.remaining(report)

    def test_batch_retains_measured_failure_and_attempts_next_event(self):
        import m02_retry_selected_event as retry
        with TemporaryDirectory() as tmp:
            report = Path(tmp)/'domain.json'
            worker.save(report, dict(state='measured-events-rejected'))
            events = [(2, 'first'), (8, 'second')]
            with patch.object(retry, 'remaining', side_effect=[events, events, events[:1]]), \
                    patch.object(retry, 'retry', side_effect=[retry.EventMeasurementRejected('saved failure'), None]) as run, \
                    patch('builtins.print'):
                with self.assertRaisesRegex(retry.EventMeasurementRejected, 'saved failure'):
                    retry.retry_remaining(report, True, None)
                self.assertEqual([call.args[1] for call in run.call_args_list], [2, 8])

    def test_interrupted_batch_replays_before_selecting_rejected_events(self):
        import m02_retry_selected_event as retry
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            report = folder/'native-libcharx-set-paired-domain.json'
            worker.save(report, dict(state='checking'))
            inputs = tuple(folder/name for name in ('delivery', 'request', 'refined'))
            with patch.object(retry, 'completed_domain_inputs', return_value=inputs), \
                    patch.object(retry, 'domain', side_effect=retry.DomainEventsRejected('replayed')) as replay, \
                    patch.object(retry, 'remaining', side_effect=[[(1,'sample')], []]), \
                    patch.object(retry, 'retry') as attempt, patch('builtins.print'):
                retry.retry_remaining(report, True, 1)
                replay.assert_called_once_with(*inputs, folder, acquire=False, paired=True)
                attempt.assert_called_once_with(report, 1, True)
            with patch.object(retry, 'completed_domain_inputs', return_value=inputs), \
                    patch.object(retry, 'domain', side_effect=ValueError('different waveform')), \
                    patch.object(retry, 'retry') as attempt:
                with self.assertRaisesRegex(ValueError, 'different waveform'):
                    retry.retry_remaining(report, True, 1)
                attempt.assert_not_called()

    def test_batch_waits_for_active_collector_before_inspecting_missing_events(self):
        import fcntl
        from concurrent.futures import ThreadPoolExecutor, TimeoutError
        from threading import Event
        import m02_retry_selected_event as retry
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            report = folder/'native-libcharx-reset-paired-domain.json'
            worker.save(report, dict(state='checking'))
            waiting = Event()
            flock = fcntl.flock
            def observe(fd, operation):
                if operation==fcntl.LOCK_SH:
                    waiting.set()
                return flock(fd, operation)
            with worker.domain_lock(folder,'reset').open('a') as collector, ThreadPoolExecutor(1) as pool:
                flock(collector,fcntl.LOCK_EX)
                with patch.object(retry.fcntl,'flock',side_effect=observe), \
                        patch.object(retry,'completed_domain_inputs') as inspect, \
                        patch.object(retry,'remaining',return_value=[]) as remaining:
                    future = pool.submit(retry.retry_remaining,report,True,None)
                    try:
                        self.assertTrue(waiting.wait(3))
                        with self.assertRaises(TimeoutError):
                            future.result(timeout=.05)
                        worker.save(report,dict(state='measured-events-rejected'))
                    finally:
                        flock(collector,fcntl.LOCK_UN)
                    future.result(timeout=3)
                    inspect.assert_not_called()
                    remaining.assert_called_once_with(report)

    def test_retry_refresh_preserves_original_rejection_and_replays_without_acquisition(self):
        import m02_retry_selected_event as retry
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            def artifact(path, data):
                path.parent.mkdir(parents=True, exist_ok=True)
                worker.save(path, data)
                return worker.ref(path)
            selection = artifact(root/'selected.json', dict(delivery=artifact(root/'delivery.json', {}),
                                                          request=artifact(root/'request.json', {})))
            refined = artifact(root/'refined/event-19/selection.json', {})
            fine = artifact(root/'original/verification.json', dict(selection=refined))
            reason = "ValueError('native waveform integral mismatch vin_ctrl')"
            failed = artifact(root/'original/coarse-acquisition/result.json', dict(status='ERROR', error=reason))
            original = artifact(root/'original/coarse-rejection.json',
                                dict(fine=fine, result=failed, reason=reason, source='vin_ctrl'))
            native = root/'recovery'
            paired = artifact(native/'native-convergence.json', {})
            report = root/'domain.json'
            initial = dict(selection=selection, rejected={'event':original})
            def replay(*args, **kwargs):
                self.assertEqual(args, (root/'delivery.json', root/'request.json', root/'refined', root))
                self.assertEqual(kwargs, dict(acquire=False, paired=True))
                worker.save(report, dict(selection=selection, verified={'event':paired},
                                         recoveredFrom={'event':original}, rejected={'other':{}}))
                raise retry.DomainEventsRejected('other')
            worker.save(report, initial)
            with patch.object(retry, 'domain', side_effect=replay):
                retry.refresh_domain(report, 'event', native)
            worker.save(report, initial)
            with patch.object(retry, 'domain', side_effect=ValueError('broken report')):
                with self.assertRaisesRegex(ValueError, 'broken report'):
                    retry.refresh_domain(report, 'event', native)

    def test_partial_recovery_preserves_other_events_and_leaves_final_gate_to_full_replay(self):
        import m02_retry_selected_event as retry
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            native=root/'native'
            native.mkdir()
            def artifact(path, data):
                worker.save(path,data)
                return worker.ref(path)
            original=artifact(root/'original.json',{})
            refined=artifact(root/'refined.json',{})
            fine=artifact(root/'fine.json',dict(selection=refined))
            convergence=artifact(native/'native-convergence.json',{})
            events=sorted(e['id'] for e in worker.power_events('rising_reset_dff',0))
            first,last=events[:2]
            selection=artifact(root/'selection.json',dict(events=events,delivery=original))
            report=root/'native-libcharx-reset-paired-domain.json'
            worker.save(report,dict(state='measured-events-rejected',eligibleForFlow=False,
                        selection=selection,verified=dict.fromkeys(events[2:],original),
                        rejected={first:original,last:original},pending=[]))
            with patch.object(retry,'rejection_inputs',return_value=dict(fine=fine)), patch(
                    'm02_native_edge_pair.replay_recovered_event',return_value=convergence) as replay:
                baseline = report.read_bytes()
                unchanged = worker.read(report)
                unchanged['verified'][events[-1]]=dict(original,sha256='0'*64)
                worker.save(report,unchanged)
                with self.assertRaisesRegex(ValueError,'Input changed'):
                    retry.refresh_domain(report,first,native)
                replay.assert_not_called()
                self.assertIn(first,worker.read(report)['rejected'])
                report.write_bytes(baseline)
                retry.refresh_domain(report,first,native)
                replay.assert_called_once_with(root,original,root/'original.json',root,first)
                self.assertFalse(retry.record_partial_recovery(report,last,native,'reset'))
            data=worker.read(report)
            self.assertEqual(data['verified'][first],convergence)
            self.assertEqual(data['recoveredFrom'],{first:original})
            self.assertEqual(data['rejected'],{last:original})
            self.assertFalse(data['eligibleForFlow'])
            self.assertNotIn('projection',data)

    def test_fine_rejection_must_match_replayed_audit(self):
        from m02_native_event_bridge import fine_rejection
        from m02_refine_rejected_charge import rejection_inputs
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            fine = root/'verification.json'
            worker.save(fine, {})
            worker.save(root/'native-convergence.json', dict(fine=worker.ref(fine)))
            audit = dict(failedRails=['vin_ctrl'], intervalSeconds=(0., 1.))
            wrong = fine_rejection(audit)
            wrong['failedRails'] = ['vin_c']
            receipt = root/'fine-rejection.json'
            worker.save(receipt, wrong)
            with patch('m02_native_event_bridge.fine_charge_check', return_value=audit):
                with self.assertRaisesRegex(ValueError, 'Different original fine integral rejection'):
                    rejection_inputs(receipt)

    def test_localized_native_rejection_requires_matching_failed_pin_or_completed_fine_run(self):
        from m02_native_edge_pair import charge_rejection
        readings = dict(vsup=dict(withinFivePercent=True), vin_ctrl=dict(withinFivePercent=False))
        raw = dict(status='ERROR', error="ValueError('native waveform integral mismatch vin_ctrl')")
        self.assertEqual(charge_rejection(raw,readings,'coarse'),['vin_ctrl'])
        self.assertEqual(charge_rejection(dict(status='RAW_ACQUIRED_NOT_QUALIFIED'),readings,'fine'),['vin_ctrl'])
        for error in ("ValueError('native waveform integral mismatch vsup')", "ValueError('native acquisition failed')"):
            with self.assertRaisesRegex(ValueError,'Unexpected native acquisition'):
                charge_rejection(dict(raw,error=error),readings,'coarse')
        with self.assertRaisesRegex(ValueError,'Unexpected native acquisition'):
            charge_rejection(raw,readings,'fine')

    def test_timeout_recovery_preserves_worker_and_rejects_an_unrelated_failure(self):
        from m02_native_edge_pair import timeout_retry
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            run=root/'acquisition'
            run.mkdir()
            source=root/'worker_v1.py'
            source.write_text('first(timeout=450)\nsecond(timeout=450)\n')
            (root/'measure_v1.py').write_text('pass')
            (run/'native.log').write_text('Reference value :  5.03e-8')
            (run/'actual.cir').write_text('tran 5p 54n 0 5p')
            result=dict(status='ERROR',error="ValueError('native acquisition failed')",elapsedSeconds=450.04)
            worker.save(run/'result.json',result)
            extended,attempt=timeout_retry(run,source,54e-9,True,"coarse")
            self.assertEqual(extended.read_text().replace('900','450'),source.read_text())
            self.assertNotEqual(attempt,run)
            self.assertEqual(timeout_retry(run,source,54e-9,False,"coarse"),(extended,attempt))
            fine=root/'fine'
            fine.mkdir()
            fine_source=fine/'worker_v1.py'
            fine_source.write_text(source.read_text().replace('450','900'))
            (fine/'measure_v1.py').write_text('pass')
            worker.save(run/'result.json',dict(result,elapsedSeconds=900.04))
            fine_worker,fine_run=timeout_retry(run,fine_source,54e-9,True,'fine')
            self.assertEqual(fine_worker.read_text(),fine_source.read_text().replace('900','1800'))
            self.assertEqual(timeout_retry(run,fine_source,54e-9,False,'fine'),(fine_worker,fine_run))
            worker.save(run/'result.json',result)
            extended.write_text('pass')
            with self.assertRaisesRegex(ValueError,'differs beyond'):
                timeout_retry(run,source,54e-9,True,"coarse")
            result['elapsedSeconds']=6
            worker.save(run/'result.json',result)
            with self.assertRaisesRegex(ValueError,'without a verified timeout'):
                timeout_retry(run,source,54e-9,True,"coarse")

    def test_signed_integral_readback_reports_all_failed_pins(self):
        from m02_refine_rejected_charge import signed_integrals
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            pins=('vsup','vret','vin_d','vin_c','vin_ctrl')
            wave=root/'trace.txt'
            wave.write_text('time '+' '.join(f'i({pin})' for pin in pins)+'\n'+
                            ''.join(f'{t} -1 2 3 4 5\n' for t in (0,1,2,3)))
            log=root/'native.log'
            log.write_text('num_threads 1\n'+''.join(f'check_{pin} = {value}\n' for pin,value in
                           zip(pins,(-2,4,8,10,10))))
            data=signed_integrals(worker.ref(wave),worker.ref(log),(0.5,2.5),1)
            currents=data['integrals']
            self.assertEqual({k for k,v in currents.items() if not v['withinFivePercent']},{'vin_c','vin_d'})
            self.assertEqual(currents['vsup']['waveformChargeC'],-2)

    def test_native_acquisition_recovery_keeps_live_and_published_evidence(self):
        import subprocess
        import sys
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            simulator = root/'ngspice'
            simulator.symlink_to('/bin/sleep')
            fixture = root/'fixture.py'
            fixture.write_text("import sys, pathlib\np=pathlib.Path(sys.argv[2]); p.mkdir()\n"
                               "(p/'result.json').write_text('{\"status\":\"PASS\"}')\n")
            for name, proof in [('acquisition','verification.json'), ('coarse-acquisition','coarse-rejection.json')]:
                run = root/name
                run.mkdir()
                log = run/'native.log'
                with (root/'native.lock').open('a') as lock:
                    def acquire(enabled):
                        worker.acquire_native(run,sys.executable,fixture,root/'case.json',enabled,lock.fileno())
                    with log.open('w') as output, subprocess.Popen([str(simulator),'10'],stdout=output) as live:
                        try:
                            with self.assertRaisesRegex(ValueError,'live writer'):
                                acquire(True)
                        finally:
                            live.terminate()
                    (run/'result.json').write_text('{')
                    with self.assertRaisesRegex(ValueError,'Incomplete'):
                        acquire(False)
                    (root/proof).touch()
                    with self.assertRaisesRegex(ValueError,'Published'):
                        acquire(True)
                    (root/proof).unlink()
                    acquire(True)
                    self.assertEqual((root/(name+'-interrupted-1')/'result.json').read_text(),'{')
                    self.assertEqual(worker.read(run/'result.json'),{'status':'PASS'})
                    before=(run/'result.json').stat().st_mtime_ns
                    acquire(True)
                    acquire(False)
                    self.assertEqual(before,(run/'result.json').stat().st_mtime_ns)

    def test_cached_events_first_and_projection_failure_is_reported(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            def artifact(name, value):
                path = root/name
                path.parent.mkdir(exist_ok=True, parents=True)
                worker.save(path, value)
                return worker.ref(path)

            events = sorted(e['id'] for e in worker.power_events('rising_reset_dff', 0))
            capture = Path(artifact('capture.json', {'role':'reset'})['path'])
            delivery = Path(artifact('delivery.json', {})['path'])
            window = artifact('window.json', {'source': 'wave'})
            inventory = {e:{'sources':{'eventEnergy':window}} for e in events}
            loads = artifact('inventory.json', {'cells':{'ff':{'events':inventory}}})
            request = Path(artifact('request.json', {'master':'ff','fullEventLoadEvidence':loads})['path'])
            for i,event in enumerate(events):
                leaf = f'event-{i:02d}'
                artifact('refined/'+leaf+'/selection.json',
                         {'capture':worker.ref(capture),'event':event,'source':'wave'})
                for name in ('convergence','bridge-baselines','direct-bridge-convergence','independent-bridge-convergence'):
                    artifact(f'refined/{leaf}/{name}.json', {})
            artifact('native-libcharx-reset-event-03/coarse-acquisition/result.json', {})
            seen = []
            def measure(_, source, target, acquire, paired):
                seen.append(source.name)
                artifact(target.name+'/native-convergence.json', {})
                artifact(target.name+'/bridge-event-pair.json', {})

            with patch.object(worker,'published_capture',return_value=capture), \
                 patch.object(worker,'single',side_effect=measure), \
                 patch.object(worker,'project_events',side_effect=ValueError('binding mismatch')):
                with self.assertRaisesRegex(ValueError,'binding mismatch'):
                    worker.domain(delivery,request,root/'refined',root,acquire=True,paired=True,collect_refinements=True)
            summary = worker.read(root/'native-libcharx-reset-paired-domain.json')
            manifest = worker.read(root/'refined/domain.json')
            self.assertEqual(set(manifest['events']),set(events))
            self.assertEqual(manifest['capture'],worker.ref(capture))
            self.assertEqual(seen[0],'event-03')
            self.assertEqual(len(set(seen)),36)
            self.assertEqual(summary['failedStage'],'event-projection')
            self.assertEqual(summary['state'],'failed')
            self.assertEqual(summary['error'],'binding mismatch')
            self.assertFalse(summary['eligibleForFlow'])
            self.assertNotIn('projection',summary)

            # A recovered pair must go through replay before projection, retaining the rejection.
            from m02_native_edge_pair import replay_recovered_event
            target = root/'native-libcharx-reset-event-03'
            rejection = artifact(target.name+'/coarse-rejection.json',dict(reason='integral mismatch'))
            artifact(target.name+'/native-local-resolution-v1/paired.json',{})
            local = artifact(target.name+'/native-local-resolution-v1/native-convergence.json',{})
            bridge = artifact(target.name+'/native-local-resolution-v1/bridge-event-pair.json',{})
            def reject_third(delivered, source, directory, acquire, paired):
                if directory==target:
                    raise worker.NativeIntegralRejected(Path(rejection['path']))
                measure(delivered,source,directory,acquire,paired)
            with patch.object(worker,'published_capture',return_value=capture), patch.object(
                    worker,'single',side_effect=reject_third), patch(
                    replay_recovered_event.__module__+'.replay_recovered_event',return_value=local) as replay, patch.object(
                    worker,'project_events',return_value={}) as project:
                self.assertTrue(worker.domain(delivery,request,root/'refined',root,acquire=True,paired=True))
                replay.assert_called_once_with(target,rejection,delivery,root/'refined/event-03',events[3])
                self.assertEqual(project.call_args.args[0][events[3]],bridge)
            recovered = worker.read(root/'native-libcharx-reset-paired-domain.json')
            self.assertEqual(recovered['recoveredFrom'],{events[3]:rejection})
            self.assertEqual(recovered['verified'][events[3]],local)
            self.assertEqual(recovered['rejected'],{})

            def timeout_third(delivered, source, directory, acquire, paired):
                if source.name=='event-03':
                    raise worker.subprocess.TimeoutExpired(['ngspice','-b','independent.cir'],600)
                measure(delivered,source,directory,acquire,paired)
            with patch.object(worker,'published_capture',return_value=capture), patch.object(
                    worker,'single',side_effect=timeout_third), patch.object(worker,'project_events') as project:
                with self.assertRaisesRegex(worker.subprocess.SubprocessError,'acquisition timed out'):
                    worker.domain(delivery,request,root/'refined',root,acquire=True,paired=True)
                project.assert_not_called()
            timed_out = worker.read(root/'native-libcharx-reset-paired-domain.json')
            self.assertEqual(timed_out['state'],'acquisition-timeout')
            self.assertEqual(timed_out['pending'],[events[3]])
            self.assertEqual(timed_out['timedOutEvents'][events[3]]['timeoutSeconds'],600)
            self.assertEqual(len(timed_out['verified']),35)

            retry_calls = []
            def resume_timeout(delivered, source, directory, acquire, paired):
                retry_calls.append(source.name)
                if source.name=='event-03' and retry_calls.count(source.name)==1:
                    (source/'direct-attempt-timeout').mkdir()
                    raise worker.subprocess.TimeoutExpired(['ngspice','-b',str(source/'direct.cir')],600)
                artifact(str(directory.relative_to(root))+'/native-convergence.json',{})
                artifact(str(directory.relative_to(root))+'/bridge-event-pair.json',{})
            with patch.object(worker,'published_capture',return_value=capture), patch.object(
                    worker,'single',side_effect=resume_timeout), patch.object(worker,'project_events',return_value={}):
                self.assertTrue(worker.domain(delivery,request,root/'refined',root/'retry',acquire=True,paired=True))
            refreshed = worker.read(root/'retry/native-libcharx-reset-paired-domain.json')
            self.assertEqual(len(retry_calls),37)
            self.assertEqual(retry_calls[-1],'event-03')
            self.assertEqual(refreshed['timedOutEvents'],{})
            self.assertEqual(set(refreshed['timeoutRetries']),{events[3]})
            self.assertEqual(len(refreshed['verified']),36)

            def reject_q(delivered, source, directory, acquire, paired):
                if source.name=='event-03':
                    raise ValueError('static signal excursion Q')
                measure(delivered,source,directory,acquire,paired)
            witness = artifact('refined/event-03/static-q-excursion.json',{})
            with patch.object(worker,'published_capture',return_value=capture), patch.object(
                    worker,'single',side_effect=reject_q), patch.object(
                    worker,'static_q_excursion',return_value=witness), patch.object(worker,'project_events') as project:
                with self.assertRaisesRegex(ValueError,'Measured static-Q excursion'):
                    worker.domain(delivery,request,root/'refined',root,acquire=True,paired=True)
                project.assert_not_called()
            failed = worker.read(root/'native-libcharx-reset-paired-domain.json')
            self.assertEqual(failed['functionalFailures'],{events[3]:witness})
            self.assertEqual(failed['pending'],[events[3]])
            self.assertEqual(len(failed['verified']),35)

            artifact('refined/event-35/fine-independent-metrics.json', {'adapter': {'sha256':'changed'}})
            with patch.object(worker,'published_capture',return_value=capture), patch.object(worker,'single') as dispatch:
                with self.assertRaisesRegex(ValueError,'Recorded measurement adapter differs'):
                    worker.domain(delivery,request,root/'refined',root,acquire=True,paired=True)
                dispatch.assert_not_called()
            summary = worker.read(root/'native-libcharx-reset-paired-domain.json')
            self.assertEqual(summary['failedStage'],'refinement-inputs')
            self.assertEqual(summary['failedEvent'],events[-1])
