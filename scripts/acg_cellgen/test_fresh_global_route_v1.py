import unittest
import fresh_global_route_v1 as route

class TestPolicy(unittest.TestCase):
    def env(self):
        return dict(route.FIXED, SCRIPTS_DIR='/s', PLATFORM_DIR='/p', RESULTS_DIR='/a', REPORTS_DIR='/b', LIB_FILES='/l', SC_LEF='/lef', GLOBAL_ROUTE_ARGS='')
    def test_seed_zero_and_equal_policies(self):
        a=self.env(); b=dict(a,RESULTS_DIR='/x',REPORTS_DIR='/y',LIB_FILES='/z',SC_LEF='/w')
        route.compare_environments(a,b)
        self.assertEqual(a['GRT_SEED'],'0')
    def test_historical_seed_rejected(self):
        a=self.env(); a['GRT_SEED']='1'
        with self.assertRaises(ValueError): route.validate_environment(a)
    def test_branch_override_rejected(self):
        a=self.env(); b=dict(a,GLOBAL_ROUTE_ARGS='-allow_congestion')
        with self.assertRaises(ValueError): route.compare_environments(a,b)
    def test_seed_command_is_in_actual_pinned_route_source(self):
        source=(route.SCRIPTS/'global_route.tcl').read_text()
        self.assertIn('set_global_routing_random -seed $seed_arg',source)
        self.assertIn('env_var_or_empty GRT_SEED',source)
        self.assertEqual(self.env()['GRT_SEED'],'0')
    def test_design_selected_route_policy_and_layer_environment(self):
        design_config=(route.DESIGN/'config.mk').read_text()
        self.assertIn('FASTROUTE_TCL = $(DESIGN_HOME)/$(PLATFORM)/$(DESIGN_NICKNAME)/fastroute.tcl', design_config)
        policy=(route.DESIGN/'fastroute.tcl').read_text()
        self.assertIn('set_global_routing_layer_adjustment $::env(MIN_ROUTING_LAYER)-$::env(MAX_ROUTING_LAYER) 0.2',policy)
        self.assertIn('set_routing_layers -clock $::env(MIN_CLK_ROUTING_LAYER)-$::env(MAX_ROUTING_LAYER)',policy)
        self.assertIn('set_routing_layers -signal $::env(MIN_ROUTING_LAYER)-$::env(MAX_ROUTING_LAYER)',policy)
        self.assertEqual([self.env()[k] for k in ('MIN_ROUTING_LAYER','MAX_ROUTING_LAYER','MIN_CLK_ROUTING_LAYER')],['met1','met5','met3'])
        a=self.env(); a['MIN_CLK_ROUTING_LAYER']='met4'
        with self.assertRaises(ValueError): route.validate_environment(a)
    def test_unobserved_seed_fails(self):
        with self.assertRaises(ValueError):route.verify_log('no seed command')
    def test_original_body_and_unique_loader(self):
        source='source $::env(SCRIPTS_DIR)/load.tcl\n'+route.MARKER+'\nputs done\n'
        out=route.compile_action(source,'read_db {fresh.odb}','puts check')
        self.assertIn('read_db {fresh.odb}',out); self.assertIn('puts done',out)
        with self.assertRaises(ValueError):route.compile_action(source+route.MARKER+'\n','x','y')

class TestSpecialWireGeometry(unittest.TestCase):
    def test_shapes_are_net_bound_sorted_and_sensitive_to_changes(self):
        from unittest.mock import patch
        class Box:
            def __init__(self, rect): self.rect=rect
            def isVia(self): return False
        class Wire:
            def __init__(self, boxes): self.boxes=boxes
            def getWires(self): return self.boxes
        class Net:
            def __init__(self,name,boxes): self.name=name; self.boxes=boxes
            def getName(self): return self.name
            def getSWires(self): return [Wire(self.boxes)]
        class Block:
            def __init__(self,nets): self.nets=nets
            def getNets(self): return self.nets
        a=Box((0,0,2,2)); b=Box((1,1,3,3))
        with patch('pdn_landing_odb_v1.rect',side_effect=lambda box: ('met1',box.rect)):
            original=route.special_wire_geometry(Block([Net('VDD',[b,a])]))
            self.assertEqual(original,route.special_wire_geometry(Block([Net('VDD',[a,b])])))
            self.assertNotEqual(original,route.special_wire_geometry(Block([Net('VSS',[a,b])])))
            self.assertNotEqual(original,route.special_wire_geometry(Block([Net('VDD',[a])])))

class TestLifecycle(unittest.TestCase):
    def test_registration_failure_reaps_child_and_restores_signal_mask(self):
        import json, os, signal, sys, tempfile, time
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory); out=base/'native'; ready=base/'ready'; stopped=base/'stopped'
            request={'path':str(base/'request.json'),'sha256':'fixture'}
            q=dict(nativeRoot=str(out),stageInput={},runId='r',recipe={},commonLockSha256='c',predecessor={},environment={'reference':dict(os.environ),'treatment':dict(os.environ)})
            lease=base/'lease.json'; lease.write_text(json.dumps(route.lease_shape(request,out,7)))
            script=('import json,signal,sys,time; from pathlib import Path; '
                'blocked=list(signal.pthread_sigmask(signal.SIG_BLOCK, [])); '
                'signal.signal(signal.SIGTERM,lambda s,f:(Path(%r).write_text("stopped"),sys.exit(0))); '
                'Path(%r).write_text(json.dumps(blocked)); time.sleep(30)' % (str(stopped),str(ready)))
            old_write=route.flow.write_new
            def write(path,value):
                if Path(path).name=='reference-process.json':
                    deadline=time.monotonic()+3
                    while not ready.exists() and time.monotonic()<deadline: time.sleep(.01)
                    self.assertTrue(ready.exists())
                    raise OSError('injected registration failure')
                return old_write(path,value)
            with patch.object(route,'recheck',return_value=q), patch.object(route,'checked',side_effect=lambda r:Path(r['path'])), patch.object(route.os,'sched_getaffinity',return_value={7}), patch.object(route,'native_argv',return_value=[sys.executable,'-c',script]), patch.object(route.flow,'write_new',side_effect=write):
                with self.assertRaisesRegex(OSError,'injected registration failure'):
                    route.execute(request,route.ref(lease),out)
            receipt=json.loads((out/'receipt.json').read_text()); process=receipt['branches']['reference']['process']
            self.assertEqual(receipt['status'],'FAILED'); self.assertTrue(process['groupAbsent'])
            self.assertEqual(process['cleanupExitCode'],0); self.assertTrue(stopped.exists())
            self.assertFalse(set(json.loads(ready.read_text())) & {int(signal.SIGTERM),int(signal.SIGINT),int(signal.SIGALRM)})

if __name__=='__main__': unittest.main()
