import hashlib
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch

import char_bridge as bridge


class BridgeTests(unittest.TestCase):
    def test_private_startup_conditions_bind_hash_and_threads_without_host_path(self):
        config = {"cells": [], "models": [{"sha256": "a"*64}], "modelEntry": {"sha256": "a"*64},
                  "ngspiceStartup": {"path": "/first/spinit", "sha256": "b"*64}, "ngspiceThreads": 1}
        canonical = bridge.conditions_canonical_json(config)
        self.assertEqual(json.loads(canonical)["ngspiceStartupSha256"], "b"*64)
        self.assertNotIn("/first/", canonical)
        moved = {**config, "ngspiceStartup": {"path": "/second/spinit", "sha256": "b"*64}}
        self.assertEqual(bridge.conditions_digest(config), bridge.conditions_digest(moved))
        self.assertNotEqual(bridge.conditions_digest(config), bridge.conditions_digest({**config, "ngspiceThreads": 2}))
        self.assertNotEqual(bridge.conditions_digest(config), bridge.conditions_digest({**config, "ngspiceStartup": {"path": "/first/spinit", "sha256": "c"*64}}))

    def test_symmetric_threshold_signed_energy_and_no_winner(self):
        result=bridge.compare_metrics({'a':20,'b':-20,'zero':0},{'a':19,'b':-19,'zero':0})
        self.assertTrue(result['accepted'])
        mismatch=bridge.compare_metrics({'signed':-1e-30},{'signed':1e-30})
        self.assertFalse(mismatch['accepted']);self.assertEqual(mismatch['code'],'TOOL_CRASH')
        self.assertEqual(mismatch['kpi_snapshot']['diagnosis']['mismatches'][0]['relativeDifference'],2)
        self.assertNotIn('winner',json.dumps(mismatch))
        self.assertFalse(bridge.compare_metrics({'a':20},{'a':18.999})['accepted'])

    def test_empty_missing_nonfinite_and_boolean_fail_closed(self):
        for a,b in [({},{}),({'a':1},{}),({'a':1},{'b':1}),({'a':float('nan')},{'a':1}),({'a':float('-inf')},{'a':1}),({'a':1},{'a':float('inf')}),({'a':True},{'a':1})]:
            with self.subTest(a=a,b=b):
                result=bridge.compare_metrics(a,b)
                self.assertFalse(result['accepted']);self.assertEqual(result['code'],'TOOL_CRASH')
                self.assertTrue(result['kpi_snapshot']['diagnosis']['issues'])
                decoded=json.loads(json.dumps(result,allow_nan=False))
                self.assertEqual(decoded['code'],'TOOL_CRASH')
                self.assertEqual(decoded['kpi_snapshot']['diagnosis']['comparedMetrics'],sorted(set(a)|set(b)))
                self.assertTrue(all(bridge.finite(value) for values in (decoded['kpi_snapshot']['directMetrics'],decoded['kpi_snapshot']['libcharxMetrics']) for value in values.values()))

    def test_measurement_parser_rejects_failed_missing_and_nonfinite(self):
        self.assertEqual(bridge.measurement_values('cb_input = 1e-10\ncb_output = 2e-10'),{'cb_input':1e-10,'cb_output':2e-10})
        for text in ['cb_input = nan','cb_input = 1\ncb_input = 2','cb_input = failed']:
            with self.assertRaises(ValueError):bridge.measurement_values(text)

    def test_liberty_parser_keeps_conditional_arcs_and_si_units(self):
        cell={'name':'NAND','inputs':['A','B'],'output':'Y','function':'!(A & B)','truthTable':{'00':1,'01':1,'10':1,'11':0}}
        arcs=bridge.scan.arcs_for(cell)
        table={'index_1':[1e-10,2e-10],'index_2':[1e-15,2e-15],'values':[[1e-10,2e-10],[3e-10,4e-10]]}
        energy={**table,'values':[[1e-15,-2e-15],[0,4e-15]]}
        cfg={'supplyVolts':1.8,'temperatureC':25,'cells':[cell],'slewSeconds':table['index_1'],'loadFarads':table['index_2']}
        text=bridge.scan.emit(cfg,[(cell,1,[(a,{k:table for k in bridge.TIMING}) for a in arcs],{p:{'rise_capacitance':1e-15,'fall_capacitance':1e-15} for p in cell['inputs']},{(a['input'],tuple(a['fixed'].values())):{k:energy for k in bridge.POWER} for a in arcs},{s:1e-9 for s in cell['truthTable']})])
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'test.lib';p.write_text(text)
            measured=bridge.reference_metrics(p,cfg)
            self.assertEqual(len(measured),2*6*4+4+4)
            self.assertTrue(any(value<0 for value in measured.values()))
            altered={**cfg,'loadFarads':[1e-15,3e-15]}
            with self.assertRaisesRegex(ValueError,'grid differs'):bridge.reference_metrics(p,altered)
            p.write_text(text.replace('related_pin : "A"','related_pin : "Z"'))
            with self.assertRaisesRegex(ValueError,'condition differs'):bridge.reference_metrics(p,cfg)

    def test_failure_result_preserves_structured_diagnosis(self):
        with tempfile.TemporaryDirectory() as tmp:
            result=bridge.run({'schemaVersion':'wrong'},Path(tmp)/'out')
            self.assertFalse(result['accepted']);self.assertEqual(result['code'],'TOOL_CRASH')
            self.assertIn('unsupported bridge schema',result['kpi_snapshot']['diagnosis']['issues'][0]['reason'])
            self.assertEqual(json.loads((Path(tmp)/'out/result.json').read_text()),result)

    def test_cli_failure_report_is_strict_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);input_path=root/'input.json'
            input_path.write_text('{"schemaVersion":"invalid","metric":NaN}')
            proc=subprocess.run([sys.executable,str(Path(bridge.__file__)),'--input',str(input_path),'--output',str(root/'output')],capture_output=True,text=True,timeout=10)
            self.assertEqual(proc.returncode,1,proc.stderr)
            def reject_constant(value):raise ValueError(value)
            persisted=json.loads((root/'output/result.json').read_text(),parse_constant=reject_constant)
            self.assertFalse(persisted['accepted']);self.assertEqual(persisted['code'],'TOOL_CRASH')
            self.assertEqual(json.loads(proc.stdout)['code'],'TOOL_CRASH')

    def test_partial_failure_sanitizes_retained_nonfinite_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            def asset(name,text):
                p=root/name;p.write_text(text)
                return {'path':str(p),'sha256':bridge.digest(p)}
            evidence=asset('evidence.json',json.dumps({'extractionScope':'device-only','parasiticsIncluded':False}))
            source=asset('net.sp','.subckt INV A Y VDD VSS\n.ends INV\n')
            config={'cells':[],'models':[],'modelEntry':source,'modelSection':None,'powerWindowSeconds':1e-4,'powerTimeStepSeconds':6e-13,'slewSeconds':[1.2e-11]}
            assets={'extractionEvidence':evidence,'extractedNetlist':source}
            def fake_scan(config,output,*args):
                d=Path(output);d.mkdir();(d/'manifest.json').write_text('{}');(d/'characterized.lib').write_text('fixture')
            with patch.object(bridge,'validate_input',return_value=(config,assets)),patch.object(bridge.scan,'run',side_effect=fake_scan),patch.object(bridge,'preflight_libcharx'),patch.object(bridge,'reference_metrics',return_value={'invalid':float('nan')}):
                result=bridge.run({'ngspice':sys.executable,'libcharxRoot':tmp},root/'output')
            self.assertFalse(result['accepted']);self.assertEqual(result['kpi_snapshot']['libcharxMetrics'],{})
            diagnosis=result['kpi_snapshot']['diagnosis']
            self.assertEqual(diagnosis['comparedMetrics'],['invalid'])
            issue=next(x for x in diagnosis['issues'] if x.get('metric')=='invalid')
            self.assertEqual(issue['rawValue'],'nan');self.assertEqual(issue['rawType'],'float')
            self.assertEqual(json.loads((root/'output/result.json').read_text()),result)

    def test_hash_binding_rejects_schematic_or_changed_gds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            def asset(name,text):
                p=root/name;p.write_text(text)
                return {'path':str(p),'sha256':bridge.digest(p)}
            gds=asset('layout.gds','fixture only, not native GDS')
            net=asset('extracted.sp','.subckt INV A Y VDD VSS\n.ends INV\n')
            evidence=asset('evidence.json',json.dumps({'schemaVersion':'acg.extracted-spice.v1','tool':'KLayout','status':'PASS','gdsSha256':'0'*64,'extractedNetlistSha256':net['sha256']}))
            with self.assertRaisesRegex(ValueError,'hash binding differs'):
                bridge.validate_input({'schemaVersion':'acg.char-bridge.v1','gds':gds,'extractedNetlist':net,'extractionEvidence':evidence})
            (root/'layout.gds').write_text('modified')
            with self.assertRaises(ValueError):bridge.validate_input({'schemaVersion':'acg.char-bridge.v1','gds':gds,'extractedNetlist':net,'extractionEvidence':evidence})

    def test_preflight_reports_missing_interpreter_dependencies(self):
        failed=subprocess.CompletedProcess([],1,stdout='',stderr='ModuleNotFoundError: pydantic')
        with patch.object(bridge.subprocess,'run',return_value=failed):
            with self.assertRaisesRegex(ValueError,'LibCharX dependencies unavailable for configured bridge interpreter'):
                bridge.preflight_libcharx(Path('/fixture/LibCharX'))

    def test_default_rejects_device_only_before_simulator_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            def asset(name,text):
                p=root/name;p.write_text(text)
                return {'path':str(p),'sha256':bridge.digest(p)}
            gds=asset('gds.fixture','unit test fixture')
            net=asset('device.sp','.subckt INV A Y VDD VSS\n.ends INV\n')
            deck=asset('deck.fixture','unit test fixture')
            evidence=asset('extraction.json',json.dumps({'schemaVersion':'acg.extracted-spice.v1','tool':'KLayout','status':'PASS','gdsSha256':gds['sha256'],'extractedNetlistSha256':net['sha256'],'extractor':deck,'technology':deck,'extractionScope':'device-only','parasiticsIncluded':False}))
            with patch.object(bridge.scan,'run') as simulate:
                result=bridge.run({'schemaVersion':'acg.char-bridge.v1','gds':gds,'extractedNetlist':net,'extractionEvidence':evidence},root/'result')
                simulate.assert_not_called()
            self.assertFalse(result['accepted']);self.assertEqual(result['code'],'TOOL_CRASH')
            self.assertIn('RC parasitic extraction required',result['kpi_snapshot']['diagnosis']['issues'][0]['reason'])

    def test_native_independent_edge_and_static_on_synthetic_inverter(self):
        ng=Path('/usr/local/bin/ngspice')
        if not ng.is_file():self.skipTest('ngspice unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);model=root/'models.sp';source=root/'inv.sp'
            model.write_text('.model n nmos level=1 vto=.4 kp=100u\n.model p pmos level=1 vto=-.4 kp=50u\n')
            source.write_text('.subckt INV A Y VDD VSS VPB VNB\nMp Y A VDD VPB p w=2u l=1u\nMn Y A VSS VNB n w=1u l=1u\nCin A VSS 1f\n.ends INV\n')
            cfg={'supplyVolts':1.8,'temperatureC':25,'slewSeconds':[1e-10],'loadFarads':[4e-15],'powerWindowSeconds':50e-9,'powerTimeStepSeconds':5e-12,'powerPlateauTimeStepSeconds':1e-9}
            cell={'name':'INV','inputs':['A'],'output':'Y','power':'VDD','ground':'VSS','bodyPins':{'VPB':'VDD','VNB':'VSS'},'truthTable':{'0':1,'1':0},'function':'!A'}
            ports=['A','Y','VDD','VSS','VPB','VNB'];arc=bridge.scan.arcs_for(cell)[0]
            merged={}
            for rising in (True,False):
                measured,_=bridge.direct_edge(cfg,cell,arc,ports,source,model,ng,root/str(rising),1e-10,4e-15,rising,30)
                merged.update(measured)
            self.assertEqual(set(merged),set(bridge.TIMING+bridge.POWER))
            self.assertTrue(all(merged[k]>0 for k in bridge.TIMING))
            # Absolute crossing times at microseconds still need sub-picosecond
            # precision when their difference is a cell delay.
            late={**cfg,'powerWindowSeconds':1e-4,'powerPlateauTimeStepSeconds':5e-8,'powerPretransitionSeconds':2e-6}
            measured,_=bridge.direct_edge(late,cell,arc,ports,source,model,ng,root/'late',1e-10,4e-15,True,30)
            for key in bridge.TIMING:
                if key in measured:self.assertLess(abs(measured[key]-merged[key])/merged[key],.002)

            static=bridge.direct_static(cfg,cell,ports,source,model,ng,root/'static',30)
            self.assertEqual(len(static),2);self.assertTrue(all(v>=0 for v in static.values()))
            # Same independent physical quantities, different integration mechanism.
            power,leak=bridge.scan.power_tables(cfg,cell,[arc],ports,source,model,ng,root/'scan-power',30)
            reference={key:power[('A',())][key]['values'][0][0] for key in bridge.POWER}
            compared=bridge.compare_metrics({k:merged[k] for k in bridge.POWER},reference)
            self.assertTrue(compared['accepted'],compared)

    def test_native_synthetic_pipeline_compares_libcharx_and_independent_path(self):
        trusted=Path('/home/duhaochen/LibCharX/.venv/bin/python')
        self.assertTrue(trusted.is_file(),'trusted LibCharX interpreter missing')
        if Path(sys.executable).absolute()!=trusted.absolute():
            proc=subprocess.run([str(trusted),'-m','unittest','test_char_bridge.BridgeTests.test_native_synthetic_pipeline_compares_libcharx_and_independent_path','-v'],cwd=Path(__file__).parent,capture_output=True,text=True,timeout=120)
            self.assertEqual(proc.returncode,0,proc.stdout+'\n'+proc.stderr)
            return
        ng=Path('/usr/local/bin/ngspice');libroot=Path('/home/duhaochen/LibCharX')
        if not ng.is_file() or not (libroot/'libcharx/characterizer.py').is_file():self.skipTest('native tools unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            def asset(name,text):
                p=root/name;p.write_text(text)
                return {'path':str(p),'sha256':bridge.digest(p)}
            model=asset('models.sp','.model n nmos level=1 vto=.4 kp=100u\n.model p pmos level=1 vto=-.4 kp=50u\n')
            net=asset('inv.sp','.subckt INV A Y VDD VSS\nMp Y A VDD VDD p w=2u l=1u\nMn Y A VSS VSS n w=1u l=1u\nCin A VSS 1f\n.ends INV\n')
            lef=asset('cells.lef','MACRO INV\n SIZE 2 BY 3 ;\nEND INV\n')
            cell={'name':'INV','inputs':['A'],'output':'Y','power':'VDD','ground':'VSS','truthTable':{'0':1,'1':0},'function':'!A','netlist':net}
            config={'models':[model],'modelEntry':model,'modelSection':None,'lef':lef,'cells':[cell],'supplyVolts':1.8,'temperatureC':25,'slewSeconds':[1e-10],'loadFarads':[4e-15],'powerWindowSeconds':50e-9,'powerTimeStepSeconds':5e-12,'powerPlateauTimeStepSeconds':1e-9}
            assets={'gds':asset('fixture.txt','synthetic test; no extraction attestation'),'extractedNetlist':net,'extractionEvidence':asset('evidence.txt',json.dumps({'extractionScope':'device-only','parasiticsIncluded':False}))}
            # This test exercises actual simulators, NOT a layout extraction claim.
            with patch.object(bridge,'validate_input',return_value=(config,assets)):
                result=bridge.run({'ngspice':str(ng),'libcharxRoot':str(libroot)},root/'output',30)
            workers='\n'.join(str(p)+'\n'+p.read_text() for p in (root/'output').rglob('worker.log'))
            self.assertTrue(result['accepted'],str(result['kpi_snapshot']['diagnosis'])+'\n'+workers)
            self.assertEqual(len(result['kpi_snapshot']['directMetrics']),10)
            self.assertEqual(set(result['kpi_snapshot']['directMetrics']),set(result['kpi_snapshot']['libcharxMetrics']))
            self.assertIn('scanLibcharManifest',result['artifacts'])
            self.assertIn('directPathLiberty',result['artifacts'])
            direct_library=bridge.reference_metrics(result['artifacts']['directPathLiberty']['path'],config)
            self.assertTrue(bridge.compare_metrics(direct_library,result['kpi_snapshot']['directMetrics'])['accepted'])


if __name__=='__main__':unittest.main()
