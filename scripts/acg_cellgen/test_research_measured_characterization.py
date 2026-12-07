"""Portable synthetic parser fixtures, no native experiments or scientific evidence."""
import copy
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path
import research_admission as a
import measured_characterization_v1 as m

def ref(p):
    p=Path(p).resolve()
    return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}

class WorkflowMeasurement(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        cell={'name':'NAND','inputs':['A','B'],'output':'Y','function':'!(A & B)','truthTable':{'00':1,'01':1,'10':1,'11':0}}
        arcs=m.bridge.scan.arcs_for(cell)
        table={'index_1':[1e-10,2e-10],'index_2':[1e-15,2e-15],'values':[[1e-10,2e-10],[3e-10,4e-10]]}
        energy={**table,'values':[[1e-15,-2e-15],[1e-15,4e-15]]}
        conditions={'supplyVolts':1.8,'temperatureC':25,'cells':[cell],'slewSeconds':table['index_1'],'loadFarads':table['index_2']}
        text=m.bridge.scan.emit(conditions,[(cell,1,[(arc,{k:table for k in m.bridge.TIMING}) for arc in arcs],{pin:{'rise_capacitance':1e-15,'fall_capacitance':1e-15} for pin in cell['inputs']},{(arc['input'],tuple(arc['fixed'].values())):{k:energy for k in m.bridge.POWER} for arc in arcs},{state:1e-9 for state in cell['truthTable']})])
        self.selected=self.save('measured.lib',text);self.master='NAND'
        gds=self.save('geometry.gds','synthetic geometry, never executed')
        pex=self.save('extracted.sp','synthetic RC, never executed')
        sources={'bridge':ref(m.bridge.__file__),'scanLibchar':ref(Path(a.__file__).parent.parent/'dtco/scan_libchar.py')}
        self.expected={'conditions':conditions,'gds':gds,'extractedNetlist':pex,'producerSources':sources}
        extraction=self.save('extraction.json',{'schemaVersion':'acg.extracted-spice.v1','status':'PASS','extractionScope':'parasitic-rc','parasiticsIncluded':True,'gdsSha256':gds['sha256'],'extractedNetlistSha256':pex['sha256']})
        raw=json.dumps(conditions,sort_keys=True)
        art={'gds':gds,'extractedNetlist':pex,'extractionEvidence':extraction,'scanLibcharLiberty':self.selected,'directPathLiberty':self.selected,'extractionScope':'parasitic-rc','parasiticsIncluded':True,'bridgeScriptSha256':sources['bridge']['sha256'],'scanLibcharScriptSha256':sources['scanLibchar']['sha256'],'characterizationConditionsCanonicalJson':raw,'conditionsSha256':hashlib.sha256(raw.encode()).hexdigest()}
        metrics=m.bridge.reference_metrics(Path(self.selected['path']),conditions)
        self.result={**m.bridge.compare_metrics(metrics,metrics),'schemaVersion':'acg.char-bridge-result.v1','artifacts':art}
        rr=self.save('original-bridge.json',self.result)
        self.variables={'cell_height_tracks':9,'pin_access_count':1,'pin_offset_phase':0,'tx_arrangement':'fold','vth0Scale':1}
        self.scope={'vector':self.save('vector.json',{'parameters':{'heightTracks':9,'accessCount':1,'accessPhase':0,'arrangement':'fold','nfetVth0Scale':1}}),'condition':{'processCorner':'TT','temperatureC':25,'vddV':1.8,'vssV':0}}
        self.plan={'branches':{'treatment':{'liberty':self.selected}}}
        self.cell={'identity':{'variables':self.variables},'workflowId':'workflow-1','masterName':self.master,'gds':gds,'liberty':self.selected,'evidence':{'characterization':rr}}
        self.workflow={'schemaVersion':'acg.candidate-workflow-inputs.v1','ownerId':'owner-1','variables':self.variables,'cells':[self.cell]}
        self.record={'id':'measurement-1','workflowInputs':self.save('workflow.json',self.workflow),'workflowId':'workflow-1','selectedLiberty':self.selected,'condition':self.scope['condition'],'result':rr,'expected':self.expected}
        self.evidence={'kind':'workflow-measured-characterization.v1','records':['measurement-1']}
    def save(self,name,data):
        p=self.root/name;p.write_text(data if isinstance(data,str) else json.dumps(data));return ref(p)
    def parser_sources(self):
        return {'measuredCharacterization':ref(m.__file__),'bridge':ref(m.bridge.__file__),'scanLibchar':ref(m.bridge.scan.__file__)}
    def registry(self):
        return self.save('registry.json',{'schemaVersion':'acg.platform-workflow-characterization-registry.v1','parserSources':self.parser_sources(),'records':[self.record]})
    def run_parser(self,registry=True):
        return a.measured_characterization(self.evidence,'treatment',self.plan,self.scope,self.registry() if registry else None)
    def rewrite_result(self):
        rr=self.save('bridge.json',self.result);self.record['result']=rr
        self.cell['evidence']['characterization']=rr
        self.record['workflowInputs']=self.save('workflow.json',self.workflow)
    def test_full_real_parser_complete_synthetic_cell(self):
        proof=self.run_parser();self.assertEqual(proof['masters'],[self.master]);self.assertEqual(proof['metricCount'],56)
        self.assertLessEqual(proof['maxRelativeDifference'],.05)
    def test_no_registry_is_missing(self):
        with self.assertRaises(a.MissingCharacterization):self.run_parser(False)
    def test_self_authorized_expected_rejected(self):
        self.evidence['expected']=self.expected
        with self.assertRaisesRegex(ValueError,'invalid keys'):self.run_parser()
    def test_duplicate_record_rejected(self):
        self.evidence['records']*=2
        with self.assertRaisesRegex(ValueError,'unique'):self.run_parser()
    def test_selected_missing_cell(self):
        text=Path(self.selected['path']).read_text();i=text.rfind('}')
        selected=self.save('larger.lib',text[:i]+'cell (unmeasured) { area : 1; }\n'+text[i:])
        self.plan['branches']['treatment']['liberty']=selected;self.record['selectedLiberty']=selected
        with self.assertRaisesRegex(a.MissingCharacterization,'unmeasured'):self.run_parser()
    def test_published_same_bytes_copies_bind(self):
        for key in ('gds','liberty'):
            self.cell[key]=self.save('published-'+key,Path(self.cell[key]['path']).read_text())
        self.record['workflowInputs']=self.save('published-workflow.json',self.workflow)
        self.assertEqual(self.run_parser()['masters'],[self.master])
    def test_published_changed_bytes_rejected(self):
        self.cell['gds']=self.save('wrong-published-gds','different')
        self.record['workflowInputs']=self.save('wrong-copy.json',self.workflow)
        with self.assertRaisesRegex(ValueError,'workflow measurement'):self.run_parser()
    def test_wrong_workflow_result(self):
        self.cell['evidence']['characterization']=self.selected
        self.record['workflowInputs']=self.save('workflow.json',self.workflow)
        with self.assertRaisesRegex(ValueError,'workflow measurement'):self.run_parser()
    def test_wrong_conditions(self):
        self.expected['conditions']['loadFarads']=[1e-14]
        with self.assertRaisesRegex(ValueError,'scientific conditions'):self.run_parser()
    def test_wrong_pex(self):
        self.expected['extractedNetlist']=self.expected['gds']
        with self.assertRaisesRegex(ValueError,'extraction evidence'):self.run_parser()
    def test_forged_pass_does_not_hide_five_percent(self):
        art=self.result['artifacts'];text=Path(art['directPathLiberty']['path']).read_text()
        def scale(match):
            return 'values ('+re.sub(r'[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?',lambda n:format(float(n[0])*1.2,'.15g'),match[1])+');'
        text=re.sub(r'values\s*\((.*?)\);',scale,text,flags=re.S)
        art['directPathLiberty']=self.save('changed-direct.lib',text)
        self.result['kpi_snapshot']['directMetrics']=m.bridge.reference_metrics(Path(art['directPathLiberty']['path']),self.expected['conditions'])
        self.rewrite_result()
        with self.assertRaisesRegex(ValueError,'fixed 5%'):self.run_parser()
    def test_changed_parser_digest_rejected(self):
        for key in self.parser_sources():
            registry=a.read_json(self.registry());registry['parserSources'][key]['sha256']='0'*64
            with self.assertRaisesRegex(ValueError,'changed'):
                a.measured_characterization(self.evidence,'treatment',self.plan,self.scope,self.save('bad-registry.json',registry))
    def test_foreign_loaded_parser_rejected(self):
        from unittest.mock import patch
        registry=self.registry()
        with patch.object(m,'__file__','/tmp/foreign-parser.py'):
            with self.assertRaisesRegex(ValueError,'foreign loaded'):
                a.measured_characterization(self.evidence,'treatment',self.plan,self.scope,registry)
    def test_wrong_treatment_vector_rejected(self):
        for name in self.variables:
            cell=copy.deepcopy(self.cell);cell['identity']['variables'][name]='different'
            workflow=copy.deepcopy(self.workflow);workflow['cells']=[cell]
            self.record['workflowInputs']=self.save('wrong-vector.json',workflow)
            with self.assertRaisesRegex(ValueError,'treatment architecture vector'):self.run_parser()
    def test_boolean_variable_not_numeric_identity(self):
        self.workflow['variables']={**self.variables,'pin_access_count':True}
        self.record['workflowInputs']=self.save('boolean-vector.json',self.workflow)
        with self.assertRaisesRegex(ValueError,'treatment architecture vector'):self.run_parser()
    def test_unapplied_controls_are_preserved_not_asserted_applied(self):
        self.workflow['unappliedControls']=['pin_access_count','pin_offset_phase','tx_arrangement','vth0Scale']
        self.record['workflowInputs']=self.save('controls.json',self.workflow)
        proof=self.run_parser()
        self.assertEqual(proof['workflowControls'][0]['unappliedControls'],self.workflow['unappliedControls'])
    def test_reference_does_not_require_research_generation_variables(self):
        self.plan['branches']['reference']=self.plan['branches']['treatment']
        self.workflow.pop('variables');self.cell.pop('identity')
        self.record['workflowInputs']=self.save('official-workflow.json',self.workflow)
        proof=a.measured_characterization(self.evidence,'reference',self.plan,self.scope,self.registry())
        self.assertEqual(proof['masters'],[self.master])
    def test_boolean_only_not_an_accepted_producer(self):
        self.evidence={'kind':'workflow-measured-characterization.v1','records':['measurement-1'],'pass':True}
        with self.assertRaisesRegex(ValueError,'invalid keys'):self.run_parser()

class OfficialMixedCoverage(WorkflowMeasurement):
    def official(self):
        source=self.save('official-source.lib','library(official) {\nvoltage_unit : "1V";\nnom_voltage : 1.8;\nnom_temperature : 25;\ncell(OFFICIAL) { area : 1; }\n}')
        record={'id':'official','kind':'official-library-provenance.v1','branch':'reference','selectedLiberty':source,
          'expected':{'sourceLiberty':source,'pdk':{'provider':'sky130','version':'v1','upstreamCommit':'a'*40,'inventory':self.save('pdk.json',{'version':'v1'})},'condition':self.scope['condition']}}
        self.plan['branches']['reference']={'liberty':source}
        registry=a.read_json(self.registry());registry['officialBaselines']=[record];registry['workflowInputs']=self.record['workflowInputs']
        registry['parserSources']['officialLibrary']=ref(Path(a.__file__).with_name('official_library_source_v1.py'))
        return registry
    def test_official_reference_entry(self):
        registry=self.official()
        proof=a.official_characterization({'kind':'official-library-provenance.v1','record':'official'},'reference',self.plan,self.scope,self.save('official-registry.json',registry))
        self.assertFalse(proof['measurementPerformed'])
        with self.assertRaisesRegex(ValueError,'reference-only'):
            a.official_characterization({'kind':'official-library-provenance.v1','record':'official'},'treatment',self.plan,self.scope,self.save('official-registry.json',registry))
    def mixed(self,changed=False):
        registry=self.official();text=Path(self.selected['path']).read_text();i=text.rfind('}')
        selected=self.save('mixed.lib',text[:i]+'cell(OFFICIAL) { area : '+('2' if changed else '1')+'; }\n'+text[i:])
        self.plan['branches']['treatment']['liberty']=selected;registry['records'][0]['selectedLiberty']=selected
        return registry
    def test_unchanged_official_treatment_inherits_source_only(self):
        proof=a.measured_characterization(self.evidence,'treatment',self.plan,self.scope,self.save('mixed-registry.json',self.mixed()))
        self.assertEqual(proof['masters'],['NAND','OFFICIAL'])
        self.assertFalse(proof['inheritedOfficialSources'][0]['measurementPerformed'])
    def test_changed_official_treatment_missing(self):
        registry=self.mixed(True)
        with self.assertRaisesRegex(a.MissingCharacterization,'OFFICIAL'):
            a.measured_characterization(self.evidence,'treatment',self.plan,self.scope,self.save('changed-registry.json',registry))

    def test_missing_generated_measurement_cannot_inherit_official(self):
        registry=self.mixed();snapshot=a.read_json(registry['workflowInputs'])
        snapshot['cells'].append({'workflowId':'missing-generated','masterName':'OFFICIAL'})
        registry['workflowInputs']=self.save('all-selected-workflows.json',snapshot)
        with self.assertRaisesRegex(a.MissingCharacterization,'OFFICIAL'):
            a.measured_characterization(self.evidence,'treatment',self.plan,self.scope,self.save('missing-generated-registry.json',registry))

    def test_selected_nominal_context_cannot_inherit(self):
        registry=self.mixed();old=self.plan['branches']['treatment']['liberty']
        selected=self.save('changed-nominal.lib',Path(old['path']).read_text().replace('nom_voltage : 1.8','nom_voltage : 1.7'))
        self.plan['branches']['treatment']['liberty']=selected;registry['records'][0]['selectedLiberty']=selected
        # Test the isolated context gate; the measured report separately binds selected tables.
        with self.assertRaisesRegex(ValueError,'nominal condition'):
            a.official_cell_copies(selected,registry['officialBaselines'][0]['expected']['sourceLiberty'])

if __name__=='__main__':unittest.main()
