from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import ExitStack
import fcntl
import unittest
from unittest.mock import patch

from m02_paired_clock_rules import collect_control, fixed_control_progress, fixed_route_inputs, read, ref, route_control, save


class ClockRulePair(unittest.TestCase):
    def test_congestion_uses_last_error_and_preceding_table(self):
        from m02_paired_clock_rules import terminal_layer_congestion
        header = '[INFO GRT-0096] Final congestion report:'
        error = '[ERROR GRT-0116] Global routing finished with congestion.'
        rows = [f'{name} 1 1 100% 0 / 0 / {value}' for name, value in
                zip(('li1','met1','met2','met3','met4','met5','Total'), (0,0,0,0,3,0,3))]
        with TemporaryDirectory() as tmp:
            log = Path(tmp)/'run.log'
            def write(lines):
                log.write_text('\n'.join(lines))
            write([header,rows[0],rows[0],error,header,*rows,error,header])
            with patch.object(Path,'read_text',side_effect=AssertionError('whole log read')):
                self.assertEqual(terminal_layer_congestion(log)['totalOverflow'],3)
            write([error,header,*rows])
            self.assertNotIn('totalOverflow',terminal_layer_congestion(log))
            write([header,rows[0],rows[0],error])
            with self.assertRaisesRegex(ValueError,'Duplicate'):
                terminal_layer_congestion(log)

    def test_interrupted_detail_requires_matching_final_native_database(self):
        import hashlib
        from m02_paired_clock_rules import recovered_detail_result
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root/'work/results/test/5_2_route.odb'
            db.parent.mkdir(parents=True)
            db.write_bytes(b'finished')
            save(root/'detail-inputs.json',{})
            log = root/'detail.log'
            write = 'write_db '+str(db)+'\n'
            log.write_text(write)
            with self.assertRaisesRegex(ValueError,'no final database summary'):
                recovered_detail_result(root,root/'work','test',[],1)
            log.write_text(write+'5_2_route .odb 1700 2310 '+hashlib.sha1(db.read_bytes()).hexdigest()[:20]+'\n')
            with patch('m02_aligned_detail_route.detail_outputs',return_value={'validated':True}) as verify:
                recovered = recovered_detail_result(root,root/'work','test',[],1)
                self.assertEqual(recovered['output'],{'validated':True})
                db.write_bytes(b'incomplete')
                with self.assertRaisesRegex(ValueError,'differs'):
                    recovered_detail_result(root,root/'work','test',[],1)
                verify.assert_called_once()

    def test_final_copy_requires_complete_matching_stream(self):
        from m02_paired_clock_rules import verify_final_copy
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, dest, log = root/'6_1_merged.gds', root/'6_final.gds', root/'finish.log'
            src.write_bytes(b'layout')
            dest.write_bytes(b'lay')
            log.write_text(f'cp {src} {dest}\n')
            with self.assertRaisesRegex(ValueError,'GDS copy'):
                verify_final_copy(log,root)
            dest.write_bytes(src.read_bytes())
            verify_final_copy(log,root)
            log.write_text('Interrupted before copy\n')
            with self.assertRaisesRegex(ValueError,'GDS copy'):
                verify_final_copy(log,root)

    def test_global_native_completion_requires_both_final_hashes(self):
        from m02_paired_clock_rules import completed_global_hashes, native_summary_hash
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root/'run.log'
            db, sdc = root/'5_1_grt.odb', root/'5_1_grt.sdc'
            db.write_bytes(b'database')
            sdc.write_bytes(b'constraints')
            first = f'5_1_grt .odb 135 706 {native_summary_hash(db)}\n'
            second = f'5_1_grt .sdc {native_summary_hash(sdc)}\n'
            log.write_text(first)
            self.assertIsNone(completed_global_hashes(log))
            log.write_text(first+second)
            self.assertEqual(completed_global_hashes(log),{'.odb':native_summary_hash(db),'.sdc':native_summary_hash(sdc)})
            log.write_text(first+second+'make: failed\n')
            self.assertIsNone(completed_global_hashes(log))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.control = self.root/'control.json'
        identity = dict(point='m02-20',seed=1)
        comparison = self.root/'comparison.json'
        save(comparison,identity)
        branches = {}
        for side in ('official','research'):
            root = self.root/side
            root.mkdir()
            standard = root/'standard.odb'
            standard.write_text(side)
            branches[side] = dict(standard=ref(standard))
        save(self.control,dict(**identity,comparison=ref(comparison),branches=branches))
        for side in branches:
            root = self.root/side
            detail = root/'detail-result.json'
            save(detail,{})
            req = root/'finish-inputs.json'
            save(req,dict(**identity,side=side,detail=ref(detail),control=ref(self.control)))
            gds = root/'work/results/scan/6_final.gds'
            gds.parent.mkdir(parents=True)
            gds.write_text(side)
            metrics = dict(area=20 if side=='research' else 12)
            native = dict(work=str(root/'work'),variant='scan',nativeMetrics=metrics,
                          nativeArtifacts={'results/scan/6_final.gds':ref(gds)})
            proof = dict(metrics=metrics,gds=ref(gds),native=native)
            save(root/'finish-result.json',dict(status='finish-verified',request=ref(req),outputs=proof))
        replay = patch('m02_paired_clock_rules.native_metrics',side_effect=lambda n:n['nativeMetrics'])
        replay.start()
        self.addCleanup(replay.stop)

    def test_access_inventory_requires_matching_native_count(self):
        from m02_paired_clock_rules import initial_access_inventory
        selected = read(self.control)['branches']['research']
        selected['executable'] = ref(self.control)
        log = self.root/'run.log'
        self.assertEqual(initial_access_inventory(selected,log)['state'],'awaiting-initial-routing-log')
        log.touch()
        self.assertEqual(initial_access_inventory(selected,log)['state'],'initial-pass-count-unavailable')
        log.write_text('[INFO DRT-0164] Number of unique instances = 2.\n[INFO DRT-0165] Start pin access.\n')
        with patch('m02_sampled_alignment.classes',return_value={'total':1}):
            with self.assertRaisesRegex(ValueError,'differs from native'):
                initial_access_inventory(selected,log)

    def test_fixed_progress_does_not_start_work_or_accept_foreign_receipts(self):
        checkpoint = self.root/'paired.json'
        save(checkpoint,{})
        self.assertIsNone(fixed_control_progress(checkpoint))
        folder = self.root/'fixed-standard-clock-control'
        branches = {}
        for side in ('official','research'):
            root = folder/side
            root.mkdir(parents=True)
            db = root/'standard.odb'
            db.write_text(side)
            branches[side] = dict(standard=ref(db))
        receipt = folder/'inputs.json'
        save(receipt,dict(checkpoint=ref(checkpoint),branches=branches))
        root = folder/'official'
        req = root/'routing-inputs.json'
        save(req,dict(control=ref(receipt),side='official',input=branches['official']['standard']))
        (root/'run.log').write_text('[INFO DRT-0165] Start pin access.\n[INFO DRT-0076]   Complete 1000 pins.\n')
        with (root/'routing.lock').open('w') as handle:
            fcntl.flock(handle,fcntl.LOCK_EX)
            state = fixed_control_progress(checkpoint)['branches']
            self.assertEqual(state['official']['state'],'worker-lock-held')
            self.assertEqual(state['official']['nativeProgress']['processedPins'],1000)
            self.assertEqual(state['research']['state'],'awaiting-inputs')
        self.assertEqual(fixed_control_progress(checkpoint)['branches']['official']['state'],'awaiting-terminal-receipt')
        global_result = root/'routing-result.json'
        save(global_result,dict(request=ref(req),status='global-route-verified'))
        detail = root/'detail-inputs.json'
        save(detail,dict(globalRoute=ref(global_result)))
        log = root/'detail.log'
        log.write_bytes(b'[INFO DRT-0165] Start pin access.\n[INFO GRT-0012] Found 1 antenna violation.\n'
                        b'[INFO GRT-0015] Inserted 1 diode.\n[INFO DRT-0165] Start pin access.\n'
                        b'[INFO DRT-0078] Complete 1854 pins.')
        def progress():
            return fixed_control_progress(checkpoint)['branches']['official']['nativeProgress']
        snapshot = progress()
        self.assertEqual(snapshot['prefixSha256'],ref(log)['sha256'])
        self.assertEqual(snapshot['routingPass'],2)
        self.assertEqual(snapshot['lastAntennaCheck'],dict(afterRoutingPass=1,violations=1,insertedDiodes=1))
        self.assertEqual(snapshot['processedPins'],0)
        with log.open('ab') as stream:
            stream.write(b'\n')
        self.assertEqual(progress()['processedPins'],1854)
        save(root/'routing-result.json',dict(request=ref(checkpoint),status='global-route-verified'))
        with self.assertRaisesRegex(ValueError,'terminal receipt'):
            fixed_control_progress(checkpoint)

    def test_staged_route_requires_selected_checkpoint_and_branch(self):
        branch = self.root/'official'
        cts = branch/'cts.json'
        save(cts,{})
        checkpoint = self.root/'checkpoint-both-cts.json'
        save(checkpoint,dict(completed=dict(official=ref(cts))))
        control = dict(checkpoint=ref(checkpoint))
        plan = branch/'planned-global-route.json'
        save(plan,{})
        manifest = self.root/'planned-both-routing.json'
        for index in (1,2):
            save(branch/f'grt-{index}.failure.json',dict(inputCheckpoint=ref(cts),branch='official',
                 stage='grt',inputs=dict(history=index)))
        for source, file in [(ref(cts),plan),(ref(checkpoint),cts)]:
            save(manifest,dict(checkpoint=source,branches=dict(official=ref(file))))
            with self.assertRaisesRegex(ValueError,'another checkpoint or branch'):
                fixed_route_inputs(control,'official',self.root/'work')

    def test_fixed_route_resumes_the_saved_branch_once(self):
        self.exercise_saved_branch(False)

    def test_reboot_recovers_only_a_matching_complete_checkpoint(self):
        self.exercise_saved_branch(True)

    def test_fixed_route_preserves_completed_congestion_failure(self):
        self.exercise_saved_branch(False, congested=True)

    def exercise_saved_branch(self, reboot, congested=False):
        side = 'research'
        root = self.root/side
        work = root/'work'
        variant = Path('sky/ibex/test')
        results = work/'results'/variant
        flow = self.root/'flow'
        (flow/'scripts').mkdir(parents=True)
        (flow/'scripts/global_route.tcl').write_text(
            'load_design 4_cts.odb 4_cts.sdc\n  log_cmd pin_access {*}$additional_args\n')
        source, clock, liberty = [root/name for name in ('4_cts.odb','4_cts.sdc','cells.lib')]
        for path in (source,clock,liberty):
            path.write_text(path.name)
        hook = Path(__file__).with_name('m02_checkpoint_clock_digest.tcl' if reboot else 'm02_checkpoint_clock_control.tcl').resolve()
        command = ['make','-C',str(flow),'LIB_FILES='+str(liberty),'NUM_CORES=4',
                   'PRE_GLOBAL_ROUTE_TCL='+str(hook),'do-grt']
        control = read(self.control)
        control['checkpoint'] = {}
        control['branches'][side]['executable'] = ref(Path('/usr/bin/true'))
        save(self.control,control)
        def interrupt(args,env,log,timeout):
            output = Path(env['M02_PIN_ACCESS_OUTPUT'])
            output.write_bytes(b'access data')
            log.write_text('[INFO DRT-0166] Complete pin access.\nM02_PIN_ACCESS_SAVED '+str(output)+'\n')
            if reboot:
                with log.open('a') as stream:
                    stream.write('M02_PIN_ACCESS_SHA256 '+ref(output)['sha256']+'\n')
                raise KeyboardInterrupt()
            if congested:
                with log.open('a') as stream:
                    stream.write('[ERROR GRT-0116] Global routing finished with congestion.\n')
                raise RuntimeError('terminal congestion')
            raise RuntimeError('timeout after pin access')
        def resume(args,env,log,timeout):
            self.assertEqual(args[-1], 'm02-resume-global-route')
            self.assertEqual((results/'pin-access.odb').read_bytes(),b'access data')
            self.assertIn('load_design pin-access.odb', (root/'resume-global.tcl').read_text())
            log.write_text('timed out again')
            raise RuntimeError('second timeout')
        with ExitStack() as stack:
            stack.enter_context(patch('m02_paired_clock_rules.fixed_route_inputs',return_value=(
                root/'cts.json',source,clock,variant,hook,command)))
            runner = stack.enter_context(patch('m02_paired_clock_rules.run_stage',side_effect=interrupt))
            if congested:
                with self.assertRaisesRegex(RuntimeError,'terminal congestion'):
                    route_control(self.control,side,9)
                previous = read(root/'routing-result.json')
                self.assertEqual(route_control(self.control,side,10),previous)
                self.assertEqual(runner.call_count,1)
                self.assertFalse((root/'resume-global.tcl').exists())
                return
            if reboot:
                owner = stack.enter_context(patch('m02_paired_clock_rules.host_boot',
                                                   return_value=dict(machine='river',boot='first')))
                with self.assertRaises(KeyboardInterrupt):
                    route_control(self.control,side,9)
                for machine,boot in [('river','first'),('other','second')]:
                    owner.return_value = dict(machine=machine,boot=boot)
                    with self.assertRaisesRegex(ValueError,'no terminal receipt'):
                        route_control(self.control,side,10)
                owner.return_value = dict(machine='river',boot='second')
                checkpoint = root/'pin-access.odb'
                checkpoint.write_bytes(b'corrupt')
                with self.assertRaisesRegex(ValueError,'no terminal receipt'):
                    route_control(self.control,side,10)
                checkpoint.write_bytes(b'access data')
            else:
                with self.assertRaisesRegex(RuntimeError,'timeout after'):
                    route_control(self.control,side,9)
            runner.side_effect = resume
            liberty.write_text('changed')
            with self.assertRaisesRegex(ValueError,'inputs changed'):
                route_control(self.control,side,10)
            liberty.write_text(liberty.name)
            with self.assertRaisesRegex(RuntimeError,'second timeout'):
                route_control(self.control,side,10)
            terminal = route_control(self.control,side,10)
            self.assertEqual(terminal['status'],'failed')
            self.assertEqual(terminal['restart']['timeoutSeconds'],10)
            self.assertEqual(runner.call_count,2)

    def test_pair_and_partial(self):
        self.assertEqual(read(collect_control(self.control))['researchMinusOfficial'],{'area':8})
        (self.root/'official/finish-result.json').unlink()
        self.assertIsNone(collect_control(self.control))

    def test_wrong_seed_point_or_side(self):
        req = self.root/'research/finish-inputs.json'
        result = req.with_name('finish-result.json')
        good = read(req)
        for change in (dict(seed=2),dict(point='m02-31'),dict(side='official')):
            save(req,dict(good,**change))
            save(result,dict(read(result),request=ref(req)))
            with self.assertRaisesRegex(ValueError,'another comparison'):
                collect_control(self.control)

    def test_modified_metrics(self):
        path = self.root/'research/finish-result.json'
        row = read(path)
        row['outputs']['metrics']['area'] += 1
        save(path,row)
        with self.assertRaisesRegex(ValueError,'native reports'):
            collect_control(self.control)
