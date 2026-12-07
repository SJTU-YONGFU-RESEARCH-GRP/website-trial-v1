import unittest
from unittest.mock import Mock, patch
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from math import nextafter

from m02_architecture_doe import collect_samples, create_design, prepare_cells, prepare_libraries, prepare_library_choices, submit_cells


class DoeDispatch(unittest.TestCase):

    def test_completed_snapshot_resumes_without_receiver_or_timeout(self):
        from m02_sampled_routing_recovery import completed_snapshot, save
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            def make(name, status, clean):
                path = root/name/'capture.json'
                path.parent.mkdir()
                save(path, dict(status=status, finalRouteInspection=dict(clean=clean)))
                return path
            make('receiver-attempt-1','native-complete',True)
            make('snapshot-attempt-1','timeout',True)
            make('snapshot-attempt-2','native-complete',False)
            self.assertIsNone(completed_snapshot(root))
            clean = make('snapshot-attempt-3','native-complete',True)
            make('snapshot-attempt-4','timeout',False)
            self.assertEqual(completed_snapshot(root),clean)

    def test_snapshot_handoff_reverified_on_standard_resume(self):
        import m02_sampled_routing_recovery as recovery
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            branch = root/'research'
            attempt = branch/'snapshot-attempt-1'
            attempt.mkdir(parents=True)
            capture = attempt/'capture.json'
            recovery.save(capture,dict(status='native-complete',finalRouteInspection=dict(clean=True)))
            recovery.save(root/'prepared.json',{})
            source = branch/'global-route.json'
            recovery.save(source,{})
            record = dict(globalRoute=recovery.ref(source), snapshotCapture=recovery.ref(capture))
            with patch.object(recovery,'snapshot_detail_record',return_value=record) as verify:
                self.assertEqual(recovery.detailed_route(root,'research',1,{}),record)
                self.assertEqual(recovery.detailed_route(root,'research',None,{},verify_only=True),record)
                self.assertEqual(verify.call_count,2)
                verify.assert_called_with(root,'research',{},capture)
                verify.return_value = dict(record,unexpected=True)
                with self.assertRaisesRegex(ValueError,'differs'):
                    recovery.detailed_route(root,'research',None,{},verify_only=True)

    def test_clean_snapshot_finish_publishes_pair_before_refresh(self):
        import m02_campaign_workflow as workflow
        import m02_sampled_routing_recovery as recovery
        import m02_sampled_ibex_pairs as pairs
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            design = root/'design.json'
            recovery.save(design,{})
            point = 'm02-46'
            folder = recovery.recovery_path(workflow.pair_directory(root)/'seed-1',1)
            branch = folder/'research'
            branch.mkdir(parents=True)
            plan = folder/'prepared.json'
            recovery.save(plan,dict(point=point,seed=1,branches=dict(official=dict(effective=dict(NUM_CORES=['1'])))))
            recovery.save(branch/'global-route.json',{})
            handoff = dict(point=point,design=recovery.ref(design),variables={},library={})
            sample = dict(point=point,seed=1,design=handoff['design'])
            capture = dict(inputs=dict(path=str(branch/'snapshot-attempt-1/inputs.json')),
                           finalRouteInspection=dict(clean=True))
            events = []
            def publish(*args, **kwargs):
                self.assertTrue(kwargs['publish'])
                events.append('pair')
                return dict(comparison={})
            with patch.object(pairs,'assigned_pairs',return_value=(handoff,None,[(sample,None)])), patch.object(
                    recovery,'capture_detail_snapshots',return_value=capture), patch.object(
                    recovery,'detailed_route',return_value={}), patch.object(
                    recovery,'finish_recovery',side_effect=lambda *args: events.append('finish') or {}), patch.object(
                    recovery,'recovery_readback',side_effect=publish), patch.object(
                    workflow,'refresh_results',side_effect=lambda directory: events.append('refresh')), patch.dict(
                    'os.environ',M02_PARENT_COLLECTS_RESULTS='0'), patch('builtins.print'):
                workflow.resume_routing(design,point,dict(directory=str(root),variables={}),1,plan,True,
                                        snapshot_side='research')
            self.assertEqual(events,['finish','pair','refresh'])

    def test_detail_replay_time_counts_each_iteration_progress_timer_once(self):
        from m02_sampled_routing_recovery import detail_iteration_elapsed
        start = '[INFO DRT-0195] Start 0th optimization iteration.'
        lines = [start, '    Completing 10% with 3 violations.',
                 '    elapsed time = 00:00:10, memory = 100 (MB).',
                 '    Completing 100% with 1 violation.',
                 '    elapsed time = 00:00:45, memory = 120 (MB).',
                 '[INFO DRT-0267] cpu time = 00:03:00, elapsed time = 00:00:46, memory = 120 (MB)',
                 '[INFO DRT-0195] Start 1st optimization iteration.',
                 '    Completing 10% with 1 violation.',
                 '    elapsed time = 00:00:15, memory = 120 (MB).']
        self.assertEqual(detail_iteration_elapsed(lines),
                         dict(observedSeconds=60,lastIteration=1,lastIterationObservedSeconds=15))
        self.assertIsNone(detail_iteration_elapsed(lines+[start]))
        self.assertIsNone(detail_iteration_elapsed(['    elapsed time = 00:00:15, memory = 120 (MB).']))


    def test_failed_stage_releases_descriptor_held_by_surviving_worker(self):
        import os
        import select
        import subprocess
        import sys
        from m02_ibex_finish_from_floorplan import run_stage
        # Both processes inherit a write descriptor, like a native stage lock.
        command = [sys.executable, '-c',
                   'import os,time; child=os.fork(); time.sleep(5) if child == 0 else os._exit(7)']
        reader, writer = os.pipe()
        try:
            with TemporaryDirectory() as tmp, os.fdopen(writer, 'wb'):
                with self.assertRaises(subprocess.CalledProcessError) as failure:
                    run_stage(command, os.environ, Path(tmp)/'run.log', 3, pass_fds=(writer,))
                self.assertEqual(failure.exception.returncode, 7)
            self.assertTrue(select.select([reader], [], [], 1)[0])
            self.assertEqual(os.read(reader, 1), b'')
        finally:
            os.close(reader)

    def test_timeout_history_filters_other_capture_inputs_and_labels_hook_changes(self):
        from m02_sampled_routing_recovery import capture_timeout_history, ref
        with TemporaryDirectory() as temp:
            branch=Path(temp)
            request=dict(globalRoute={'sha256':'route'},side='research',snapshotHook={'sha256':'new'})
            folder=branch/'snapshot-attempt-1'
            folder.mkdir()
            inputs=folder/'inputs.json'
            inputs.write_text(json.dumps(dict(request,snapshotHook={'sha256':'old'},timeoutSeconds=180)))
            log=folder/'run.log'
            log.touch()
            capture=folder/'capture.json'
            record=dict(inputs=ref(inputs),log=ref(log),status='timeout',snapshotFiles=[])
            capture.write_text(json.dumps(record))
            self.assertEqual(capture_timeout_history(branch,request),[
                dict(capture=ref(capture),timeoutSeconds=180,sameHook=False)])
            effective = dict(request, effectiveHookSha256='old')
            self.assertTrue(capture_timeout_history(branch, effective)[0]['sameHook'])
            self.assertEqual(capture_timeout_history(branch,dict(request,restartReceipt={'sha256':'restart'})),[])
            self.assertEqual(capture_timeout_history(branch,dict(request,normalAccessCheckpoint={'sha256':'access'})),[])
            capture.write_text(json.dumps(dict(record,snapshotFiles=['pass-1/checkpoint.odb'])))
            self.assertEqual(capture_timeout_history(branch,request),[])

    def test_sibling_threshold_measurements_share_layout_and_exclude_same_sample(self):
        import fcntl
        from m02_7t_fold_inverter_measure import sampled_measurement_lock
        with TemporaryDirectory() as temp:
            layout=Path(temp)
            with sampled_measurement_lock(layout,'m02-19'), sampled_measurement_lock(layout,'m02-36'):
                for name in ('measurement.lock','m02-19-measurement.lock','m02-36-measurement.lock'):
                    with (layout/name).open('a') as other:
                        with self.assertRaises(BlockingIOError):
                            fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with (layout/'measurement.lock').open('a') as legacy:
                fcntl.flock(legacy,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(ValueError), sampled_measurement_lock(layout,'../another'):
                pass

    def test_live_characterization_binds_request_output_log_and_process(self):
        from m02_campaign_workflow import live_characterization, ref
        import sys
        with TemporaryDirectory() as temp:
            root=Path(temp)
            proc=root/'proc'
            worker=proc/'120'
            (worker/'fd').mkdir(parents=True)
            binary=Path(sys.executable).resolve()
            (worker/'exe').symlink_to(binary)
            driver=root/'char.py'
            driver.write_text('')
            runtime=dict(charBridge=ref(driver),charInterpreter=str(binary))
            request=root/'request.json'
            request.write_text('{}')
            log=root/'run.log'
            log.touch()
            (worker/'fd/1').symlink_to(log)
            args=[str(binary),str(driver),'--input',str(request),'--output',str(root/'output'),'--timeout','1800']
            (worker/'cmdline').write_bytes(chr(0).join(args+['']).encode())
            stat=worker/'stat'
            stat.write_text('120 (python) S '+' '.join(['0']*18+['452']))
            self.assertEqual(live_characterization(request,runtime,proc),dict(pid=120,startTicks=452,timeoutSeconds=1800))
            self.assertIsNone(live_characterization(root/'other.json',runtime,proc))
            stat.write_text(stat.read_text().replace(') S',') Z'))
            self.assertIsNone(live_characterization(request,runtime,proc))
            stat.write_text(stat.read_text().replace(') Z',') S'))
            (worker/'fd/1').unlink()
            self.assertIsNone(live_characterization(request,runtime,proc))

    def test_dual_access_full_rc_preserves_published_sibling_and_its_inverter(self):
        from m02_interdigit_composed_access import electrical_workspace, derived_inverter_workspace
        variables=dict(cell_height_tracks=7,pin_access_count=2,pin_offset_phase=1)
        with TemporaryDirectory() as temp:
            root=Path(temp)
            old=root/'platform/m02-18/verified-window-profile/publication.json'
            old.parent.mkdir(parents=True)
            old.write_text('{}')
            inv=root/'inverter-1/windowed-1'
            self.assertEqual(electrical_workspace(root,variables),root)
            for point in ('m02-18','m02-05','m02-38'):
                suffix='' if point=='m02-18' else 'kpex-full-rc-v1'
                self.assertEqual(electrical_workspace(root,variables,point),root/suffix)
                self.assertEqual(derived_inverter_workspace(inv,variables,point),inv/suffix)

    def test_inverter_progress_ignores_superseded_reduced_measurement(self):
        from m02_campaign_workflow import index_logic_measurement
        with TemporaryDirectory() as temp:
            root=Path(temp)
            legacy=root/'electrical/m02-28/receipt.json'
            legacy.parent.mkdir(parents=True)
            legacy.write_text('{}')
            row=dict(variables=dict(cell_height_tracks=9,pin_access_count=1,pin_offset_phase=1))
            index_logic_measurement(row,root/'route.json','m02-28',{}, {}, {}, {}, 'INV', {})
            self.assertNotIn('measuredCells',row)

    def test_9t_single_access_inverter_preserves_existing_publications(self):
        from m02_interdigit_composed_access import derived_inverter_workspace
        variables=dict(cell_height_tracks=9,pin_access_count=1,pin_offset_phase=1)
        with TemporaryDirectory() as temp:
            layout=Path(temp)
            full=layout/'kpex-full-rc-v1'
            receipt=Path('platform/m02-28/verified-window-profile/publication.json')
            self.assertEqual(derived_inverter_workspace(layout,variables,'m02-28'),full)
            for base,expected in ((layout,layout),(full,full)):
                (base/receipt).parent.mkdir(parents=True)
                (base/receipt).write_text('{}')
                self.assertEqual(derived_inverter_workspace(layout,variables,'m02-28'),expected)

    def test_full_rc_inverter_parent_publication_is_immutable_on_retry(self):
        from m02_7t_fold_inverter_publish import expose_verified_publication
        from m02_interdigit_composed_access import derived_inverter_workspace
        with TemporaryDirectory() as temp:
            root=Path(temp)
            variables=dict(cell_height_tracks=7,pin_access_count=1,pin_offset_phase=1)
            workspace=derived_inverter_workspace(root,variables,"m02-14")
            self.assertNotEqual(workspace,root)
            self.assertEqual(derived_inverter_workspace(root,dict(variables,pin_offset_phase=0),"m02-14"),root)
            workspace.mkdir()
            published=workspace/'publication.json'
            canonical=root/'platform/point/publication.json'
            published.write_bytes(b'first')
            expose_verified_publication(published,canonical)
            expose_verified_publication(published,canonical)
            published.write_bytes(b'second')
            with self.assertRaisesRegex(ValueError,'different inverter'):
                expose_verified_publication(published,canonical)
            self.assertEqual(canonical.read_bytes(),b'first')


    def test_repeat_fixed_congestion_requires_current_identical_terminal_attempt(self):
        import m02_finish_replayed_pair as runner
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root/'grt-1.log'
            failure = log.with_suffix('.failure.json')
            clock = root/'cts.json'
            clock.write_text('{}')
            log.write_text('[ERROR GRT-0116] Global routing finished with congestion. Check the congestion regions in the DRC Viewer.\nError: global_route.tcl, 156 GRT-0116\n')
            plan = dict(command=['make','do-grt'],placement={'sha256':'fixed'})
            record = dict(stage='grt',branch='research',attempt=log.name,inputs=plan,
                          inputCheckpoint=runner.ref(clock),log=runner.ref(log),
                          error=dict(type='CalledProcessError',phase='execution'))
            runner.save(failure,record)
            def prior(current=plan):
                return runner.prior_terminal_congestion(root,'research',current)
            self.assertEqual(prior(),failure)
            resume = dict(plan,accessRestart=dict(failure=runner.ref(failure)))
            self.assertEqual(runner.prior_terminal_congestion(root,'research',resume,plan),failure)
            cross = dict(plan,accessRestart=dict(failure=runner.ref(failure),sourceCapacity='default'))
            self.assertIsNone(runner.prior_terminal_congestion(root,'research',cross,plan))
            self.assertIsNone(prior(dict(plan,command=['make','changed-grt'])))
            self.assertIsNone(runner.prior_terminal_congestion(root,'official',plan))
            (root/'grt-2.log').write_text('new attempt')
            self.assertIsNone(prior())
            (root/'grt-2.log').unlink()
            runner.save(failure,dict(record,error=dict(type='TimeoutExpired',phase='execution')))
            self.assertIsNone(prior())
            runner.save(failure,record)
            log.write_text(log.read_text()+'Error: failing-script.tcl, 20 OTHER-0001\n')
            runner.save(failure,dict(record,log=runner.ref(log)))
            self.assertIsNone(prior())
            log.write_text('different log')
            with self.assertRaises(ValueError):
                prior()
            runner.save(failure,dict(record,log=runner.ref(log)))
            self.assertIsNone(prior())

    def test_terminal_congestion_grid_survives_next_attempt(self):
        import subprocess
        import m02_finish_replayed_pair as runner
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            clock = root/'4_cts.odb'
            source = root/'5_1_grt-failed.odb'
            log = root/'grt-2.log'
            clock.write_bytes(b'clock')
            source.write_bytes(b'first terminal grid')
            (root/'cts.json').write_text('{}')
            command = ['make','do-grt']
            record = dict(clockDatabase=runner.ref(clock),command=command)
            error = '[ERROR GRT-0116] Global routing finished with congestion.'
            write = 'write_db '+str(source)
            for lines in ([write,error], [error,'write_db '+str(root/'other.odb')]):
                log.write_text('\n'.join(lines))
                self.assertIsNone(runner.archive_congestion_database(log,record['clockDatabase']))
            log.write_text(error+'\n'+write+'\n')
            with patch.object(runner,'run_stage',side_effect=subprocess.CalledProcessError(2,command)), patch.object(
                    runner,'record_pin_access_classes'), self.assertRaises(subprocess.CalledProcessError):
                with runner.run_native_stage('research','grt',root,record,{},log,60):
                    self.fail('Failed route entered stage validation')
            receipt = runner.read(log.with_suffix('.failure.json'))
            self.assertEqual(receipt['error']['exitCode'],2)
            source.write_bytes(b'second terminal grid')
            self.assertEqual(runner.checked(receipt['error']['congestionDatabase']).read_bytes(),b'first terminal grid')

    def test_fixed_coordinate_batch_continues_after_each_local_failure(self):
        import m02_release_state_delivery as delivery
        from contextlib import redirect_stderr
        from io import StringIO
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'delivered-web-qualifications.json').write_text('{}')
            requested = []
            def plan(release, key, through, full_capacity, clock_met2=False):
                if key == 'h7-v095':
                    raise ValueError('Bad placement input')
                return dict(binding=key,remaining=[] if key=='h9-v105' else ['ibex-paired-cts'])
            def run(command, **kwargs):
                key = command[command.index('--coordinate')+1]
                requested.append(key)
                if key == 'h7-v105':
                    raise delivery.subprocess.CalledProcessError(7, command)
            with patch.object(delivery,'selected_placement_plan',side_effect=plan), patch.object(
                    delivery.subprocess,'run',side_effect=run), redirect_stderr(StringIO()):
                result = delivery.fixed_coordinate_batch(root,'ibex-paired-cts',False,123,False)
            rows = result['outcomes']
            self.assertEqual(requested,['h7-v105','h9-v095'])
            self.assertEqual([rows[key]['stage'] for key in ('h7-v095','h7-v105','h9-v095')],
                             ['preflight','dispatch','readback'])
            self.assertEqual(rows['h7-v105']['returncode'],7)
            self.assertEqual(rows['h9-v105']['status'],'previously-verified')

    def test_pin_access_distinguishes_pattern_search_from_completed_pin_enumeration(self):
        from m02_finish_replayed_pair import routing_progress
        with TemporaryDirectory() as tmp:
            log = Path(tmp)/'grt-1.log'
            start = '[INFO DRT-0165] Start pin access.\n'
            pin = '[INFO DRT-0078]   Complete 27542 pins.\n'
            pattern = '[INFO DRT-0079]   Complete 3000 unique inst patterns.\n'
            log.write_text(start + pin)
            self.assertTrue(routing_progress(log,current_pass=True)['pinAccessStep']['completed'])
            log.write_text(start + pin + pattern)
            observed = routing_progress(log,current_pass=True)
            self.assertEqual(observed['pinAccessStep'],dict(name='unique inst patterns',processed=3000,
                                                           completed=False,message='DRT-0079'))
            self.assertEqual(observed['processedPins'],27542)
            log.write_text(start + pin + pattern + '[INFO DRT-0166] Complete pin access.\n' + start)
            self.assertNotIn('pinAccessStep',routing_progress(log,current_pass=True))

    def test_static_publication_recovers_only_once_from_network_mismatch(self):
        import m02_7t_fold_inverter_publish as publisher
        import m02_remeasure_reduced_static as reduced
        with TemporaryDirectory() as directory:
            root = Path(directory)
            cell = root/'tie'
            sample = cell/'electrical/m02-14/receipt.json'
            sample.parent.mkdir(parents=True)
            extraction = root/'extraction.json'
            extraction.write_text('{}')
            sample.write_text(json.dumps(dict(extraction=publisher.ref(extraction))))
            mismatch = publisher.StaticNetworkMismatch('different network')
            with patch.object(publisher,'publish_selected',side_effect=[mismatch,mismatch]) as attempt, patch.object(reduced,'prepare_reduced_static') as prepare:
                with self.assertRaises(publisher.StaticNetworkMismatch):
                    publisher.publish(root,'m02-14','TIEHI',tie_root=cell)
                self.assertEqual(attempt.call_count,2)
                prepare.assert_called_once_with(root,cell,'m02-14')
            with patch.object(publisher,'publish_selected',side_effect=ValueError('different geometry')), patch.object(reduced,'prepare_reduced_static') as prepare:
                with self.assertRaisesRegex(ValueError,'different geometry'):
                    publisher.publish(root,'m02-14','TIEHI',tie_root=cell)
                prepare.assert_not_called()

    def test_full_rc_publication_requires_matching_extractor_and_reduction(self):
        from m02_access_platform_publication import verify_capacitance_policy
        full = dict(capacitanceReduction={'mode':'retain-all','minimumFf':0.0}, extractor={'sha256':'a'})
        verify_capacitance_policy(full, dict(full))
        verify_capacitance_policy({}, {})
        for field in ('inputLvsDatabase','measuredExtraction'):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'Missing platform configuration'):
                verify_capacitance_policy({}, {field:{}})
        for measured, published in [(full, {}), ({}, full), (full, dict(full, extractor={'sha256':'b'}))]:
            with self.subTest(measured=measured, published=published), self.assertRaises(ValueError):
                verify_capacitance_policy(measured, published)

    def test_physical_merge_order_requires_matching_reduced_database_replay(self):
        from m02_access_platform_publication import verify_capacitance_policy
        physical = dict(capacitanceMergeOrder='physical-v1')
        for baseline, published in ((physical, {}), ({}, physical), (physical, physical)):
            with self.subTest(baseline=baseline, published=published), self.assertRaises(ValueError):
                verify_capacitance_policy(baseline, published)
        full = dict(physical, capacitanceReduction={'mode':'retain-all','minimumFf':0.0}, inputLvsDatabase={})
        with self.assertRaisesRegex(ValueError, 'requires reduced database replay'):
            verify_capacitance_policy(full, full)

    def test_collection_rechecks_changed_physical_inputs(self):
        from m02_ibex_finish_evidence import collection_check, collection_physical_checks
        with TemporaryDirectory() as tmp:
            data = Path(tmp)/'layout'
            checker = Path(tmp)/'checker'
            data.touch()
            checker.touch()
            check = Mock(return_value={'connections': [2]})
            with collection_physical_checks():
                def readback():
                    return collection_check(check,(data,),(checker,))
                readback()['connections'].clear()
                self.assertEqual(readback(), {'connections':[2]})
                self.assertEqual(check.call_count,1)
                checker.write_text('updated')
                readback()
                self.assertEqual(check.call_count,2)
                data.write_text('next')
                check.side_effect = lambda path: path.write_text('changed while reading')
                with self.assertRaisesRegex(ValueError,'changed during'):
                    readback()
                check.side_effect = None
                readback()
            with collection_physical_checks():
                readback()
            self.assertEqual(check.call_count,5)

    def test_min_access_points_are_bound_to_each_native_detail_pass(self):
        from m02_sampled_routing_recovery import detail_entry, pin_access_command, recovery_path
        directory = Path('/design')
        loaded = ['read_db -hier /design/5_1_grt.odb','read_sdc /design/5_1_grt.sdc']
        default = 'detailed_route -or_seed 1 -via_in_pin_bottom_layer met2 -output_maze /design/maze.log'
        candidate = default+' -min_access_points 2'
        self.assertEqual(detail_entry(loaded+[candidate],directory,1,2),[candidate.split()])
        for command in [default,default+' -min_access_points 3',candidate+' -min_access_points 2']:
            with self.assertRaisesRegex(ValueError,'min_access_points'):
                detail_entry(loaded+[candidate,command],directory,1,2)
        with self.assertRaisesRegex(ValueError,'min_access_points'):
            detail_entry(loaded+[candidate],directory,1)
        self.assertEqual(pin_access_command({'minAccessPoints':2}),
                         'pin_access -via_in_pin_bottom_layer met2 -min_access_points 2')
        self.assertNotEqual(recovery_path(directory,4),recovery_path(directory,4,min_access_points=2))

    def test_receiver_snapshot_is_bound_to_trial_content_and_separate_from_baseline(self):
        from m02_sampled_routing_recovery import latest_snapshot_receipt, ref
        with TemporaryDirectory() as tmp:
            branch = Path(tmp)
            trial = branch/'route-check.json'
            trial.write_text('first placement')
            attempt = branch/'receiver-attempt-one'
            attempt.mkdir()
            receipt = attempt/'capture.json'
            receipt.write_text(json.dumps({'verifiedFirstPassSnapshot': {'ok': True}}))
            (attempt/'inputs.json').write_text(json.dumps({'receiverTrial': ref(trial)}))
            self.assertEqual(latest_snapshot_receipt(branch, trial), receipt)
            with self.assertRaises(ValueError):
                latest_snapshot_receipt(branch)
            trial.write_text('different placement')
            with self.assertRaises(ValueError):
                latest_snapshot_receipt(branch, trial)

    def test_receiver_retry_checks_older_snapshot_after_invalid_newest(self):
        import os
        import m02_sampled_routing_recovery as recovery
        with TemporaryDirectory() as tmp:
            branch = Path(tmp)
            trial = branch/'trial.json'
            trial.write_text('selected')
            receipts = []
            for order in (1, 2):
                folder = branch/f'receiver-attempt-{order}'
                folder.mkdir()
                inputs = folder/'inputs.json'
                inputs.write_text(json.dumps({'receiverTrial': recovery.ref(trial)}))
                receipt = folder/'capture.json'
                receipt.write_text(json.dumps({'inputs': recovery.ref(inputs), 'verifiedFirstPassSnapshot': True}))
                os.utime(receipt,(order,order))
                receipts.append(receipt)
            source = branch/'moved.odb'
            saved = branch/'pin_access.odb'
            config = {'effective': {'OPENROAD_EXE': ['openroad']}}
            record = {}
            with patch.object(recovery, 'archived_detail_snapshot', return_value=saved), patch.object(
                    recovery, 'verify_first_pass_snapshot', side_effect=[ValueError('wrong placement'), {'ok': True}]):
                selected = recovery.receiver_restart(branch, {}, config, Path('scan'), trial, source, record)
            self.assertEqual(selected, (receipts[0], saved))
            self.assertEqual(record['receiverRecovery']['attempts'][0]['rejected'], 'wrong placement')
            self.assertEqual(record['restartReceipt'], recovery.ref(receipts[0]))
            with patch.object(recovery, 'archived_detail_snapshot', side_effect=ValueError('invalid')):
                record = {}
                selected = recovery.receiver_restart(branch, {}, config, Path('scan'), trial, source, record)
            self.assertEqual(selected, (None, source))
            self.assertEqual(len(record['receiverRecovery']['attempts']), 2)
            self.assertNotIn('restartReceipt', record)

    def test_latest_regular_snapshot_skips_damaged_inputs_before_native_recheck(self):
        import os
        import m02_sampled_routing_recovery as recovery
        with TemporaryDirectory() as tmp:
            branch = Path(tmp)
            for order in (1, 2):
                folder = branch / f'snapshot-attempt-{order}'
                folder.mkdir()
                inputs = folder / 'inputs.json'
                inputs.write_text('{}')
                receipt = folder / 'capture.json'
                receipt.write_text(json.dumps(dict(inputs=recovery.ref(inputs), verifiedFirstPassSnapshot=True)))
                os.utime(receipt, (order, order))
            inputs.write_text('{"changed": true}')
            record = {}
            saved = branch / 'saved.odb'
            config = {'effective': {'OPENROAD_EXE': ['openroad']}}
            with patch.object(recovery, 'archived_detail_snapshot', return_value=saved) as archive, patch.object(
                    recovery, 'verify_first_pass_snapshot', return_value={'checked': True}) as native:
                receipt, database = recovery.receiver_restart(branch, {}, config, Path('variant'), None,
                                                             branch / 'global.odb', record)
            self.assertEqual(receipt.parent.name, 'snapshot-attempt-1')
            self.assertEqual(database, saved)
            self.assertIn('rejected', record['snapshotRecovery']['attempts'][0])
            archive.assert_called_once()
            native.assert_called_once_with(branch / 'global.odb', saved, 'openroad')

    def test_interval_readback_selects_latest_report_with_its_own_wires(self):
        from m02_sampled_routing_recovery import latest_saved_interval
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root/'work/reports/test'
            reports.mkdir(parents=True)
            base = reports/'5_route_drc.rpt'
            lines = [f'detailed_route -output_drc {base}']
            for n in (5,10):
                lines += [f'[INFO DRT-0195] Start {n}th optimization iteration.',
                          '[INFO DRT-0199]   Number of violations = 1.']
                base.with_name(f'{base.name}-{n}.rpt').write_text(
                    'violation type: Metal Spacing\n  srcs: net:VDD net:n1\n  bbox = (1, 2) - (3, 4) on Layer met1\n')
            self.assertIsNone(latest_saved_interval(lines,root,'test',root))
            (root/'drt_iter5.odb').touch()
            (root/'drt_iter9.odb').touch()
            self.assertEqual(latest_saved_interval(lines,root,'test',root)['iteration'],5)
            (root/'drt_iter10.odb').touch()
            self.assertEqual(latest_saved_interval(lines,root,'test',root)['iteration'],10)

    def test_latest_snapshot_skips_unfinished_captures_and_other_branches(self):
        import os
        from m02_sampled_routing_recovery import latest_snapshot_receipt
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for side, n, verified in [('research', 1, True), ('research', 2, True),
                                      ('research', 3, False), ('official', 4, True)]:
                receipt = root/side/f'snapshot-attempt-{n}'/'capture.json'
                receipt.parent.mkdir(parents=True)
                receipt.write_text(json.dumps({'verifiedFirstPassSnapshot': {'id': n}} if verified else {}))
                os.utime(receipt, (n, n))
            selected = latest_snapshot_receipt(root/'research')
            self.assertEqual(selected.parent.name, 'snapshot-attempt-2')
            with self.assertRaisesRegex(ValueError, 'No verified first-pass'):
                latest_snapshot_receipt(root/'empty')

    def test_shared_control_compares_generated_routing_hook_contents(self):
        from m02_sampled_routing_recovery import official_config_at
        with TemporaryDirectory() as tmp:
            source, destination = [Path(tmp)/name for name in ('source','destination')]
            def config(root):
                root.mkdir()
                hook = root/'route-hooks.tcl'
                hook.write_text('source {/absolute/path/to/placement.tcl}')
                work = root/'official/work'
                return dict(command=['WORK_HOME='+str(work),'PRE_GLOBAL_ROUTE_TCL='+str(hook)],
                            effective=dict(RESULTS_DIR=[str(work/'results/scan')],PRE_GLOBAL_ROUTE_TCL=[str(hook)]))
            donor, receiver = config(source),config(destination)
            self.assertEqual(official_config_at(donor,source,destination),receiver)
            (destination/'route-hooks.tcl').write_text('set changed 1')
            self.assertNotEqual(official_config_at(donor,source,destination),receiver)

    def test_recovery_prefers_verified_detail_over_earlier_global_route(self):
        import m02_sampled_routing_recovery as recovery
        from m02_campaign_workflow import existing_full_capacity_route
        from m02_ibex_finish_from_floorplan import ref
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            sample = dict(seed=1)
            for incremental,sites in ((False,False),(True,'new-buffers')):
                folder = recovery.recovery_path(root,4,True,incremental,sites)
                branch = folder/'research'
                attempt = branch/'attempt-1'
                attempt.mkdir(parents=True)
                log = attempt/'run.log'
                log.write_text('route')
                record = dict(log=ref(log),command=['make'],timeoutSeconds=60)
                checkpoint = branch/'global-route.json'
                checkpoint.write_text(json.dumps(record))
            (branch/'detailed-route.json').write_text('{}')
            with patch.object(recovery,'assigned_pairs',return_value=({},root,[(sample,{})])), \
                    patch.object(recovery,'prepare_locked'), patch.object(recovery,'finished_route',return_value=record), \
                    patch.object(recovery,'detailed_route') as detail:
                flags,chosen = existing_full_capacity_route(root,root,{},sample)
                self.assertEqual(chosen,ref(checkpoint))
                self.assertIn('--new-buffers',flags)
                detail.assert_called_once_with(folder,'research',None,record,verify_only=True)
                detail.side_effect = ValueError('stale detail')
                with self.assertRaisesRegex(ValueError,'stale detail'):
                    existing_full_capacity_route(root,root,{},sample)

    def test_exhausted_congestion_recovers_only_after_terminal_single_thread_failure(self):
        from m02_architecture_doe import exhausted_congestion
        command = ['make', 'NUM_CORES=1', 'grt']
        rounds = dict(round=8, iteration=30, iterationLimit=30, disabledNdrNets=['clk_i'])
        progress = dict(globalCongestion=rounds, lastToolError='[ERROR GRT-0116] Global routing finished with congestion.')
        self.assertTrue(exhausted_congestion(command, progress))
        self.assertFalse(exhausted_congestion(['NUM_CORES=4'], progress))
        self.assertFalse(exhausted_congestion(command, dict(progress, lastToolError='[ERROR GRT-9999] unrelated')))
        for change in (dict(iteration=18), dict(round=1), dict(disabledNdrNets=[])):
            self.assertFalse(exhausted_congestion(command, dict(progress, globalCongestion=dict(rounds, **change))))

    def test_only_expired_repeated_congestion_selects_timeout_recovery(self):
        import subprocess
        from m02_architecture_doe import congestion_timeout
        command = ['make','NUM_CORES=1','grt']
        receipt = dict(command=command,timeoutSeconds=100,expiredAfterSeconds=100,timeoutKind='total',
                       reason=str(subprocess.TimeoutExpired(command,100)))
        rounds = dict(round=2,disabledNdrNets=['clk_i'],iteration=2,iterationLimit=30)
        log = ['[INFO GRT-0102] Start extra iteration 2/30']
        self.assertTrue(congestion_timeout(receipt,dict(globalCongestion=rounds),log))
        for changed in (dict(timeoutKind='idle'),dict(expiredAfterSeconds=99),dict(reason='tool error')):
            self.assertFalse(congestion_timeout(dict(receipt,**changed),dict(globalCongestion=rounds),log))
        self.assertFalse(congestion_timeout(receipt,dict(globalCongestion=rounds),log+['Starting design repair']))
        self.assertFalse(congestion_timeout(receipt,dict(globalCongestion=dict(rounds,round=1)),log))

    def test_congestion_hotspots_preserve_native_layer_and_rank_by_excess_demand(self):
        from m02_sampled_routing_recovery import congestion_snapshots
        with TemporaryDirectory() as tmp:
            report = Path(tmp)/'congestion-5.rpt'
            report.write_text('violation type: Vertical congestion\nsrcs: net:a\n'
                              'comment: capacity:2 usage:5 congestion:3\n'
                              'bbox = (-12, 100) - (-8, 104) on Layer -\n'
                              'violation type: Horizontal congestion\nsrcs: net:b\n'
                              'comment: capacity:1 usage:2 congestion:1\n'
                              'bbox = (110, 8) - (120, 12) on Layer met1\n')
            ordinary, _ = congestion_snapshots(report.parent)
            self.assertNotIn('hotspots',ordinary[0])
            records, _ = congestion_snapshots(report.parent,include_hotspots=True)
            stats = records[0]['hotspots']
            self.assertEqual(stats['reportedLayers'],{'-':1,'met1':1})
            self.assertEqual(stats['topTiles'][0],dict(lowerLeftMicrons=[-100,100],markers=1,
                                                       capacity=2,usage=5,Vertical=3,totalOverflow=3))

    def test_global_congestion_rounds_restart_after_clock_rule_relaxation(self):
        from m02_finish_replayed_pair import routing_progress
        with TemporaryDirectory() as tmp:
            log=Path(tmp)/'grt.log'
            log.write_text('[INFO GRT-0102] Start extra iteration 29/30\n'
                           '[WARNING GRT-0273] Disabled NDR (to reduce congestion) for net: clk_i\n'
                           '[INFO GRT-0102] Start extra iteration 1/30\n'
                           '[INFO GRT-0102] Start extra iteration 2/30\n'
                           '[INFO GRT-0102] Start extra iteration 3/30')
            self.assertEqual(routing_progress(log,current_pass=True)['globalCongestion'],
                             dict(round=2,iteration=2,iterationLimit=30,disabledNdrNets=['clk_i']))
            self.assertNotIn('globalCongestion',routing_progress(log))

    def test_placement_constraints_on_fresh_and_resumed_runs(self):
        from m02_ibex_finish_from_floorplan import ref, verify_placement_constraints
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            copied = directory/'2_1_floorplan.sdc'
            final = directory/'2_floorplan.sdc'
            copied.write_text('create_clock -period 10 clk')
            binding = ref(copied)
            verify_placement_constraints(directory,binding)
            with self.assertRaisesRegex(ValueError,'2_floorplan.sdc'):
                verify_placement_constraints(directory,binding,require_final=True)
            final.write_bytes(copied.read_bytes())
            verify_placement_constraints(directory,binding,require_final=True)
            placed = directory/'3_place.sdc'
            with self.assertRaisesRegex(ValueError,'3_place.sdc'):
                verify_placement_constraints(directory,binding,require_placed=True)
            placed.write_bytes(copied.read_bytes())
            verify_placement_constraints(directory,binding,require_placed=True)
            placed.write_text('create_clock -period 20 clk')
            with self.assertRaisesRegex(ValueError,'3_place.sdc'):
                verify_placement_constraints(directory,binding)
            placed.write_bytes(copied.read_bytes())
            final.write_text('create_clock -period 20 clk')
            with self.assertRaisesRegex(ValueError,'2_floorplan.sdc'):
                verify_placement_constraints(directory,binding)
            copied.write_bytes(final.read_bytes())
            with self.assertRaisesRegex(ValueError,'2_1_floorplan.sdc'):
                verify_placement_constraints(directory,binding)

    def test_interdigit_batch_reuses_verified_cells_and_checks_every_new_publication(self):
        import m02_campaign_workflow as workflow
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'sampled-cell-identities.json').write_text('{}')
            publication={'path':'verified','sha256':'abc'}
            published={'m02-26'}
            def lookup(source,directory,*,selected_point):
                supported=selected_point in {'m02-03','m02-11','m02-14','m02-21','m02-26'}
                route=dict(sampledRoute={'path':str(root/'route.json')}) if selected_point=='m02-14' else {}
                return {selected_point:dict(nand2Prototype=dict(stages=['nand2-publish'] if supported else [],**route),
                                            publishedCells={'NAND2':publication} if selected_point in published else {})}
            def run(argv,*,check):
                self.assertTrue(check)
                if argv==['m02-03']:
                    raise OSError('worker unavailable')
                if argv==['m02-21']:
                    published.add('m02-21')
            out=StringIO()
            with patch.object(workflow,'index',side_effect=lookup), patch.object(
                    workflow,'command',side_effect=lambda source,point,*args:[point]), patch.object(
                    workflow,'routing_lock_owner',return_value={'pid':14}) as owner, patch.object(
                    workflow.subprocess,'run',side_effect=run) as worker, redirect_stdout(out), redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit):
                    workflow.interdigit_publications(root,True)
            rows=json.loads(out.getvalue())['points']
            self.assertEqual(len(rows),24)
            owner.assert_called_once_with(root/'m02-14.lock')
            self.assertEqual((rows['m02-14']['status'],rows['m02-14']['worker']),('running',{'pid':14}))
            self.assertEqual([c.args[0] for c in worker.call_args_list],[['m02-03'],['m02-11'],['m02-21']])
            self.assertEqual({p for p,r in rows.items() if r['status']=='failed'},{'m02-03','m02-11'})
            self.assertEqual(rows['m02-21'],rows['m02-26'])
            self.assertEqual(rows['m02-21']['publication'],publication)

    def test_measured_queue_only_dispatches_points_with_verified_measurements(self):
        import m02_campaign_workflow as workflow
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'sampled-cell-identities.json').write_text('{}')
            published = set()
            def lookup(source, directory, *, selected_point):
                prototype = dict(stages=['nand2-publish'])
                if selected_point == 'm02-03':
                    prototype['measurement'] = {'path': 'measured'}
                cells = {'NAND2': {'path': 'published'}} if selected_point in published else {}
                return {selected_point: dict(nand2Prototype=prototype, publishedCells=cells)}
            def publish(command, *, check):
                self.assertTrue(check)
                published.add(command[0])
            output = StringIO()
            with patch.object(workflow, 'index', side_effect=lookup), patch.object(
                    workflow, 'command', side_effect=lambda source,point,*args:[point]), patch.object(
                    workflow.subprocess, 'run', side_effect=publish), redirect_stdout(output), redirect_stderr(StringIO()):
                workflow.interdigit_publications(root, True, measured_only=True)
            rows = json.loads(output.getvalue())['points']
            self.assertEqual(published, {'m02-03'})
            self.assertEqual(rows['m02-03']['status'], 'published')
            self.assertEqual(sum(r['status']=='deferred' for r in rows.values()), 23)

    def test_inverter_dispatch_recognizes_only_the_sample_holding_the_lock(self):
        import os
        from contextlib import redirect_stdout
        from io import StringIO
        import m02_campaign_workflow as workflow
        from m02_7t_fold_inverter_measure import sampled_measurement_lock
        with TemporaryDirectory() as tmp:
            layout = Path(tmp)
            (layout/'sampled-cell-identities.json').write_text('{}')
            route = {'path': str(layout/'route.json')}
            points = [dict(pointId=point, variables=dict(tx_arrangement='interdigit'))
                      for point in ('m02-03', 'm02-42')]
            row = dict(interdigitInverter=dict(route=route))
            out = StringIO()
            with sampled_measurement_lock(layout, 'm02-03'), patch.object(
                    workflow, 'create_design', return_value=dict(points=points)), patch.object(
                    workflow, 'index', return_value={p['pointId']: row for p in points}), patch.object(
                    workflow, 'command', return_value=['unused']), redirect_stdout(out):
                workflow.interdigit_publications(layout, False, measured_only=True, cell='INV')
            result = json.loads(out.getvalue())['points']
            self.assertEqual(result['m02-03']['status'], 'running')
            self.assertEqual(result['m02-03']['worker']['pid'], os.getpid())
            self.assertEqual(result['m02-42']['status'], 'deferred')

    def test_interdigit_buffer_queue_respects_height_and_measurement(self):
        import m02_campaign_workflow as workflow
        from contextlib import redirect_stdout, redirect_stderr
        from io import StringIO
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'sampled-cell-identities.json').write_text('{}')
            route = {'path':str(root/'route.json')}
            measured = root/'measurement.json'
            measured.write_text(json.dumps(dict(route=route)))
            published = {'m02-02'}
            samples={p['pointId']:p['variables'] for p in create_design(41,[1,2,3])['points']}
            def lookup(source,directory,*,selected_point):
                row = dict(interdigitBufferSource={'physical':{}},interdigitBufferRoute=route)
                if samples[selected_point]['cell_height_tracks']==7:
                    row=dict(interdigitInverter={'route':route})
                if selected_point in published:
                    row['publishedCells'] = {'BUF':{'path':'verified'}}
                if selected_point == 'm02-03':
                    row['measuredCells'] = {'BUF':workflow.ref(measured)}
                return {selected_point:row}
            def run(argv,*,check):
                self.assertEqual(argv,['m02-03','buf-publish'])
                published.add(argv[0])
            out = StringIO()
            with patch.object(workflow,'index',side_effect=lookup), patch.object(
                    workflow,'command',side_effect=lambda source,point,row,stage,runtime:[point,stage]), patch.object(
                    workflow.subprocess,'run',side_effect=run) as worker, redirect_stdout(out), redirect_stderr(StringIO()):
                workflow.interdigit_publications(root,True,measured_only=True,cell='BUF')
            rows = json.loads(out.getvalue())['points']
            worker.assert_called_once()
            self.assertEqual(len(rows),24)
            waiting=[r for r in rows.values() if r['status']=='awaiting-parent-publication']
            self.assertEqual(len(waiting),12)
            self.assertTrue(all(r['nextStage']=='inv-publish' for r in waiting))
            self.assertEqual({p for p,r in rows.items() if r['status']=='published'},published)
            self.assertEqual(sum(r['status']=='deferred' for r in rows.values()),10)

    def test_parallel_publications_are_reused_after_unsuccessful_dispatch(self):
        from subprocess import CompletedProcess
        import m02_campaign_workflow as workflow
        plan = dict(verifiedCellPublications=['NAND2'], availablePublications=['INV', 'BUF'])
        verified = dict.fromkeys(workflow.LIBRARY_CELLS, True)
        row = dict(publishedCells=verified)
        with patch.object(workflow.subprocess, 'run', return_value=CompletedProcess([], 1)) as dispatch, \
                patch.object(workflow, 'index', return_value={'m02-05': row}):
            failures = workflow.advance_sampled_cells(None, None, 'm02-05', plan, [], {}, [])
        self.assertEqual(failures, [])
        dispatch.assert_called_once_with(['inv-publish'], env={})

    def test_routed_buffer_can_be_measured_while_its_inverter_is_unpublished(self):
        from subprocess import CompletedProcess
        from threading import Barrier
        import m02_campaign_workflow as workflow
        row = dict(variables=dict(cell_height_tracks=7), nand2Prototype=dict(sampledRoute=True),
                   interdigitBufferRoute=True, measuredCells={}, publishedCells={'NAND2': True})
        plan = workflow.sampled_physical_plan(row, row['publishedCells'])
        self.assertTrue(plan['measureBufferDuringInverterPublication'])
        rendezvous = Barrier(2)
        calls = []
        def dispatch(command, env):
            stage = command[-1]
            calls.append(stage)
            if stage in ('inv-publish', 'buf'):
                rendezvous.wait(timeout=3)
            if stage == 'buf':
                row['measuredCells']['BUF'] = True
            return CompletedProcess(command, int(stage == 'inv-publish'))
        plan.update(verifiedCellPublications=['NAND2'], constantMeasurementStages=[])
        with patch.object(workflow.subprocess, 'run', side_effect=dispatch), patch.object(
                workflow, 'index', return_value={'m02-14':row}):
            failures = workflow.advance_sampled_cells(None, None, 'm02-14', plan, [], {}, [])
        self.assertCountEqual(calls, ['inv-publish', 'buf'])
        self.assertIn(dict(point='m02-14',stage='buf-publish',missingParent='INV'),failures)
        self.assertNotIn('measureBufferDuringInverterPublication',
                         workflow.sampled_physical_plan(row, row['publishedCells']))

    def test_campaign_dispatches_only_supported_interdigit_publications(self):
        import m02_campaign_workflow as workflow
        from contextlib import redirect_stdout
        from io import StringIO
        from subprocess import CompletedProcess
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            design=create_design(41,[1,2,3])
            (root/'sampled-cell-identities.json').write_text(json.dumps(dict(points=design['points'])))
            (root/'admitted-pair-collection.json').write_text(json.dumps(dict(results=dict(verifiedPairs=0,completePoints=0))))
            rows={r['pointId']:dict(workflow='requires-physical-source') for r in design['points']}
            for point in ('m02-03','m02-11','m02-21','m02-28'):
                rows[point].update(nand2Prototype=dict(stages=['nand2-access-route','nand2-publish']))
            rows['m02-33'].update(nand2Prototype=dict(stages=['nand2-access-route']))
            rows['m02-28']['publishedCells']={'NAND2':{}}
            for point in ('m02-03','m02-21','m02-28'):
                rows[point]['interdigitBufferRoute']={'path':'verified-route.json'}
            rows['m02-03']['interdigitInverter']={'route':{'path':'inverter-route.json'}}
            rows['m02-03']['measuredCells']={'TIELO':{}}
            rows['m02-33']['interdigitInverter']={'route':{'path':'inverter-route.json'}}
            calls=[]
            def run(command,*,env):
                point=command[command.index('--point')+1]
                stage=command[-1]
                if stage in ('tiehi','tielo'):
                    calls.append((point,stage))
                    rows[point].setdefault('measuredCells',{})[stage.upper()]={}
                    return CompletedProcess(command,0)
                if stage=='latch-contact-publish':
                    calls.append((point,stage))
                    rows[point].setdefault('publishedCells',{})['LATCH_N']={}
                    return CompletedProcess(command,0)
                if stage in ('set-access-publish','reset-access-publish'):
                    calls.append((point,stage))
                    rows[point].setdefault('publishedCells',{})['DFF_'+stage.split('-')[0].upper()]={}
                    return CompletedProcess(command,0)
                if stage in ('latch-access-function','latch-access-pads','latch-contact-function','reset-access-function','set-access-function','set-access-timing','reset-access-timing','set-access-leakage','reset-access-leakage','set-access-assemble','reset-access-assemble','set-access-pads','reset-access-pads','set-access-contactchar','reset-access-contactchar','latch-contact-timing','latch-contact-leakage','latch-contact-constraints','latch-contact-charge-acquire','latch-contact-assemble','latch-contact-publish'):
                    calls.append((point,stage))
                    return CompletedProcess(command,int(point=='m02-28' and stage in ('latch-contact-timing','reset-access-contactchar')))
                self.assertIn(stage,('nand2-publish','buf-publish','tiehi-publish','tielo-publish','latch-source-gds','reset-source-gds','set-source-gds'))
                calls.append((point,stage))
                if stage in ('reset-source-gds','set-source-gds'):
                    return CompletedProcess(command,int(point=='m02-33' and stage=='reset-source-gds'))
                if stage=='latch-source-gds':
                    return CompletedProcess(command,1 if point=='m02-33' else 0)
                if point=='m02-21' and stage=='buf-publish':
                    return CompletedProcess(command,1)
                if point=='m02-28' and stage=='buf-publish':
                    rows[point]['interdigitInverter']={'route':{'path':'newly-indexed-route.json'}}
                if stage in ('buf-publish','tiehi-publish','tielo-publish') or point=='m02-03':
                    rows[point].setdefault('publishedCells',{})[stage.split('-')[0].upper()]={}
                return CompletedProcess(command,int(point=='m02-21' and stage=='nand2-publish'))
            output=StringIO()
            with patch.object(workflow,'index',return_value=rows), patch.object(
                    workflow,'admitted_floorplans',return_value=False), patch.object(
                    workflow,'refresh_results'), patch.object(workflow.subprocess,'run',side_effect=run), redirect_stdout(output):
                with self.assertRaises(SystemExit):
                    workflow.run_ibex_campaign(root,True)
            plan,summary=map(json.loads,output.getvalue().splitlines())
            self.assertEqual(plan['dispatchOrder'],['m02-03','m02-11','m02-21','m02-28','m02-33'])
            self.assertEqual(plan['floorplanPrerequisites']['m02-33']['nextStage'],'reset-source-gds')
            self.assertEqual(plan['floorplanPrerequisites']['m02-03']['constantMeasurementStages'],['tiehi'])
            self.assertNotIn(('m02-03','tielo'),calls)
            self.assertLess(calls.index(('m02-03','tiehi')),calls.index(('m02-03','buf-publish')))
            self.assertIn(('m02-03','latch-source-gds'),calls)
            self.assertIn(('m02-03','set-access-pads'),calls)
            self.assertNotIn(('m02-33','reset-access-pads'),calls)
            self.assertLess(calls.index(('m02-03','set-access-pads')),calls.index(('m02-03','set-access-contactchar')))
            self.assertIn(('m02-21','buf-publish'),calls)
            self.assertNotIn(('m02-28','nand2-publish'),calls)
            self.assertIn(('m02-28','set-source-gds'),calls)
            self.assertIn(('m02-28','latch-source-gds'),calls)
            errors={f['point']:f for f in summary['failures']}
            self.assertEqual({f['stage'] for f in summary['failures'] if f['point']=='m02-33'},
                             {'reset-source-gds','latch-source-gds'})
            self.assertIn(('m02-33','set-source-gds'),calls)
            self.assertIn(('m02-33','set-access-function'),calls)
            self.assertLess(calls.index(('m02-33','set-access-function')),calls.index(('m02-33','set-access-pads')))
            self.assertNotIn(('m02-33','reset-access-timing'),calls)
            self.assertNotIn(('m02-33','reset-access-leakage'),calls)
            self.assertIn(('m02-33','set-access-publish'),calls)
            self.assertNotIn(('m02-28','reset-access-publish'),calls)
            self.assertNotIn(('m02-33','latch-access-function'),calls)
            self.assertNotIn(('m02-33','reset-access-function'),calls)
            self.assertIn(('m02-28','latch-access-function'),calls)
            self.assertLess(calls.index(('m02-28','latch-access-function')),calls.index(('m02-28','latch-contact-timing')))
            self.assertNotIn(('m02-33','latch-contact-timing'),calls)
            self.assertNotIn(('m02-33','latch-contact-leakage'),calls)
            self.assertIn(('m02-28','latch-contact-leakage'),calls)
            self.assertIn(('m02-28','latch-contact-constraints'),calls)
            self.assertNotIn(('m02-28','latch-contact-assemble'),calls)
            self.assertNotIn(('m02-28','latch-contact-publish'),calls)
            self.assertIn(('m02-03','latch-contact-publish'),calls)
            self.assertNotIn(('m02-33','latch-contact-constraints'),calls)
            self.assertIn(('m02-28','latch-contact-charge-acquire'),calls)
            self.assertNotIn(('m02-33','latch-contact-charge-acquire'),calls)
            self.assertEqual(errors['m02-28']['stage'],'latch-contact-timing')
            self.assertEqual(errors['m02-11']['stage'],'nand2-publish-readback')
            failed_parent=[f for f in summary['failures'] if f['point']=='m02-21']
            self.assertEqual({f['stage'] for f in failed_parent if f.get('returncode')==1},
                             {'nand2-publish','buf-publish'})
            self.assertEqual({f['stage'] for f in failed_parent if f.get('missingParent')=='BUF'},
                             {'tiehi-publish','tielo-publish'})
            self.assertEqual(set(rows['m02-21']['measuredCells']),{'TIEHI','TIELO'})
            self.assertNotIn(('m02-21','tiehi-publish'),calls)
            self.assertNotIn(('m02-21','tielo-publish'),calls)
            for point in ('m02-03','m02-28'):
                self.assertLess(calls.index((point,'buf-publish')),calls.index((point,'tiehi-publish')))
                self.assertLess(calls.index((point,'buf-publish')),calls.index((point,'tielo-publish')))
            self.assertEqual(set(errors['m02-03']['missingCells']),workflow.LIBRARY_CELLS-{'NAND2','BUF','TIEHI','TIELO','DFF_RESET','DFF_SET','LATCH_N'})

    def test_trigger_publication_recovers_prepared_contact_request(self):
        import m02_campaign_workflow as workflow
        import m02_sampled_trigger_publication as trigger
        import m02_sampled_dff_request as measurement
        import m02_7t_fold_inverter_publish as platform
        from contextlib import ExitStack
        with TemporaryDirectory() as tmp, ExitStack() as mocks:
            root = Path(tmp)
            point, cell = 'm02-03', 'DFF_RESET'
            target = trigger.marker(root,point,cell)
            target.parent.mkdir(parents=True)
            row = dict(workflow='requires-physical-source',variables=dict(tx_arrangement='interdigit'),
                       publishedCells={k:{} for k in workflow.LIBRARY_CELLS if k!=cell})
            def plan():
                return workflow.cell_publication_plan(root/'design.json',point,row)
            self.assertEqual(plan()['unavailablePublishers'],[cell])
            base = root/'base.json'
            base.write_text('{}')
            binding = trigger.ref(base)
            trigger.save(target.with_name('prepared.json'),binding)
            self.assertEqual(plan()['commands'][cell][-3:],['--through','reset-access-publish','--execute'])
            validate = mocks.enter_context(patch.object(trigger,'prepared_request',return_value=binding))
            collect = mocks.enter_context(patch.object(measurement,'measure_sample'))
            assemble = mocks.enter_context(patch.object(measurement,'assemble',return_value=base))
            measured = mocks.enter_context(patch.object(trigger,'measured'))
            publish = mocks.enter_context(patch.object(platform,'publish',return_value=binding))
            mocks.enter_context(patch.object(trigger,'read_publication',return_value=binding))
            collect.side_effect = [None, RuntimeError('interrupted')]
            with self.assertRaisesRegex(RuntimeError,'interrupted'):
                trigger.publish(root,point,cell)
            self.assertFalse(target.exists())
            publish.assert_not_called()
            collect.side_effect = None
            self.assertEqual(trigger.publish(root,point,cell),binding)
            validate.assert_called_with(root,point,cell,base)
            self.assertEqual([c.args for c in collect.call_args_list[-2:]],[(base,'timing'),(base,'leakage')])
            assemble.assert_called_once_with(base)
            measured.assert_called_once_with(root,point,cell,base)
            self.assertEqual(trigger.read(target),binding)
            publish.assert_called_once_with(root,point,cell,trigger_measurement=base)

    def test_contact_latch_cells_plan_uses_measured_layout_and_forwards_timeout(self):
        import m02_campaign_workflow as workflow
        from unittest.mock import patch
        row=dict(workflow='requires-physical-source',variables=dict(tx_arrangement='interdigit'),
                 publishedCells={k:{} for k in workflow.LIBRARY_CELLS if k!='LATCH_N'})
        with patch.object(workflow,'contact_latch_functions',return_value=[]):
            plan=workflow.cell_publication_plan(Path('/campaign/design.json'),'m02-41',row)
            self.assertEqual(plan['unavailablePublishers'],['LATCH_N'])
        with patch.object(workflow,'contact_latch_functions',return_value=[Path('/contact/functional.json')]):
            plan=workflow.cell_publication_plan(Path('/campaign/design.json'),'m02-41',row,
                                                ['--capacitance-timeout-seconds','600'])
            self.assertEqual(plan['commands']['LATCH_N'][-5:],
                             ['--through','latch-contact-publish','--execute','--capacitance-timeout-seconds','600'])

    def test_contact_leakage_resumes_only_after_both_worker_outputs(self):
        import m02_sampled_sequential_pv as pv
        import m02_7t_fold_inverter_measure as native
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            measurements = folder/'leakage/measurements'
            measurements.mkdir(parents=True)
            (measurements/'replay.json').write_text('{}')
            expected = dict(point='m02-03',verified=True)
            with patch.object(native,'measure_latch_leakage') as worker, patch.object(native,'latch_leakage_readback',return_value=expected) as check:
                pv.resume_latch_leakage(folder)
                worker.assert_called_once_with(folder)
                check.assert_not_called()
                (measurements/'leakage.json').write_text('{}')
                target = pv.resume_latch_leakage(folder)
                self.assertEqual(pv.read(target),expected)
                self.assertEqual(pv.resume_latch_leakage(folder),target)
                target.write_text('{}')
                with self.assertRaisesRegex(ValueError,'Stored leakage receipt'):
                    pv.resume_latch_leakage(folder)
                self.assertEqual(worker.call_count,1)

    def test_latch_publication_from_shared_physical_requires_exact_source(self):
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            def artifact(name, contents):
                path = root/name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text(json.dumps(contents))
                return workflow.ref(path)

            point = 'm02-42'
            design = artifact('design.json', {})
            parent = artifact('inv.json', {})
            reference = artifact('cell.sp','latch')
            gds = artifact('cell.gds','layout')
            variables = dict(tx_arrangement='interdigit', vth0Scale=1.035)
            row = dict(workflow='requires-physical-source', variables=variables,
                       interdigitInverter=dict(route=parent), publishedCells={k:{} for k in workflow.LIBRARY_CELLS if k!='LATCH_N'})
            parents = dict(inv=parent,nand=artifact('nand.json',{}))
            artifact(f'latch-source/{point}/schematic-latch.json',
                     dict(point=point,design=design,variables=variables,parentRoutes=parents,reference=reference))
            layout = 'latch-layout/attempt-1/verified-feedback-1/'
            detailed = dict(parentRoutes=parents,sourceSha256=reference['sha256'])
            artifact(layout+'detailed-route.json',detailed)
            physical = dict(physicalPass=True,lvsPass=True,returnCode=0,markersByRule={},source=reference,
                            route=artifact(layout+'gds-export-1/export.json',dict(gds=gds)),gds=gds)
            path = layout+'gds-export-1/pv-1/physical.json'
            artifact(path,physical)
            plan = workflow.cell_publication_plan(Path(design['path']),point,row)
            self.assertIn('latch-contact-publish',plan['commands']['LATCH_N'])
            for field, value in [('lvsPass',False),('physicalPass',False),('markersByRule',{'m1.2':1})]:
                artifact(path,dict(physical,**{field:value}))
                self.assertFalse(workflow.sampled_latch_physical_ready(Path(design['path']),point,row))
            artifact(path,physical)
            artifact(layout+'detailed-route.json',dict(detailed,sourceSha256='other'))
            self.assertFalse(workflow.sampled_latch_physical_ready(Path(design['path']),point,row))

    def test_contact_publish_bootstraps_and_rechecks_function_before_measurements(self):
        import sys
        import m02_campaign_workflow as workflow
        point='m02-39'
        row=dict(workflow='requires-physical-source',variables=dict(tx_arrangement='interdigit',
                 pin_offset_phase=0,cell_height_tracks=7,pin_access_count=2))
        with TemporaryDirectory() as tmp:
            receipt=Path(tmp)/'functional.json'
            argv=['campaign',tmp,'--point',point,'--through','latch-contact-publish','--execute']
            for verified in (False,True):
                calls=[]
                def captures(*args):
                    return [receipt] if verified and calls else []
                with self.subTest(verified=verified), patch.object(sys,'argv',argv), patch.object(
                        workflow,'index',return_value={point:row}), patch.object(
                        workflow,'contact_latch_functions',side_effect=captures), patch.object(
                        workflow,'contact_latch_measurement_stages',return_value=['latch-contact-timing']), patch.object(
                        workflow.subprocess,'run',side_effect=lambda cmd,**kw:calls.append(cmd)), patch('builtins.print'):
                    if verified:
                        workflow.main()
                        self.assertEqual([c[-1] for c in calls],['function','timing','assemble','publish'])
                        self.assertTrue(all(str(receipt) in c for c in calls[1:]))
                    else:
                        with self.assertRaises(SystemExit):
                            workflow.main()
                        self.assertEqual([c[-1] for c in calls],['function'])

    def test_extended_leakage_requires_matching_original_failure(self):
        import m02_latch_settling_retry as retry
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            root = folder/'leakage'
            root.mkdir()
            self.assertEqual(retry.active_measurements(folder),root/'measurements')
            witness = dict(state='G1D1Q0',powerWatts=[1.71e-9,1.62e-9])
            (root/'settling-rejection.json').write_text(json.dumps(witness))
            for original in (None,dict(witness,state='G1D0Q0'),witness):
                with self.subTest(original=original), patch.object(retry,'settling_rejection',return_value=original):
                    if original == witness:
                        self.assertEqual(retry.active_measurements(folder),root/'measurements-801ns')
                    else:
                        with self.assertRaises(ValueError):
                            retry.active_measurements(folder)

    def test_contact_publication_finishes_independent_measurements_after_leakage_rejection(self):
        import sys
        import m02_campaign_workflow as workflow
        point = 'm02-39'
        row = dict(workflow='requires-physical-source',variables=dict(tx_arrangement='interdigit',
                   pin_offset_phase=0,cell_height_tracks=7,pin_access_count=2))
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            publication = folder/'functional.json'
            publication.touch()
            (folder/'extracted-latch.json').touch()
            stages = ['leakage','charge-acquire','constraints']
            calls = []
            def run(cmd,check):
                stage = cmd[cmd.index('--through')+1]
                calls.append(stage)
                if stage == 'leakage':
                    raise workflow.subprocess.CalledProcessError(1,cmd)
            with patch.object(sys,'argv',['campaign',tmp,'--point',point,'--through','latch-contact-publish','--execute']), patch.object(
                    workflow,'index',return_value={point:row}), patch.object(workflow,'contact_latch_functions',return_value=[publication]), patch.object(
                    workflow,'contact_latch_measurement_stages',return_value=['latch-contact-'+s for s in stages]), patch.object(
                    workflow.subprocess,'run',side_effect=run), patch('builtins.print'), self.assertRaises(SystemExit) as error:
                workflow.main()
            self.assertEqual(error.exception.code,1)
            self.assertCountEqual(calls,stages)

    def test_partial_pairs_prioritize_only_assigned_unfinished_matched_branches(self):
        import m02_campaign_workflow as workflow
        from contextlib import redirect_stdout
        from io import StringIO
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            design = create_design(41,[1,2,3])
            (root/'sampled-cell-identities.json').write_text(json.dumps({'points':design['points']}))
            def row(point,seed,*sides,status='partial'):
                branches = {s:{'finalResult':{'stage':'collected'}} for s in sides}
                return dict(pointId=point,seed=seed,status=status,pairedRowRouting={'branches':branches})
            pairs = [row('m02-20',3,'official'),row('m02-10',2,'research'),row('m02-10',1,'official','research'),
                     row('m02-21',1,'official',status='verified'),row('m02-19',4,'official')]
            pairs.append(dict(pointId='m02-04',seed=1,status='partial',officialResultPresent=True))
            (root/'admitted-pair-collection.json').write_text(json.dumps({'results':{'pairs':pairs,'verifiedPairs':0,'completePoints':0}}))
            with patch.object(workflow,'index',side_effect=lambda *a,selected_point:{selected_point:{}}), patch.object(
                    workflow,'admitted_floorplans',return_value=True), patch.object(workflow,'collected_campaign_roots',
                    return_value=[]), patch.object(workflow,'refresh_results'), patch.object(workflow.subprocess,'run',
                    return_value=Mock(returncode=0)) as runner, redirect_stdout(StringIO()) as stream:
                workflow.run_ibex_campaign(root,False)
                plan=json.loads(stream.getvalue())
                runner.assert_not_called()
                with self.assertRaises(SystemExit):
                    workflow.run_ibex_campaign(root,True)
                actual=[(c.args[0][c.args[0].index('--point')+1],int(c.args[0][-1])) for c in runner.call_args_list]
            self.assertEqual(plan['dispatchOrder'][:2],['m02-10','m02-20'])
            self.assertEqual(plan['dispatchBatches'][:2],[{'point':'m02-10','seeds':[2]},{'point':'m02-20','seeds':[3]}])
            dispatched=[(b['point'],s) for b in plan['dispatchBatches'] for s in b['seeds']]
            self.assertEqual(actual,dispatched)
            self.assertEqual(len(set(dispatched)),144)
            self.assertEqual(len(dispatched),144)
            self.assertEqual(plan['assignments']['m02-20'],[3,1,2])
            self.assertEqual(plan['assignments']['m02-10'],[2,1,3])
            self.assertEqual(plan['partialPairFinishedSides'],{'m02-10':{'2':'research'},'m02-20':{'3':'official'}})
            self.assertEqual(sum(map(len,plan['assignments'].values())),144)

    def test_batch_recovery_resumes_unique_policy_and_reports_ambiguous_seed(self):
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = root/'prepared.json'
            plan.write_text('{}')
            binding = workflow.ref(plan)
            official = dict(verifiedThrough='finish', receipt=binding)
            research = dict(verifiedThrough='global-route', receipt=binding, nextPinAccess=dict(mode='resume'),
                            latestAttempt=dict(stage='detailed-route', status='timeout', receipt=binding))
            route = dict(plan=binding, branches=dict(official=official, research=research))
            rows = [dict(pointId='m02-46', seed=1, status='partial', policyA=route),
                    dict(pointId='m02-09', seed=1, status='partial', policyA=route, policyB=route)]
            (root/'admitted-pair-collection.json').write_text(json.dumps(dict(results=dict(pairs=rows))))
            assignments = {row['pointId']:[1] for row in rows}
            partial, recovery, ambiguous = workflow.partial_pair_dispatch(root, set(assignments), assignments, True)
            self.assertEqual(partial, {'m02-46':{1:'official'}})
            self.assertEqual(recovery['m02-46'][1]['plan'], binding)
            self.assertEqual(ambiguous, {'m02-09':{1:['policyA','policyB']}})
            self.assertEqual(workflow.partial_pair_dispatch(root, set(assignments), assignments), ({},{},{}))

    def test_entire_ibex_campaign_isolates_failures_and_checks_final_count(self):
        import m02_campaign_workflow as workflow
        import subprocess
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            plan=create_design(41,[1,2,3])
            (root/'sampled-cell-identities.json').write_text(json.dumps(dict(points=plan['points'])))
            rows={r['pointId']:r for r in plan['points']}
            rows['m02-05'].update(workflow='requires-physical-source',nand2Prototype={'stages':['nand2-placement']})
            rows['m02-01'].update(workflow='requires-physical-source',latchPhysicalStage='latch-access-route',publishedCells={'INV':{}})
            report=root/'admitted-pair-collection.json'
            report.write_text(json.dumps(dict(results=dict(verifiedPairs=0,completePoints=0))))
            from threading import Barrier
            both_running = Barrier(2)
            def run(command,*,env=None):
                point=command[command.index('--point')+1]
                stage=command[command.index('--through')+1]
                if stage=='ibex':
                    self.assertIsNone(env)
                else:
                    self.assertEqual(env['M02_PARENT_COLLECTS_RESULTS'],'1')
                if ((point=='m02-02' and command[-2:]==['--seed','1'])
                        or (point=='m02-01' and stage=='floorplan')):
                    both_running.wait(timeout=5)
                fail=(point=='m02-01' and stage=='floorplan' or
                      point=='m02-02' and command[-2:]==['--seed','1'])
                return subprocess.CompletedProcess(command,int(fail))
            roots = [root/'sample']
            def preflight(directory,row,point,**kwargs):
                self.assertIs(kwargs['roots'],roots)
                if point=='m02-03':
                    raise ValueError('Malformed floorplan receipt')
                return point not in ('m02-01','m02-05')
            def point_index(design_file,directory,*,selected_point):
                if selected_point == 'm02-04':
                    raise ValueError('Malformed cell publication')
                return {selected_point:rows[selected_point]}
            with patch.object(workflow,'index',side_effect=point_index) as indexed, patch.object(
                    workflow,'collected_campaign_roots',return_value=roots) as discover, patch.object(
                    workflow,'admitted_floorplans',side_effect=preflight) as eligible, patch.object(
                    workflow.subprocess,'run',side_effect=run) as calls, patch.object(workflow,'refresh_results') as refresh:
                from contextlib import redirect_stdout
                from io import StringIO
                output = StringIO()
                with redirect_stdout(output):
                    workflow.run_ibex_campaign(root,False,point_workers=2,stage_timeout=90,charge_timeout_seconds=900)
                preview = json.loads(output.getvalue())
                self.assertEqual(preview['pointsNeedingFloorplan'], ['m02-01','m02-05'])
                self.assertEqual(len(preview['pointsWithFloorplan']), 44)
                self.assertEqual({f['point'] for f in preview['preflightFailures']}, {'m02-03','m02-04','m02-05'})
                self.assertEqual(preview['dispatchOrder'][:2], ['m02-02','m02-01'])
                self.assertNotIn('m02-05',preview['dispatchOrder'])
                self.assertEqual(preview['floorplanPrerequisites']['m02-05']['nextStage'],'physical-source')
                self.assertNotIn('INV',preview['floorplanPrerequisites']['m02-01']['missingCellPublications'])
                cells=preview['floorplanPrerequisites']['m02-01']['cellPublicationPlan']
                self.assertEqual(cells['reused'],['INV'])
                self.assertNotIn('INV',cells['commands'])
                self.assertEqual(cells['commands']['LATCH_N'][-5:],['--through','latch-publish','--execute','--capacitance-timeout-seconds','900'])
                self.assertEqual(set(cells['commands']) | set(cells['unavailablePublishers']),set(cells['missingLibraryCells']))
                self.assertNotIn('cellPublicationPlan',preview['floorplanPrerequisites']['m02-05'])
                calls.assert_not_called()
                refresh.assert_not_called()
                indexed.reset_mock()
                discover.reset_mock()
                with self.assertRaises(SystemExit):
                    workflow.run_ibex_campaign(root,True,point_workers=2,stage_timeout=90,charge_timeout_seconds=900)
                commands=[c.args[0] for c in calls.call_args_list]
                self.assertEqual(len(commands),44*3+1)
                for command in commands:
                    if 'ibex' in command:
                        self.assertEqual(command[command.index('--routing-stage-timeout')+1],'90')
                    else:
                        self.assertNotIn('--routing-stage-timeout',command)
                        self.assertEqual(command[-2:],['--capacitance-timeout-seconds','900'])
                self.assertFalse(any(p in c for c in commands for p in ('m02-03','m02-04','m02-05')))
                self.assertEqual(indexed.call_count,48)
                indexed.side_effect = None
                indexed.return_value = rows
                discover.assert_called_once_with(root)
                eligible.side_effect = None
                eligible.return_value = True
                self.assertEqual({c[c.index('--point')+1] for c in commands[:2]},{'m02-01','m02-02'})
                self.assertEqual([c[-1] for c in commands if 'm02-02' in c],['1','2','3'])
                refresh.assert_called_once_with(root)
                calls.side_effect=lambda c,**kwargs:subprocess.CompletedProcess(c,0)
                with self.assertRaises(SystemExit):
                    workflow.run_ibex_campaign(root,True)
                report.write_text(json.dumps(dict(results=dict(verifiedPairs=144,completePoints=47))))
                with self.assertRaises(SystemExit):
                    workflow.run_ibex_campaign(root,True)
                report.write_text(json.dumps(dict(results=dict(verifiedPairs=144,completePoints=48))))
                workflow.run_ibex_campaign(root,True)

    def test_verified_seed_recovers_missing_campaign_entry(self):
        from m02_campaign_workflow import needs_floorplan_collection
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            def pending(operation):
                return needs_floorplan_collection(directory,'m02-45',1,operation)
            operation = dict(state='verified',comparison={'sha256':'current'})
            self.assertFalse(pending(dict(state='running')))
            self.assertTrue(pending(operation))
            collection = directory/'admitted-pair-collection.json'
            row = dict(pointId='m02-45',seed=1,status='verified',comparison=operation['comparison'])
            for change in ({'pointId':'m02-46'},{'seed':2},{'status':'pending'},{'comparison':{'sha256':'old'}},{}):
                collection.write_text(json.dumps(dict(results=dict(pairs=[dict(row,**change)]))))
                self.assertEqual(pending(operation),bool(change))
            row['pairedRowRouting'] = dict(comparison=operation['comparison'])
            row['comparison'] = {'sha256':'baseline'}
            collection.write_text(json.dumps(dict(results=dict(pairs=[row]))))
            self.assertFalse(pending(operation))

    def test_sampled_routing_progress_binds_completed_database(self):
        from m02_replay_paired_detail_place import sampled_routing_progress, ref
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            root = directory/'sampled-row-placement'
            handoff = dict(point='m02-06',floorplan={'path':'test-floorplan'})
            placement = dict(**handoff,seed=1,branches={})
            for side in ('official','research'):
                attempt = root/side/'attempt-test'
                attempt.mkdir(parents=True)
                placed = attempt/'placed.json'
                placed.write_text(json.dumps(dict(database={'path':str(attempt/'3_place.odb')})))
                placement['branches'][side] = ref(placed)
            (root/'paired-placement.json').write_text(json.dumps(placement))
            official = root/'official/attempt-test'
            (official/'grt-1.log').write_text('completed\n')
            output = official/'5_1_grt.odb'
            output.write_bytes(b'original database')
            receipt = official/'grt.json'
            receipt.write_text(json.dumps(dict(placement=placement['branches']['official'],output=ref(output))))
            branches = sampled_routing_progress(directory,handoff,1)['branches']
            self.assertEqual(branches['official']['completedCheckpoint'],ref(receipt))
            self.assertIsNone(branches['research']['attempt'])
            # A final PPA from the opposite library cannot promote a routed checkpoint.
            (official/'route-1.log').write_text('completed\n')
            routed = official/'5_2_route.odb'
            routed.write_bytes(b'routed database')
            route = official/'route.json'
            route.write_text(json.dumps(dict(placement=placement['branches']['official'],output=ref(routed))))
            ppa = official/'ppa.json'
            ppa.write_text(json.dumps(dict(branch='research')))
            with self.assertRaisesRegex(ValueError,'another sampled branch'):
                sampled_routing_progress(directory,handoff,1)
            ppa.unlink()
            route.unlink()
            (official/'route-1.log').unlink()
            research = root/'research/attempt-test'
            clock_db = research/'4_cts.odb'
            clock_db.write_bytes(b'clock tree')
            clock = research/'cts.json'
            clock.write_text(json.dumps(dict(placement=placement['branches']['research'],output=ref(clock_db))))
            status = sampled_routing_progress(directory,handoff,1)['branches']['research']
            self.assertEqual(status,dict(attempt=None,stage='cts',completedCheckpoint=ref(clock)))
            clock_db.write_bytes(b'changed clock tree')
            with self.assertRaisesRegex(ValueError,'Input changed'):
                sampled_routing_progress(directory,handoff,1)
            clock_db.write_bytes(b'clock tree')
            output.write_bytes(b'changed database')
            with self.assertRaisesRegex(ValueError,'Input changed'):
                sampled_routing_progress(directory,handoff,1)

    def test_failed_routing_preview_verifies_resume_database(self):
        from m02_finish_replayed_pair import latest_routing_progress, ref
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            side = root/'research'
            side.mkdir()
            log = side/'grt-1.log'
            log.write_text('stopped')
            database = side/'work/results/chip/4_cts.odb'
            database.parent.mkdir(parents=True)
            database.write_bytes(b'original')
            checkpoint = side/'cts.json'
            (side/'placed.json').write_text('placement')
            placement = ref(side/'placed.json')
            checkpoint.write_text(json.dumps(dict(placement=placement,output=ref(database))))
            failure = dict(branch='research',stage='grt',attempt=log.name,log=ref(log),error={},
                           inputs=dict(placement=placement,clockDatabase=ref(database)),inputCheckpoint=ref(checkpoint))
            log.with_suffix('.failure.json').write_text(json.dumps(failure))
            constraints = database.with_suffix('.sdc')
            constraints.write_text('original clock')
            readback = side/'clock-readback.json'
            readback.write_text(json.dumps(dict(constraints=ref(constraints),database=ref(database))))
            from m02_finish_replayed_pair import archive_attempt_markers
            from m02_release_state_delivery import add_routing_failure
            reports = side/'work/reports/chip'
            reports.mkdir(parents=True)
            (reports/'congestion-5.rpt').write_text('violation type: Vertical congestion\nsrcs: net\n'
                    'comment: capacity:1 usage:3 congestion:2\nbbox = (0, 0) - (1, 1) on Layer met2\n')
            markers = archive_attempt_markers(side, log, ref(database), 0)
            failure['error'].update(type='TimeoutExpired', congestionMarkerReports=markers)
            log.with_suffix('.failure.json').write_text(json.dumps(failure))
            progress = latest_routing_progress(root,'research')
            status = {}
            add_routing_failure(status,root,'research',progress,ref(checkpoint))
            self.assertEqual(status['routingFailure']['congestionMarkerReports'],markers)
            self.assertNotIn('congestion',status['routingFailure'])
            markers[0]['hotspots']['topTiles'][0]['totalOverflow'] += 1
            log.with_suffix('.failure.json').write_text(json.dumps(failure))
            with self.assertRaisesRegex(ValueError,'Congestion summary differs'):
                latest_routing_progress(root,'research')
            markers[0]['hotspots']['topTiles'][0]['totalOverflow'] -= 1
            log.with_suffix('.failure.json').write_text(json.dumps(failure))
            self.assertEqual(progress['resumeCheckpoint']['database'],ref(database))
            self.assertEqual(progress['resumeCheckpoint']['constraints'],ref(constraints))
            retry = side/'grt-2.log'
            retry.write_text('[INFO DRT-0165] Start pin access.\n')
            latest = latest_routing_progress(root,'research')
            self.assertEqual(latest['attempt'],retry.name)
            self.assertTrue(latest['pinAccessStarted'])
            self.assertNotIn('failure',latest)
            self.assertEqual(latest_routing_progress(root,'research',failures_only=True),progress)
            constraints.write_text('changed clock')
            with self.assertRaisesRegex(ValueError,'Input changed'):
                latest_routing_progress(root,'research',failures_only=True)
            constraints.write_text('original clock')
            database.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Input changed'):
                latest_routing_progress(root,'research',failures_only=True)

    def test_repeated_routing_failure_reports_original_saved_access(self):
        import m02_finish_replayed_pair as finish
        from shutil import copyfile
        ref=finish.ref
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            side=root/'research'
            results=side/'work/results/chip'
            results.mkdir(parents=True)
            def file(path,content):
                path.write_text(content)
                return ref(path)
            def receipt(path,record):
                return file(path,json.dumps(record))
            db=file(results/'4_cts.odb','clock database')
            sdc=file(results/'4_cts.sdc','clock constraints')
            placed=file(side/'placed.json','placement')
            cts=receipt(side/'cts.json',dict(placement=placed,output=db))
            receipt(side/'clock-readback.json',dict(database=db,constraints=sdc))
            src=file(side/'grt-1.pin-access.odb','access database')
            log=file(side/'grt-1.log','[INFO ORD-0030] Using 4 thread(s).\n'
                     'pin_access -via_in_pin_bottom_layer met2\n'
                     '[INFO DRT-0166] Complete pin access.\nM02_PIN_ACCESS_SAVED '+src['path']+'\n')
            policy=file(side/'policy','bound policy')
            native=file(side/'global_route.tcl','native')
            inputs=dict(clockDatabase=db,placement=placed,command=['make','do-grt'],
                        accessInputs=dict(native=native,constraints=sdc,liberty=policy,executable=policy),
                        **dict.fromkeys(('accessWriter','baseHook','railHook','capacityHook','supplyHook'),policy))
            failure=dict(stage='grt',branch='research',inputCheckpoint=cts,inputs=inputs,
                         attempt='grt-1.log',log=log,error=dict(savedPinAccess=src))
            origin=receipt(side/'grt-1.failure.json',failure)
            def checkpoint():
                return finish.latest_routing_progress(root,'research')['resumeCheckpoint']
            expected=dict(stage='pin-access',receipt=origin,database=src,constraints=sdc)
            self.assertEqual(checkpoint(),expected)
            # Default-capacity routing has only the native supply repair hook.
            for key in ('railHook','capacityHook'):
                del inputs[key]
            inputs['supplyHook']=ref(Path(finish.__file__).with_name('m02_checkpoint_clock_control.tcl'))
            inputs['baseHook']=ref(Path(finish.__file__).with_name('m02_pre_grt_supplies.tcl'))
            origin=receipt(side/'grt-1.failure.json',failure)
            expected['receipt']=origin
            self.assertEqual(checkpoint(),expected)
            saved=results/'grt-1.pin-access.odb'
            copyfile(src['path'],saved)
            stage=side/'grt-1-resume.tcl'
            restart=dict(failure=origin,database=ref(saved),stage=file(stage,'resumed stage'))
            command=finish.resumed_routing_command(inputs['command'],stage,Path(native['path']))
            rules=ref(Path(finish.__file__).with_name('m02_resume_global_route.mk'))
            retry=dict(failure,attempt='grt-2.log',log=file(side/'grt-2.log','stopped again'),
                       error={},inputs=dict(inputs,command=command,accessRestart=restart,resumeRules=rules))
            receipt(side/'grt-2.failure.json',retry)
            self.assertEqual(checkpoint(),expected)
            saved.write_text('changed staged copy')
            with self.assertRaises(ValueError):
                checkpoint()

    def test_interdigit_native_report_requires_a_readable_routed_stream(self):
        from m02_interdigit_nand_route import routed_stream
        with TemporaryDirectory() as tmp:
            report = Path(tmp)/'N.routing.json'
            routed = dict(outcome='ROUTED',status='ROUTED',feasibility='FEASIBLE')
            self.assertIsNone(routed_stream(report,dict(outcome='MODEL_INFEASIBLE'),'N'))
            with self.assertRaisesRegex(ValueError,'without a GDS'):
                routed_stream(report,routed,'N')
            gds = Path(tmp)/'N.gds'
            gds.write_bytes(b'broken')
            with patch('m02_interdigit_nand_route.gds_cells',return_value={'another-master'}), patch(
                    'm02_interdigit_nand_route.shutil.which',return_value='/bin/true'):
                with self.assertRaisesRegex(ValueError,'expected nonempty master'):
                    routed_stream(report,routed,'N')

    def test_pin_access_timeout_records_expired_budget_and_diagnostic(self):
        import subprocess
        import m02_finish_replayed_pair as paired
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory/'cts.json').write_text('{}')
            command = ['make','OPENROAD_EXE=/test/openroad']
            for n,(total,idle,expired,kind) in enumerate(((1800,1800,1800,'total'),(3600,1800,1800,'idle'))):
                log = directory/f'grt-{n}.log'
                log.write_text('[INFO DRT-0164] Number of unique instances = 12.\n[INFO DRT-0165] Start pin access.\n')
                with patch.object(paired,'run_stage',side_effect=subprocess.TimeoutExpired(command,expired)), \
                     patch('m02_ibex_finish_from_floorplan.pin_access_classes',return_value={'verifiedClasses':12}) as measure:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        with paired.run_native_stage('research','grt',directory,dict(command=command),{},log,total,idle):
                            self.fail('Timed-out routing cannot validate')
                    measure.assert_called_once_with(directory/'cts.json','/test/openroad',12,log.with_suffix('.classes.log'))
                error = paired.read(log.with_suffix('.failure.json'))['error']
                self.assertEqual((error['limit'],error['totalLimitSeconds'],error['idleLimitSeconds']), (kind,total,idle))
                self.assertEqual(error['pinAccessClasses']['verifiedClasses'],12)

    def test_verified_paired_finish_exits_before_dispatch(self):
        import m02_campaign_workflow as campaign
        from m02_replay_paired_detail_place import finished_sampled_comparison
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertIsNone(finished_sampled_comparison(root,{},1))
            result = dict(comparison={'path':'published'},researchMinusOfficial={'area':-1})
            with patch('m02_replay_paired_detail_place.finished_sampled_comparison',return_value=result), \
                 patch.object(campaign,'running_pair_scheduler',side_effect=AssertionError), \
                 patch.object(campaign.subprocess,'run',side_effect=AssertionError):
                operation = campaign.floorplan_resume_command(root,{},dict(seed=1))
                self.assertEqual(operation,dict(state='verified',stage='paired-row-finish',**result))
                campaign.execute_floorplan(root,{},dict(seed=1),None,operation)

    def test_unpublished_native_pair_resumes_collection_without_dispatch(self):
        import m02_campaign_workflow as campaign
        with TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root/'sampled-ibex-pairs/seed-1/sampled-row-placement/comparison.json'
            archive.parent.mkdir(parents=True)
            archive.write_text('{}')
            with patch.object(campaign,'running_pair_scheduler',side_effect=AssertionError), \
                 patch.object(campaign.subprocess,'run',side_effect=AssertionError):
                operation = campaign.floorplan_resume_command(root,{},dict(seed=1))
                self.assertEqual(operation,dict(state='awaiting-collection',stage='paired-row-finish',
                                                native=campaign.ref(archive)))
                with patch('m02_replay_paired_detail_place.sampled_replay',
                           side_effect=ValueError('Missing paired placement manifest')) as verify:
                    with self.assertRaisesRegex(ValueError,'Missing paired placement'):
                        campaign.execute_floorplan(root,{},dict(seed=1),None,operation)
                    verify.assert_called_once_with(root.resolve(),1,None,verify_only=True)
                self.assertFalse((archive.parent/'paired-comparison.json').exists())
                archive.unlink()
                with self.assertRaisesRegex(ValueError,'disappeared'):
                    campaign.execute_floorplan(root,{},dict(seed=1),None,operation)

    def test_sampled_finish_requires_each_stage_in_its_own_attempt(self):
        from m02_finish_replayed_pair import STAGES, require_finished_branches
        from m02_7t_dff_catalog import ref
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            branches = {}
            for side in ('research','official'):
                attempt = root/side/'attempt-one'
                attempt.mkdir(parents=True)
                (attempt/'placed.json').write_text('{}')
                branches[side] = ref(attempt/'placed.json')
                for stage,_,_ in STAGES:
                    (attempt/(stage+'.json')).write_text('{}')
            sampled = dict(branches=branches)
            require_finished_branches(root,sampled)
            (root/'research'/'attempt-one'/'finish.json').rename(root/'research'/'finish.json')
            with self.assertRaisesRegex(ValueError,'research/attempt-one/finish.json'):
                require_finished_branches(root,sampled)
            branches['research'] = branches['official']
            with self.assertRaisesRegex(ValueError,'another sampled branch'):
                require_finished_branches(root,sampled)

    def test_ordinary_resume_finds_alternate_policy_only_with_live_worker(self):
        import m02_campaign_workflow as campaign
        from m02_finish_replayed_pair import branch_lock
        from m02_sampled_routing_recovery import recovery_path
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed = root/'sampled-ibex-pairs/seed-1'
            folder = recovery_path(seed,4,True,True,'new-buffers',min_access_points=2)
            (folder/'official').mkdir(parents=True)
            plan = folder/'prepared.json'
            plan.write_text('{}')
            workers = {'official':{'status':'running','worker':{'pid':42}}}
            with patch('m02_sampled_routing_recovery.recovery_settings',return_value={}), patch.object(
                    campaign,'plan_recovery_workers',return_value=workers) as native:
                def operation():
                    return campaign.floorplan_resume_command(root,{},dict(seed=1))
                with branch_lock(folder,'official'):
                    selected = operation()
                    self.assertEqual(selected['plan'],campaign.ref(plan))
                    self.assertNotIn('command',selected)
                    native.return_value = {}
                    self.assertIn('command',operation())
                native.reset_mock()
                self.assertIn('command',operation())
                native.assert_not_called()

    def test_paired_owner_tracks_only_the_selected_live_exclusive_lock(self):
        import os
        from m02_campaign_workflow import paired_routing_owner
        from m02_finish_replayed_pair import branch_lock
        with TemporaryDirectory() as temp:
            seed = Path(temp)/'seed-1'
            root = seed/'sampled-row-placement'
            (root/'research').mkdir(parents=True)
            with branch_lock(root,'research'):
                self.assertIsNone(paired_routing_owner(seed))
            import fcntl
            with (root/'paired-workers.lock').open('a') as workers:
                fcntl.flock(workers,fcntl.LOCK_EX)
                self.assertEqual(paired_routing_owner(seed)['pid'],os.getpid())
            with branch_lock(root,'both'):
                self.assertEqual(paired_routing_owner(seed)['pid'],os.getpid())
                # Another descriptor can close while the owner keeps its finish lock.
                from unittest.mock import Mock
                vanished = Mock()
                vanished.exists.return_value = True
                vanished.samefile.side_effect = FileNotFoundError()
                iterdir = Path.iterdir
                def descriptors(path):
                    if path == Path('/proc')/str(os.getpid())/'fd':
                        yield vanished
                    yield from iterdir(path)
                with patch.object(Path,'iterdir',descriptors):
                    self.assertEqual(paired_routing_owner(seed)['pid'],os.getpid())
                self.assertIsNone(paired_routing_owner(Path(temp)/'seed-2'))
            self.assertIsNone(paired_routing_owner(seed))


    def test_folded_leakage_diagnosis_requires_the_points_original_rejection(self):
        import m02_sample_routed_latch_leakage as leakage
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)/'m02-20'
            measurements = folder/'leakage/measurements'
            measurements.mkdir(parents=True)
            inputs = measurements/'inputs.json'
            inputs.write_text('{}')
            rejected = dict(state='G1D0Q0', relativeDifferences={'direct-80':[.058,.059]})
            receipt = dict(inputs=leakage.ref(inputs), **rejected)
            expected = measurements.parent/'rejected-windows.json'
            other = folder/'other-point.json'
            other.write_text(json.dumps(receipt))
            expected.write_text(json.dumps(dict(receipt, state='G0D0Q0')))
            with patch.object(leakage,'selected',return_value=({},None,None)), patch.object(
                    leakage,'quiet_window_readback',return_value=rejected), patch.object(
                    leakage,'measure_finer_step') as acquire:
                for candidate in (other, expected):
                    with self.subTest(candidate=candidate), self.assertRaisesRegex(ValueError,'unchanged rejected'):
                        leakage.diagnose_folded_step(folder,candidate)
                acquire.assert_not_called()

    def test_sampled_placement_frame_selection(self):
        from m02_placement_stream import required
        with TemporaryDirectory() as tmp:
            library = Path(tmp)
            for height, arrangement, expected in (
                    (7, 'fold', True), (9, 'fold', False),
                    (7, 'interdigit', True), (9, 'interdigit', True)):
                with self.subTest(height=height, arrangement=arrangement):
                    variables = dict(cell_height_tracks=height, tx_arrangement=arrangement)
                    (library/'receipt.json').write_text(json.dumps(dict(pointId='sample', variables=variables)))
                    self.assertEqual(required(library), expected)

    def test_interdigit_resume_requires_selected_stream(self):
        from m02_campaign_workflow import admitted_floorplans, ref
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = root/'library'
            destination = library/'placement-stream'
            destination.mkdir(parents=True)
            stream = destination/'common.gds'
            stream.write_bytes(b'placement')
            (destination/'receipt.json').write_text(json.dumps(dict(stream=ref(stream))))
            point = 'm02-41'
            handoff = root/'sampled-ibex-floorplan.json'
            (root/'sampled-ibex-requests.json').write_text('{}')
            row = dict(directory=str(root), variables=dict(cell_height_tracks=9, tx_arrangement='interdigit'))
            inputs = root/'inputs.json'
            for selected, expected in ((dict(path='export/common.gds', sha256='raw'), []), (ref(stream), [handoff])):
                inputs.write_text(json.dumps(dict(receipt=dict(path=str(library/'receipt.json')),
                    views=dict(commonGds=selected), resolved=dict(GDS_FILES=[selected['path']]))))
                handoff.write_text(json.dumps(dict(point=point, inputs=ref(inputs))))
                self.assertEqual(admitted_floorplans(root, row, point, roots=[root]), expected)

    def test_buffer_handoff_checks_selected_measurement_before_synthesis(self):
        from m02_sample_latch import floorplan_from_library, ref
        from contextlib import ExitStack
        with TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            library = root/'library'
            library.mkdir()
            (library/'receipt.json').write_text('{}')
            (root/'sampled-library.json').write_text(json.dumps(dict(receipt=ref(library/'receipt.json'))))
            point = create_design(41,[1,2,3])['points'][0]
            measurement = dict(point=point['pointId'], variables=point['variables'], design={})
            domain = dict(measurement={'sha256':'measurement'},inputSlewNs=[0.012,0.335],
                          outputLoadPf=[0.0087166,0.017,0.023])
            path = root/'inputs.json'
            for module in ('m02_sample_latch.verify_common_gds','m02_placement_stream.required',
                           'm02_ibex_finish_from_floorplan.write_sample_requests'):
                stack.enter_context(patch(module,return_value=False if module.endswith('required') else []))
            prepare = stack.enter_context(patch('m02_sample_latch.prepare_ibex'))
            synth = stack.enter_context(patch('m02_release_measured_libraries.synthesize_point'))
            for key, invalid in [('measurement',{}),('inputSlewNs',[0.012]),('outputLoadPf',[0.017])]:
                path.write_text(json.dumps(dict(bufferDomain=dict(domain,**{key:invalid}))))
                prepare.return_value = ref(path)
                with self.assertRaisesRegex(ValueError,key):
                    floorplan_from_library(root,measurement,library,expected_buffer_domain=domain)
                synth.assert_not_called()
                self.assertFalse((root/'sampled-ibex-inputs.json').exists())
            path.write_text(json.dumps(dict(bufferDomain=domain)))
            prepare.return_value = ref(path)
            synth.return_value = dict(inputs=ref(path))
            floorplan_from_library(root,measurement,library,expected_buffer_domain=domain)
            synth.assert_called_once()
            self.assertTrue((root/'sampled-ibex-floorplan.json').is_file())

    def test_floorplan_preparation_selects_the_synthesis_retry(self):
        from m02_sample_latch import prepare_ibex, ref
        with TemporaryDirectory() as tmp:
            parent = Path(tmp)
            library = parent/'library'
            library.mkdir()
            (library/'receipt.json').write_text('{}')
            point = 'm02-32'
            inputs = dict(pointId=point, receipt=ref(library/'receipt.json'), bufferDomain={'measured':True})
            previous = parent/(point+'-ibex-attempt-1')
            previous.mkdir()
            (previous/'inputs.json').write_text(json.dumps(inputs))
            (previous/'synth.log').write_text('interrupted')
            def prepare(script, selected_library, directory, *flags):
                self.assertEqual(selected_library, library)
                if '--resume-prepared' not in flags:
                    directory.mkdir()
                    (directory/'inputs.json').write_text(json.dumps(inputs))
            with patch('m02_release_measured_libraries.run', side_effect=prepare) as stage:
                second = parent/(point+'-ibex-attempt-2')
                self.assertEqual(prepare_ibex(library,parent,point),ref(second/'inputs.json'))
                self.assertNotIn('--resume-prepared',stage.call_args.args)
                self.assertEqual(prepare_ibex(library,parent,point),ref(second/'inputs.json'))
                self.assertIn('--resume-prepared',stage.call_args.args)
                (parent/(point+'-ibex')).symlink_to(second.name, target_is_directory=True)
                self.assertEqual(prepare_ibex(library,parent,point),ref(second/'inputs.json'))
                self.assertEqual((previous/'synth.log').read_text(),'interrupted')

    def test_folded_buffer_index_checks_master_and_signal_set(self):
        import m02_campaign_workflow as campaign
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            design=create_design(41,[1,2,3])
            def put(path,data):
                path.write_text(json.dumps(data))
                return campaign.ref(path)
            source=put(root/'design.json',design)
            point='m02-47'
            variables=next(p['variables'] for p in design['points'] if p['pointId']==point)
            cell=root/'folded-7t-buf-access-v1'/point
            cell.mkdir(parents=True)
            for master,pins,valid in [('research_buf_2inv_v1',['A','Y'],True),
                                      ('sky130_inverter_placement_replay',['A','Y'],False),
                                      ('research_buf_2inv_v1',['A','B','Y'],False)]:
                with self.subTest(master=master,pins=pins):
                    plan=put(cell/'plan.json',dict(master=master,variables=variables,design=source,
                             selected={pin:[[230,510,[]]] for pin in pins}))
                    physical=put(cell/'physical.json',dict(point=point,plan=plan))
                    route=put(cell/'route.json',dict(source=physical,cases={'window-1':{}},
                              coveredCentersNm={pin:[[230,510]] for pin in pins}))
                    if valid:
                        self.assertEqual(campaign.index(root/'design.json',root)[point]['routedBuffer'],route)
                    else:
                        with self.assertRaisesRegex(ValueError,'Routed BUF'):
                            campaign.index(root/'design.json',root)

    def test_static_network_accepts_port_order_and_rejects_changed_parasitics(self):
        from m02_kpex_network import network
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'cell.sp'
            original = '.SUBCKT cell LO VDD VSS\nRext_1 LO VDD 2\nCext_2 VSS VDD 3a\n.ENDS\n'
            path.write_text(original)
            baseline = network(path)
            path.write_text(original.replace('cell LO VDD VSS','cell VDD VSS LO'))
            self.assertEqual(network(path)[:2],baseline[:2])
            path.write_text(original.replace('VSS VDD 3a','VSS VDD 4a'))
            self.assertNotEqual(network(path)[:2],baseline[:2])

    def test_repeated_rc_signatures_preserve_distinct_nodes_and_edges(self):
        from m02_kpex_network import network
        from m02_kpex_equivalence import equivalent
        with TemporaryDirectory() as tmp:
            left,right=[Path(tmp)/name for name in ('left.sp','right.sp')]
            text=('.SUBCKT cell A Y VSS\nRext_1 A n.$1.m 2\nRext_2 Y n.$2.m 2\n'
                  'Cext_1 n.$1.m VSS 3a\nCext_2 n.$2.m VSS 3a\n.ENDS cell\n')
            left.write_text(text)
            right.write_text(text.replace('$1','$3'))
            self.assertNotEqual(network(left)[:2],network(right)[:2])
            self.assertTrue(equivalent(left,right))
            right.write_text(text.replace('Rext_2 Y','Rext_2 A'))
            self.assertFalse(equivalent(left,right))

    def test_constant_publication_rechecks_replay_values(self):
        import m02_campaign_workflow as campaign
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'frozen.json'
            def receipt(direct, independent):
                item = dict(accepted=True, code='PASS', kpi_snapshot=dict(
                    directMetrics={'leakage':direct}, libcharxMetrics={'leakage':independent}))
                path.write_text(json.dumps(item))
                return item, campaign.ref(path)
            full, source = receipt(4e-12, 4e-12)
            for direct, independent, valid in [(4.000001e-12,4e-12,True),
                                               (4.00004e-12,4e-12,False),
                                               (4e-12,4.000001e-12,False)]:
                _, frozen = receipt(direct, independent)
                published=Path(tmp)/'platform.json'
                published.write_bytes(path.read_bytes())
                artifact=campaign.ref(published)
                stage=dict(artifacts=[dict(role='characterization',relativePath=published.name,
                                           storedSha256=artifact['sha256'],sha256=artifact['sha256'])])
                workflow=Path(tmp)/'workflow.json'
                workflow.write_text(json.dumps(dict(storageRoot=tmp,workflow=dict(stages=[stage]))))
                args = (dict(independentFullPrecision=source, independentFrozenReplay=frozen,workflow=campaign.ref(workflow)),
                        dict(result=source), full)
                if valid:
                    campaign.verify_constant_replay(*args)
                    other=json.loads(published.read_text())
                    other['kpi_snapshot']['directMetrics']['leakage']*=2
                    published.write_text(json.dumps(other))
                    changed=campaign.ref(published)['sha256']
                    stage['artifacts'][0].update(sha256=changed,storedSha256=changed)
                    workflow.write_text(json.dumps(dict(storageRoot=tmp,workflow=dict(stages=[stage]))))
                    args[0]['workflow']=campaign.ref(workflow)
                    with self.assertRaisesRegex(ValueError,'platform metrics'):
                        campaign.verify_constant_replay(*args)
                else:
                    with self.assertRaises(ValueError):
                        campaign.verify_constant_replay(*args)

    def test_latch_timing_rebinds_master_and_actual_port_order(self):
        from m02_sample_routed_latch_timing import bind_extraction
        from m02_7t_dff_catalog import ref
        with TemporaryDirectory() as tmp:
            old=Path(tmp)/'base.sp'
            new=Path(tmp)/'sample.sp'
            old.write_text('.SUBCKT old Q D GATE_N VSS VDD\n.ends\n')
            new.write_text('.SUBCKT new VSS D GATE_N Q VDD\n.ends\n')
            pins=dict(Q='q',D='d',GATE_N='g',VDD='v',VSS='s')
            before=f'.include "{old}"\nXcell q d g s v old\n'
            actual=bind_extraction(before,ref(old),dict(master='new',input=ref(new)),'Xcell',pins,'old')
            self.assertEqual(actual,f'.include "{new}"\nXcell s d g q v new\n')

    def test_point_index_isolates_other_points_invalid_measurements(self):
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            design = root/'design.json'
            design.write_text(json.dumps(create_design(41,[1,2,3])))
            group = root/'sample'
            group.mkdir()
            for name in ('sample-inputs.json','measurement.json','prepared-dff-inputs.json','dff-publications.json'):
                with self.subTest(name=name):
                    path = group/name
                    path.write_text(json.dumps(dict(point='m02-01',design={})))
                    rows = workflow.index(design,root,selected_point='m02-02')
                    self.assertEqual(set(rows),{'m02-02'})
                    for selected_point in ('m02-01',None):
                        with self.assertRaises((KeyError,ValueError)):
                            workflow.index(design,root,selected_point=selected_point)
                    path.unlink()

    def test_folded_latch_routing_uses_sampled_layout(self):
        import m02_campaign_workflow as campaign
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/'design.json'
            path.write_text(json.dumps(create_design(41,[1,2,3])))
            rows=campaign.index(path,root)
            points=[(point,row) for point,row in rows.items() if row.get('latchPhysicalStage')]
            self.assertEqual(len(points),9)
            for point,row in points:
                argv=campaign.command(path,point,row,'latch-access-route',None)
                self.assertEqual(argv[2:],[str(root),point,'--cell','LATCH_N','--route'])
                for target,flags in [('latch-access-extract',[]),('latch-access-function',['--check-function']),
                                     ('latch-access-timing',['--timing']), ('latch-access-leakage',['--leakage'])]:
                    argv=campaign.command(path,point,row,target,None)
                    self.assertEqual(argv[2:],[str(root),point,'--cell','LATCH_N',*flags])

    def test_folded_dff_stages_keep_the_async_control_identity(self):
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            design=root/'design.json'
            design.write_text(json.dumps(create_design(41,[1,2,3])))
            rows=workflow.index(design,root)
            for point,row in rows.items():
                if not row.get('latchPhysicalStage'): continue
                for kind in ('reset','set'):
                    for stage,flags in [('route',['--route']),('extract',[]),('function',['--check-function'])]:
                        argv=workflow.command(design,point,row,f'{kind}-access-{stage}',None)
                        self.assertEqual(argv[2:],[str(root),point,'--cell','DFF_'+kind.upper(),*flags])
                    publish=workflow.command(design,point,row,kind+'-publish',None)
                    self.assertEqual(Path(publish[1]).name,'m02_7t_fold_inverter_publish.py')
                    self.assertEqual(publish[2:],[str(root),point,'DFF_'+kind.upper()])
                    for stage,flags in [('prepare',['--prepare-only']),('measure',[])]:
                        argv=workflow.command(design,point,row,f'{kind}-{stage}',None)
                        self.assertEqual(Path(argv[1]).name,'m02_folded_dff_characterization.py')
                        self.assertEqual(argv[2:],[str(root),point,'DFF_'+kind.upper(),*flags])
                        with self.assertRaisesRegex(ValueError,'sampled catalog runtime'):
                            workflow.command(design,point,row,f'{kind}-{stage}','unrelated-runtime')

    def test_folded_dff_replay_checks_raw_stage_evidence(self):
        import m02_folded_dff_characterization as char
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            request = root/'request.json'
            request.write_text('{}')
            binding = char.ref(request)
            waveform = root/'waveform'
            waveform.write_text('original')

            def measure(target):
                target.mkdir()
                output = target/'evidence.json'
                log=target/'ngspice.log'
                states=[]
                lines=[]
                for i in range(4):
                    q,d=divmod(i,2)
                    for j in range(3):
                        lines.extend([f'cb_s{i}_i{j} = -1e-9',f'cb_s{i}_v{j} = {q}'])
                    states.append(dict(q=q,d=d,clk=0,leakageWatts=1e-9,
                                       sampleLeakageWatts=[1e-9]*3,sampleOutputVolts=[q]*3))
                log.write_text('\n'.join(lines))
                char.save(output, dict(waveform=char.ref(waveform),log=char.ref(log),conditions={'vddV':1},states=states))
                return output

            with patch.object(char, 'verify_output', side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    char.stage(root, 'leakage', binding, measure)
            self.assertFalse((root/'leakage-stage.json').exists())
            expected = char.stage(root, 'leakage', binding, Mock(side_effect=AssertionError('reran simulator')))
            self.assertFalse((root/'leakage-awaiting-verification.json').exists())
            modified=char.load(expected)
            modified['states'][0]['leakageWatts']*=1.01
            with self.assertRaisesRegex(ValueError,'differs from the native log'):
                char.verify_leakage_log(modified)
            unused = Mock(side_effect=AssertionError('attempted duplicate measurement'))
            self.assertEqual(char.stage(root, 'leakage', binding, unused), expected)
            request.write_text('{"different":true}')
            with self.assertRaisesRegex(ValueError, 'another request'):
                char.stage(root, 'leakage', char.ref(request), unused)
            request.write_text('{}')
            waveform.write_text('altered')
            with self.assertRaises((ValueError, RuntimeError)):
                char.stage(root, 'leakage', binding, unused)
            unused.assert_not_called()

    def test_dff_reuses_finished_attempt_after_interruption_before_checkpoint(self):
        import m02_folded_dff_characterization as char
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            request = root/'request.json'
            request.write_text('{}')
            binding = char.ref(request)
            def interrupted(target):
                target.mkdir()
                char.save(target/'manifest.json', {'inputRequest': binding})
                raise InterruptedError
            with self.assertRaises(InterruptedError):
                char.stage(root, 'producer', binding, interrupted)
            unused = Mock(side_effect=AssertionError('duplicate producer'))
            self.assertEqual(char.stage(root, 'producer', binding, unused),
                             char.ref(root/'producer-1/manifest.json'))
            self.assertFalse((root/'producer-active.json').exists())
            unused.assert_not_called()

    def test_folded_constant_workflows_preserve_output_identity(self):
        import m02_campaign_workflow as campaign
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/'design.json'
            path.write_text(json.dumps(create_design(41,[1,2,3])))
            rows=campaign.index(path,root)
            for point,row in rows.items():
                if 'tiePhysicalStages' not in row: continue
                for target in ('tiehi','tielo'):
                    for suffix,script,args in [
                        ('-access-route','m02_7t_fold_inverter.py',['--cell',target.upper(),'--route']),
                        ('','m02_7t_fold_inverter_measure.py',['--cell',target.upper()]),
                        ('-publish','m02_7t_fold_inverter_publish.py',[target.upper()]),
                    ]:
                        cmd=campaign.command(path,point,row,target+suffix,None)
                        self.assertEqual(Path(cmd[1]).name,script)
                        self.assertEqual(cmd[2:],[str(root),point,*args])
            self.assertEqual(sum('tiePhysicalStages' in row for row in rows.values()),9)

    def test_floorplan_retry_selects_matched_capacity_only_for_verified_congestion(self):
        from m02_campaign_workflow import floorplan_resume_command
        from m02_7t_dff_catalog import ref
        with TemporaryDirectory() as folder:
            root = Path(folder)
            library = root/'library.json'
            library.write_text('{}')
            handoff = dict(library=ref(library))
            sample = dict(seed=1,point={})
            directory = root/'sampled-ibex-pairs/seed-1'
            directory.mkdir(parents=True)
            with patch('m02_architecture_doe.research_attempt') as attempt:
                self.assertNotIn('--full-capacity',floorplan_resume_command(root,handoff,sample)['command'])
                self.assertEqual(floorplan_resume_command(root,handoff,sample,90)['command'][-2:],['--stage-timeout','90'])
                with self.assertRaisesRegex(ValueError,'positive'):
                    floorplan_resume_command(root,handoff,sample,0)
                attempt.assert_not_called()
                (directory/'official-reuse.json').touch()
                attempt.return_value = dict(state='failed',stage='grt')
                self.assertNotIn('--full-capacity',floorplan_resume_command(root,handoff,sample)['command'])
                attempt.return_value.update(capacityRecovery=dict(error='GRT-0116'),receipt={'id':'failure'})
                operation = floorplan_resume_command(root,handoff,sample)
                self.assertEqual(operation['failure'],{'id':'failure'})
                self.assertEqual(operation['command'][-7:],['--threads','4','--full-capacity','--run','both','--through','finish'])
                attempt.return_value['capacityRecovery']=dict(reason='global-congestion-timeout')
                limited = floorplan_resume_command(root,handoff,sample,90)['command']
                self.assertIn('--full-capacity',limited)
                self.assertEqual(limited[-2:],['--timeout','90'])
                self.assertNotIn('--stage-timeout',limited)
                with patch('m02_campaign_workflow.buffer_placement_timeout',return_value={'path':'outcome.json'}):
                    next_run = floorplan_resume_command(root,handoff,sample)
                    self.assertEqual(next_run['command'][-9:],['--full-capacity','--incremental-placement',
                                     '--free-sites','--new-buffers','--complete-supplies','--run','both','--through','finish'])
                    self.assertEqual(next_run['recovery']['bufferPlacementTimeout'],{'path':'outcome.json'})
                worker = dict(research=dict(status='running',worker=dict(pid=42)))
                with patch('m02_campaign_workflow.running_pair_scheduler',return_value=None), patch(
                        'm02_campaign_workflow.active_recovery_workers',return_value=worker):
                    operation = floorplan_resume_command(root,handoff,sample)
                    self.assertEqual(operation['state'],'running')
                    self.assertEqual(operation['workers'],worker)
                    self.assertNotIn('command',operation)
                    self.assertNotIn('scheduler',operation)
                (directory/'research').mkdir()
                (directory/'research/physical-result.json').touch()
                self.assertNotIn('--full-capacity',floorplan_resume_command(root,handoff,sample)['command'])

    def test_folded_charge_resume_requires_committed_matching_acquisition(self):
        from m02_campaign_workflow import pending_latch_measurements, ref
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            charge = folder/'charge'
            charge.mkdir()
            inputs = [folder/'functional.json', folder/'extracted-latch.json']
            for path in inputs:
                path.write_text('{}')
            plan = charge/'prepared.json'
            plan.write_text(json.dumps(dict(point=folder.name, bindings=list(map(ref, inputs)))))
            receipt = charge/'acquisition-readback.json'
            receipt.write_text(json.dumps(dict(point=folder.name, plan=ref(plan))))
            stage = 'latch-charge-acquire'
            self.assertIn(stage, pending_latch_measurements(folder))
            progress = charge/'acquisition-progress.json'
            progress.write_text(json.dumps(dict(point=folder.name, stage='acquired',
                                                plan=ref(plan), readback=ref(receipt))))
            self.assertNotIn(stage, pending_latch_measurements(folder))
            inputs[1].write_text('{"changed":true}')
            self.assertIn(stage, pending_latch_measurements(folder))
            inputs[1].write_text('{}')
            receipt.write_text('{"point":"different"}')
            self.assertIn(stage, pending_latch_measurements(folder))

    def test_folded_constraint_resume_detects_partial_or_missing_results(self):
        from m02_7t_latch_constraint import KITS
        from m02_campaign_workflow import pending_latch_constraint_arcs, pending_latch_measurements, ref

        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            constraints = folder/'constraints'
            constraints.mkdir()
            receipt = constraints/'acquisition.json'
            source = folder/'extracted-latch.json'
            source.write_text('{}')
            records = {}
            for arc in KITS:
                result = constraints/arc/'result.json'
                result.parent.mkdir()
                result.write_text(json.dumps({'arc': arc}))
                records[arc] = ref(result)
            def save(failed):
                receipt.write_text(json.dumps(dict(point=folder.name,inputs=ref(source),records=records,failedArcs=failed)))
            save([])
            self.assertNotIn('latch-constraints',pending_latch_measurements(folder))
            original = records['hold_D_fall']
            records['hold_D_fall'] = records['hold_D_rise']
            save([])
            self.assertEqual(pending_latch_constraint_arcs(receipt),['hold_D_fall'])
            records['hold_D_fall'] = original
            save([])
            source.write_text('{"new":true}')
            self.assertEqual(pending_latch_constraint_arcs(receipt),sorted(KITS))
            del records['setup_D_fall']
            Path(records['hold_D_rise']['path']).unlink()
            save(['pulse_G_high'])
            self.assertEqual(pending_latch_measurements(folder)['latch-constraints'],'constraints/acquisition.json')
            self.assertEqual(pending_latch_constraint_arcs(receipt),['hold_D_rise','pulse_G_high','setup_D_fall'])

    def test_charge_retry_reports_the_failed_simulator_and_checks_its_input(self):
        from m02_campaign_workflow import last_charge_failure,ref
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            deck=root/'event-05-direct.cir'
            deck.write_text('.end')
            sim=root/'ngspice'
            sim.touch()
            run=root/'event-05-direct-1'
            run.mkdir()
            bench=run/'bench.cir'
            bench.write_text(deck.read_text())
            log=run/'ngspice.log'
            log.write_text('in progress')
            status=run/'ngspice.status.json'
            status.write_text(json.dumps(dict(exitCode=-9,processGroupAbsent=True,elapsedSeconds=900.1,
                timedOutOrMemoryGuard=True,argv=[str(sim),'-b',str(bench)],log=ref(log))))
            events={str(i):{} for i in range(5)}
            events['next']={'direct':{'deck':ref(deck)}}
            plan=dict(events=events,bindings=[ref(sim)])
            update=dict(eventIndex=5,method='direct',event='next',deck=ref(deck))
            (root/'event-05-direct-2').mkdir()
            self.assertEqual(last_charge_failure(root,plan,update)['receipt'],ref(status))
            bench.write_text('.different')
            with self.assertRaisesRegex(ValueError,'differs from the active measurement'):
                last_charge_failure(root,plan,update)
            self.assertIsNone(last_charge_failure(root,plan,dict(update,method='independent')))

    def test_sampled_floorplan_waits_for_verified_library_cells(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            (Path(tmp)/'sampled-cell-identities.json').write_text('{}')
            point = 'm02-07'
            row = dict(workflow='requires-physical-source', variables={'tx_arrangement': 'interdigit'},
                       publishedCells={'NAND2': {}})
            for stage in ('floorplan', 'ibex'):
                args = ['campaign', tmp, '--point', point, '--through', stage, '--execute',
                        '--capacitance-timeout-seconds', '900']
                with self.subTest(stage=stage), patch.object(sys, 'argv', args), patch.object(
                        workflow, 'index', return_value={point: row}), patch.object(
                        workflow, 'command', return_value=['python', 'builder']), patch.object(
                        workflow.subprocess, 'run') as launch, patch('builtins.print'):
                    with self.assertRaises(SystemExit):
                        workflow.main()
                    launch.assert_called_once_with([sys.executable, str(Path(workflow.__file__).resolve()), tmp,
                        '--point', point, '--through', 'library', '--execute',
                        '--capacitance-timeout-seconds', '900'], check=True)

    def test_single_interdigit_library_requires_all_publications_after_dispatch(self):
        from contextlib import nullcontext
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            (Path(tmp)/'sampled-cell-identities.json').write_text('{}')
            point = 'm02-39'
            missing = {'LATCH_N', 'DFF_SET', 'DFF_RESET'}
            row = dict(workflow='requires-physical-source', variables={'tx_arrangement': 'interdigit'},
                       interdigitInverter={'route': 'existing'}, publishedCells=dict.fromkeys(workflow.LIBRARY_CELLS - missing))
            args = ['campaign', tmp, '--point', point, '--through', 'library', '--execute']
            for complete in (False, True):
                current = {**row, 'publishedCells': dict.fromkeys(workflow.LIBRARY_CELLS)} if complete else row
                with self.subTest(complete=complete), patch.object(sys, 'argv', args), patch.object(
                        workflow, 'index', side_effect=[{point: row}, {point: current}]), patch.object(
                        workflow, 'command', return_value=['python', 'build-library']), patch.object(
                        workflow, 'advance_sampled_cells', return_value=[]) as advance, patch.object(
                        workflow, 'collect_after_stage', return_value=nullcontext()), patch.object(
                        workflow.subprocess, 'run') as run, patch('builtins.print'):
                    if complete:
                        workflow.main()
                        run.assert_called_once_with(['python', 'build-library'], check=True)
                    else:
                        with self.assertRaises(SystemExit):
                            workflow.main()
                        run.assert_not_called()
                    plan = advance.call_args.args[3]
                    self.assertEqual(set(plan['missingCellPublications']), missing)
                    self.assertEqual(plan['dffSourceStages'], ['reset-source-gds', 'set-source-gds'])
                    self.assertEqual(plan['latchSourceStage'], 'latch-source-gds')

    def test_batch_library_progress_distinguishes_measured_from_published(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'sampled-cell-identities.json').write_text('{}')
            row = dict(variables=dict(tx_arrangement='interdigit', cell_height_tracks=7),
                       workflow='requires-physical-source', measuredCells={'BUF': {}},
                       publishedCells={'NAND2': {}, 'INV': {}})
            args = ['campaign', tmp, '--interdigit-points', '--through', 'library', '--read-library-progress']
            with patch.object(sys, 'argv', args), patch.object(workflow, 'index', return_value={'m02-05': row}), \
                    patch.object(workflow.subprocess, 'run') as launch, patch('builtins.print') as output:
                workflow.main()
                result = json.loads(output.call_args.args[0])
                pending = result['points']['m02-05']
                self.assertEqual(pending['measuredCells'], ['BUF'])
                self.assertIn('BUF', pending['missing'])
                self.assertEqual(result['publishedCounts']['BUF'], 0)
                self.assertEqual(pending['nextCellStage'], 'buf-publish')
                self.assertEqual(pending['queuedCellPublications'], ['BUF','TIEHI','TIELO'])
                del row['publishedCells']['INV']
                parent = {'path': 'nand2/route.json'}
                route = {'path': 'inverter/route.json'}
                measured = {'path': 'inverter/measurement.json'}
                row['nand2Prototype'] = {'sampledRoute': parent}
                for stage, evidence in [('inv-access-route', {'parentRoute': parent}),
                                        ('inv-access-measure', {'route': route}),
                                        ('inv-publish', {'measurement': measured})]:
                    if 'route' in evidence:
                        row['interdigitInverter'] = evidence
                    if 'measurement' in evidence:
                        row['measuredCells']['INV'] = measured
                    workflow.main()
                    point = json.loads(output.call_args.args[0])['points']['m02-05']
                    self.assertEqual(point['inverterInput'], dict(stage=stage, **evidence))
                launch.assert_not_called()

    def test_library_progress_reads_current_publications_before_admission(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'sampled-cell-identities.json').write_text('{}')
            point = 'm02-06'
            published = {cell: {'path': cell} for cell in workflow.LIBRARY_CELLS - {'LATCH_N'}}
            row = dict(directory=str(root/'sample'), publishedCells=published)
            args = ['campaign',tmp,'--point',point,'--through','library','--read-library-progress']
            with patch.object(sys,'argv',args), patch.object(workflow,'index',return_value={point:row}), patch.object(
                    workflow.subprocess,'run') as launch, patch('builtins.print') as output:
                workflow.main()
                status = json.loads(output.call_args.args[0])
                self.assertEqual(status['status'],'awaiting-admission')
                self.assertEqual(status['indexedPublications'],published)
                self.assertEqual(status['cellsWithoutIndexedPublication'],['LATCH_N'])
                launch.assert_not_called()
                row['latchPhysicalStage'] = 'latch-access-route'
                charge = root/'electrical'/point/'charge'
                charge.mkdir(parents=True)
                plan = charge/'prepared.json'
                plan.write_text(json.dumps(dict(point=point)))
                update = dict(point=point,plan=workflow.ref(plan),stage='failed',eventIndex=2,
                              method='direct',error='simulation timeout')
                progress = charge/'acquisition-progress.json'
                progress.write_text(json.dumps(update))
                with patch('m02_7t_fold_inverter.access_directory',return_value=root):
                    workflow.main()
                    status = json.loads(output.call_args.args[0])
                    self.assertEqual(status['reportedChargeAcquisition']['error'],'simulation timeout')
                    self.assertIn('latch-charge-acquire',status['pendingLatchMeasurements'])
                    progress.write_text(json.dumps(dict(update,point='m02-25')))
                    with patch('sys.stderr.write') as errors, self.assertRaises(SystemExit) as stopped:
                        workflow.main()
                    self.assertEqual(stopped.exception.code,2)
                    self.assertIn('another point or plan',errors.call_args.args[0])
                launch.assert_not_called()

    def test_seed_with_timeout_prepares_then_reuses_admitted_floorplan(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            point = 'm02-32'
            sample_root = root/'sample'
            sample_root.mkdir()
            design = root/'sampled-cell-identities.json'
            design.write_text('{}')
            row = dict(workflow='baseline',directory=str(sample_root),variables={})
            handoff = dict(point=point,design=workflow.ref(design),variables={})
            path = sample_root/'sampled-ibex-floorplan.json'
            sample = dict(seed=1)
            def prepare(argv,check,env):
                self.assertEqual(env['M02_PARENT_COLLECTS_RESULTS'],'1')
                self.assertTrue(check)
                self.assertEqual(argv[-5:],['--point',point,'--through','floorplan','--execute'])
                path.write_text(json.dumps(handoff))
                (sample_root/'sampled-ibex-requests.json').write_text('{}')
            args = ['campaign',tmp,'--point',point,'--seed','1','--through','ibex',
                    '--routing-stage-timeout','7200','--execute']
            with patch.object(sys,'argv',args), patch.object(workflow,'index',return_value={point:row}), \
                    patch.object(workflow,'collected_campaign_roots',return_value=[sample_root]), \
                    patch.object(workflow.subprocess,'run',side_effect=prepare) as build, \
                    patch('m02_sampled_ibex_pairs.assigned_pairs',return_value=(handoff,None,[(sample,None)])), \
                    patch.object(workflow,'floorplan_resume_command',return_value=dict(state='running')) as resume, \
                    patch.object(workflow,'execute_floorplan') as execute, patch('builtins.print'), \
                    patch.object(workflow,'refresh_results') as refresh:
                execute.side_effect = lambda *_: self.assertFalse(refresh.called)
                workflow.main()
                refresh.assert_called_once_with(root)
                execute.side_effect = None
                refresh.reset_mock()
                workflow.main()
                refresh.assert_not_called()
            build.assert_called_once()
            self.assertEqual(execute.call_count,2)
            self.assertEqual(resume.call_count,2)
            resume.assert_called_with(sample_root,handoff,sample,7200)
            path.unlink()
            with patch.object(sys,'argv',args), patch.object(workflow,'index',return_value={point:row}), \
                    patch.object(workflow,'collected_campaign_roots',return_value=[sample_root]), \
                    patch.object(workflow.subprocess,'run',side_effect=workflow.subprocess.CalledProcessError(1,['floorplan'])), \
                    patch.object(workflow,'refresh_results') as refresh, patch('builtins.print'):
                with self.assertRaises(workflow.subprocess.CalledProcessError):
                    workflow.main()
                refresh.assert_called_once_with(root)


    def test_running_baseline_returns_worker_without_queuing_a_second_run(self):
        from m02_campaign_workflow import execute_floorplan, floorplan_resume_command
        from m02_7t_dff_catalog import ref
        with TemporaryDirectory() as folder:
            root = Path(folder)
            branch = root/'sampled-ibex-pairs/seed-1/research'
            branch.mkdir(parents=True)
            (branch/'pair-settings.json').touch()
            library = root/'library.json'
            library.write_text('{}')
            worker = dict(pid=123,startTicks=456)
            live = dict(state='running',stage='grt',attempt='grt-1.log',worker=worker,
                        routingProgress=dict(pinAccessStarted=True,processedPins=500))
            handoff, sample = dict(library=ref(library)), dict(seed=1,point={})
            with patch('m02_architecture_doe.research_attempt',return_value=live), patch(
                    'm02_campaign_workflow.subprocess.run') as start:
                for has_control in (False,True):
                    if has_control:
                        (branch.parent/'official-reuse.json').touch()
                    operation = floorplan_resume_command(root,handoff,sample)
                    self.assertEqual(operation,live)
                    execute_floorplan(root,handoff,sample,None,operation)
                start.assert_not_called()

    def test_recovery_worker_before_pin_access(self):
        import m02_sampled_routing_recovery as recovery
        with TemporaryDirectory() as tmp:
            branch = Path(tmp)/'research'
            attempt = branch/'detail-attempt-1'
            attempt.mkdir(parents=True)
            (attempt/'run.log').write_text('Loading routing inputs\n')
            with patch.object(recovery,'live_route_worker',return_value={'pid':42}):
                state = recovery.latest_recovery_attempt(branch,'detailed-route',{})
            self.assertEqual(state['status'],'running')
            self.assertEqual(state['worker'],{'pid':42})
            self.assertFalse(state['routingProgress'].get('pinAccessStarted'))
            with patch.object(recovery,'live_route_worker',return_value=None):
                self.assertEqual(recovery.latest_recovery_attempt(branch,'detailed-route',{})['status'],'attempt-recorded')

    def test_running_recovery_matches_only_the_same_scheduler_request(self):
        import os
        import sys
        from m02_campaign_workflow import running_pair_scheduler
        with TemporaryDirectory() as folder:
            proc=Path(folder)
            process=proc/'123'
            process.mkdir()
            (process/'exe').symlink_to(Path(sys.executable).resolve())
            command=[sys.executable,'/repo/recover.py','/measurement','--seed','1','--run','both','--through','finish']
            (process/'cmdline').write_bytes(os.fsencode(chr(0).join(command)+chr(0)))
            fields=['S']+['0']*18+['456']
            (process/'stat').write_text('123 (python) '+' '.join(fields))
            self.assertEqual(running_pair_scheduler(command,proc),dict(pid=123,startTicks=456))
            default_timeout = [*command,'--timeout','21600']
            self.assertEqual(running_pair_scheduler(default_timeout,proc),dict(pid=123,startTicks=456))
            (process/'cmdline').write_bytes(os.fsencode(chr(0).join(default_timeout)+chr(0)))
            self.assertEqual(running_pair_scheduler(command,proc),dict(pid=123,startTicks=456))
            self.assertEqual(running_pair_scheduler([*command,'--timeout','7200'],proc),
                             dict(pid=123,startTicks=456,activeTimeoutSeconds=21600,requestedTimeoutSeconds=7200))
            for invalid in ('0','-5','no-limit'):
                bad=[*command,'--timeout',invalid]
                (process/'cmdline').write_bytes(os.fsencode(chr(0).join(bad)+chr(0)))
                self.assertIsNone(running_pair_scheduler(command,proc))
            (process/'cmdline').write_bytes(os.fsencode(chr(0).join(default_timeout)+chr(0)))
            for old,new in [('1','2'),('both','research'),('finish','grt')]:
                self.assertIsNone(running_pair_scheduler([new if arg==old else arg for arg in command],proc))
            baseline=[command[0],'pairs.py','/sample','--seed','1']
            requested=[*baseline,'--stage-timeout','60']
            (process/'cmdline').write_bytes(os.fsencode(chr(0).join(requested)+chr(0)))
            self.assertEqual(running_pair_scheduler(baseline,proc,timeout_flag='--stage-timeout'),
                             dict(pid=123,startTicks=456,activeTimeoutSeconds=60,requestedTimeoutSeconds=21600))
            self.assertIsNone(running_pair_scheduler(baseline,proc))
            self.assertIsNone(running_pair_scheduler([*baseline[:-1],'2'],proc,timeout_flag='--stage-timeout'))
            (process/'cmdline').write_bytes(os.fsencode(chr(0).join(default_timeout)+chr(0)))
            workspace=proc/'repo'
            workspace.mkdir()
            (workspace/'pairs.py').touch()
            (workspace/'sample').mkdir()
            (process/'cwd').symlink_to(workspace)
            live=['python3','-u','pairs.py','sample','--seed','1']
            (process/'cmdline').write_bytes(os.fsencode(chr(0).join(live)+chr(0)))
            selected=[sys.executable,str(workspace/'pairs.py'),str(workspace/'sample'),'--seed','1']
            self.assertEqual(running_pair_scheduler(selected,proc),dict(pid=123,startTicks=456))
            (workspace/'sample2').mkdir()
            self.assertIsNone(running_pair_scheduler([*selected[:2],str(workspace/'sample2'),*selected[3:]],proc))
            (process/'cmdline').write_bytes(os.fsencode(chr(0).join(default_timeout)+chr(0)))
            fields[0]='Z'
            (process/'stat').write_text('123 (python) '+' '.join(fields))
            self.assertIsNone(running_pair_scheduler(command,proc))

    def test_new_baseline_congestion_hands_off_once(self):
        import subprocess
        from m02_campaign_workflow import execute_floorplan
        with TemporaryDirectory() as folder:
            root=Path(folder)
            branch=root/'sampled-ibex-pairs/seed-1/research'
            branch.mkdir(parents=True)
            receipt=branch/'grt-1.json'
            initial=dict(command=['baseline'])
            recovery=dict(command=['recovery'],recovery={'error':'GRT-0116'},failure={'path':str(receipt)})
            failure=subprocess.CalledProcessError(1,['baseline'])
            with patch('m02_campaign_workflow.subprocess.run') as run, patch(
                    'm02_campaign_workflow.floorplan_resume_command',return_value=recovery) as choose:
                run.side_effect=[failure,None]
                execute_floorplan(root,{'point':'m02-22'},{'seed':1},90,initial)
                self.assertEqual([c.args[0] for c in run.call_args_list],[['baseline'],['recovery']])
                receipt.touch()
                run.reset_mock();run.side_effect=[failure]
                with self.assertRaises(subprocess.CalledProcessError):
                    execute_floorplan(root,{}, {'seed':1},90,initial)
                self.assertEqual(run.call_count,1)
                choose.reset_mock();run.side_effect=[failure]
                with self.assertRaises(subprocess.CalledProcessError):
                    execute_floorplan(root,{}, {'seed':1},90,recovery)
                choose.assert_not_called()

    def test_placement_recovery_uses_selected_grid_floorplan(self):
        import subprocess
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            campaign = Path(tmp)
            root = campaign/'m02-41'/'grid-variant'
            run = root/'sampled-ibex-pairs/seed-1'
            run.mkdir(parents=True)
            (run/'official-reuse.json').touch()
            failure = run/'place-1.json'
            failure.write_text(json.dumps(dict(command=['place'],timeoutSeconds=60,timeoutKind='total',
                                               reason=str(subprocess.TimeoutExpired(['place'],60)))))
            attempt = dict(stage='place',state='failed',receipt=workflow.ref(failure),
                           placementProgress=dict(placementPasses=[dict(last={'iteration':1})]))
            handoff = dict(design={'path':str(campaign/'design.json')},library={})
            with patch('m02_campaign_workflow.pair_directory',return_value=run.parent), patch(
                    'm02_replay_paired_detail_place.finished_sampled_comparison',return_value=None), patch(
                    'm02_campaign_workflow.running_pair_scheduler',return_value=None), patch(
                    'm02_campaign_workflow.load',side_effect=[{}, json.loads(failure.read_text())]), patch(
                    'm02_architecture_doe.research_attempt',return_value=attempt), patch(
                    'm02_replay_paired_detail_place.sampled_routing_progress',return_value=None):
                op = workflow.floorplan_resume_command(root,handoff,dict(seed=1,point=dict(pointId='m02-41')),60)
            cmd = op['command']
            self.assertEqual(cmd[cmd.index('--resume-floorplan')+1],str(root/'sampled-ibex-floorplan.json'))
            self.assertEqual(cmd[cmd.index('--routing-stage-timeout')+1], '60')
            self.assertEqual(op['failure'],workflow.ref(failure))

    def test_existing_placement_failure_does_not_trigger_new_handoff(self):
        import subprocess
        from m02_campaign_workflow import execute_floorplan
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            branch = root/'sampled-ibex-pairs/seed-1/research'
            branch.mkdir(parents=True)
            receipt = branch/'place-1.json'
            receipt.touch()
            recovery = dict(command=['paired-placement'],recovery={'reason':'native-placement-timeout'},
                            failure={'path':str(receipt)})
            with patch('m02_campaign_workflow.subprocess.run',side_effect=subprocess.CalledProcessError(1,['baseline'])) as run, patch(
                    'm02_campaign_workflow.floorplan_resume_command',return_value=recovery):
                with self.assertRaises(subprocess.CalledProcessError):
                    execute_floorplan(root,{},dict(seed=1),90,dict(command=['baseline']))
                self.assertEqual(run.call_count,1)

    def test_native_finish_collects_for_standalone_owner(self):
        import os
        import m02_sampled_routing_recovery as route
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            design = root/'design.json'
            design.write_text('{}')
            route.save(root/'sampled-ibex-floorplan.json',dict(design=route.ref(design)))
            with patch.dict(os.environ, M02_PARENT_COLLECTS_RESULTS=''), patch('m02_campaign_workflow.refresh_results') as refresh:
                with route.campaign_collection(root,'both','finish'):
                    pass
                refresh.assert_called_once_with(root)
                refresh.reset_mock()
                with self.assertRaisesRegex(RuntimeError,'route failed'), route.campaign_collection(root,'research','finish'):
                    raise RuntimeError('route failed')
                refresh.assert_called_once_with(root)
                refresh.reset_mock()
                with route.campaign_collection(root,'both','route'):
                    pass
                with patch.dict(os.environ,M02_PARENT_COLLECTS_RESULTS='1'), route.campaign_collection(root,'both','finish'):
                    pass
                refresh.assert_not_called()

    def test_pin_retry_hands_off_only_on_verified_congestion(self):
        import subprocess
        from m02_campaign_workflow import execute_floorplan
        first = dict(command=['met2'],recovery={'reason':'pin-access-timeout'})
        next_op = dict(command=['full-capacity'],recovery={'failedPinRetry':{'path':'outcome.json'}})
        failure = subprocess.CalledProcessError(1,first['command'])
        with patch('m02_campaign_workflow.subprocess.run') as run, patch(
                'm02_campaign_workflow.floorplan_resume_command') as choose:
            choose.return_value = next_op
            run.side_effect = [failure,None]
            execute_floorplan(Path('.'),{}, {'seed':1},30,first)
            self.assertEqual([call.args[0] for call in run.call_args_list],[first['command'],next_op['command']])
            choose.return_value = first
            run.reset_mock()
            run.side_effect = [failure]
            with self.assertRaises(subprocess.CalledProcessError):
                execute_floorplan(Path('.'),{}, {'seed':1},30,first)
            self.assertEqual(run.call_count,1)

    def test_pin_retry_then_buffer_placement_timeout_continues_in_same_run(self):
        import subprocess
        from m02_campaign_workflow import execute_floorplan
        pin = dict(command=['met2'],recovery={'reason':'pin-access-timeout'})
        capacity = dict(command=['route','--full-capacity'],recovery={'failedPinRetry':{'path':'pin.json'}})
        placement = dict(command=[*capacity['command'],'--incremental-placement','--free-sites','--new-buffers'],
                         recovery={'bufferPlacementTimeout':{'path':'placement.json'}})
        with patch('m02_campaign_workflow.subprocess.run') as run, patch(
                'm02_campaign_workflow.floorplan_resume_command',side_effect=[capacity,placement]):
            run.side_effect = [subprocess.CalledProcessError(1,pin['command']),
                               subprocess.CalledProcessError(1,capacity['command']),None]
            execute_floorplan(Path('.'),{},dict(seed=1),90,pin)
            self.assertEqual([call.args[0] for call in run.call_args_list],
                             [pin['command'],capacity['command'],placement['command']])

    def test_d_view_finish_continues_ready_official_branch(self):
        import m02_sampled_routing_recovery as route
        from m02_regenerate_d_guides import finish_from_preview
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            official = root/'official'
            research = root/'research/regenerated-guides/attempt-1'
            official.mkdir()
            (research/'detailed-route-preview').mkdir(parents=True)
            plan = root/'prepared.json'
            route.save(plan, dict(point='m02-09', seed=1))
            route.save(research/'global-route.json', {})
            detail = dict(globalRoute=route.ref(research/'global-route.json'))
            preview = dict(layout=dict(top='ibex_top'))
            route.save(research/'detailed-route-preview/preview.json', preview)

            def finish(recovery, side, timeout, global_route, detail, *, verify_only, guide_source=None):
                receipt = (research if guide_source else official)/'finish.json'
                if not verify_only:
                    route.save(receipt, dict(metrics=dict(area=5 if side == 'research' else 3)))
                return route.read(receipt)

            def resume(execute):
                return finish_from_preview(plan, 'met23', preview, detail, execute, 10)

            with patch.object(route, 'finish_recovery', side_effect=finish) as runner:
                self.assertEqual(resume(True)['missing'], ['global-route.json', 'detailed-route.json'])
                route.save(official/'global-route.json', {})
                route.save(official/'detailed-route.json', {})
                self.assertEqual(resume(False)['status'], 'awaiting matched official finish')
                self.assertFalse((official/'finish.json').exists())
                comparison = resume(True)
                self.assertEqual(comparison['researchMinusOfficial'], dict(area=2))
                self.assertEqual(route.read(research/'paired-comparison.json'), comparison)
                self.assertEqual(resume(False), comparison)
                official_calls = [call for call in runner.call_args_list if call.args[1] == 'official']
                self.assertEqual([call.kwargs['verify_only'] for call in official_calls], [False, True])

            # A bound official baseline can reside in another sampling directory.
            original = root/'source-point/official/finish.json'
            original.parent.mkdir(parents=True)
            (official/'finish.json').rename(original)
            (official/'global-route.json').unlink()
            (official/'detailed-route.json').unlink()
            (research/'paired-comparison.json').unlink()
            binding = dict(finish=route.ref(original))
            route.save(official/'shared-finish.json', binding)
            with patch.object(route, 'shared_official_finish', return_value=(binding, route.read(original))) as shared, \
                    patch.object(route, 'finish_recovery', side_effect=finish) as runner:
                compared = resume(True)
                self.assertEqual(compared['finishes']['official'], binding['finish'])
                self.assertEqual(compared['researchMinusOfficial'], dict(area=2))
                self.assertEqual(resume(False), compared)
                self.assertEqual([call.args[1] for call in runner.call_args_list], ['research', 'research'])
                self.assertEqual([call.kwargs['bind'] for call in shared.call_args_list], [True, False])

    def test_finish_resumes_verification_after_interrupt(self):
        from contextlib import ExitStack
        import m02_sampled_routing_recovery as route
        for changed, error in ((False,KeyboardInterrupt()),(False,OSError("temporarily unavailable")),(True,OSError("temporarily unavailable"))):
            with self.subTest(changed=changed,error=type(error).__name__), TemporaryDirectory() as tmp, ExitStack() as mocks:
                root = Path(tmp)
                branch = root/'official'
                branch.mkdir()
                original = root/'original.log'
                original.write_text('original')
                config = dict(command=['make','WORK_HOME=old','OPENROAD_EXE=openroad','KLAYOUT_EXE=klayout','route'],
                              effective=dict(RESULTS_DIR=[str(branch/'work/results/chip')]),originalLog=route.ref(original))
                route.save(root/'prepared.json',dict(seed=1,branches=dict(official=config)))
                global_route = dict(constraints=route.ref(original),log=route.ref(original))
                route.save(branch/'global-route.json',global_route)
                detail = dict(globalRoute=route.ref(branch/'global-route.json'),database=route.ref(original),
                              metrics=route.ref(original),markerReport=route.ref(original))
                route.save(branch/'detailed-route.json',detail)
                def native(cmd,env,log,timeout,**kwargs):
                    log.write_text('finish')
                    for name in ('6_final.odb','6_final.gds'):
                        (log.parent/'work/results/chip'/name).write_text(name)
                run = mocks.enter_context(patch.object(route,'run_stage',side_effect=native))
                mocks.enter_context(patch.object(route,'runtime_environment',return_value={}))
                mocks.enter_context(patch.object(route,'verify_native_seeds',return_value={}))
                mocks.enter_context(patch.object(route,'verify_final_supplies',return_value={}))
                verify = mocks.enter_context(patch.object(route,'finish_outputs',side_effect=[error,{}]))
                def finish():
                    return route.finish_recovery(root,'official',30,global_route,detail)
                with self.assertRaises(type(error)):
                    finish()
                attempt = branch/'finish-attempt-1'
                self.assertTrue((attempt/'native-success.json').is_file())
                self.assertFalse((branch/'finish.json').exists())
                if changed:
                    (attempt/'work/results/chip/6_final.gds').write_text('different')
                    with self.assertRaisesRegex(ValueError,'completed command or final layout'):
                        finish()
                    self.assertEqual(verify.call_count,1)
                    self.assertFalse((branch/'finish.json').exists())
                else:
                    self.assertEqual(finish(),route.read(branch/'finish.json'))
                    self.assertEqual(verify.call_count,2)
                run.assert_called_once()
                self.assertFalse((branch/'finish-attempt-2').exists())

    def test_pin_access_checkpoint_composes_only_the_recorded_two_access_policy(self):
        import m02_sampled_routing_recovery as route
        policy = Path(route.__file__).with_name('m02_min_access_points.tcl').resolve()
        option = 'PRE_DETAIL_ROUTE_TCL='+str(policy)
        plan = dict(minAccessPointsHook=route.ref(policy))
        config = dict(command=['make',option], minAccessPoints=2)
        self.assertTrue(route.checkpoint_hook_supported(plan,config))
        self.assertFalse(route.checkpoint_hook_supported({},config))
        self.assertFalse(route.checkpoint_hook_supported(plan,dict(config,command=['make',option+'-custom'])))
        self.assertFalse(route.checkpoint_hook_supported(plan,dict(config,command=['make',option,option])))
        self.assertEqual(route.detail_checkpoint_command(config['command'],['PRE_DETAIL_ROUTE_TCL=combined']),
                         ['make','PRE_DETAIL_ROUTE_TCL=combined'])
        self.assertEqual(route.detail_checkpoint_command(config['command'],[]),config['command'])

    def test_folded_assembly_status_checks_the_live_lock(self):
        import fcntl
        from m02_campaign_workflow import folded_assembly_progress
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            lock = folder/'assembly.lock'
            self.assertEqual(folded_assembly_progress(folder)['status'],'awaiting-assembly')
            self.assertFalse(lock.exists())
            with lock.open('a') as writer:
                fcntl.flock(writer,fcntl.LOCK_EX)
                self.assertEqual(folded_assembly_progress(folder)['status'],'assembling')
            self.assertEqual(folded_assembly_progress(folder)['status'],'awaiting-assembly')

    def test_regular_pin_access_input_rejects_changed_plan(self):
        import m02_sampled_routing_recovery as route
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            attempt = root/'detail-attempt-1'
            attempt.mkdir()
            hook = attempt/'m02_capture_access.tcl'
            hook.write_text('hook')
            plan = root/'prepared.json'
            source = root/'global-route.json'
            plan.write_text('original')
            route.save(source,dict(database=dict(path='db',sha256='hash')))
            route.save(attempt/'access-inputs.json',dict(plan=route.ref(plan),globalRoute=route.ref(source),
                                                        hook=route.ref(hook),checkpoint=None))
            _, args = route.normal_access_inputs(attempt,source,Path('variant'),plan)
            self.assertEqual(args,['PRE_DETAIL_ROUTE_TCL='+str(hook)])
            plan.write_text('different seed or routing conditions')
            with self.assertRaises(ValueError):
                route.normal_access_inputs(attempt,source,Path('variant'),plan)

    def test_interrupted_native_route_preserves_verified_pin_access(self):
        import m02_sampled_routing_recovery as route
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            branch = root/'research'
            branch.mkdir()
            config = dict(command=['make', 'WORK_HOME=old', 'target'],
                          effective=dict(RESULTS_DIR=[str(branch/'work/results/variant')],
                                         OPENROAD_EXE=['openroad'], NUM_CORES=['4']))
            route.save(root/'prepared.json', dict(seed=1, branches=dict(research=config)))
            inputs = {}
            for key in ('database','constraints','guide'):
                path = root/key
                path.write_text(key)
                inputs[key] = route.ref(path)
            source = branch/'global-route.json'
            route.save(source,inputs)
            def interrupt(cmd, env, log, timeout, **kwargs):
                log.write_text('interrupted native process')
                snapshot = log.parent/'work/results/variant/snapshots/pass-1/pin_access.odb'
                snapshot.parent.mkdir(parents=True)
                snapshot.write_text('saved access')
                raise KeyboardInterrupt()
            def inspect(original, snapshot, executable):
                return dict(source=dict(database=route.ref(original)),snapshot=dict(database=route.ref(snapshot)))
            with patch.object(route,'runtime_environment',return_value={}), patch.object(
                    route,'run_stage',side_effect=interrupt), patch.object(
                    route,'verify_first_pass_snapshot',side_effect=inspect):
                with self.assertRaises(KeyboardInterrupt):
                    route.detailed_route(root,'research',10,inputs)
            attempt = branch/'detail-attempt-1'
            self.assertEqual(route.read(attempt/'outcome.json')['error'],'KeyboardInterrupt')
            self.assertFalse((branch/'detailed-route.json').exists())
            _, receipt, database = route.select_access_checkpoint(branch/'detail-attempt-2',
                Path('variant'),root/'prepared.json',source,inputs)
            self.assertEqual(receipt,route.ref(attempt/'access-checkpoint.json'))
            self.assertEqual(database,route.ref(attempt/'work/results/variant/snapshots/pass-1/pin_access.odb'))

    def test_detail_resume_after_native_exit_before_verification(self):
        import subprocess
        import m02_sampled_routing_recovery as route
        artifacts = ('work/results/variant/5_2_route.odb','work/logs/variant/5_2_route.json',
                     'work/reports/variant/5_route_drc.rpt','work/reports/variant/drt_antennas.log')
        for change in (None, 'legacy', 'verification-timeout', 'run.log', *artifacts):
            with self.subTest(change=change), TemporaryDirectory() as tmp:
                root = Path(tmp)
                branch = root/'research'
                branch.mkdir()
                config = dict(command=['make', 'WORK_HOME=old', 'old-target'],
                              effective=dict(NUM_CORES=['4'], RESULTS_DIR=[str(branch/'work/results/variant')]))
                route.save(root/'prepared.json', dict(seed=1, branches=dict(research=config)))
                inputs = {}
                for name in ('database', 'constraints', 'guide'):
                    source = root/name
                    source.write_text(name)
                    inputs[name] = route.ref(source)
                route.save(branch/'global-route.json', inputs)
                def native(cmd, env, log, timeout, **kwargs):
                    log.write_text('native process completed')
                    for name in artifacts:
                        path = log.parent/name
                        path.parent.mkdir(parents=True,exist_ok=True)
                        path.write_text(name)
                interruption = (subprocess.TimeoutExpired('read_db',10) if change=='verification-timeout'
                                else KeyboardInterrupt())
                with patch.object(route, 'runtime_environment', return_value={}), patch.object(
                        route, 'run_stage', side_effect=native) as run, patch.object(
                        route, 'verify_detail_outputs', side_effect=[interruption, dict(drcCount=0)]) as verify:
                    with self.assertRaises(type(interruption)):
                        route.detailed_route(root, 'research', 10, inputs)
                    self.assertFalse((branch/'detailed-route.json').exists())
                    attempt = branch/'detail-attempt-1'
                    if change == 'legacy':
                        receipt = route.read(attempt/'native-success.json')
                        del receipt['outputs']
                        route.save(attempt/'native-success.json',receipt)
                    if change=='verification-timeout':
                        self.assertEqual(route.read(attempt/'outcome.json')['retryVerification'],route.ref(attempt/'native-success.json'))
                    if change not in (None, 'legacy', 'verification-timeout'):
                        (attempt/change).write_text('changed')
                        with self.assertRaisesRegex(ValueError, 'completed command'):
                            route.detailed_route(root, 'research', 10, inputs)
                        self.assertEqual(verify.call_count, 1)
                    else:
                        result = route.detailed_route(root, 'research', 10, inputs)
                        self.assertEqual(result['drcCount'], 0)
                        self.assertEqual(verify.call_count, 2)
                    run.assert_called_once()
                    self.assertFalse((branch/'detail-attempt-2').exists())

    def test_regenerated_guide_capacity_uses_the_prepared_plan(self):
        from m02_regenerate_d_guides import TOOLS, capacity_adjustment, ref
        branch = {}
        plan = dict(branches=dict(research=branch))
        self.assertEqual(capacity_adjustment(plan),0.2)
        plan['routingCapacityHook'] = ref(TOOLS/'m02_full_routing_capacity.tcl')
        self.assertEqual(capacity_adjustment(plan),0.0)
        branch['fullCapacity'] = True
        self.assertEqual(capacity_adjustment(plan),0.0)
        branch['fullCapacity'] = False
        with self.assertRaisesRegex(ValueError,'capacity differs'):
            capacity_adjustment(plan)

    def test_detailed_markers_match_the_native_pass_and_complete_iteration(self):
        from m02_sampled_routing_recovery import detail_marker_progress, detail_marker_summary
        with TemporaryDirectory() as tmp:
            attempt = Path(tmp)
            variant = Path('design/variant')
            base = attempt/'work/reports'/variant/'5_route_drc.rpt'
            base.parent.mkdir(parents=True)
            command = 'detailed_route -output_drc '+str(base)
            lines = [command]
            record = 'violation type: Short\n  srcs: net:A net:A inst:B\n  bbox = (0, 0) - (1, 1) on Layer met1\n'
            for number in (5,10):
                lines.extend([f'[INFO DRT-0195] Start {number}th optimization iteration.',
                              '[INFO DRT-0199]   Number of violations = 2.'])
                base.with_name(f'{base.name}-{number}.rpt').write_text(record*(2 if number==5 else 1))
            result = detail_marker_summary(lines,attempt,variant)
            self.assertEqual(result['iteration'],5)
            self.assertEqual(result['rules'],{'Short / met1':2})
            self.assertEqual(result['frequentSources'],{'inst:B':2,'net:A':2})
            partial = detail_marker_summary(lines,attempt,variant,allow_partial=True)
            self.assertEqual((partial['iteration'],partial['violations'],partial['listedMarkers'],partial['complete']),
                             (10,2,1,False))
            state = detail_marker_progress(lines,attempt,variant)
            self.assertEqual(state,{'detailMarkers':result,'partialDetailMarkers':partial})
            from m02_route_marker_connections import compare_intervals
            with self.assertRaisesRegex(ValueError,'complete interval'):
                compare_intervals(result,partial)
            current_file = base.with_name(f'{base.name}-10.rpt')
            current_file.write_text(record.replace('net:A net:A inst:B','inst:B net:A net:A')+
                                    record.replace('(1, 1)','(1, 2)'))
            current = detail_marker_summary(lines,attempt,variant)
            previous = detail_marker_summary(lines,attempt,variant,before_iteration=current['iteration'])
            change = compare_intervals(previous,current)
            self.assertEqual((change['recurring'],change['previousOnly'],change['currentOnly']),(1,1,1))
            self.assertEqual(change['frequentRecurringSources'],{'inst:B':1,'net:A':1})
            previous_path = base.with_name(f'{base.name}-5.rpt')
            previous_path.write_text(record)
            prior_subset = detail_marker_summary(lines,attempt,variant,before_iteration=10,allow_partial=True)
            bounds = compare_intervals(prior_subset,current)
            self.assertEqual((bounds['recurringMin'],bounds['recurringMax'],bounds['previousUnlisted']),(1,2,1))
            self.assertNotIn('currentOnly',bounds)
            previous_path.write_text(record*2)
            # An unfinished record must not be counted as a whole reported marker.
            base.with_name(f'{base.name}-10.rpt').write_text(record+'violation type: Short')
            self.assertEqual(detail_marker_progress(lines,attempt,variant),{'detailMarkers':result})
            for number, kind in [(11, 'stubborn tiles'), (15, 'guides tiles')]:
                lines.extend([f'[INFO DRT-0195] Start {number}th {kind} iteration.',
                              '[INFO DRT-0199]   Number of violations = 1.'])
                base.with_name(f'{base.name}-{number}.rpt').write_text(record)
                self.assertEqual(detail_marker_summary(lines,attempt,variant)['iteration'],number)
            self.assertIsNone(detail_marker_summary(lines+[command],attempt,variant))
            self.assertIsNone(detail_marker_summary([command+'-elsewhere',*lines[1:]],attempt,variant))

    def test_recurring_supply_spacing_preserves_the_current_marker_numbers(self):
        from m02_route_marker_connections import compare_intervals,ref
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            row = 'violation type: Metal Spacing\n  srcs: net:VDD net:A\n  bbox = (0, 0) - (1, 1) on Layer met1\n'
            short = row.replace('Metal Spacing','Short')
            generic = row.replace('net:VDD','net:B')
            def report(name,number,rows):
                path = folder/name
                path.write_text(''.join(rows))
                return dict(iteration=number,report=ref(path),complete=True,listedMarkers=len(rows),violations=len(rows))
            previous = report('old',5,[row,short,generic,row])
            current = report('new',10,[generic,row,short,row,row])
            result = compare_intervals(previous,current)
            self.assertEqual(result['recurringSupplySpacing'],dict(observedMarkers=2,mostFrequent=[
                dict(layer='met1',rail='VDD',net='A',markers=2,markerNumbers=[2,4])]))
            self.assertEqual(result['recurring'],4)

    def test_antenna_reroute_uses_only_current_pass_layer_counts(self):
        from m02_sampled_routing_recovery import detail_marker_progress
        with TemporaryDirectory() as tmp:
            attempt = Path(tmp)
            variant = Path('sky/design')
            base = attempt/'work/reports'/variant/'5_route_drc.rpt'
            base.parent.mkdir(parents=True)
            base.with_name(base.name+'-0.rpt').write_text(
                'violation type: Short\n  srcs: net:A\n  bbox = (0, 0) - (1, 1) on Layer met1\n')
            start = '[INFO DRT-0165] Start pin access.'
            table = ['[INFO DRT-0195] Start 0th optimization iteration.',
                     '[INFO DRT-0199]   Number of violations = 1.',
                     'Viol/Layer met1','Short 1','[INFO DRT-0267] cpu time']
            lines = ['detailed_route -output_drc '+str(base), start, *table]
            self.assertIn('detailMarkers',detail_marker_progress(lines,attempt,variant))
            lines.append(start)
            self.assertEqual(detail_marker_progress(lines,attempt,variant),{})
            state = detail_marker_progress(lines+table,attempt,variant)
            self.assertEqual(set(state),{'detailLayerCounts'})
            self.assertEqual(state['detailLayerCounts']['rules'],{'Short':{'met1':1}})
            clean = ['[INFO DRT-0195] Start 1st optimization iteration.',
                     '[INFO DRT-0199]   Number of violations = 0.', '[INFO DRT-0267] cpu time']
            self.assertEqual(detail_marker_progress(lines+table+clean,attempt,variant),
                             {'detailLayerCounts':dict(iteration=1,violations=0,rules={})})

    def test_marker_pin_overlap_uses_exact_bounds_layer_and_unique_pins(self):
        from m02_route_marker_connections import pin_overlaps, ref
        with TemporaryDirectory() as tmp:
            report, shapes = Path(tmp)/'report', Path(tmp)/'shapes'
            def marker(net, left):
                return f'violation type: Short\n srcs: net:{net}\n bbox = ({left}, 1) - (2, 2) on Layer met1\n'
            report.write_text(marker('A inst:u1','1.0005')+marker('A net:B','1.0000')+marker('B','1.0000'))
            shapes.write_text('1000\n'+'met1\t0\t1000\t1000\t1500\tBUF\tY\tu1\n'*2
                              +'met2\t1001\t1000\t2000\t1500\tBUF\tY\tu2\n')
            result = pin_overlaps(ref(report),'net:A',shapes)
            self.assertEqual((result['markers'],result['overlappingMarkers']),(2,1))
            self.assertEqual(result['hits'],[dict(marker=2,rule='Short',layer='met1',
                                                   connectedPins=[dict(master='BUF',pin='Y',instance='u1')])])
            self.assertEqual(result['shortMarkers'],[
                dict(marker=1,layer='met1',sources=['net:A','inst:u1'],boundsMicrons=['1.0005','1','2','2']),
                dict(marker=2,layer='met1',sources=['net:A','net:B'],boundsMicrons=['1.0000','1','2','2'])])
            points = Path(tmp)/'preferred'
            points.write_text('TERM\tBUF\tY\tu1\t1\nAP\tmet1\t1000\t1000\n'
                              'TERM\tBUF\tY\tu2\t1\nAP\tmet2\t1000\t1000\nTERM\tBUF\tY\tu3\t0\n')
            preferred = pin_overlaps(ref(report),'net:A',shapes,points)['preferredAccess']
            self.assertEqual(preferred['byCellPin']['BUF']['Y'],dict(terminals=3,withoutPreferredPoint=1,
                                                                      layers={'met1':1,'met2':1}))
            self.assertEqual([h['marker'] for h in preferred['hits']],[2])
            self.assertEqual(preferred['hits'][0]['points'][0]['instance'],'u1')
            with self.assertRaisesRegex(ValueError,'no markers'):
                pin_overlaps(ref(report),'net:absent',shapes)

    def test_detailed_layers_available_before_first_marker_file(self):
        from m02_sampled_routing_recovery import detail_marker_progress
        attempt, variant = Path('/test'),Path('native')
        command = 'detailed_route -output_drc /test/work/reports/native/5_route_drc.rpt'
        table = ['[INFO DRT-0195] Start 0th optimization iteration.',
                 '[INFO DRT-0199]   Number of violations = 7.', 'Viol/Layer met1 via met2',
                 'Metal Spacing 4 0 1','Short 1 1 0','[INFO DRT-0267] cpu time = 00:10:00']
        def progress(lines):
            return detail_marker_progress([command,*lines],attempt,variant)
        counts = progress(table)['detailLayerCounts']
        self.assertEqual(counts['rules']['Metal Spacing'],{'met1':4,'via':0,'met2':1})
        self.assertEqual((counts['iteration'],counts['violations']),(0,7))
        self.assertEqual(progress(table[:-1]),{})
        self.assertEqual(progress([*table[:4],'Short 1 2 0',table[-1]]),{})
        self.assertEqual(progress([*table,command,*table[:-1]]),{})

    def test_cts_handoff_uses_recorded_database_and_both_native_writes(self):
        import hashlib
        from m02_sampled_routing_recovery import clock_tree_handoff,ref
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            raw=root/'4_1_cts.odb'
            db=root/'4_cts.odb'
            sdc=root/'4_cts.sdc'
            raw.write_bytes(b'checkpoint')
            db.write_bytes(raw.read_bytes())
            sdc.write_text('create_clock')
            log=root/'4_1_cts.log'
            summary='4_1_cts .odb 100 20 '+hashlib.sha1(raw.read_bytes()).hexdigest()[:20]
            native=[f'write_db {raw}',f'write_sdc -no_timestamp {sdc}',summary]
            log.write_text('\n'.join(native))
            self.assertEqual(clock_tree_handoff(root,log,ref(db))['constraints'],ref(sdc))
            log.write_text('\n'.join(native[:2]+[summary[:-1]]))
            with self.assertRaisesRegex(ValueError,'log summary'):
                clock_tree_handoff(root,log,ref(db))
            log.write_text('\n'.join([native[0],summary]))
            with self.assertRaisesRegex(ValueError,'write both'):
                clock_tree_handoff(root,log,ref(db))
            db.write_bytes(b'other')
            with self.assertRaisesRegex(ValueError,'copy differs'):
                clock_tree_handoff(root,log,ref(db))

    def test_routed_charge_replay_acquires_missing_traces_before_readback(self):
        from m02_sample_routed_sequential import charge_commands
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            charge=root/'latch-charge'
            reports=charge/'replay'
            reports.mkdir(parents=True)
            def commands(preparing):
                return charge_commands('m02-17',root/'dff-publications.json',root,preparing)
            with patch('m02_replay_routed_latch_charge.report_directory',return_value=reports):
                acquire,replay=commands(False)
                self.assertEqual(Path(acquire[1]).name,'m02_sample_latch_charge_acquisition.py')
                self.assertEqual(acquire[2:],['m02-17',str(root/'dff-publications.json'),str(charge)])
                self.assertEqual(Path(replay[1]).name,'m02_replay_routed_latch_charge.py')
                self.assertEqual(commands(True),[replay+['--prepare-only']])
                (reports/'result.json').touch()
                self.assertEqual(commands(False),[replay])
            with patch('m02_replay_routed_latch_charge.report_directory',return_value=charge):
                current,=commands(False)
                self.assertEqual(Path(current[1]).name,'m02_sample_routed_latch_charge.py')

    def test_baseline_floorplan_reuse_requires_current_sample_and_export(self):
        from m02_sample_dff_requests import measurement, reusable_floorplan
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            def write(name, data):
                path = root/name
                path.write_text(json.dumps(data))
                return measurement.ref(path)
            measured = dict(point='m02-04', design=write('design.json', {}), variables={'vth0Scale': 1.01})
            receipt = write('receipt.json', {'version': 1})
            library = write('sampled-library.json', {'receipt': receipt})
            inputs = write('inputs.json', {'receipt': receipt})
            handoff = dict(measured, library=library, inputs=inputs)
            with patch('m02_placement_stream.required', return_value=False):
                self.assertFalse(reusable_floorplan(root, measured, root))
                write('sampled-ibex-floorplan.json', handoff)
                self.assertTrue(reusable_floorplan(root, measured, root))
                for changed in (dict(point='m02-09'), dict(design=library), dict(variables={}), dict(library=inputs)):
                    write('sampled-ibex-floorplan.json', dict(handoff, **changed))
                    self.assertFalse(reusable_floorplan(root, measured, root))
                write('sampled-ibex-floorplan.json', handoff)
                write('receipt.json', {'version': 2})
                self.assertFalse(reusable_floorplan(root, measured, root))

    def test_new_baseline_selects_only_matching_archive_and_preserves_existing_runs(self):
        from m02_sample_dff_requests import baseline_runtime, measurement
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            out=root/'sample'
            out.mkdir()
            def write(path,data):
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text(json.dumps(data))
                return measurement.ref(path)
            report=root/'design.json'
            design=write(report,{})
            runtime={'charInventory':write(root/'original.json',{})}
            inventory=write(root/'archive/inventory.json',{})
            archive=root/'archive/runtime-source.json'
            write(archive,dict(source=runtime['charInventory'],inventory=inventory))
            receipt=root/'workflow.json'
            pub=root/'m02-48-cell-access/platform-latch-v1/publication.json'
            config=write(root/'config.json',dict(charRuntime=dict(charInventory=inventory)))
            def publish(design):
                write(pub,dict(entry=dict(config=config),workflow=write(receipt,dict(design=design))))
            publish(design)
            self.assertEqual(baseline_runtime(report,out,runtime),archive)
            self.assertIsNone(baseline_runtime(report,out,{'charInventory':{}}))
            publish({})
            with self.assertRaisesRegex(ValueError,'another design'):
                baseline_runtime(report,out,runtime)
            (out/'DFF_SET-workflow').mkdir()
            self.assertIsNone(baseline_runtime(report,out,runtime))
            (out/'catalog-verified-runtime').mkdir()
            self.assertEqual(baseline_runtime(report,out,runtime),out/'catalog-verified-runtime/runtime-source.json')

    def test_dispatch_keeps_pinned_producer_when_original_is_restored(self):
        from m02_sample_dff_requests import measurement, pin_dispatch_latches
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog, target = root/'catalog', root/'pinned'
            catalog.mkdir()
            live = root/'producer.py'
            live.write_bytes(b'original')
            producer = measurement.ref(live)
            archive = live.with_name('producer_'+producer['sha256'][:12]+'.py')
            archive.write_bytes(live.read_bytes())
            cfg = catalog/'cell.json'
            cfg.write_text(json.dumps(dict(charRuntime=dict(latchProducer=producer))))
            cell = dict(id='latch',function='LATCH_N',config=measurement.ref(cfg),
                        charSemantics=dict(producer=producer))
            (catalog/'experimental-catalog.json').write_text(json.dumps(dict(cells=[cell])))
            (catalog/'recipe.json').write_text('{}')
            self.assertEqual(pin_dispatch_latches(catalog,target),catalog)
            live.write_bytes(b'updated')
            self.assertEqual(pin_dispatch_latches(catalog,target),target)
            pinned = measurement.ref(target/'experimental-catalog.json')
            live.write_bytes(archive.read_bytes())
            self.assertEqual(pin_dispatch_latches(catalog,target),target)
            self.assertEqual(measurement.ref(target/'experimental-catalog.json'),pinned)
            archive.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'file changed'):
                pin_dispatch_latches(catalog,target)

    def test_archived_baseline_preserves_cell_configuration(self):
        from m02_sample_dff_requests import archived_dispatch_catalog,measurement
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            base=root/'base'
            target=root/'archived'
            base.mkdir()
            target.mkdir()
            def write(path,value):
                path.write_text(json.dumps(value))
                return measurement.ref(path)
            write(base/'recipe.json',{})
            write(target/'recipe.json',{})
            original=write(root/'original.json',{'helpers':[]})
            archived=write(target/'char-inventory.json',{'helpers':[]})
            def config(inventory, height):
                return {'height':height,'charRuntime':{'charInventory':inventory}}
            original_cell=write(base/'dff.json',config(original,7))
            def catalog(binding):
                return {'cells':[dict(id='dff',height=7,function='DFF_RESET',config=binding)]}
            original_catalog=write(base/'experimental-catalog.json',catalog(original_cell))
            archive=target/'runtime-source.json'
            write(archive,dict(source=original,inventory=archived,archives=[],sourceCatalog=original_catalog,
                               sourceConfigs={'dff':original_cell}))
            for height in (7,9):
                fresh=write(target/'dff.json',config(archived,height))
                write(target/'experimental-catalog.json',catalog(fresh))
                if height==7:
                    self.assertEqual(archived_dispatch_catalog(base,target,7,archive),target)
                else:
                    with self.assertRaisesRegex(ValueError,'changed beyond'):
                        archived_dispatch_catalog(base,target,7,archive)

    def test_official_reuse_binds_both_requests_and_keeps_the_original_receipt(self):
        import m02_sampled_ibex_pairs as pairs
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            source_dir = base/'source/sampled-ibex-pairs/seed-1/official-attempt-1'
            source_dir.mkdir(parents=True)
            directory = base/'destination/sampled-ibex-pairs/seed-1'
            directory.mkdir(parents=True)
            def assignment(name):
                request = base/name/'reference-request.json'
                request.write_text('{"seed":1}')
                return dict(seed=1, reference=pairs.ref(request), conditions={}, hooks={},
                            sample=dict(design=dict(sha256='abc'),point=dict(pointId=name)))
            source = assignment('source')
            target = assignment('destination')
            result = source_dir/'result.json'
            result.write_text('{}')
            receipt = source_dir/'official-readback.json'
            with patch.object(pairs,'assigned_pairs',return_value=(None,None,[(None,source)])), patch.object(
                    pairs,'sampled_reference_metrics',return_value=({'powerW':1},{'seed':1})):
                pairs.save(receipt,pairs.official_readback(result,source))
                original = pairs.ref(receipt)
                stale = base/'aaa/old/sampled-ibex-pairs/seed-1/official-attempt-1/official-readback.json'
                stale.parent.mkdir(parents=True)
                stale.write_text('{}')
                self.assertIsNone(pairs.discover_control(base,directory,dict(target,reference={'sha256':'other'})))
                with patch.object(pairs,'official_command',side_effect=AssertionError('duplicate official run')):
                    with patch.object(pairs,'discover_control',return_value=None):
                        with self.assertRaisesRegex(ValueError,'No verified official result'):
                            pairs.official_result(directory,target,campaign_root=base,reuse_only=True)
                    self.assertFalse(list(directory.glob('official-attempt-*')))
                    self.assertEqual(pairs.official_result(directory,target,campaign_root=base,reuse_only=True),result)
                self.assertEqual(pairs.read(directory/'official-reuse.json')['sourceReadback'],original)
                self.assertEqual(pairs.bind_shared_reference(directory,target,receipt),result)
                self.assertEqual(pairs.official_result(directory,target),result)
                from m02_sampled_routing_recovery import official_checkpoint_source
                recovered, provenance = official_checkpoint_source(directory,target)
                self.assertEqual(recovered,result)
                self.assertEqual(provenance,dict(sharedOfficialReadback=pairs.ref(directory/'official-reuse.json')))
                conflict = directory/'official-attempt-1.log'
                conflict.touch()
                with self.assertRaisesRegex(ValueError,'Ambiguous'):
                    official_checkpoint_source(directory,target)
                conflict.unlink()
                legacy=directory/'official-readback.json'
                legacy.write_text('{}')
                with self.assertRaisesRegex(ValueError,'local official attempt'):
                    pairs.bind_shared_reference(directory,target,receipt)
                with self.assertRaisesRegex(ValueError,'Ambiguous'):
                    pairs.official_result(directory,target)
                legacy.unlink()
                self.assertEqual(original,pairs.ref(receipt))
                with self.assertRaisesRegex(ValueError,'same official seed'):
                    pairs.shared_reference(directory.with_name('seed-2'),target,receipt)
                changed = base/'other-request.json'
                changed.write_text('{"seed":2}')
                with self.assertRaisesRegex(ValueError,'conditions differ'):
                    pairs.shared_reference(directory,dict(target,reference=pairs.ref(changed)),receipt)
                receipt.write_text('{}')
                with self.assertRaises(ValueError):
                    pairs.official_result(directory,target)

    def test_corrected_floorplan_uses_separate_pair_work(self):
        from m02_architecture_doe import pair_directory
        with TemporaryDirectory() as tmp:
            point = Path(tmp)
            digest = 'a'*64
            for prefix, expected in ((point, 'sampled-ibex-pairs'),
                                     (point/('ibex-stream-'+digest), 'sampled-ibex-pairs-'+digest)):
                handoff = dict(inputs=dict(path=str(prefix/'synthesis/inputs.json')))
                self.assertEqual(pair_directory(point,handoff), point/expected)

    def test_concurrent_points_share_one_official_run(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        import os
        import m02_sampled_ibex_pairs as pairs
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            requests = {}
            directories = {}
            for name in ('first','second'):
                directory = base/name/'sampled-ibex-pairs/seed-1'
                directory.mkdir(parents=True)
                path = base/name/'request.json'
                path.write_text('{"seed":1}')
                requests[name] = dict(seed=1,reference=pairs.ref(path),conditions={},hooks={},
                                      sample=dict(design=dict(sha256='design'),point=dict(pointId=name)))
                directories[name] = directory
            entered, competing = Event(), Event()
            original_flock = pairs.fcntl.flock
            def observe_lock(fd, operation):
                if entered.is_set() and Path(os.readlink(f'/proc/self/fd/{fd.fileno()}')).name.startswith('.official-request-'):
                    competing.set()
                return original_flock(fd, operation)
            def run(command, env, log, timeout, *, idle_timeout, pass_fds):
                self.assertEqual(len(pass_fds),2)
                entered.set()
                self.assertTrue(competing.wait(5))
                output = Path(command[0])
                output.mkdir()
                (output/'result.json').write_text('{}')
            with patch.object(pairs.fcntl,'flock',side_effect=observe_lock), patch.object(
                    pairs,'assigned_pairs',side_effect=lambda root, *, official_only:(None,None,[(None,requests[root.name])])), patch.object(
                    pairs,'sampled_reference_metrics',return_value=({'powerW':1},{'seed':1})), patch.object(
                    pairs,'official_command',side_effect=lambda request,out:[str(out)]), patch.object(
                    pairs,'run_stage',side_effect=run) as launches, ThreadPoolExecutor(max_workers=2) as workers:
                first = workers.submit(pairs.official_result,directories['first'],requests['first'],60,base)
                self.assertTrue(entered.wait(5))
                second = workers.submit(pairs.official_result,directories['second'],requests['second'],60,base)
                self.assertEqual(first.result(timeout=10),second.result(timeout=10))
                self.assertEqual(launches.call_count,1)
                self.assertEqual(pairs.read(directories['second']/'official-reuse.json')['sourcePoint'],'first')

    def test_buffer_repair_counts_follow_native_stages(self):
        from m02_architecture_doe import placement_progress
        with TemporaryDirectory() as tmp:
            log = Path(tmp)/'place.log'
            log.write_text('Running global_place.tcl, stage 3_3_place_gp\n'
                           '[INFO RSZ-0027] Inserted 149 BUF input buffers.\n'
                           '[INFO RSZ-0036] Found 407 capacitance violations.\n'
                           '[INFO RSZ-0038] Inserted 8317 buffers in 407 nets.\n'
                           'Running resize.tcl, stage 3_4_place_resized\n'
                           '[INFO RSZ-0038] Inserted 29756 buffers in 13574 nets.\n'
                           '[INFO RSZ-0038] Inserted 1 buffers in 1 nets.')
            records = placement_progress(log, pending=True)['bufferRepairsByStage']
            self.assertEqual(records['3_3_place_gp'], dict(inputBuffers=149, capacitanceViolationCounts=[407],
                                                           insertions=[dict(buffers=8317, nets=407)]))
            self.assertEqual(records['3_4_place_resized'], dict(insertions=[dict(buffers=29756, nets=13574)]))

    def test_cts_hold_buffer_limit_requires_native_hold_repair_evidence(self):
        from m02_architecture_doe import placement_progress
        with TemporaryDirectory() as tmp:
            log = Path(tmp)/'cts.log'
            warning = '[WARNING RSZ-0066] Unable to repair all hold violations.'
            insertion = '[INFO RSZ-0032] Inserted 9304 hold buffers.'
            error = '[ERROR RSZ-0060] Max buffer count reached.'
            for lines, expected in [([error], False), ([warning, insertion], False),
                                    ([warning, insertion, error], True)]:
                with self.subTest(lines=lines):
                    log.write_text('\n'.join(lines) + '\n')
                    self.assertEqual(placement_progress(log).get('holdBufferLimitReached', False), expected)

    def test_cts_summary_keeps_placement_passes_separate_from_repair_timing(self):
        from m02_architecture_doe import placement_progress
        with TemporaryDirectory() as tmp:
            log=Path(tmp)/'cts.log'
            header='Iteration | Violations | Cells | Sites'
            log.write_text('\n'.join([header,'--------','0 | 40 | 10 | 30','10 | 0 | 0 | 0',
                'Negotiation phase 1 converged at iteration 10.','Iteration | Area | WNS | TNS',
                '99 | 10 | 20 | 30','[INFO RSZ-0032] Inserted 15 hold buffers.',header,
                '0 | 90 | 20 | 70','5 | 20 | 5 | 15',
                'Negotiation phase 2: isolation point active, 1000 iterations.','12 | 44 | 9 | 35',header]))
            result=placement_progress(log)
            self.assertEqual(result['insertedHoldBuffers'],[15])
            first,second=result['placementPasses']
            self.assertEqual(first['last']['violations'],0)
            self.assertEqual(second['first']['illegalCells'],20)
            self.assertEqual(second['bestPlacement'],dict(iteration=5,violations=20,illegalCells=5,illegalSites=15))
            self.assertEqual(second['latestPhase'],2)
            self.assertEqual(second['last']['illegalCells'],9)

    def test_pending_placement_stages_report_only_complete_log_rows(self):
        from m02_architecture_doe import research_attempt
        from m02_7t_dff_catalog import ref
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            reference = root/'reference.json'
            reference.write_text('{"seed":1}')
            point = {'pointId':'m02-30','variables':{}}
            layout=root/'floorplan.json'
            layout.write_text(json.dumps(dict(source=dict(path=str(root/'synthesis.json')),
                command=['OPENROAD_EXE=/opt/openroad','NUM_CORES=1'],
                database=dict(path=str(root/'work/results/chip/2_floorplan.odb')))))
            floorplan=dict(floorplan=ref(layout))
            library=dict(admission=ref(reference))
            sample = dict(seed=1,point=point,reference=ref(reference))
            (root/'pair-settings.json').write_text(json.dumps(dict(seed=1,sample=sample,reference=ref(reference))))
            for stage in ('place', 'cts'):
                with self.subTest(stage=stage):
                    log = root/f'{stage}-1.log'
                    log.write_text(('Running detail_place.tcl, stage 3_5_place_dp\n' if stage=='place' else '')+'Iteration | Violations | Cells | Sites\n0 | 8 | 4 | 4\n1 | 9 | 3 | 1')
                    attempt = research_attempt(root,floorplan,library,point,1)
                    self.assertEqual(attempt['state'],'attempt-recorded')
                    self.assertEqual(attempt['placementProgress']['placementPasses'][0]['last']['iteration'],0)
                    with log.open('a') as stream:
                        stream.write('2\n')
                    updated = research_attempt(root,floorplan,library,point,1)
                    self.assertEqual(updated['placementProgress']['placementPasses'][0]['last']['illegalSites'],12)
                    worker=dict(pid=123, startTicks=456)
                    with patch('m02_sampled_routing_recovery.find_router',return_value=worker) as find:
                        live=research_attempt(root,floorplan,library,point,1)
                    find.assert_called_once_with(Path('/opt/openroad'),'1',
                        'detail_place.tcl' if stage=='place' else 'cts.tcl',
                        root/'work/logs/chip'/('3_5_place_dp.json' if stage=='place' else '4_1_cts.json'),attempt_log=log)
                    self.assertEqual(live['state'],'running')
                    self.assertEqual(live['worker'],worker)
                    if stage=='cts':
                        self.assertEqual(live['lastVerifiedCheckpoint']['stage'],'place')
                    self.assertEqual(live['placementProgress'],updated['placementProgress'])
                    checkpoint=root/'work/results/chip'/('3_place.odb' if stage=='place' else '4_cts.odb')
                    checkpoint.parent.mkdir(parents=True,exist_ok=True)
                    checkpoint.write_text(stage)
                    if stage=='place':
                        for name in ('2_1_floorplan.sdc','2_floorplan.sdc','3_place.sdc'):
                            (checkpoint.parent/name).write_text('create_clock -period 10 clk')
                    else:
                        clock_sdc = checkpoint.with_name('4_cts.sdc')
                        constraints = 'create_clock -period 10 clk\nset_propagated_clock [get_clocks {core_clk}]\n'
                        clock_sdc.write_text(constraints)
                    command=['make','OPENROAD_EXE=/opt/openroad','NUM_CORES=1','WORK_HOME='+str(root/'work'),
                             'GPL_RANDOM_SEED=1','GRT_SEED=1','OR_SEED=1',stage]
                    (root/f'{stage}.json').write_text(json.dumps(dict(source=ref(layout),**point,**library,
                                                                      command=command,output=ref(checkpoint))))
            self.assertEqual(research_attempt(root,floorplan,library,point,1)['stage'],'grt')
            clock_sdc.write_text(constraints.replace('-period 10','-period 20'))
            rejected=research_attempt(root,floorplan,library,point,1)
            self.assertEqual((rejected['stage'],rejected['check']),('cts','checkpoint-verification'))
            self.assertEqual(rejected['lastVerifiedCheckpoint']['stage'],'place')
            clock_sdc.write_text(constraints)
            placed_sdc=checkpoint.with_name('3_place.sdc')
            placed_sdc.write_text('create_clock -period 20 clk')
            rejected=research_attempt(root,floorplan,library,point,1)
            self.assertEqual((rejected['stage'],rejected['check']),('place','checkpoint-verification'))
            self.assertNotIn('lastVerifiedCheckpoint',rejected)
            placed_sdc.write_text('create_clock -period 10 clk')
            (root/'grt-1.log').write_text('[INFO DRT-0165] Start pin access.\n'
                                          '[INFO DRT-0076]   Complete 1000 pins.\n'
                                          '[INFO DRT-0076]   Complete 2000 pins.')
            routing = research_attempt(root,floorplan,library,point,1)
            self.assertEqual(routing['lastVerifiedCheckpoint'],dict(stage='cts',database=ref(checkpoint)))
            self.assertEqual(routing['state'],'attempt-recorded')
            self.assertEqual(routing['routingProgress']['processedPins'],1000)
            checkpoint.write_text('altered')
            failed=research_attempt(root,floorplan,library,point,1)
            self.assertEqual((failed['stage'],failed['state'],failed['check']),('cts','failed','checkpoint-verification'))
            self.assertEqual(failed['lastVerifiedCheckpoint'],dict(stage='place',
                             database=ref(root/'work/results/chip/3_place.odb')))
            checkpoint.unlink()
            self.assertEqual(research_attempt(root,floorplan,library,point,1)['stage'],'cts')

    def test_ibex_handoff_waits_for_the_routed_publisher_and_checks_its_library(self):
        from concurrent.futures import ThreadPoolExecutor
        import fcntl
        from threading import Event
        import m02_sampled_ibex_pairs as pairs
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def write(name,data):
                file=root/name
                file.write_text(json.dumps(data))
                return pairs.ref(file)
            adm=write('admission.json',{'id':'job'})
            meta=dict(point='m02-08',design={'id':'design'})
            write('latch-admission.json',dict(meta,admission=adm))
            plan=write('floorplan.json',{})
            library=write('sampled-library.json',dict(admission=adm))
            for name in ('campaign.lock','.latch-publication.lock'):
                with ThreadPoolExecutor(1) as pool, (root/name).open('a') as lock:
                    fcntl.flock(lock,fcntl.LOCK_EX)
                    entered=Event()
                    def wait():
                        entered.set()
                        pairs.await_publication(root)
                    job=pool.submit(wait)
                    self.assertTrue(entered.wait(timeout=2))
                    self.assertFalse(job.done())
                    write('sampled-ibex-floorplan.json',dict(meta,floorplan=plan,library=library))
                    fcntl.flock(lock,fcntl.LOCK_UN)
                    job.result(timeout=3)
                write('sampled-ibex-floorplan.json',dict(meta,point='other',floorplan=plan,library=library))
                with self.assertRaisesRegex(ValueError,'another publication'):
                    pairs.await_publication(root)
                (root/name).unlink()
                (root/'sampled-ibex-floorplan.json').unlink()

    def test_external_reader_waits_for_baseline_floorplan_after_library_publication(self):
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
        import fcntl
        import m02_sampled_ibex_pairs as pairs
        with TemporaryDirectory() as tmp:
            root=Path(tmp)/'sample'
            root.mkdir()
            (root/'.latch-publication.lock').touch()
            with ThreadPoolExecutor(1) as pool, (root.parent/'.sample.campaign.lock').open('a') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX)
                job=pool.submit(pairs.await_publication,root,wait_for_campaign=True)
                with self.assertRaises(FutureTimeout):
                    job.result(timeout=.1)
                fcntl.flock(lock,fcntl.LOCK_UN)
                with self.assertRaisesRegex(ValueError,'without a sampled Ibex floorplan'):
                    job.result(timeout=3)

    def test_concurrent_baseline_publication_preserves_winner(self):
        from concurrent.futures import ThreadPoolExecutor
        from m02_architecture_doe import publish_baseline_comparison
        from threading import Barrier
        with TemporaryDirectory() as tmp:
            result = Path(tmp)/'paired-comparison.json'
            start = Barrier(2)
            def submit(value):
                start.wait(timeout=5)
                publish_baseline_comparison(result, value)
            with ThreadPoolExecutor(2) as pool:
                jobs = [pool.submit(submit, {'delta': delta}) for delta in (1, 2)]
                errors = [job.exception(timeout=10) for job in jobs]
            self.assertEqual(sum(isinstance(error, ValueError) for error in errors), 1)
            winner = json.loads(result.read_bytes())
            self.assertEqual(errors[winner['delta']-1], None)
            publish_baseline_comparison(result, winner)
            self.assertEqual(list(result.parent.iterdir()), [result])

    def test_partial_seed_runs_publish_only_the_verified_complete_set(self):
        import m02_sampled_ibex_pairs as pairs
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            campaign = root/'sampled-ibex-pairs'
            design = root/'design.json'
            pairs.save(design, {})
            pairs.save(root/'sampled-ibex-requests.json', {})
            handoff = dict(point='m02-08',library={},floorplan={},design=pairs.ref(design))
            assigned = []
            reports = []
            for n in (1,2,3):
                work = campaign/f'seed-{n}'/'research'
                work.mkdir(parents=True)
                sample = dict(seed=n,design=handoff['design'])
                pairs.save(work/'pair-settings.json',dict(sample=sample))
                pairs.save(work/'physical-result.json',dict(floorplan=handoff['floorplan']))
                assigned.append((sample, {}))
                reports.append(work.parent/'paired-comparison.json')
            with patch.object(pairs,'assigned_pairs',return_value=(handoff,design,assigned)), patch.object(
                    pairs,'compare',return_value={}), patch.object(pairs,'official_result'), patch.object(
                    pairs,'collect_samples') as collect:
                import subprocess
                first_result = reports[0].parent/'research'/'physical-result.json'
                first_result.unlink()
                with patch.object(pairs,'finish',side_effect=subprocess.TimeoutExpired('research-route',5)), patch.object(
                        pairs,'official_result',side_effect=[subprocess.CalledProcessError(2,'official-route'),root,root]):
                    with self.assertRaises(RuntimeError) as failed:
                        pairs.advance(root)
                self.assertIn('research-route',str(failed.exception))
                self.assertIn('official-route',str(failed.exception))
                self.assertEqual([path.exists() for path in reports],[False,True,True])
                self.assertFalse((campaign/'results.json').exists())
                collect.assert_not_called()
                for path in reports[1:]:
                    path.unlink()
                with patch.object(pairs,'finish',side_effect=pairs.PhysicalOutputRejected('route: disconnected net')):
                    with self.assertRaisesRegex(RuntimeError,'seed 1: route: disconnected net'):
                        pairs.advance(root)
                self.assertEqual([path.exists() for path in reports],[False,True,True])
                self.assertFalse((campaign/'results.json').exists())
                for path in reports[1:]:
                    path.unlink()
                with patch.object(pairs,'finish',side_effect=ValueError('Floorplan identity differs')):
                    with self.assertRaisesRegex(ValueError,'Floorplan identity differs'):
                        pairs.advance(root)
                self.assertFalse(any(path.exists() for path in reports))
                pairs.save(first_result,dict(floorplan=handoff['floorplan']))
                with patch.object(pairs,'official_result',side_effect=[
                        subprocess.CalledProcessError(2,'route'),subprocess.TimeoutExpired('route',5),root]):
                    with self.assertRaises(RuntimeError) as failed:
                        pairs.advance(root)
                self.assertIn('seed 1:',str(failed.exception))
                self.assertIn('exit status 2',str(failed.exception))
                self.assertIn('seed 2:',str(failed.exception))
                self.assertIn('timed out',str(failed.exception))
                self.assertEqual([path.exists() for path in reports],[False,False,True])
                self.assertFalse((campaign/'results.json').exists())
                collect.assert_not_called()
                reports[2].unlink()
                with patch.object(pairs,'official_result',side_effect=[
                        subprocess.TimeoutExpired('route',5), root, root]):
                    with self.assertRaisesRegex(RuntimeError,'seed 1'):
                        pairs.advance(root)
                self.assertEqual([path.exists() for path in reports],[False,True,True])
                self.assertFalse((campaign/'results.json').exists())
                collect.assert_not_called()
                reports[2].unlink()
                for n in (2,1):
                    self.assertEqual(pairs.advance(root,seed=n),reports[n-1])
                    self.assertFalse((campaign/'results.json').exists())
                with patch.object(pairs,'compare',return_value={'unexpected':True}):
                    with self.assertRaisesRegex(ValueError,'Existing baseline comparison differs'):
                        pairs.advance(root,seed=1)
                self.assertEqual(pairs.read(reports[0]),{})
                collect.assert_not_called()
                collect.return_value = {'pairs':[]}
                with self.assertRaisesRegex(ValueError,'three baseline comparisons'):
                    pairs.advance(root,seed=3)
                self.assertFalse((campaign/'results.json').exists())
                collect.return_value = {'pairs':[dict(pointId='m02-08',seed=n,status='verified',
                                           comparison=pairs.ref(path)) for n,path in enumerate(reports,1)]}
                verified_set = collect.return_value
                collect.return_value = {'pairs': verified_set['pairs'][:-1]}
                with self.assertRaisesRegex(ValueError,'three baseline comparisons'):
                    pairs.advance(root)
                self.assertFalse((campaign/'results.json').exists())
                collect.return_value = verified_set
                pairs.advance(root)
                expected = {str(n):pairs.ref(path) for n,path in enumerate(reports,1)}
                self.assertEqual(pairs.read(campaign/'results.json')['comparisons'],expected)
                self.assertEqual(pairs.advance(root,seed=3),reports[2])
                self.assertEqual(pairs.read(campaign/'results.json')['comparisons'],expected)

    def test_routed_sample_continues_from_its_own_published_latch(self):
        import m02_campaign_workflow as campaign
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            design = base/'design.json'
            design.write_text('{}')
            sample = base/'m02-08'
            row = dict(directory=str(sample),workflow='routed',variables={'vth0Scale':0.96})
            def command(target):
                return campaign.command(design,'m02-08',row,target,None)
            self.assertEqual(Path(command('library')[1]).name,'m02_sample_routed_sequential.py')
            folder = sample/'platform-latch-v1'
            folder.mkdir(parents=True)
            receipt = folder/'receipt.json'
            record = dict(pointId='m02-08',design=campaign.ref(design),identity=dict(variables=row['variables']),
                          catalog={'id':'test'},workflow=dict(status='awaiting-qualification'))
            inventory = folder/'inventory.json'
            inventory.write_text('{}')
            config = folder/'config.json'
            config.write_text(json.dumps(dict(charRuntime=dict(charInventory=campaign.ref(inventory)))))
            def publish():
                receipt.write_text(json.dumps(record))
                (folder/'publication.json').write_text(json.dumps(dict(workflow=campaign.ref(receipt),
                    catalog={'id':'test'},entry=dict(config=campaign.ref(config)))))
            publish()
            for target in ('library','floorplan','ibex'):
                self.assertEqual(command(target)[2:],['--sample',str(sample),'--through',target])
            self.assertEqual(Path(command('prepare')[1]).name,'m02_sample_routed_sequential.py')
            runtime = folder/'runtime-source.json'
            runtime.write_text(json.dumps(dict(inventory=campaign.ref(inventory))))
            for target in ('library','floorplan','ibex'):
                self.assertEqual(command(target)[-2:],['--runtime-source',str(runtime)])
            record['pointId']='m02-17'
            publish()
            with self.assertRaisesRegex(ValueError,'requested experiment'):
                command('floorplan')

    def test_clock_met2_has_isolated_output_and_requires_native_confirmation(self):
        from m02_finish_replayed_pair import fixed_routing_root, verify_clock_met2
        pair = Path('pair')
        self.assertNotEqual(fixed_routing_root(pair, 'met2', 4, True, True),
                            fixed_routing_root(pair, 'met2', 4, True))
        with self.assertRaises(ValueError):
            fixed_routing_root(pair, 'met2', 4, False, True)
        initial = 'M02_CLOCK_RANGE met3-met5'
        command = 'set_routing_layers -clock met2-met5'
        final = 'M02_CLOCK_RANGE met2-met5'
        route = 'global_route -verbose'
        verify_clock_met2([initial, command, final, route])
        for lines in ([initial, final, route], [initial, command, final, 'set_routing_layers -clock met3-met5', route],
                      [route, initial, command, final]):
            with self.assertRaises(ValueError):
                verify_clock_met2(lines)

    def test_full_capacity_requires_native_policy_to_remain_applied_before_access(self):
        from m02_finish_replayed_pair import verify_full_capacity, fixed_routing_root
        full='set_global_routing_layer_adjustment met1-met5 0.0'
        partial='set_global_routing_layer_adjustment met2 0.3'
        access='pin_access -via_in_pin_bottom_layer met2'
        route='global_route -congestion_iterations 30'
        incremental='global_route -end_incremental'
        verify_full_capacity([partial,full,access,route,incremental])
        for lines in ([full,access], [full,route,access], [full,access,partial,route],
                      [full,access,route,partial,incremental]):
            with self.assertRaises(ValueError):
                verify_full_capacity(lines)
        for lines in ([partial,access,full,route],[full,partial,access,route],[full,full,access,route]):
            with self.assertRaises(ValueError):
                verify_full_capacity(lines)
        self.assertNotEqual(fixed_routing_root(Path('pair'),'met2',4,True),
                            fixed_routing_root(Path('pair'),'met2',4))
        with self.assertRaises(ValueError):
            fixed_routing_root(Path('pair'),'met2',1,True)

    def test_fixed_pair_routes_branches_independently_after_matching_checkpoints(self):
        from threading import Barrier
        import m02_finish_replayed_pair as finish
        root = Path('paired')
        for fail in (False,True):
            overlap = Barrier(2)
            finished = []
            def stage(directory,side,through,layer,collect,threads,*,stage_timeout,full_capacity):
                self.assertEqual(full_capacity,fail)
                self.assertEqual(stage_timeout,28800 if fail else None)
                self.assertEqual((directory,layer,threads),(root,'met2',4))
                if side=='both':
                    if collect:
                        self.assertEqual(set(finished),{'research','official'})
                        return 'compared'
                    self.assertEqual(through,'cts')
                    return
                self.assertEqual((through,collect),('finish',False))
                overlap.wait(timeout=3)
                if fail and side=='research':
                    raise ValueError('rejected guides')
                finished.append(side)
            with patch.object(finish,'run_stages',side_effect=stage) as stages:
                if fail:
                    with self.assertRaisesRegex(RuntimeError,'research: rejected guides'):
                        finish.run_pair(root,pin_layer='met2',threads=4,stage_timeout=28800,full_capacity=True)
                    self.assertEqual(finished,['official'])
                    self.assertEqual(stages.call_count,3)
                else:
                    self.assertEqual(finish.run_pair(root,pin_layer='met2',threads=4),'compared')
                self.assertEqual(stages.call_args_list[0].args,(root,'both','cts','met2',False,4))
        with patch.object(finish,'run_stages',side_effect=ValueError('conditions differ')) as stages:
            with self.assertRaisesRegex(ValueError,'conditions differ'):
                finish.run_pair(root,pin_layer='met2',threads=4)
            self.assertEqual(stages.call_count,1)

    def test_sampled_pair_keeps_one_thread_per_branch_and_checks_both_before_collection(self):
        from threading import Barrier
        import m02_finish_replayed_pair as finish
        manifest = {'point': 'm02-25', 'seed': 1}
        barrier = Barrier(2)
        completed = []
        def stage(root, side, through, layer, collect, threads, **options):
            self.assertIs(options['sampled'], manifest)
            self.assertEqual((layer, threads, options['full_capacity']), (None, 1, False))
            if side != 'both':
                barrier.wait(timeout=3)
                completed.append(side)
            elif collect:
                self.assertCountEqual(completed, ['research', 'official'])
                return 'compared'
            else:
                self.assertEqual(through, 'cts')
        with TemporaryDirectory() as temp, patch.object(finish, 'run_stages', side_effect=stage):
            self.assertEqual(finish.run_pair(Path(temp), sampled=manifest), 'compared')
            with self.assertRaisesRegex(ValueError, 'routing conditions'):
                finish.run_pair(Path('pair'), sampled=manifest, pin_layer='met2')

    def test_sampled_pair_refreshes_first_finish_while_other_branch_routes(self):
        from threading import Event
        import m02_finish_replayed_pair as finish
        for first in ('official','research'):
            refreshed = Event()
            def stage(root, side, through, layer, collect, threads, **options):
                if side == 'both':
                    if collect:
                        self.assertTrue(refreshed.is_set())
                    return
                if side != first:
                    self.assertTrue(refreshed.wait(5), 'Completed side did not trigger a refresh')
            with TemporaryDirectory() as temp, patch.object(finish, 'run_stages', side_effect=stage):
                finish.run_pair(Path(temp), sampled={'seed':1}, refresh_partial=refreshed.set)

    def test_sampled_retry_dispatches_only_unfinished_branch_before_strict_collection(self):
        import m02_finish_replayed_pair as finish
        with TemporaryDirectory() as temp:
            root = Path(temp)/'sampled-row-placement'
            root.mkdir()
            manifest = dict(point='m02-20',seed=1)
            path = root/'paired-placement.json'
            path.write_text(json.dumps(manifest))
            verified = dict(placement=finish.ref(path), branches=dict(official={'finalResult': {}},research={}))
            with patch('m02_replay_paired_detail_place.sampled_routing_progress',return_value=verified), patch.object(finish,'run_stages') as stages:
                finish.run_pair(root,sampled=manifest)
            self.assertEqual([(call.args[1],call.args[2],call.args[4]) for call in stages.call_args_list],
                             [('both','cts',False),('research','finish',False),('both','finish',True)])

    def test_fixed_progress_reads_inherited_cts_and_rejects_changed_staged_database(self):
        from m02_finish_replayed_pair import fixed_routing_progress, fixed_routing_root, ref, save
        with TemporaryDirectory() as tmp:
            pair = Path(tmp)
            original = pair/"research"
            staged = fixed_routing_root(pair,"met2",4)/"research"
            results = Path("work/results/test")
            for directory in [original,staged]:
                (directory/results).mkdir(parents=True)
                (directory/results/"4_cts.odb").write_bytes(b"clock")
                save(directory/"placed.json",dict(database=dict(path=str(original/results/"3_place.odb"))))
            record = dict(placement=ref(original/"placed.json"),output=ref(original/results/"4_cts.odb"))
            for directory in [original,staged]:
                save(directory/"cts.json",record)
            result = fixed_routing_progress(pair,"research","met2",4)
            self.assertEqual(result["archivedCheckpoint"]["output"],ref(staged/results/"4_cts.odb"))
            (staged/results/"4_cts.odb").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError,"Copied clock checkpoint"):
                fixed_routing_progress(pair,"research","met2",4)

    def test_staged_clock_readback_accepts_repeat_native_check_with_same_content(self):
        import m02_finish_replayed_pair as finish
        with TemporaryDirectory() as tmp:
            source, target = Path(tmp)/'original', Path(tmp)/'staged'
            for folder in (source,target):
                folder.mkdir()
            logs = [source/f'check-clock-placement-{n}.log' for n in (1,2)]
            for log in logs:
                log.write_text('matching counts')
            def record(folder,log,count):
                (folder/'clock-readback.json').write_text(json.dumps(dict(log=finish.ref(log),loadPins=count)))
            record(source,logs[0],2)
            finish.stage_clock_readback(source,target)
            original = finish.ref(target/'clock-readback.json')
            record(source,logs[1],2)
            finish.stage_clock_readback(source,target)
            self.assertEqual(original,finish.ref(target/'clock-readback.json'))
            record(source,logs[1],3)
            with self.assertRaisesRegex(ValueError,'differs'):
                finish.stage_clock_readback(source,target)
            logs[1].write_text('changed diagnostic')
            record(source,logs[1],2)
            with self.assertRaisesRegex(ValueError,'differs'):
                finish.stage_clock_readback(source,target)

    def test_fixed_retry_dispatches_only_missing_branch_then_collects_both(self):
        import m02_finish_replayed_pair as finish
        with TemporaryDirectory() as tmp:
            pair = Path(tmp)
            folder = finish.fixed_routing_root(pair,'met2',4)
            official = folder/'official'
            official.mkdir(parents=True)
            (pair/'official').mkdir()
            for parent in (pair/'official',official):
                (parent/'placed.json').write_text('placement')
            (official/'ppa.json').write_text('{}')
            (folder/'checkpoint-both-cts.json').write_text('{"libraries":{}}')
            with patch.object(finish,'record_branch_metrics') as verify, patch.object(finish,'run_stages') as stage:
                finish.run_pair(pair,pin_layer='met2',threads=4)
                verify.assert_called_once_with(official,{},verify_existing=True)
                self.assertEqual([(c.args[1],c.args[2],c.args[4]) for c in stage.call_args_list],
                                 [('both','cts',False),('research','finish',False),('both','finish',True)])
                verify.side_effect = ValueError('changed archive')
                stage.reset_mock()
                with self.assertRaisesRegex(ValueError,'changed archive'):
                    finish.run_pair(pair,pin_layer='met2',threads=4)
                self.assertEqual(stage.call_count,1)

    def test_fixed_pair_deadline_reaches_collection_and_both_workers(self):
        import m02_finish_replayed_pair as finish
        root = Path("paired")
        with patch.object(finish, "run_stages") as stages:
            finish.run_pair(root, pin_layer="met2", threads=4, stage_timeout=43200)
            self.assertCountEqual([(c.args[1:3], c.args[4], c.kwargs["stage_timeout"])
                                   for c in stages.call_args_list], [
                (("both", "cts"), False, 43200), (("research", "finish"), False, 43200),
                (("official", "finish"), False, 43200), (("both", "finish"), True, 43200),
            ])
            stages.reset_mock()
            with self.assertRaisesRegex(ValueError, "positive"):
                finish.run_pair(root, stage_timeout=0)
            stages.assert_not_called()

    def test_revised_inverter_requires_an_archived_single_child_timeout(self):
        from m02_sample_access_inverter import recovery_publication
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            point='m02-30'
            release=root/(point+'-access-inverter-publication')/'solver-60s/publication.json'
            release.parent.mkdir(parents=True)
            release.write_text('{}')
            folder=root/(point+'-dual-library')/'library-latch-archived-v1/library'
            folder.mkdir(parents=True)
            inv=dict(master='inv',status='failed',childWorkflowId='first',childStages=[
                dict(kind='generate',jobStatus='failed',errorCode='TOOL_TIMEOUT')])
            items=[inv]+[dict(master=name,status='complete') for name in
                         ('buf','nand2','dff_reset','dff_set','latch_n','tiehi','tielo')]
            record=dict(pointId=point,admission={'sha256':'same'},preparation=dict(id='one',status='blocked',items=items))
            def select():
                (folder/'receipt.json').write_text(json.dumps(record))
                return recovery_publication(root,point)
            self.assertIsNone(select())
            (folder/'blocked-one.json').write_text(json.dumps(record))
            self.assertEqual(select(),release)
            inv['childStages'][0]['errorCode']='DIFFERENT'
            self.assertIsNone(select())
            inv['childStages'][0]['errorCode']='TOOL_TIMEOUT'
            items[1]['status']='failed'
            self.assertIsNone(select())

    def test_phase_zero_function_requires_matching_layout_first(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            point = 'm02-16'
            row = dict(workflow='requires-physical-source', variables=dict(cell_height_tracks=9,
                       tx_arrangement='fold',pin_access_count=2,pin_offset_phase=0))
            args = ['campaign',tmp,'--point',point,'--through','phase-zero-sequential-function','--execute']
            with patch.object(sys,'argv',args), patch.object(workflow,'index',return_value={point:row}), patch.object(workflow.subprocess,'run') as run, patch('builtins.print'):
                workflow.main()
            commands = [call.args[0] for call in run.call_args_list]
            self.assertEqual([Path(argv[1]).name for argv in commands], ['phase-zero-layouts.py','check-function.py'])
            self.assertEqual(commands[1][-3:],[point,'--phase','0'])
            row['variables']['pin_offset_phase']=1
            with self.assertRaisesRegex(ValueError,'phase-zero'):
                workflow.command(Path(tmp)/'design.json',point,row,'phase-zero-sequential-function',None)

    def test_phase_zero_publication_uses_its_own_layout_and_function(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            point='m02-16'
            row=dict(workflow='requires-physical-source',variables=dict(cell_height_tracks=9,
                     tx_arrangement='fold',pin_access_count=2,pin_offset_phase=0))
            args=['campaign',tmp,'--point',point,'--through','set-publish','--execute']
            with patch.object(sys,'argv',args), patch.object(workflow,'index',return_value={point:row}), patch.object(workflow.subprocess,'run') as run, patch('builtins.print'):
                workflow.main()
            calls=[call.args[0] for call in run.call_args_list]
            self.assertEqual([Path(argv[1]).name for argv in calls],['phase-zero-layouts.py','check-function.py',
                             'characterize-routed-dff.py','prepare-windowed-layouts.py','publish-windowed-dff.py'])
            self.assertEqual(calls[1][-4:],['--phase','0','--master','research_nand_dff_set_v1'])
            self.assertEqual(Path(calls[3][2]).name,'platform-layouts-phase0')
            self.assertEqual(calls[3][-2:],['--phase','0'])

    def test_cells_replans_after_each_verified_parent(self):
        import sys
        import m02_campaign_workflow as workflow
        point = 'm02-14'
        published = dict.fromkeys(workflow.LIBRARY_CELLS - {'INV', 'BUF', 'TIEHI'})
        parents = {'BUF': 'INV', 'TIEHI': 'BUF'}
        def inventory(*args, **kwargs):
            return {point: dict(publishedCells=dict(published))}
        def publisher(design, selected, row, target, runtime):
            cell = target.split('-')[0].upper()
            if cell in parents and parents[cell] not in row['publishedCells']:
                raise ValueError('Parent missing')
            return [cell]
        def run(argv, check):
            self.assertTrue(check)
            published[argv[0]] = 'verified'
        with TemporaryDirectory() as tmp, patch.object(sys, 'argv', [
                'campaign',tmp,'--point',point,'--through','cells','--execute']), patch.object(
                workflow,'index',side_effect=inventory), patch.object(workflow,'command',side_effect=publisher), patch.object(
                workflow.subprocess,'run',side_effect=run) as runner, patch('builtins.print'):
            workflow.main()
        self.assertEqual([call.args[0] for call in runner.call_args_list], [['INV'], ['BUF'], ['TIEHI']])

    def test_characterization_retry_checks_original_failure_report(self):
        from m02_access_platform_publication import failed_characterization_report
        from m02_7t_dff_catalog import ref, save
        with TemporaryDirectory() as tmp:
            report = Path(tmp)/'jobs'/'buf-job'/'output'/'acg-char-bridge'/'result.json'
            report.parent.mkdir(parents=True)
            snapshot = dict(directMetrics={}, libcharxMetrics={'rise': 1},
                            diagnosis=dict(issues=[dict(exceptionType='TimeoutExpired')]))
            save(report, dict(code='TOOL_CRASH', accepted=False, kpi_snapshot=snapshot))
            stage = dict(kind='char-bridge', status='failed', job={'id': 'buf-job'},
                         error=dict(code='TOOL_CRASH', details=dict(reportSha256=ref(report)['sha256'])))
            run = dict(storageRoot=tmp, workflow=dict(stages=[stage]))
            diagnosis = failed_characterization_report(run)
            self.assertEqual(diagnosis['issues'], snapshot['diagnosis']['issues'])
            self.assertEqual(diagnosis['libcharxMetricCount'], 1)
            report.write_text(report.read_text() + ' ')
            with self.assertRaises(ValueError):
                failed_characterization_report(run)
            report.unlink()
            self.assertIsNone(failed_characterization_report(run))
            stage['error']['details'] = None
            self.assertIsNone(failed_characterization_report(run))

    def test_cells_reconciles_failed_attempt_with_verified_publication(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)/'runtime.json'
            runtime.write_text('{}')
            for verified, explicit, success in [(True,False,True),(False,False,False),(True,True,False)]:
                args = ['campaign',tmp,'--point','m02-27','--through','cells','--execute']
                if explicit:
                    args.extend(['--runtime-source',str(runtime)])
                existing = dict.fromkeys(('INV','BUF','NAND2','TIEHI','TIELO','DFF_RESET','DFF_SET'))
                final = dict(existing,LATCH_N='receipt') if verified else existing
                rows = [{'m02-27':dict(publishedCells=cells)} for cells in (existing,final)]
                with patch.object(sys,'argv',args), patch.object(workflow,'index',side_effect=rows), patch.object(
                        workflow,'command',return_value=['publisher']), patch.object(workflow.subprocess,'run',
                        side_effect=workflow.subprocess.CalledProcessError(1,['publisher'])), patch('builtins.print'):
                    if success:
                        workflow.main()
                    else:
                        with self.assertRaises(SystemExit) as error:
                            workflow.main()
                        self.assertEqual(error.exception.code,2)

    def test_dual_floorplan_resumes_only_missing_publications(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            cells = ('BUF','INV','NAND2','TIEHI','TIELO','DFF_RESET','DFF_SET')
            row = dict(workflow='dual-routed',publishedCells=dict.fromkeys(cells))
            args = ['campaign',tmp,'--point','m02-30','--through','floorplan','--execute']
            with patch.object(sys,'argv',args), patch.object(workflow,'index',return_value={'m02-30':row}), \
                    patch.object(workflow.subprocess,'run') as run, patch('builtins.print'):
                def publish_cells(argv, **kwargs):
                    if argv[-3:] == ['--through', 'cells', '--execute']:
                        row['publishedCells']['LATCH_N'] = {}
                run.side_effect = publish_cells
                workflow.main()
                calls = [call.args[0] for call in run.call_args_list]
                self.assertEqual(len(calls),3)
                self.assertEqual(calls[0][-3:],['--through','cells','--execute'])
                self.assertEqual(calls[1][-2:],['--through','floorplan'])
                self.assertEqual(calls[2][-1],'--refresh-results')
                run.reset_mock()
                workflow.main()
                self.assertEqual(run.call_count,2)
                self.assertEqual(run.call_args_list[-1].args[0][-1],'--refresh-results')

    def test_dual_latch_publication_dispatches_measured_dependencies_in_order(self):
        import m02_campaign_workflow as workflow
        import sys
        point='m02-30'
        with TemporaryDirectory() as tmp:
            directory=Path(tmp).resolve()
            design=directory/'sampled-cell-identities.json'
            row=dict(workflow='requires-physical-source',variables=dict(
                cell_height_tracks=9,tx_arrangement='fold',pin_access_count=2,pin_offset_phase=1))
            args=['campaign',str(directory),'--point',point,'--through','latch-publish','--execute']
            with patch.object(sys,'argv',args), patch.object(workflow,'index',return_value={point:row}), \
                    patch.object(workflow.subprocess,'run') as run, patch('builtins.print'):
                workflow.main()
            commands=[call.args[0] for call in run.call_args_list]
            names = [Path(cmd[1]).name for cmd in commands]
            self.assertEqual(names[:4], ['check-function.py','check-function.py','characterize-routed-dff.py',
                                         'm02_sample_routed_latch_timing.py'])
            self.assertCountEqual(names[4:7], ['m02_sample_latch_charge_acquisition.py',
                                               'm02_sample_routed_latch_leakage.py',
                                               'm02_sample_routed_latch_constraints.py'])
            self.assertLess(names.index('m02_sample_routed_latch_leakage.py'),
                            names.index('m02_sample_routed_latch_constraints.py'))
            self.assertEqual(names[7:], ['m02_sample_routed_latch_charge.py',
                                         'prepare-windowed-layouts.py','publish-windowed-latch.py'])
            charge_acquisition = commands[names.index('m02_sample_latch_charge_acquisition.py')]
            charge_validation = commands[7]
            self.assertEqual(charge_acquisition[-1],charge_validation[-1])
            self.assertEqual(charge_acquisition[3],charge_validation[3])
            self.assertTrue(charge_validation[-2].endswith('leakage/timing-and-leakage.json'))
            self.assertEqual(commands[-1][-2:],['--dual-point',point])
            self.assertTrue(all(call.kwargs.get('check') for call in run.call_args_list))
            row['variables']['pin_access_count']=1
            with self.assertRaisesRegex(ValueError,'No matching dual-access'):
                workflow.command(design,point,row,'latch-publish',None)

    def test_latch_charge_progress_only_reads_while_acquisition_prepares_its_cell(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            point = 'm02-30'
            row = dict(workflow='dual-routed', variables=dict(cell_height_tracks=9,tx_arrangement='fold',
                       pin_access_count=2,pin_offset_phase=1))
            base = ['campaign',tmp,'--point',point,'--through','latch-charge-acquire']
            for flag in ['--read-charge-progress','--execute']:
                with self.subTest(flag=flag), patch.object(sys,'argv',base+[flag]), patch.object(
                        workflow,'index',return_value={point:row}), patch.object(
                        workflow.subprocess,'run') as run, patch('builtins.print'):
                    workflow.main()
                    commands = [c.args[0] for c in run.call_args_list]
                    names = [Path(c[1]).name for c in commands]
                    if flag=='--read-charge-progress':
                        self.assertEqual(names,['m02_sample_latch_charge_acquisition.py'])
                        self.assertEqual(commands[0][-1],'--read-progress')
                    else:
                        self.assertEqual(names,['check-function.py','m02_sample_latch_charge_acquisition.py'])
                        self.assertEqual(commands[0][-2:],['--master','research_hierarchical_latch'])

    def test_timing_progress_before_function_runs_no_jobs(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            args=['campaign',tmp,'--point','m02-40','--through','latch-access-timing','--read-timing-progress']
            row=dict(latchPhysicalStage='latch-access-route')
            with patch.object(sys,'argv',args),patch.object(workflow,'index',return_value={'m02-40':row}), patch.object(
                    workflow.subprocess,'run') as run, patch('builtins.print') as emit:
                workflow.main()
                self.assertEqual(json.loads(emit.call_args.args[0]),dict(point='m02-40',status='awaiting-function'))
                run.assert_not_called()
                self.assertEqual(list(Path(tmp).iterdir()),[])

    def test_high_pulse_published_during_prefix_replay_waits_for_next_snapshot(self):
        import m02_sample_latch as latch
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            arc = 'pulse_G_high'
            (work/'request.json').write_text('{}')
            request = latch.ref(work/'request.json')
            trials = [dict(path='direct')]
            (work/'trials.json').write_text(json.dumps(trials))
            prefix = dict(arc=arc, request=request, nextTrial=dict(path='independent'))
            def publish(*args, **kwargs):
                result = dict(arc=arc, request=request, trials=trials, status='FAILED_AT_TESTED_WIDTH')
                (work/'result.json').write_text(json.dumps(result))
                return json.dumps(prefix)
            with patch.object(latch.subprocess,'check_output',side_effect=publish):
                self.assertEqual(latch.read_constraint_trials(work,arc,[]),prefix)
            with patch.object(latch.subprocess,'check_output',return_value=json.dumps(dict(prefix,nextTrial=None))):
                verified = latch.read_constraint_trials(work,arc,[])
            self.assertEqual(verified['result'],latch.ref(work/'result.json'))
            self.assertEqual(verified['recordedStatus'],'FAILED_AT_TESTED_WIDTH')

    def test_folded_high_pulse_progress_keeps_rejected_receipt_out_of_verified_results(self):
        import m02_sample_routed_latch_constraints as constraints
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            arc = 'pulse_G_high'
            work = root/arc
            work.mkdir()
            inputs = root/'extracted-latch.json'
            inputs.write_text(json.dumps(dict(point='m02-20',netlist='selected')))
            request = work/'request.json'
            request.write_text(json.dumps(dict(extractedNetlist='selected',bindings=dict(gds='gds'),
                                               models=dict(entry='model',files=[]))))
            result = work/'result.json'
            status = 'INCONCLUSIVE_TRANSPARENT_CONTROL_PASSED'
            result.write_text(json.dumps(dict(arc=arc,request=constraints.ref(request),status=status)))
            replay = dict(arc=arc,result=constraints.ref(result),recordedStatus=status)
            selected = (dict(input='selected',model='model',models=[]),None,dict(gds='gds'))
            with patch.object(constraints,'KITS',[arc]), patch.object(constraints,'selected',return_value=selected), patch(
                    'm02_sample_latch.read_constraint_trials',return_value=replay) as read_trials, patch.dict(
                    constraints.os.environ, {'M02_LIBCHARX_PYTHON':str(root/'libcharx-python')}):
                readback = constraints.advance('m02-20',root/'functional.json',inputs,root,False,read_progress=True)
            self.assertEqual(read_trials.call_args.args[2][0],str(root/'libcharx-python'))
            self.assertEqual(readback['failedArcs'],[arc])
            self.assertEqual(readback['rejectedResults'],{arc:replay})
            self.assertEqual(readback['verifiedResults'],{})
            self.assertEqual(readback['records'],{})
            self.assertEqual(readback['pendingArcs'],[])

    def test_folded_constraint_resumes_multiple_productive_deadlines(self):
        import subprocess
        import m02_sample_routed_latch_constraints as constraints
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            publication = folder/'functional.json'
            inputs = folder/'extracted-latch.json'
            inputs.write_text(json.dumps(dict(point='m02-10',netlist='selected')))
            results = [subprocess.CompletedProcess([],code) for code in
                       (constraints.RESUMABLE_DEADLINE,constraints.RESUMABLE_DEADLINE,2)]
            with patch.object(constraints,'KITS',['setup_D_rise']), patch.object(constraints,'selected',
                    return_value=({'input':'selected'},None,{})), patch.object(constraints.subprocess,'run',
                    side_effect=results) as run, self.assertRaisesRegex(ValueError,'setup_D_rise'):
                constraints.advance('m02-10',publication,inputs,folder,False)
            self.assertEqual(run.call_count,3)
            self.assertEqual(json.loads((folder/'acquisition.json').read_text())['failedArcs'],['setup_D_rise'])

    def test_constraint_timeout_gives_other_arcs_a_turn_before_resuming(self):
        import subprocess
        import m02_sample_routed_latch_constraints as constraints
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            inputs = folder/'extracted-latch.json'
            inputs.write_text(json.dumps(dict(point='m02-39',netlist='selected')))
            arcs = ['setup_D_rise','setup_D_fall']
            calls = []
            def run(cmd,**options):
                arc = cmd[4]
                calls.append(arc)
                return subprocess.CompletedProcess(cmd,constraints.RESUMABLE_DEADLINE if len(calls)==1 else 2)
            with patch.object(constraints,'KITS',arcs), patch.object(constraints,'selected',
                    return_value=({'input':'selected'},None,{})), patch.object(constraints.subprocess,'run',side_effect=run), self.assertRaises(ValueError):
                constraints.advance('m02-39',folder/'functional.json',inputs,folder,False)
            self.assertEqual(calls,[*arcs,arcs[0]])
            self.assertCountEqual(json.loads((folder/'acquisition.json').read_text())['failedArcs'],arcs)

    def test_resume_deadline_requires_owned_clean_simulator_timeout_and_progress(self):
        from m02_7t_latch_constraint import clean_deadline
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = root/'native'
            run.mkdir()
            file = run/'process.json'
            exc = TimeoutError('native run unavailable or cleanup unverified; evidence at '+str(run))
            status = dict(timedOut=True,cancelled=False,cleanupStatus='GROUP_GONE',cleanupError=None)
            file.write_text(json.dumps(status))
            self.assertTrue(clean_deadline(exc,root,0,True))
            self.assertFalse(clean_deadline(exc,root,float('inf'),True))
            self.assertFalse(clean_deadline(exc,root,0,False))
            self.assertFalse(clean_deadline(exc,root/'other',0,True))
            file.write_text(json.dumps(dict(status,cleanupStatus='UNKNOWN')))
            self.assertFalse(clean_deadline(exc,root,0,True))

    def test_measured_model_constraint_retry_preserves_attempt_and_lock(self):
        import subprocess
        import m02_sample_latch as latch
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            retry = subprocess.CalledProcessError(latch.RESUMABLE_DEADLINE, ['measure'])
            failure = subprocess.CalledProcessError(2, ['measure'])
            with patch.object(latch, 'KITS', ['setup_D_rise', 'hold_D_rise']), patch.object(
                    latch, 'run', side_effect=[retry, None, failure]) as measure:
                with self.assertRaises(subprocess.CalledProcessError) as raised:
                    latch.advance_constraints(root, root/'constraints', root/'model')
                self.assertIs(raised.exception, failure)
                first, second, third = measure.call_args_list
                self.assertEqual(first, second)
                self.assertEqual(first.args[3], 'setup_D_rise')
                self.assertEqual(len(first.kwargs['pass_fds']), 1)
                self.assertEqual(third.args[3], 'hold_D_rise')

    def test_direct_timeout_matches_current_attempt_and_coordinate(self):
        from m02_7t_latch_constraint import clean_deadline
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root/'direct'/'run-0000'
            folder.mkdir(parents=True)
            ledger = folder.parent/'runs.json'
            exc = ValueError('native process failed/timed out/cancelled; not an electrical failure')
            status = dict(cwd=str(folder), timedOut=True, cancelled=False,
                          cleanupStatus='GROUP_GONE', cleanupError=None, launchError=None)
            def check(**changes):
                record = dict(coordinateSeconds=1e-10, deck=dict(path=str(folder/'bench.cir')),
                              process=dict(status, **changes))
                ledger.write_text(json.dumps([record]))
                return clean_deadline(exc, root, 0, True, coordinate=1e-10)
            self.assertTrue(check())
            self.assertFalse(check(cancelled=True))
            self.assertFalse(check(timedOut=False))
            self.assertFalse(check(cleanupStatus='UNKNOWN'))
            self.assertFalse(check(cwd=str(root)))
            self.assertTrue(check())
            self.assertFalse(clean_deadline(exc, root, 0, True, coordinate=2e-10))
            self.assertFalse(clean_deadline(exc, root, 0, False, coordinate=1e-10))
            self.assertFalse(clean_deadline(exc, root, float('inf'), True, coordinate=1e-10))

    def test_folded_constraints_reject_a_foreign_extraction_before_dispatch(self):
        import m02_sample_routed_latch_constraints as constraints
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            foreign=root/'another-extraction.json'
            foreign.write_text(json.dumps(dict(point='m02-47',netlist={'sha256':'same'})))
            with patch.object(constraints,'selected',return_value=({'input':{'sha256':'same'}},None,{})), patch.object(
                    constraints.subprocess,'run') as run, self.assertRaisesRegex(ValueError,'Foreign folded'):
                constraints.advance('m02-47',root/'functional.json',foreign,root,True)
            run.assert_not_called()

    def test_folded_latch_publish_assembles_its_own_coordinate_first(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            point='m02-47'
            row=dict(workflow='requires-physical-source',latchPhysicalStage='latch-access-route',
                     variables=dict(pin_offset_phase=1,cell_height_tracks=7,tx_arrangement='fold'))
            args=['campaign',tmp,'--point',point,'--through','latch-publish','--execute']
            with patch.object(sys,'argv',args), patch.object(workflow,'index',return_value={point:row}), patch.object(
                    workflow.subprocess,'run') as run, patch('builtins.print'):
                workflow.main()
            assembly,publish=[call.args[0] for call in run.call_args_list]
            self.assertEqual(assembly[2:],[tmp,'--point',point,'--through','latch-assemble','--execute'])
            self.assertEqual(publish[2:],[tmp,point,'LATCH_N'])

    def test_folded_assembly_passes_charge_timeout_only_to_missing_acquisition(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            point='m02-12'
            row=dict(workflow='requires-physical-source',latchPhysicalStage='latch-access-route')
            budget=['--capacitance-timeout-seconds','90']
            with patch.object(workflow,'index',return_value={point:row}),patch('builtins.print') as output:
                for stage in ('latch-publish','latch-assemble'):
                    with patch.object(sys,'argv',['campaign',tmp,'--point',point,'--through',stage,*budget]):
                        workflow.main()
                    plan=json.loads(output.call_args.args[0])
                    timed=[cmd for cmd in plan['prerequisites'] if budget[0] in cmd]
                    target='latch-assemble' if stage=='latch-publish' else 'latch-charge-acquire'
                    self.assertEqual(len(timed),1)
                    self.assertEqual(timed[0][-4:],[target,'--execute',*budget])
                    self.assertNotIn(budget[0],plan['command'])

    def test_folded_assembly_continues_independent_measurements_after_failure(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            point = 'm02-12'
            row = dict(workflow='requires-physical-source', latchPhysicalStage='latch-access-route')
            args = ['campaign',tmp,'--point',point,'--through','latch-assemble','--execute']
            stages = []
            def measure(argv, check):
                self.assertTrue(check)
                stage = argv[argv.index('--through') + 1]
                stages.append(stage)
                if stage in ('latch-access-leakage','latch-constraints'):
                    raise workflow.subprocess.CalledProcessError(1, argv)
            with patch.object(sys,'argv',args), patch.object(workflow,'index',return_value={point:row}), patch.object(
                    workflow.subprocess,'run',side_effect=measure), patch('builtins.print'), patch('sys.stderr.write') as errors:
                with self.assertRaises(SystemExit) as ended:
                    workflow.main()
                self.assertEqual(ended.exception.code,1)
                self.assertEqual(stages,['latch-access-timing','latch-access-leakage','latch-charge-acquire','latch-constraints'])
                message = errors.call_args.args[0]
                for stage in ('latch-access-leakage','latch-constraints'):
                    self.assertIn(stage,message)
                self.assertNotIn('latch-charge-acquire',message)

    def test_available_assembly_reports_missing_charge_without_waiting_for_acquisition(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            point='m02-10'
            row=dict(workflow='requires-physical-source',latchPhysicalStage='latch-access-route')
            worker=workflow.command(Path(tmp)/'sampled-cell-identities.json',point,row,'latch-assemble',None)
            folder=Path(worker[-1])
            for name in ('timing/timing-domain.json','leakage/receipt.json'):
                path=folder/name
                path.parent.mkdir(parents=True)
                path.write_text('{}')
            args=['campaign',tmp,'--point',point,'--through','latch-assemble','--assemble-available','--execute']
            with patch.object(sys,'argv',args), patch.object(workflow,'index',return_value={point:row}), patch(
                    'builtins.print') as output, patch.object(workflow.subprocess,'run') as run:
                with self.assertRaises(SystemExit) as stopped:
                    workflow.main()
                self.assertEqual(stopped.exception.code,2)
                self.assertEqual(json.loads(output.call_args.args[0])['pendingInputs'],['charge/acquisition-readback.json'])
                run.assert_not_called()
                charge=folder/'charge/acquisition-readback.json'
                charge.parent.mkdir()
                charge.write_text('{}')
                workflow.main()
                run.assert_called_once_with(worker,check=True)

    def test_folded_assembly_overlaps_archived_acquisitions_and_reports_failure(self):
        import sys
        from threading import Barrier
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            point = 'm02-10'
            row = dict(workflow='requires-physical-source', latchPhysicalStage='latch-access-route')
            design = Path(tmp)/'sampled-cell-identities.json'
            folder = Path(workflow.command(design,point,row,'latch-assemble',None)[-1])
            for name in ('functional.json','extracted-latch.json','timing/timing-domain.json','leakage/receipt.json'):
                path = folder/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text('{}')
            barrier = Barrier(2)
            finished = []
            def measure(argv, check):
                stage = argv[argv.index('--through')+1]
                barrier.wait(timeout=5)
                if stage == 'latch-charge-acquire':
                    raise workflow.subprocess.CalledProcessError(7,argv)
                finished.append(stage)
            args = ['campaign',tmp,'--point',point,'--through','latch-assemble','--execute']
            with patch.object(sys,'argv',args), patch.object(workflow,'index',return_value={point:row}), patch.object(
                    workflow.subprocess,'run',side_effect=measure), patch('builtins.print'), patch('sys.stderr.write') as errors:
                with self.assertRaises(SystemExit) as stopped:
                    workflow.main()
                self.assertEqual(stopped.exception.code,1)
                self.assertIn('"latch-charge-acquire": 7',errors.call_args.args[0])
                self.assertEqual(finished,['latch-constraints'])

    def test_folded_charge_starts_while_timing_is_still_running(self):
        from threading import Event
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            for name in ('functional.json','extracted-latch.json'):
                (folder/name).touch()
            stages=['latch-access-timing','latch-access-leakage','latch-charge-acquire','latch-constraints']
            charge_started=Event()
            timing_finished=Event()
            def measure(command,check):
                stage=command[-1]
                if stage==stages[0]:
                    self.assertTrue(charge_started.wait(5))
                    timing_finished.set()
                if stage==stages[1]:
                    self.assertTrue(timing_finished.is_set())
                if stage==stages[2]:
                    charge_started.set()
                if stage==stages[3]:
                    raise workflow.subprocess.CalledProcessError(7,command)
            with patch.object(workflow.subprocess,'run',side_effect=measure):
                failed=workflow.run_folded_latch_measurements(folder,[['--through',s] for s in stages])
            self.assertEqual(failed,{'latch-constraints':7})

    def test_dual_latch_prepared_constraints_skip_busy_leakage_preparation(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            point = 'm02-46'
            row = dict(workflow='dual-routed',variables=dict(cell_height_tracks=9,tx_arrangement='fold',
                                                             pin_access_count=2,pin_offset_phase=1))
            design = Path(tmp)/'sampled-cell-identities.json'
            worker = workflow.command(design,point,row,'latch-constraints',None)
            handoff = Path(worker[-2])
            handoff.parent.mkdir(parents=True)
            handoff.write_text('{}')
            for execute in (False,True):
                args = ['campaign',tmp,'--point',point,'--through','latch-constraints']
                if execute:
                    args.append('--execute')
                with patch.object(sys,'argv',args), patch.object(workflow,'index',return_value={point:row}), patch(
                        'builtins.print') as output, patch.object(workflow.subprocess,'run') as run:
                    workflow.main()
                    plan = json.loads(output.call_args.args[0])
                    self.assertEqual(plan['preparedConstraintInputs'],workflow.ref(handoff))
                    self.assertEqual(plan['prerequisites'],[])
                    if execute:
                        run.assert_called_once_with(worker,check=True)
                    else:
                        run.assert_not_called()

    def test_dual_latch_acquisition_can_overlap_constraints(self):
        import threading
        import m02_campaign_workflow as workflow
        started = threading.Event()
        constraints = threading.Event()
        commands = {s: [s] for s in ('latch-charge-acquire','latch-leakage','latch-charge','latch-constraints')}

        def execute(argv, check):
            if argv == commands['latch-charge-acquire']:
                started.set()
                self.assertTrue(constraints.wait(3))
            elif argv == commands['latch-constraints']:
                self.assertTrue(started.wait(3))
                constraints.set()

        with patch.object(workflow.subprocess,'run',side_effect=execute):
            self.assertEqual(workflow.run_dual_latch_measurements(commands), {})

    def test_dual_latch_failure_preserves_independent_constraint_measurements(self):
        import subprocess
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            point = 'm02-46'
            row = dict(workflow='dual-routed',variables={'pin_offset_phase':1})
            def command(design, point, row, target, runtime):
                return [sys.executable,target]
            for failed in ('latch-charge-acquire','latch-leakage','latch-charge'):
                steps = []
                def execute(argv, **kwargs):
                    steps.append(argv[1:])
                    if argv[1:] == [failed]:
                        raise subprocess.CalledProcessError(1,argv)
                with self.subTest(failed=failed), patch.object(workflow,'index',return_value={point:row}), patch.object(
                        workflow,'command',command), patch.object(workflow.subprocess,'run',side_effect=execute), patch(
                        'builtins.print'), patch.object(sys,'argv',['campaign',tmp,'--point',point,'--through','latch-publish','--execute']):
                    with self.assertRaises(SystemExit) as stopped:
                        workflow.main()
                    self.assertEqual(stopped.exception.code,1)
                    self.assertIn(['latch-leakage'],steps)
                    self.assertIn(['latch-constraints'],steps)
                    self.assertEqual(['latch-charge'] in steps,failed=='latch-charge')
                    self.assertEqual(['latch-leakage','--prepare-only'] in steps,failed=='latch-leakage')

    def test_dual_library_charge_timeout_reaches_only_charge_acquisition(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            point = 'm02-06'
            row = dict(workflow='dual-routed', publishedCells={name: {} for name in workflow.LIBRARY_CELLS - {'LATCH_N'}})
            budget = ['--capacitance-timeout-seconds','90']
            def command(design, point, row, target, runtime):
                return [sys.executable,target]
            with patch.object(workflow,'index',return_value={point:row}), patch.object(workflow,'command',command), patch(
                    'builtins.print') as output, patch.object(workflow.subprocess,'run') as run:
                for stage in ('library','cells','latch-publish'):
                    args = ['campaign',tmp,'--point',point,'--through',stage,*budget]
                    if stage == 'latch-publish':
                        args.append('--execute')
                    with patch.object(sys,'argv',args):
                        workflow.main()
                    if stage == 'library':
                        plan = json.loads(output.call_args.args[0])
                        self.assertEqual(plan['prerequisites'][0][-2:],budget)
                        self.assertNotIn(budget[0],plan['command'])
                    if stage == 'cells':
                        self.assertEqual(json.loads(output.call_args.args[0])['commands']['LATCH_N'][-2:],budget)
                timed = [call.args[0] for call in run.call_args_list if budget[0] in call.args[0]]
                self.assertEqual(timed,[[sys.executable,'latch-charge-acquire',*budget]])

    def test_folded_charge_prepares_only_its_own_function_and_forwards_timeout(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            for phase,point in [(0,'m02-25'),(1,'m02-47')]:
                row = dict(workflow='requires-physical-source',latchPhysicalStage='latch-access-route',
                           variables=dict(pin_offset_phase=phase,cell_height_tracks=7,tx_arrangement='fold'))
                args=['campaign',tmp,'--point',point,'--through','latch-charge-acquire',
                      '--capacitance-timeout-seconds','90','--execute']
                with self.subTest(point=point), patch.object(sys,'argv',args), patch.object(
                        workflow,'index',return_value={point:row}), patch.object(
                        workflow.subprocess,'run') as run, patch('builtins.print'):
                    workflow.main()
                    function,charge = [call.args[0] for call in run.call_args_list]
                    self.assertEqual(function[-4:],[point,'--cell','LATCH_N','--check-function'])
                    folder=Path(tmp)/'folded-7t-latch-access-v1'/point/'electrical'/point
                    self.assertEqual(charge[2:],[point,str(folder/'functional.json'),str(folder/'charge'),
                                                 '--capacitance-timeout-seconds','90'])

    def test_single_contact_constraint_resume_uses_the_points_own_handoff(self):
        from m02_campaign_workflow import command
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root/'sample'
            row = dict(workflow='routed',directory=str(folder))
            def plan():
                return command(root/'design.json','m02-17',row,'latch-constraints',None)
            self.assertEqual(plan()[2:],['m02-17',str(folder),'--latch-through','constraints'])
            inputs = folder/'latch-leakage/prepared.json'
            inputs.parent.mkdir(parents=True)
            inputs.touch()
            resumed = plan()
            self.assertEqual(Path(resumed[1]).name,'m02_sample_routed_latch_constraints.py')
            self.assertEqual(resumed[2:],['m02-17',str(folder/'dff-publications.json'),
                                         str(inputs),str(folder/'latch-constraints')])

    def test_single_contact_latch_uses_its_published_measurement_directory(self):
        import sys
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)/'m02-17-routed-sequential-v1'
            row=dict(workflow='routed',directory=str(folder),variables=dict(pin_offset_phase=1))
            for flags in (['--read-charge-progress'],['--read-charge-progress','--include-energy'],['--execute']):
                argv=['campaign',tmp,'--point','m02-17','--through','latch-charge-acquire',*flags]
                with patch.object(sys,'argv',argv), patch.object(workflow,'index',return_value={'m02-17':row}), patch.object(
                        workflow.subprocess,'run') as run, patch('builtins.print'):
                    workflow.main()
                    cmd=run.call_args.args[0]
                    self.assertEqual(run.call_count,1)
                    self.assertEqual(cmd[2:5],['m02-17',str(folder/'dff-publications.json'),str(folder/'latch-charge')])
                    self.assertEqual('--read-progress' in cmd,'--read-charge-progress' in flags)
                    self.assertEqual('--include-energy' in cmd,'--include-energy' in flags)

    def test_diagnostic_reuses_failed_sample_without_running_publication(self):
        import m02_campaign_workflow as workflow
        import sys
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            failure=root/'failure.json'
            failure.write_text('{}')
            row=dict(workflow='requires-physical-source', variables=dict(
                cell_height_tracks=9, tx_arrangement='fold', pin_access_count=2, pin_offset_phase=1))
            args=['campaign',tmp,'--point','m02-30','--through','latch-leakage',
                  '--diagnose-latch-step',str(failure),'--execute']
            with patch.object(sys,'argv',args), patch.object(workflow,'index',return_value={'m02-30':row}), \
                    patch.object(workflow.subprocess,'run') as run, patch('builtins.print'):
                workflow.main()
            run.assert_called_once()
            argv=run.call_args.args[0]
            self.assertEqual(Path(argv[1]).name,'m02_sample_routed_latch_leakage.py')
            self.assertEqual(argv[-2:],['--diagnose-step',str(failure)])

    def test_static_domain_retains_failed_windows_and_continues_after_timeout(self):
        import m02_sample_routed_latch_leakage as leakage
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'measurements').mkdir()
            leakage.save(root/'measurements/inputs.json',{})
            states=leakage.STATES
            def acquire(out,state,plan,*,folded):
                self.assertEqual(folded, folded_case)
                if state==states[1]:
                    raise leakage.subprocess.TimeoutExpired(['simulator'],300)
                difference={states[0]:.051,states[2]:None}.get(state,.05)
                leakage.save(out/f'{state}-state-readback.json',
                             dict(relativeDifferences={'direct-80':[difference,.01]}))
            for folded_case in (False, True):
                with patch.object(leakage,'acquire_state',side_effect=acquire), patch.object(leakage,'compare_quiet_sampling') as compare:
                    with self.assertRaisesRegex(ValueError,states[1]):
                        leakage.acquire_states(root,{},folded=folded_case)
                saved=leakage.read(root/'state-domain-readback.json')
                self.assertEqual([call.args[1] for call in compare.call_args_list],[states[0],states[2]])
                self.assertEqual(saved['rejected'],[states[0],states[2]])
                self.assertEqual(set(saved['acquisitionErrors']),{states[1]})
                self.assertEqual(set(saved['readbacks']),set(states)-{states[1]})
                self.assertFalse(saved['eligibleForFlow'])

    def test_failed_leakage_worker_cleans_its_native_child(self):
        import os
        import subprocess
        import sys
        import time
        from m02_sample_routed_latch_leakage import run_acquisition
        with TemporaryDirectory() as directory:
            log=Path(directory)/'worker.log'
            code=("import subprocess,sys; child=subprocess.Popen(['sleep','30']); "
                  "print(child.pid,flush=True); sys.exit(17)")
            with self.assertRaises(subprocess.CalledProcessError) as error:
                run_acquisition([sys.executable,'-c',code],log)
            self.assertEqual(error.exception.returncode,17)
            pid=int(log.read_text())
            stat=Path(f'/proc/{pid}/stat')
            for _ in range(100):
                try:
                    state=stat.read_text().split()[2]
                except (FileNotFoundError, ProcessLookupError):
                    break
                if state=='Z':
                    break
                time.sleep(.01)
            else:
                os.kill(pid,9)
                self.fail('Native child survived failed acquisition')

    def test_live_router_starts_fresh_after_antenna_repair(self):
        from m02_finish_replayed_pair import routing_progress
        start='[INFO DRT-0165] Start pin access.\n'
        with TemporaryDirectory() as tmp:
            log=Path(tmp)/'run.log'
            log.write_text(start+'[INFO DRT-0195] Start 6th stubborn tiles iteration.\n'
                           +'[INFO DRT-0199]   Number of violations = 0.\n')
            with log.open('a') as stream:
                stream.write('[INFO DRT-0166] Complete pin access.\n'
                             '[INFO DRT-0267] cpu time = 01:19:56, elapsed time = 00:20:24, memory = 918 (MB)\n'
                             '[INFO DRT-0267] cpu time = 00:35:00, elapsed time = 00:10:00, memory = 940 (MB)\n'
                             'Took 21041 seconds: pin_access -via_in_pin_bottom_layer met2\n'
                             'Took 8 seconds: other_command\n')
            first=routing_progress(log,current_pass=True)
            self.assertEqual(first['nativePinAccessElapsedSeconds'],1224)
            self.assertEqual(first['pinAccessSeconds'],21041)
            self.assertEqual(first['optimization']['kind'],'stubborn tiles')
            self.assertEqual(first['lastCompletedIteration'],dict(iteration=6,violations=0))
            with log.open('a') as stream:
                stream.write('[INFO GRT-0012] Found 32 antenna violations.\n'
                             '[INFO GRT-0015] Inserted 43 diodes.\n'+start)
            second=routing_progress(log,current_pass=True)
            self.assertEqual(second['lastAntennaCheck'],dict(afterRoutingPass=1,violations=32,insertedDiodes=43))
            self.assertEqual(second['routingPass'],2)
            self.assertNotIn('nativePinAccessElapsedSeconds',second)
            self.assertNotIn('pinAccessSeconds',second)
            self.assertNotIn('lastCompletedIteration',second)
            self.assertNotIn('optimization',second)
            self.assertNotIn('routingPass',routing_progress(log))

    def test_collection_follows_real_stages_and_preserves_worker_error(self):
        import m02_campaign_workflow as workflow
        directory=Path('sample-campaign')
        with patch.object(workflow,'refresh_results') as refresh:
            with patch.dict(workflow.os.environ,M02_PARENT_COLLECTS_RESULTS='1'):
                with workflow.collect_after_stage(directory,True):
                    pass
                with self.assertRaises(RuntimeError), workflow.collect_after_stage(directory,True):
                    raise RuntimeError('child failed')
                refresh.assert_not_called()
            with workflow.collect_after_stage(directory,False):
                pass
            refresh.assert_not_called()
            with workflow.collect_after_stage(directory,True):
                refresh.assert_not_called()
            refresh.assert_called_once_with(directory)
            refresh.reset_mock()
            with self.assertRaisesRegex(RuntimeError,'routing failed'), workflow.collect_after_stage(directory,True):
                raise RuntimeError('routing failed')
            refresh.assert_called_once_with(directory)
            refresh.side_effect=ValueError('invalid metrics')
            with patch('sys.stderr'), self.assertRaisesRegex(RuntimeError,'routing failed'), workflow.collect_after_stage(directory,True):
                raise RuntimeError('routing failed')
            with self.assertRaisesRegex(ValueError,'invalid metrics'), workflow.collect_after_stage(directory,True):
                pass

    def test_campaign_entry_refreshes_library_floorplan_and_ibex(self):
        import m02_campaign_workflow as workflow
        from contextlib import redirect_stdout
        from io import StringIO
        with TemporaryDirectory() as tmp:
            directory=Path(tmp).resolve()
            rows={'m02-09':{'workflow':'baseline'}}
            with patch.object(workflow,'index',return_value=rows), patch.object(workflow,'command',return_value=['worker']), \
                    patch.object(workflow.subprocess,'run') as run, patch.object(workflow,'refresh_results') as refresh, \
                    redirect_stdout(StringIO()):
                for stage in ('library','floorplan','ibex'):
                    argv=['campaign',tmp,'--point','m02-09','--through',stage]
                    with patch.object(workflow.sys,'argv',argv):
                        workflow.main()
                    run.assert_not_called()
                    refresh.assert_not_called()
                    with patch.object(workflow.sys,'argv',argv+['--execute']):
                        workflow.main()
                    run.assert_called_once_with(['worker'],check=True)
                    refresh.assert_called_once_with(directory)
                    run.reset_mock()
                    refresh.reset_mock()
                run.side_effect=workflow.subprocess.CalledProcessError(1,['worker'])
                with patch.object(workflow.sys,'argv',argv+['--execute']), self.assertRaises(workflow.subprocess.CalledProcessError):
                    workflow.main()
                refresh.assert_called_once_with(directory)

    def test_refresh_uses_fresh_interpreter_and_standalone_command_publishes(self):
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp, patch.object(workflow.subprocess,'run') as run:
            directory=Path(tmp).resolve()
            workflow.refresh_results(directory)
            argv=[workflow.sys.executable,str(Path(workflow.__file__).resolve()),str(directory),'--refresh-results']
            run.assert_called_once_with(argv,check=True)
            with patch.object(workflow.sys,'argv',argv[1:]), patch.object(workflow,'publish_results') as publish:
                workflow.main()
                publish.assert_called_once_with(directory)
            self.assertEqual(run.call_count,1)

    def test_refresh_coalesces_only_requests_preceding_inventory(self):
        import fcntl
        from concurrent.futures import ThreadPoolExecutor
        from queue import Queue
        from threading import Event
        import m02_campaign_workflow as workflow
        arrived, started, proceed = Queue(), Event(), Event()
        flock = fcntl.flock
        def observed_lock(file, mode):
            arrived.put(True)
            return flock(file, mode)
        scans = []
        def inventory(design, directory, *, finalize_recoveries):
            scans.append(len(scans)+1)
            if len(scans)==1:
                started.set()
                self.assertTrue(proceed.wait(5))
            design['results']=dict(constructedLibraryPoints=[],verifiedPairs=0,expectedPairs=144)
        with TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=3) as pool:
            folder=Path(tmp)
            with (folder/'collection.lock').open('a') as gate:
                flock(gate,fcntl.LOCK_EX)
                with patch.object(workflow.fcntl,'flock',observed_lock), patch.object(workflow,'collect_campaign',inventory):
                    first=pool.submit(workflow.publish_results,folder)
                    second=pool.submit(workflow.publish_results,folder)
                    try:
                        for _ in range(2):
                            arrived.get(timeout=5)
                    finally:
                        flock(gate,fcntl.LOCK_UN)
                    try:
                        self.assertTrue(started.wait(5))
                        third=pool.submit(workflow.publish_results,folder)
                        arrived.get(timeout=5)
                    finally:
                        proceed.set()
                    for job in (first,second,third):
                        job.result(timeout=5)
            self.assertEqual(scans,[1,2])
            self.assertFalse(list(folder.glob('.m02-refresh-request-*')))

    def test_campaign_refresh_preserves_previous_report_on_invalid_metric(self):
        import m02_campaign_workflow as workflow
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            report=root/'admitted-pair-collection.json'
            report.write_text('previous')
            def bad_metric(design,directory,*,finalize_recoveries):
                self.assertTrue(finalize_recoveries)
                design['results']={'invalid':float('nan')}
            with patch.object(workflow,'collect_campaign',bad_metric), self.assertRaises(ValueError):
                workflow.publish_results(root)
            self.assertEqual(report.read_text(),'previous')
            self.assertEqual({p.name for p in root.iterdir()},{report.name,'collection.lock'})

    def test_campaign_discovers_only_point_level_measurements(self):
        from m02_architecture_doe import campaign_measurements
        with TemporaryDirectory() as tmp:
            campaign = Path(tmp)
            for name in ('point-b', 'point-a', 'point-b/replay', 'partial/attempt'):
                directory = campaign/name
                directory.mkdir(parents=True)
                (directory/'measurement.json').write_text('{}')
            self.assertEqual(campaign_measurements(campaign), [campaign/'point-a', campaign/'point-b'])
            with self.assertRaisesRegex(ValueError, "does not exist"):
                campaign_measurements(campaign/'unknown')

    def test_recovered_library_discovery_without_prior_admission(self):
        from m02_architecture_doe import collected_campaign_roots
        for replacement in ('library-inv-solver-60s', 'library-interdigit-archived-pex'):
            with self.subTest(replacement=replacement), TemporaryDirectory() as tmp:
                campaign = Path(tmp)
                sample = campaign/'sample'
                archived = sample/'library-latch-archived-v1'
                recovered = sample/replacement
                for directory in (archived, recovered):
                    directory.mkdir(parents=True)
                (archived/'latch-admission.json').write_text('{}')
                self.assertEqual(collected_campaign_roots(campaign), [archived])
                (recovered/'latch-admission.json').write_text('{}')
                self.assertEqual(collected_campaign_roots(campaign), [recovered])
                (archived/'latch-admission.json').unlink()
                self.assertEqual(collected_campaign_roots(campaign), [recovered])

    def test_route_hook_callback_state_survives_orfs_procedure(self):
        from subprocess import run
        from m02_sampled_routing_recovery import combined_route_hooks, recovery_path

        placement = Path(__file__).with_name('m02_route_free_sites.tcl').resolve()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            capacity = root/'capacity hook.tcl'
            capacity.write_text('')
            wrapper = root/'route hooks.tcl'
            for scoped in (False, True):
                with self.subTest(scoped=scoped):
                    wrapper.write_text(combined_route_hooks(capacity, placement, global_placement=scoped))
                    code = f"""
                        proc detailed_placement {{args}} {{}}
                        proc load_step {{path}} {{source $path}}
                        load_step {{{wrapper}}}
                        puts [list [info exists ::m02_site_pass] [info exists ::m02_site_worker]]
                    """
                    result = run(['tclsh'],input=code,text=True,capture_output=True,check=True)
                    self.assertEqual(result.stderr, '')
                    self.assertEqual(result.stdout.splitlines()[-1], '1 1' if scoped else '0 0')
            self.assertNotEqual(recovery_path(root,4,True,True,True),
                                recovery_path(root,4,True,True,'global-source'))

    def test_incremental_placement_markers_belong_to_separate_repairs(self):
        from m02_sampled_routing_recovery import placement_checkpoints
        legal = 'M02_INCREMENTAL_ROUTE_PLACEMENT_LEGAL'
        end = 'global_route -end_incremental -congestion_report_file out.rpt'
        first = ['repair_design -verbose', 'detailed_placement']
        second = ['Repair setup and hold violations...', 'detailed_placement']
        self.assertEqual(placement_checkpoints(first), {'design':'started'})
        self.assertEqual(placement_checkpoints(first+[legal,end]+second+[legal,end]),
                         {'design':'verified','timing':'verified'})
        with self.assertRaisesRegex(ValueError,'without verified design'):
            placement_checkpoints(first+[end]+second+[legal,legal,end])

    def test_free_site_moves_must_belong_to_each_repair(self):
        from m02_sampled_routing_recovery import placement_checkpoints
        start = ['repair_design -verbose','detailed_placement']
        moves = 'M02_ROUTE_SITE_MOVES 7082'
        end = ['M02_INCREMENTAL_ROUTE_PLACEMENT_LEGAL','global_route -end_incremental -congestion_report_file out']
        timing = ['Repair setup and hold violations...','detailed_placement']
        self.assertEqual(placement_checkpoints(start+[moves]+end+timing+['M02_ROUTE_SITE_MOVES native']+end,True),
                         {'design':'verified','timing':'verified'})
        for invalid in (start+end, start+[moves,moves]+end, start+[moves]+end+timing+end):
            with self.assertRaises(ValueError):
                placement_checkpoints(invalid,True)

    def test_finish_status_tracks_make_through_last_gds_target(self):
        import subprocess
        from m02_sampled_routing_recovery import STAGES, latest_recovery_attempt
        with TemporaryDirectory() as tmp:
            branch = Path(tmp)/'research'
            attempt = branch/'finish-attempt-1'
            attempt.mkdir(parents=True)
            targets = list(STAGES[-1][1])
            makefile = attempt/'Makefile'
            makefile.write_text(' '.join(targets[:-1])+':\n\t@:\n'+targets[-1]+':\n\t@read release\n')
            base = ['/usr/bin/make','-f',str(makefile)]
            config = dict(command=base+['WORK_HOME='+str(branch/'work'),'do-5_1_grt'])
            cmd = base+['WORK_HOME='+str(attempt/'work')]+targets
            log = attempt/'run.log'
            with log.open('w') as output, subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=output) as worker:
                try:
                    state = latest_recovery_attempt(branch,'finish',config)
                    self.assertEqual((state['status'],state['worker']['pid']),('running',worker.pid))
                    other = dict(command=base+['GRT_SEED=2']+config['command'][-2:])
                    self.assertEqual(latest_recovery_attempt(branch,'finish',other)['status'],'attempt-recorded')
                    log.rename(attempt/'original.log')
                    log.touch()
                    self.assertEqual(latest_recovery_attempt(branch,'finish',config)['status'],'attempt-recorded')
                finally:
                    worker.communicate(b'done\n',timeout=5)
                self.assertEqual(worker.returncode,0)
            self.assertEqual(latest_recovery_attempt(branch,'finish',config)['status'],'attempt-recorded')

    def test_live_route_worker_identifies_native_stage_and_attempt(self):
        from m02_sampled_routing_recovery import live_route_worker
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            branch = root/'research'
            attempt = branch/'attempt-1'
            exe = root/'openroad'
            exe.touch()
            config = dict(effective=dict(OPENROAD_EXE=[str(exe)],NUM_CORES=['4'],
                                         RESULTS_DIR=[str(branch/'work/results/variant')]))
            pid = root/'91'
            pid.mkdir()
            (pid/'exe').symlink_to(exe)
            target = str(attempt/'work/logs/variant/5_1_grt.json')
            argv = [str(exe),'-threads','4','/flow/global_route.tcl','-metrics',target]
            def observe(args):
                (pid/'cmdline').write_bytes(chr(0).join(args).encode())
                return live_route_worker(branch,attempt,'global-route',config,root)
            import os
            def stat(state, user, system):
                fields = [state]+['0']*18+['501']
                fields[11:13] = [str(user),str(system)]
                (pid/'stat').write_text('91 (route) worker) '+' '.join(fields))
            stat('R',30,2)
            worker = dict(pid=91,metricsTarget=target,processState='R',startTicks=501,
                          cpuTicks=32,ticksPerSecond=os.sysconf('SC_CLK_TCK'))
            self.assertEqual(observe(argv),worker)
            stat('Z',30,2)
            self.assertIsNone(observe(argv))
            stat('S',31,3)
            worker.update(processState='S',cpuTicks=34)
            self.assertEqual(observe(argv),worker)
            self.assertIsNone(observe(argv[:-1]+[target.replace('attempt-1','attempt-2')]))
            self.assertIsNone(observe([arg if arg!='4' else '1' for arg in argv]))
            self.assertIsNone(observe([arg.replace('global_route','cts') for arg in argv]))
            from m02_sampled_routing_recovery import find_router
            observe(argv)
            fd = root/'90/fd'
            fd.mkdir(parents=True)
            log = root/'grt-1.log'
            log.touch()
            other = root/'grt-2.log'
            other.touch()
            (fd/'1').symlink_to(log)
            (pid/'status').write_text('PPid:\t90\n')
            def baseline(logfile):
                return find_router(exe,'4','global_route.tcl',Path(target),root,logfile)
            self.assertEqual(baseline(log),worker)
            self.assertIsNone(baseline(other))
            (fd/'1').unlink()
            self.assertIsNone(baseline(log))
            (pid/'exe').unlink()
            self.assertIsNone(observe(argv))

    def test_post_repair_legalization_table(self):
        from m02_sampled_routing_recovery import design_repair_progress
        prefix = ['[INFO GRT-0014] Routed nets: 482', 'repair_design -verbose',
                  'detailed_placement', 'Iteration | Violations | Cells | Sites', '------']
        lines = prefix+['0 | 25 | 5 | 18','10 | 31 | 4 | 22','20 | 12 | 2 | 8']
        result = design_repair_progress(lines+['Repair setup and hold violations...', '30 | 1 | 1 | 1'])
        self.assertEqual(result['stage'],'timing-repair-started')
        self.assertEqual(result['legalization']['initial']['illegalCells'],5)
        self.assertEqual(result['legalization']['latest'],dict(iteration=20,violations=12,illegalCells=2,illegalSites=8))
        phase = lines+['Negotiation phase 2: isolation point active, 1000 iterations.']
        self.assertEqual(design_repair_progress(phase+['30 | 7 | 1 | 6'])['legalization']['latest']['illegalCells'],1)
        sampled = design_repair_progress(phase+['30 | 16 | 3 | 11'])['legalization']
        self.assertEqual(sampled['latestPhase'],2)
        self.assertEqual(sampled['bestPlacement'],result['legalization']['latest'])
        self.assertEqual(sampled['latest']['illegalCells'],3)
        with self.assertRaisesRegex(ValueError,'negotiation phase'):
            design_repair_progress(phase+['Negotiation phase 2: isolation point active, 1000 iterations.'])
        with self.assertRaisesRegex(ValueError,'iteration order'):
            design_repair_progress(phase+['10 | 7 | 1 | 6'])
        with self.assertRaisesRegex(ValueError,'iteration order'):
            design_repair_progress(lines+['10 | 11 | 2 | 7'])
        self.assertNotIn('legalization', design_repair_progress(prefix[:3]+['0 | 25 | 5 | 18']))

    def test_post_timing_repair_stages_keep_electrical_counts_separate(self):
        from m02_sampled_routing_recovery import design_repair_progress
        lines = ['[INFO GRT-0014] Routed nets: 12','repair_design -verbose',
                 '[INFO RSZ-0038] Inserted 3 buffers in 2 nets.', 'Repair setup and hold violations...',
                 '[INFO RSZ-0038] Inserted 8 buffers in 5 nets.', 'detailed_placement',
                 'global_route -end_incremental -congestion_report_file /tmp/congestion_post_repair_timing.rpt']
        self.assertEqual(design_repair_progress(lines)['stage'],'rerouting-after-timing-repair')
        result = design_repair_progress(lines+['Repair antennas...', '[INFO GRT-0012] Found 4 antenna violations.',
            '[INFO GRT-0012] Found 0 antenna violations.','Estimate parasitics...',
            'Report metrics stage 5, global route...'])
        self.assertEqual(result['insertedBuffers'],3)
        self.assertEqual(result['antennaViolationCounts'],[4,0])
        self.assertEqual(result['stage'],'reporting-global-route')

    def test_native_recovery_holds_branch_after_launcher_exit(self):
        import fcntl
        import os
        import subprocess
        import sys
        import time
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            (root/'research').mkdir()
            (root/'official').mkdir()
            (root/'Makefile').write_text('all:\n\t@touch ready; timeout 10 cat gate >/dev/null\n')
            os.mkfifo(root/'gate')
            runner = """
import os, sys
from pathlib import Path
from m02_finish_replayed_pair import branch_lock
from m02_ibex_finish_from_floorplan import run_stage
root = Path(sys.argv[1])
with branch_lock(root, 'research') as locks:
    run_stage(['make','-C',str(root)],os.environ,root/'run.log',15,pass_fds=locks)
"""
            launcher = subprocess.Popen([sys.executable,'-c',runner,str(root)],cwd=Path(__file__).parent)
            try:
                deadline = time.monotonic()+5
                while not (root/'ready').exists():
                    self.assertIsNone(launcher.poll())
                    self.assertLess(time.monotonic(),deadline)
                    time.sleep(.02)
                launcher.kill()
                launcher.wait(timeout=5)
                for filename in ['finish.lock','research/finish.lock']:
                    with (root/filename).open('a') as lock, self.assertRaises(BlockingIOError):
                        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                from m02_finish_replayed_pair import branch_lock
                with branch_lock(root,'official'):
                    pass
                with (root/'gate').open('w') as gate:
                    gate.write('finish')
                with (root/'finish.lock').open('a') as lock:
                    deadline = time.monotonic()+5
                    while True:
                        try:
                            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                            break
                        except BlockingIOError:
                            self.assertLess(time.monotonic(),deadline)
                            time.sleep(.02)
            finally:
                if launcher.poll() is None:
                    launcher.kill()
                    launcher.wait()

    def test_finish_handoff_does_not_retry_an_unpublished_route(self):
        import subprocess
        import m02_sampled_routing_recovery as routing
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'research').mkdir()
            with patch.object(routing,'run_routing') as route, patch.object(routing,'finish_recovery') as finish:
                with self.assertRaisesRegex(subprocess.SubprocessError,'without a verified receipt'):
                    routing.run_branches(root,root,{'branches':{'research':{}}},'research','finish',30,after_detail=True)
                route.assert_not_called()
                finish.assert_not_called()
            with patch.object(routing,'await_detail_receipts',return_value=['global','detail']), patch.object(
                    routing,'detailed_route') as detail, patch.object(routing,'finish_recovery') as finish:
                routing.run_branches(root,root,{'branches':{'research':{}}},'research','finish',30,after_detail=True)
                detail.assert_not_called()
                finish.assert_called_once_with(root,'research',30,'global','detail')

    def test_finish_handoff_preserves_sibling_after_missing_detail(self):
        import subprocess
        from contextlib import ExitStack
        import m02_sampled_routing_recovery as routing

        report = {'branches': {'official': {}, 'research': {}}}
        with TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            missing = subprocess.SubprocessError('official detailed routing ended without a verified receipt')
            stack.enter_context(patch.object(routing, 'await_detail_receipts',
                                             side_effect=[missing, ['global', 'detail']]))
            route = stack.enter_context(patch.object(routing, 'run_routing'))
            detail = stack.enter_context(patch.object(routing, 'detailed_route'))
            finish = stack.enter_context(patch.object(routing, 'finish_recovery'))
            publish = stack.enter_context(patch.object(routing, 'publish_comparison'))
            with self.assertRaisesRegex(subprocess.SubprocessError, 'official detailed routing ended'):
                routing.run_branches(root, root, report, 'both', 'finish', 30, after_detail=True)
            finish.assert_called_once_with(root, 'research', 30, 'global', 'detail')
            route.assert_not_called()
            detail.assert_not_called()
            publish.assert_not_called()

    def test_paired_routing_finishes_ready_side_while_other_routes(self):
        from contextlib import ExitStack
        import m02_sampled_routing_recovery as routing
        from threading import Barrier, Event
        detailed=Barrier(2, timeout=5)
        official_finished=Event()
        order = []
        def worker(stage):
            def run(directory, side, timeout, *inputs):
                self.assertEqual(inputs, tuple((n, side) for n in range(stage)))
                if stage==1:
                    detailed.wait()
                    if side=='research':
                        self.assertTrue(official_finished.wait(timeout=5))
                order.append((stage, side))
                if stage==2 and side=='official':
                    official_finished.set()
                return stage, side
            return run
        report = dict(branches={'official': {}, 'research': {}})
        with ExitStack() as stack:
            for stage, name in enumerate(('run_routing', 'detailed_route', 'finish_recovery')):
                stack.enter_context(patch.object(routing, name, worker(stage)))
            compare = stack.enter_context(patch.object(routing, 'comparison_record'))
            publish = stack.enter_context(patch.object(routing, 'publish_comparison'))
            routing.run_branches(Path('.'), Path('.'), report, 'both', 'finish', 45)
            self.assertEqual([stage for stage,_ in order],[0,0,1,2,1,2])
            self.assertEqual(set(order), {(n,side) for n in range(3) for side in report['branches']})
            self.assertEqual(compare.call_args.args[-1], {side: (2, side) for side in report['branches']})
            publish.assert_called_once_with(Path('.'), compare.return_value)

    def test_matching_shared_finish_skips_only_official_routing(self):
        import m02_sampled_routing_recovery as routing
        report=dict(branches={'official':{},'research':{}},sharedOfficialReadback={'path':'reference'})
        with TemporaryDirectory() as directory:
            root=Path(directory)
            with patch.object(routing,'shared_official_finish',return_value=({'finish':'archived'},'verified-official')) as shared, patch.object(
                    routing,'run_routing',return_value='global') as route, patch.object(routing,'detailed_route',return_value='detail') as detail, patch.object(
                    routing,'finish_recovery',return_value='measured-research') as finish, patch.object(routing,'comparison_record') as comparison, patch.object(routing,'publish_comparison') as publish:
                def research_route(*args):
                    shared.assert_called_once_with(root,report,bind=True)
                    return 'global'

                route.side_effect = research_route
                routing.run_branches(root,root,report,'both','finish',30)
                shared.assert_called_once_with(root,report,bind=True)
                route.assert_called_once_with(root,'research',30)
                detail.assert_called_once_with(root,'research',30,'global')
                finish.assert_called_once_with(root,'research',30,'global','detail')
                self.assertEqual(comparison.call_args.args[-1],{'official':'verified-official','research':'measured-research'})
                publish.assert_called_once_with(root,comparison.return_value)

                (root/'official').mkdir()
                routing.save(root/'official/shared-finish.json', {})
                with patch.object(routing, 'await_detail_receipts', side_effect=AssertionError('already finished')):
                    routing.run_branches(root,root,report,'official','finish',30,after_detail=True)
                self.assertEqual(shared.call_count, 2)
                self.assertEqual(finish.call_count, 1)

    def test_research_finish_can_collect_a_late_shared_control(self):
        from contextlib import ExitStack
        import m02_sampled_routing_recovery as route
        with TemporaryDirectory() as tmp, ExitStack() as mocks:
            root = Path(tmp)
            point,seed = 'm02-46',1
            route.save(root/'design.json',{})
            sample = dict(point=point,seed=seed,design=route.ref(root/'design.json'))
            reader = mocks.enter_context(patch.object(route,'assigned_pairs',return_value=(
                {'library':'library'},None,[(sample,{})])))
            recovery = route.recovery_path(route.pair_directory(root)/'seed-1',1)
            branch = recovery/'research'
            branch.mkdir(parents=True)
            (recovery/'official').mkdir()
            plan = dict(point=point,seed=seed,branches=dict(research={},official=dict(effective=dict(NUM_CORES=['1']))),
                        sharedOfficialReadback='assigned')
            route.save(recovery/'prepared.json',plan)
            (branch/'log').touch()
            global_route = dict(log=route.ref(branch/'log'),command=[],timeoutSeconds=60)
            route.save(branch/'global-route.json',global_route)
            route.save(branch/'detailed-route.json',{})
            research = dict(metrics={'area':12},gds='research-gds')
            official = dict(metrics={'area':10},gds='official-gds')
            route.save(branch/'finish.json',research)
            route.save(root/'source-finish.json',official)
            binding = dict(finish=route.ref(root/'source-finish.json'))
            def shared(path,report,*,bind=False,assignment_reader=None):
                self.assertIs(assignment_reader,reader)
                if bind:
                    route.save(path/'official/shared-finish.json',binding)
                return binding,official
            control = mocks.enter_context(patch.object(route,'shared_official_finish',side_effect=shared))
            for name,value in [('prepare_locked',plan),('finished_route',global_route),('detailed_route',{}),
                               ('finish_recovery',research),('latest_recovery_attempt',None),
                               ('await_detail_receipts',[global_route,{}])]:
                mocks.enter_context(patch.object(route,name,return_value=value))
            self.assertNotIn('comparison',route.recovery_readback(root,{},point,seed,'library'))
            control.assert_not_called()
            self.assertFalse((recovery/'official/shared-finish.json').exists())
            route.run_branches(root,recovery,plan,'research','finish',60,after_detail=True)
            result = route.recovery_readback(root,{},point,seed,'library')
            self.assertEqual(result['researchMinusOfficial'],{'area':2})
            self.assertEqual(route.read(recovery/'paired-comparison.json')['finishes']['official'],binding['finish'])
            self.assertEqual([call.kwargs.get('bind',False) for call in control.call_args_list],[True,False])

    def test_after_detail_can_bind_finished_control_before_first_local_receipt(self):
        import m02_sampled_routing_recovery as routing
        with TemporaryDirectory() as folder:
            root = Path(folder)
            plan = dict(branches={'official': {}}, sharedOfficialReadback={'path': 'source'})
            with patch.object(routing, 'shared_official_finish', return_value=({}, 'verified')) as shared, patch.object(
                    routing, 'await_detail_receipts') as wait:
                routing.run_branches(root, root, plan, 'official', 'finish', 30, after_detail=True)
                shared.assert_called_once_with(root, plan, bind=True)
                wait.assert_not_called()
            with patch.object(routing, 'shared_official_finish', return_value=None), patch.object(
                    routing, 'await_detail_receipts', return_value=['global', 'detail']) as wait, patch.object(
                    routing, 'finish_recovery') as finish:
                routing.run_branches(root, root, plan, 'official', 'finish', 30, after_detail=True)
                wait.assert_called_once_with(root, 'official')
                finish.assert_called_once_with(root, 'official', 30, 'global', 'detail')

    def test_control_finishes_during_research_global_routing(self):
        import m02_sampled_routing_recovery as routing
        report = dict(branches={'official':{},'research':{}},sharedOfficialReadback={'path':'reference'})
        with TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(routing,'shared_official_finish',side_effect=[None,({},'official-final')]) as shared, \
                    patch.object(routing,'run_routing',return_value='global') as route, \
                    patch.object(routing,'detailed_route',return_value='detail'), \
                    patch.object(routing,'finish_recovery',return_value='research-final'), \
                    patch.object(routing,'comparison_record') as compare, patch.object(routing,'publish_comparison'):
                def research(*args):
                    self.assertEqual(shared.call_count,1)
                    return 'global'
                route.side_effect = research
                routing.run_branches(root,root,report,'both','finish',30)
                route.assert_called_once_with(root,'research',30)
                self.assertEqual(shared.call_count,2)
                self.assertEqual(compare.call_args.args[-1],{'official':'official-final','research':'research-final'})

    def test_local_official_route_keeps_its_lock_during_shared_preflight(self):
        import m02_sampled_routing_recovery as routing
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'official/attempt-1').mkdir(parents=True)
            with patch.object(routing,'branch_lock',side_effect=AssertionError('local route already active')):
                self.assertIsNone(routing.shared_official_finish(root,{'sharedOfficialReadback':{}},bind=True))

    def test_shared_reference_prioritizes_sample_unless_reference_has_checkpoint(self):
        import m02_sampled_routing_recovery as routing
        with TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'official').mkdir()
            report=dict(branches={'official':{},'research':{}},sharedOfficialReadback={'path':'reference'})
            for first in ('research','official'):
                if first=='official':
                    (root/'official/global-route.json').touch()
                with patch.object(routing,'run_routing',return_value={}) as run:
                    routing.run_branches(root,root,report,'both','grt',30)
                self.assertEqual([c.args[1] for c in run.call_args_list],
                                 [first,'research' if first=='official' else 'official'])

    def test_ready_route_finishes_before_peer_global_route_exits(self):
        import subprocess
        from threading import Event
        import m02_sampled_routing_recovery as routing
        for ready in ('official','research'):
            with self.subTest(ready=ready), TemporaryDirectory() as folder:
                root = Path(folder)
                other = 'research' if ready=='official' else 'official'
                (root/ready).mkdir()
                (root/ready/'global-route.json').touch()
                finished = Event()
                def global_route(directory,side,timeout):
                    if side==other:
                        self.assertTrue(finished.wait(2))
                        raise subprocess.TimeoutExpired('router',timeout)
                    return 'global'
                def finish(directory,side,timeout,global_result,detail):
                    self.assertEqual((side,global_result,detail),(ready,'global','detail'))
                    finished.set()
                    return 'finished'
                with patch.object(routing,'run_routing',side_effect=global_route), patch.object(
                        routing,'detailed_route',return_value='detail'), patch.object(
                        routing,'finish_recovery',side_effect=finish), patch.object(routing,'publish_comparison') as publish:
                    with self.assertRaisesRegex(subprocess.SubprocessError,other+' global-route timed out'):
                        routing.run_branches(root,root,{'branches':{other:{},ready:{}}},'both','finish',30)
                    publish.assert_not_called()

    def test_routing_failure_preserves_independent_branch(self):
        import subprocess
        import m02_sampled_routing_recovery as routing
        report = dict(branches={'official': {}, 'research': {}})
        for error, message in [(subprocess.TimeoutExpired('router',45),'timed out after 45s'),
                               (subprocess.CalledProcessError(2,'router'),'exited with code 2')]:
            with self.subTest(message=message), patch.object(routing,'run_routing',side_effect=[error,{}]) as run, \
                    patch.object(routing,'detailed_route') as detail, patch.object(routing,'finish_recovery') as finish, \
                    patch.object(routing,'publish_comparison') as publish:
                with self.assertRaisesRegex(subprocess.SubprocessError,'official global-route '+message):
                    routing.run_branches(Path('.'),Path('.'),report,'both','finish',45)
                self.assertEqual([call.args[1] for call in run.call_args_list],['official','research'])
                self.assertEqual(detail.call_args.args[1],'research')
                self.assertEqual(finish.call_args.args[1],'research')
                publish.assert_not_called()
        with patch.object(routing,'run_routing',side_effect=ValueError('wrong input')) as run:
            with self.assertRaisesRegex(ValueError,'wrong input'):
                routing.run_branches(Path('.'),Path('.'),report,'both','finish',45)
            self.assertEqual(run.call_count,1)

    def test_detailed_route_timeout_finishes_only_successful_side(self):
        import subprocess
        from contextlib import ExitStack
        from threading import Barrier
        import m02_sampled_routing_recovery as routing
        paired=Barrier(2,timeout=5)
        def detail(directory,side,timeout,global_route):
            paired.wait()
            if side=='official':
                raise subprocess.TimeoutExpired('detailed router',timeout)
            return {'side':side}
        with ExitStack() as stack:
            stack.enter_context(patch.object(routing,'run_routing',return_value={}))
            stack.enter_context(patch.object(routing,'detailed_route',side_effect=detail))
            finish=stack.enter_context(patch.object(routing,'finish_recovery'))
            publish=stack.enter_context(patch.object(routing,'publish_comparison'))
            report=dict(branches={'official':{},'research':{}})
            with self.assertRaisesRegex(subprocess.SubprocessError,'official detailed-route timed out'):
                routing.run_branches(Path('.'),Path('.'),report,'both','finish',45)
            finish.assert_called_once_with(Path('.'),'research',45,{}, {'side':'research'})
            publish.assert_not_called()

    def test_reproducible_supported_requests_and_stable_retries(self):
        design = create_design(3, [1, 2, 3])
        profile = dict(cellName="fixture", heights=[7, 9], arrangements=["fold", "interdigit"],
                       accessCombinations=[dict(height=h, values=[[n, p] for n in (1, 2) for p in (0, 1)]) for h in (7, 9)])
        options = dict(available=True, capabilities=[profile], continuousNfetVth0=True)
        rows = prepare_cells(design, options, "fixture")
        self.assertEqual(144, len(design["pairs"]))
        self.assertEqual(48, len({row["request"]["idempotencyKey"] for row in rows}))
        expected = prepare_cells(create_design(3, [1, 2, 3]), options, "fixture")
        submit_cells(rows, lambda request: {"id": request["idempotencyKey"], "status": "queued"})
        self.assertEqual([r["workflow"]["id"] for r in rows], [r["request"]["idempotencyKey"] for r in expected])

    def test_incomplete_catalog_does_not_start_partial_campaign(self):
        profile = dict(cellName="sky130_inverter", heights=[7, 9], arrangements=[])
        rows = prepare_cells(create_design(1, [42, 43, 44]), dict(available=True, continuousNfetVth0=True,
                             capabilities=[profile]), "sky130_inverter")
        self.assertEqual(6, sum(not r["reasons"] for r in rows))
        send = Mock()
        with self.assertRaises(ValueError):
            submit_cells(rows, send)
        send.assert_not_called()

    def test_identical_settings_in_different_catalogs_use_distinct_keys(self):
        design = create_design(1, [1, 2, 3])
        def keys(digest):
            rows = prepare_cells(design, {"catalogSha256": digest}, "sky130_inverter")
            return {row["request"]["idempotencyKey"] for row in rows}
        self.assertTrue(keys("a" * 64).isdisjoint(keys("b" * 64)))

    def test_stale_library_configuration_stops_before_preflight_or_submission(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import os
        import subprocess
        import sys
        from threading import Thread

        requests = []
        class Catalog(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"data": {"configurationId": "new"}}).encode())

            def do_POST(self):
                requests.append(self.path)
                self.send_error(500)

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Catalog) as server:
            handler = Thread(target=server.serve_forever, daemon=True)
            handler.start()
            try:
                run = subprocess.run([
                    sys.executable, str(Path(__file__).with_name("m02_architecture_doe.py")),
                    "--design-seed", "41", "--run-seeds", "1", "2", "3",
                    "--platform", f"http://127.0.0.1:{server.server_port}", "--library-group", "ibex",
                    "--submit-library-point", "m02-20", "--preflight-submitted-point-only",
                    "--expected-library-configuration", "previous",
                ], env=dict(os.environ, M02_SESSION_COOKIE="session=test"), capture_output=True, text=True, timeout=15)
            finally:
                server.shutdown()
                handler.join()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("Library configuration changed", run.stderr)
        self.assertEqual(requests, ["/api/acg-cellgen/research-library-options"])

    def test_library_requires_an_exact_joint_recipe(self):
        original = create_design(41, [1, 2, 3])["points"][0]["variables"]
        anchor = dict(original, vth0Scale=0.95, pin_access_count=1)
        other = dict(anchor, vth0Scale=1.05, pin_access_count=2)
        values = [anchor, dict(anchor, vth0Scale=nextafter(0.95, 1.0)), dict(anchor, pin_access_count=2)]
        design = {"points": [dict(pointId=str(i), variables=v) for i, v in enumerate(values)],
                  "pairs": [dict(pointId=str(i), seed=s) for i in range(3) for s in range(3)]}
        options = dict(available=True, configurationId="config", recipe={}, catalog={},
                       groups=[dict(id="g", points=[dict(coordinate="first", variables=anchor),
                                                    dict(coordinate="second", variables=other)])])
        result = prepare_libraries(design, options, "g")
        self.assertEqual((1, 3), (result["supportedPointCount"], result["supportedPairCount"]))
        self.assertEqual([{"groupId": "g", "coordinate": "first"}, None, None],
                         [row["request"] for row in result["points"]])

    def test_measured_non_endpoint_counts_only_its_three_pairs(self):
        design = create_design(41, [1, 2, 3])
        selected = next(p for p in design["points"] if p["pointId"] == "m02-09")
        group = {"id": "g", "points": [{"coordinate": "h9-v095",
                 "variables": dict(selected["variables"], vth0Scale=0.95)}]}
        options = dict(available=True, configurationId="c", recipe={}, catalog={}, groups=[group])
        checked = dict(configurationId="c", groupId="g", points=[
            dict(variables=p["variables"], ready=p == selected, coordinate=None,
                 issues=[] if p == selected else [{"code": "catalog-entry-unavailable"}])
            for p in design["points"]])
        result = prepare_libraries(design, options, "g", checked)
        self.assertEqual((1, 3), (result["supportedPointCount"], result["supportedPairCount"]))
        requests = [p["request"] for p in result["points"] if p["request"]]
        self.assertEqual(requests, [{"groupId": "g", "variables": selected["variables"]}])
        checked["points"].reverse()
        with self.assertRaises(ValueError):
            prepare_libraries(design, options, "g", checked)

    def test_whole_group_choice_and_tie_priority(self):
        design = create_design(41, [1, 2, 3])
        anchor = dict(design["points"][0]["variables"], vth0Scale=1.05)
        groups = ["first", "second"]
        options = dict(available=True, supportsVariablePreflight=True, configurationId="rev",
                       recipe={}, catalog={}, groups=[dict(id=g, points=[dict(coordinate="anchor", variables=anchor)]) for g in groups])
        def check(group):
            points = []
            for index, point in enumerate(design["points"]):
                # Both groups lack one distinct master except where only the second is ready.
                issues = [] if index == 0 and group == "second" else [dict(master=group)]
                points.append(dict(variables=point["variables"], coordinate=None, ready=not issues, issues=issues))
            return dict(configurationId="rev", groupId=group, points=points)
        result = prepare_library_choices(design, options, groups, check)
        self.assertEqual((1, 3), (result["supportedPointCount"], result["supportedPairCount"]))
        self.assertEqual(result["points"][0]["request"]["groupId"], "second")
        self.assertEqual(result["points"][1]["groupId"], "first")
        self.assertIsNone(result["points"][1]["request"])
        options["supportsVariablePreflight"] = False
        with self.assertRaisesRegex(ValueError, "exact variable preflight"):
            prepare_library_choices(design, options, groups, check)

    def test_invalid_physical_seeds(self):
        for seeds in [[1, 1, 2], [-1, 0, 1], [0, 1, 2**31], [True, 2, 3]]:
            with self.assertRaises(ValueError):
                create_design(0, seeds)

    def test_collect_requires_three_verified_pairs_for_a_point_median(self):
        from m02_7t_dff_catalog import ref
        def put(path, data):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data))
            return ref(path)
        design = create_design(41, [1, 2, 3])
        point = design["points"][0]
        point_id = point["pointId"]
        with TemporaryDirectory() as tmp, patch("m02_compare_finished_coordinate.compare") as verify, patch(
                "m02_ibex_synthesis_from_export.verify_export") as export:
            root = Path(tmp)
            plan = put(root/"design.json",design)
            put(root/"measurement.json",dict(point=point_id,variables=point["variables"],design=plan))
            wrong_plan = put(root/"other.json", dict(points=[]))
            put(root/"measurement.json",dict(point=point_id,variables=point["variables"],design=wrong_plan))
            with self.assertRaisesRegex(ValueError, "source does not contain"):
                collect_samples(design,[root])
            put(root/"measurement.json",dict(point=point_id,variables=point["variables"],design=plan))
            items = [dict(master=m) for m in ("inv","nand2","buf","tiehi","tielo","latch_n","dff_reset","dff_set")]
            prep = dict(id="test-library",variables=point["variables"],items=items)
            admission = put(root/"admission.json",dict(point=dict(pointId=point_id,preparation=prep),repeatId=prep["id"]))
            put(root/"latch-admission.json",dict(point=point_id,design=plan,admission=admission))
            built = put(root/"library/receipt.json",dict(admission=admission,pointId=point_id,
                        variables=point["variables"],preparation=dict(id=prep["id"],status="constructed")))
            gds = root/"library/export/common.gds"
            binding = put(gds,dict(layout=1))
            export.return_value = ({"INV":"inv"}, "site", {"commonGds":gds})
            sample_library = dict(point=point_id,variables=point["variables"],receipt=built,admission=admission,
                                  masters={"INV":"inv"},site="site",views={"commonGds":binding})
            for changed in (dict(point="other-point"),dict(variables=dict(point["variables"],vth0Scale=0))):
                put(root/"sampled-library.json",{**sample_library,**changed})
                with self.assertRaisesRegex(ValueError,"library differs from its admission"):
                    collect_samples(design,[root])
            for folder in ("latch-publication-attempt-2", "latch-publication-attempt-10"):
                publication = root/folder
                retry_admission = put(publication/"library-admission.json", json.loads(Path(admission["path"]).read_bytes()))
                put(root/"latch-admission.json", dict(point=point_id, design=plan, admission=retry_admission))
                retry_build = dict(json.loads(Path(built["path"]).read_bytes()), admission=retry_admission)
                for destination, valid in ((root/"latch-publication", False), (publication, True)):
                    retry_receipt = put(destination/"library/receipt.json", retry_build)
                    put(root/"sampled-library.json",dict(sample_library,admission=retry_admission,receipt=retry_receipt))
                    if valid:
                        self.assertIn(point_id, collect_samples(design,[root])["constructedLibraryPoints"])
                    else:
                        with self.assertRaisesRegex(ValueError, "another export"):
                            collect_samples(design,[root])
            put(root/"latch-admission.json",dict(point=point_id,design=plan,admission=admission))
            lib = put(root/"sampled-library.json",sample_library)
            put(gds,dict(layout=2))
            with self.assertRaisesRegex(ValueError,"exported views"):
                collect_samples(design,[root])
            put(gds,dict(layout=1))
            placed = put(root/"library/placement-stream/common.gds",dict(layout="placement coordinates"))
            inputs = put(root/"inputs.json",dict(views=dict(commonGds=placed),
                                                 resolved=dict(GDS_FILES=[placed["path"]])))
            put(root/"sampled-ibex-floorplan.json",dict(library=lib,floorplan="floorplan",inputs=inputs))
            late_library = root/"sampled-library.json"
            original = late_library.read_bytes()
            def published_during_scan():
                late_library.unlink()
                yield root
                late_library.write_bytes(original)
            snapshot = collect_samples(design,published_during_scan())
            self.assertNotIn(point_id,snapshot["constructedLibraryPoints"])
            self.assertEqual({row["status"] for row in snapshot["pairs"] if row["pointId"]==point_id},
                             {"awaiting-library-verification"})
            reports = {}
            verify.side_effect = lambda research, official: reports[research]
            for seed, delta in [(1, 8), (2, 16), (3, 1)]:
                pair = root/"sampled-ibex-pairs"/f"seed-{seed}"
                research = pair/"research"
                settings = put(research/"pair-settings.json", dict(sample=dict(point=point,seed=seed,design=plan)))
                treatment = put(research/"physical-result.json",dict(library=built,floorplan="floorplan"))
                reference = put(pair/"official-attempt-1"/"result.json",dict(seed=seed))
                report = dict(pointId=point_id,settings=settings,treatment=treatment,reference=reference,
                              researchMinusOfficial=dict(areaUm2=delta))
                reports[research] = report
                put(pair/"paired-comparison.json",report)
                collected = collect_samples(design,[root])
                for field in ("measuredPoints", "admittedLibraryPoints", "constructedLibraryPoints"):
                    self.assertEqual(collected[field], [point_id])
                self.assertEqual(collected["verifiedPairs"],seed)
                expected = {point_id:{"areaUm2":8}} if seed == 3 else {}
                self.assertEqual(collected["threeSeedMedianDeltas"],expected)
            # Seed 3 first has only the recovery policy. It must not complete a mixed-policy median.
            baseline_path = pair/'paired-comparison.json'
            baseline_path.unlink()
            local_receipt = pair/'official-attempt-1/official-readback.json'
            put(local_receipt, {'verified':True})
            sample = json.loads((research/'pair-settings.json').read_text())['sample']
            assignment = ({'library':ref(late_library),'point':point_id}, None, [(sample,{})])
            with patch('m02_sampled_ibex_pairs.assigned_pairs',return_value=assignment), patch(
                    'm02_sampled_ibex_pairs.official_readback',return_value={'verified':True}):
                self.assertEqual(collect_samples(design,[root])['verifiedPairs'],2)
                self.assertFalse(baseline_path.exists())
                reports[research] = dict(report,pointId='other')
                with self.assertRaisesRegex(ValueError,'another experiment'):
                    collect_samples(design,[root],finalize_recoveries=True)
                self.assertFalse(baseline_path.exists())
                reports[research] = report
                rebuilt = collect_samples(design,[root],finalize_recoveries=True)
                self.assertEqual(rebuilt['verifiedPairs'],3)
                self.assertEqual(json.loads(baseline_path.read_text()),report)
            baseline_path.unlink()
            local_receipt.unlink()
            def recovered(root, design, point, seed, library, *, threads, full_capacity, incremental_placement, publish, assignment_reader):
                return dict(comparison={'path':f'recovered-{seed}'},researchMinusOfficial={'areaUm2':10*seed})
            with patch('m02_sampled_routing_recovery.recovery_readback',side_effect=recovered) as recover:
                put(pair/'routing-via-in-pin-met2/prepared.json',{})
                mixed = collect_samples(design,[root])
                self.assertEqual((mixed['verifiedPairs'],mixed['completePoints']),(3,0))
                for index in (1,2):
                    put(root/'sampled-ibex-pairs'/f'seed-{index}'/'routing-via-in-pin-met2/prepared.json',{})
                self.assertFalse(recover.call_args.kwargs['publish'])
                restored = collect_samples(design,[root],finalize_recoveries=True)
                self.assertTrue(recover.call_args.kwargs['publish'])
                self.assertEqual(restored['verifiedPairs'],3)
                self.assertEqual(restored['threeSeedMediansByRoutingPolicy'][point_id],{'met2':{'areaUm2':20}})
                threaded = root/'sampled-ibex-pairs/seed-3/routing-via-in-pin-met2-4threads/prepared.json'
                single = pair/'routing-via-in-pin-met2/prepared.json'
                put(threaded,{})
                single.unlink()
                separate = collect_samples(design,[root])
                self.assertEqual((separate['verifiedPairs'],separate['completePoints']),(3,0))
                self.assertEqual(next(r for r in separate['pairs'] if r['pointId']==point_id and r['seed']==3)['routingPolicy'],'met2-4threads')
                capacity = threaded.parent.with_name(threaded.parent.name+'-full-capacity')/'prepared.json'
                put(capacity,{})
                threaded.unlink()
                separate = collect_samples(design,[root])
                self.assertTrue(recover.call_args.kwargs['full_capacity'])
                self.assertEqual((separate['verifiedPairs'],separate['completePoints']),(3,0))
                self.assertEqual(next(r for r in separate['pairs'] if r['pointId']==point_id and r['seed']==3)['routingPolicy'],'met2-4threads-full-capacity')
                capacity.unlink()
                incremental = capacity.parent.with_name(capacity.parent.name+'-incremental-placement')/'prepared.json'
                put(incremental,{})
                separate = collect_samples(design,[root])
                self.assertTrue(recover.call_args.kwargs['incremental_placement'])
                self.assertTrue(recover.call_args.kwargs['full_capacity'])
                self.assertEqual(separate['completePoints'],0)
                selected = next(r for r in separate['pairs'] if r['pointId']==point_id and r['seed']==3)
                self.assertEqual(selected['routingPolicy'],'met2-4threads-full-capacity-incremental-placement')
                for status in ('attempt-recorded','running'):
                    recover.side_effect = None
                    recover.return_value = dict(branches={'research':dict(latestAttempt=dict(status=status))})
                    result = collect_samples(design,[root])
                    row = next(r for r in result['pairs'] if r['pointId']==point_id and r['seed']==3)
                    self.assertEqual(result['verifiedPairs'],2)
                    if status=='running':
                        self.assertEqual(row['status'],'routing-recovery-running')
                        self.assertEqual(row['baselineStatus'],'awaiting-comparison')
                        self.assertEqual(row['activeRoutingPolicies'],['met2-4threads-full-capacity-incremental-placement'])
                    else:
                        self.assertEqual(row['status'],'awaiting-comparison')
                        self.assertNotIn('activeRoutingPolicies',row)
                recover.side_effect = recovered
                incremental.unlink()
                put(single,{})
                put(baseline_path,report)
                combined = collect_samples(design,[root])
                self.assertEqual(combined['verifiedPairs'],3)
                self.assertEqual(combined['threeSeedMediansByRoutingPolicy'][point_id],
                                 {'baseline':{'areaUm2':8},'met2':{'areaUm2':20}})
            for index in (1,2,3):
                (root/'sampled-ibex-pairs'/f'seed-{index}'/'routing-via-in-pin-met2/prepared.json').unlink()
            put(pair/"paired-comparison.json",dict(report,researchMinusOfficial=dict(areaUm2=999)))
            with self.assertRaisesRegex(ValueError,"physical runs"):
                collect_samples(design,[root])
            with self.assertRaisesRegex(ValueError,"Duplicate"):
                collect_samples(design,[root,root])
            put(root/"sampled-library.json",dict(receipt=built,admission=plan))
            with self.assertRaisesRegex(ValueError,"library differs from its admission"):
                collect_samples(design,[root])
            (root/"latch-admission.json").unlink()
            with self.assertRaisesRegex(ValueError,"lacks its library admission"):
                collect_samples(design,[root])
