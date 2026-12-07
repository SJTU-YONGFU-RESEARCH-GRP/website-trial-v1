"""Synthetic builder fixtures: never used as native or acceptance evidence."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from prepare_m0_inputs import build

def sha(data): return hashlib.sha256(data).hexdigest()

class BuilderTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        def put(name,text):
            p=self.root/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_text(text); return str(p)
        self.put=put
        source=put('lock-source','source'); reporttext='Startpoint: flop\n (rising edge-triggered flip-flop clocked by core_clk)\nEndpoint: end\n (rising edge-triggered flip-flop clocked by core_clk)\nPath Group: core_clk\nPath Type: max\n 0.0 0.0 clock core_clk (rise edge)\n 100.0 100.0 clock core_clk (rise edge)\n 0.0 1.0 ^ flop/CLK (ff)\n 11.0 data arrival time\n'; report=put('report',reporttext)
        self.spec={'sourceRef':'fixture','sourcePath':source,'sourceSha256':sha(b'source'),'baselineReportPath':report,'baselineEvidencePath':put('baseline.json',json.dumps({'schemaVersion':'dtco.scan.baseline-worst-path.v1','worstPathNs':10,'clockPeriodNs':11.0,'staReportSha256':sha(reporttext.encode()),'selection':'maximum data delay among reported worst-slack rising-edge register-to-register setup paths per endpoint in core_clk; half-cycle paths require separate timing checks','measurementClockPeriodNs':100.0,'reportPathCap':10000,'reportedPathCount':1,'startpoint':'flop','endpoint':'end','launchOffsetNs':1.0,'arrivalNs':11.0,'launchReportLine':'0.0 1.0 ^ flop/CLK (ff)','arrivalReportLine':'11.0 data arrival time'})),'assets':[],'conditions':{'supplyVolts':1.8,'temperatureC':25},'ibexTop':'ibex_top'}
        self.spec['baselineEvidenceSha256']=sha(Path(self.spec['baselineEvidencePath']).read_bytes())
        for role in ('model','teaching-cells','ibex-rtl','sdc-template','tech','lef','gds','rcx'):
            text='create_clock -period {{CLOCK_PERIOD_NS}} clk\n' if role=='sdc-template' else role
            source=put('source/'+role,text)
            self.spec['assets'].append({'source':source,'path':'assets/'+role,'role':role,'sha256':sha(text.encode())})
        tool=put('tool','tool')
        self.spec['toolsPath']=put('tools.json',json.dumps({'tools':[{'name':'test','path':tool,'version':'test','sha256':sha(b'tool'),'probe':{'status':'healthy'},'selfTest':{'status':'healthy','passed':True}}]}))
        self.spec['earlyConfigPath']=put('early.json','{}')
        cells=[{'name':'sky130_fd_sc_hd__'+n+'_1'} for n in ('inv','nand2','xor3')]
        self.spec['libcharConfigPath']=put('lib.json',json.dumps({'cells':cells,'pointPhysicalLayouts':{}}))
        self.spec['ibexConfigPath']=put('ibex.json',json.dumps({'pointPhysicalLayouts':{}}))
        self.spec['physical']={'lefPath':'assets/lef','gdsPaths':['assets/gds'],'referenceNetlistPath':'assets/teaching-cells','driverTemplate':{'dummy':'synthetic'}}
        self.widths=[round(.42*(i+1),2) for i in range(11)]; self.lengths=[.15,.2,.3,.4,.5]
    def tearDown(self): self.tmp.cleanup()
    def run_build(self,out='output'):
        return build(self.spec,self.root/out,self.widths,.42,self.lengths,.05,probe=False)
    def test_manifest_and_provenance(self):
        manifest=self.run_build(); self.assertEqual(manifest['lock']['normalizedClockPeriodNs'],11)
        self.assertEqual(len(json.loads((self.root/'output/scan/libchar-config.json').read_text())['pointPhysicalLayouts']),55)
        self.assertEqual(json.loads((self.root/'output/scan/fixed-layout-provenance.json').read_text())['mode'],'fixed-official-layout-recharacterization')
        self.assertTrue(all(not (self.root/'output'/a['path']).is_symlink() for a in manifest['assets']))
    def test_rejects_unmeasured_baseline_and_changed_asset(self):
        p=Path(self.spec['baselineEvidencePath']); data=json.loads(p.read_text()); data['worstPathNs']=9; p.write_text(json.dumps(data)); self.spec['baselineEvidenceSha256']=sha(p.read_bytes())
        with self.assertRaises(ValueError): self.run_build()
        data['worstPathNs']=10; p.write_text(json.dumps(data)); self.spec['baselineEvidenceSha256']=sha(p.read_bytes())
        Path(self.spec['assets'][0]['source']).write_text('changed')
        with self.assertRaises(ValueError): self.run_build()
        self.assertFalse((self.root/'output').exists())
    def test_rejects_nonmaximum_reported_path(self):
        report=Path(self.spec['baselineReportPath']); original=report.read_text()
        report.write_text(original+original.replace('Startpoint: flop','Startpoint: other').replace('flop/CLK','other/CLK').replace('Endpoint: end','Endpoint: end2').replace('11.0 data arrival time','12.0 data arrival time'))
        receipt=Path(self.spec['baselineEvidencePath']); data=json.loads(receipt.read_text()); data['staReportSha256']=sha(report.read_bytes()); data['reportedPathCount']=2; receipt.write_text(json.dumps(data)); self.spec['baselineEvidenceSha256']=sha(receipt.read_bytes())
        with self.assertRaisesRegex(ValueError,'receipt differs'): self.run_build()
    def test_rejects_half_cycle_path(self):
        report=Path(self.spec['baselineReportPath'])
        report.write_text(report.read_text().replace('100.0 100.0 clock core_clk (rise edge)','50.0 50.0 clock core_clk (rise edge)'))
        receipt=Path(self.spec['baselineEvidencePath']); data=json.loads(receipt.read_text()); data['staReportSha256']=sha(report.read_bytes()); receipt.write_text(json.dumps(data)); self.spec['baselineEvidenceSha256']=sha(receipt.read_bytes())
        with self.assertRaisesRegex(ValueError,'full rising-edge cycle'): self.run_build()
    def test_reference_policy_requires_locked_characterization(self):
        p=Path(self.spec['baselineEvidencePath']); data=json.loads(p.read_text()); data['clockPeriodNs']=11.0; p.write_text(json.dumps(data)); self.spec['baselineEvidenceSha256']=sha(p.read_bytes())
        liberty='reference measured liberty'; lp=self.put('reference.lib',liberty)
        identity='{"fixture":true}'
        ref={'schemaVersion':'dtco.libchar.v1','worstCellDelayNs':0.12,'characterizationIdentityCanonicalJson':identity,'characterizationIdentitySha256':sha(identity.encode()),'libertySha256':sha(liberty.encode())}
        rp=self.put('reference.json',json.dumps(ref))
        self.spec['assets'] += [{'source':lp,'path':'reference/reference.lib','role':'other','sha256':sha(liberty.encode())},{'source':rp,'path':'reference/reference.json','role':'other','sha256':sha(Path(rp).read_bytes())}]
        self.spec['referenceManifestAsset']='reference/reference.json'
        self.run_build()
        policy=json.loads((self.root/'output/scan/score-policy.json').read_text())
        self.assertEqual(policy['referenceWorstCellDelayNs'],0.12)
        self.assertEqual(policy['baselineAssetSha256'],self.spec['baselineEvidenceSha256'])
        self.assertEqual(json.loads((self.root/'output/scan/ibex-config.json').read_text())['scorePolicy']['metric'],'wnsNs')
        ref['characterizationIdentitySha256']='0'*64; Path(rp).write_text(json.dumps(ref)); self.spec['assets'][-1]['sha256']=sha(Path(rp).read_bytes())
        with self.assertRaises(ValueError): self.run_build('bad-reference')
    def test_rejects_off_grid_and_unhealthy_tools(self):
        self.widths[0]=.43
        with self.assertRaises(ValueError): self.run_build()
        self.widths[0]=.42
        data=json.loads(Path(self.spec['toolsPath']).read_text()); data['tools'][0]['selfTest']['passed']=False
        Path(self.spec['toolsPath']).write_text(json.dumps(data))
        with self.assertRaises(ValueError): self.run_build()

if __name__=='__main__': unittest.main()
