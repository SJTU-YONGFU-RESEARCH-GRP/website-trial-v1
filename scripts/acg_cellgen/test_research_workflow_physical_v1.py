"""Synthetic workflow geometry parser fixtures; no PV or native experiment."""
import copy
import hashlib
import json
from pathlib import Path
import pytest
import research_workflow_physical_v1 as p
from test_common_gds_assembly import library

class Fixture:
    def __init__(self,root):
        self.root=root
        self.gds=self.save('source.gds',library('NAND'))
        self.lef=self.save('source.lef','MACRO NAND\n PIN A\n DIRECTION INPUT ;\n END A\n PIN Y\n DIRECTION OUTPUT ;\n END Y\nEND NAND\n')
        self.generation=self.save('generation.json',{})
        self.evidence=self.save('lef.json',{'schemaVersion':'acg.lef.evidence.v1','topcell':'NAND','subckt':'nand_source','netlistSha256':'a'*64,'manifestSha256':self.generation['sha256'],'gdsSha256':self.gds['sha256'],'lefSha256':self.lef['sha256'],'pinDirections':{'A':'INPUT','Y':'OUTPUT'}})
        self.reports=[self.save('report'+str(i)+'.xml',f'<report-database><top-cell>NAND</top-cell><generator>deck{i}</generator><categories><category><name>nwell.1</name></category></categories><items/></report-database>') for i in range(2)]
        self.decks=['b'*64,'c'*64]
        self.summary={'schema_version':2,'pass':True,'overall_status':'PASS','topcell':'NAND','input_sha256':{'/work/input/cell.gds':self.gds['sha256']},'drc':{'pass':True,'coverage_schema':'sky130.open-pdk-drc.v2','gds_sha256':self.gds['sha256'],'decks':[{'id':name,'status':'PASS','marker_count':0,'groups':['FEOL','BEOL','OFFGRID'],'deck_sha256':deck,'report_sha256':report['sha256']} for name,deck,report in zip(('sky130A_mr','sky130A_feol'),self.decks,self.reports)]},'lvs':{'pass':True,'status':'PASS','exit_code':0,'named_ports':{'pass':True,'expected':['A','Y'],'missing':[],'extra':[],'disconnected':[]},'pin_bindings':{'pass':True,'policy':'exact top port correspondence; symmetric alternate mappings fail closed','mismatches':[],'pairs':[['A','A','Match'],['Y','Y','Match']]}}}
        self.pv=self.save('pv.json',self.summary)
        self.cell={'workflowId':'w1','masterName':'NAND','identity':{'cellName':'nand_source','sourceHashes':{'netlist':'a'*64}},'gds':self.gds,'lef':self.lef,'evidence':{'generation':self.generation,'lefEvidence':self.evidence,'pv':self.pv,'drcReports':self.reports}}
        self.workflow={'schemaVersion':'acg.candidate-workflow-inputs.v1','ownerId':'owner','cells':[self.cell]}
        self.record={'id':'r1','kind':'workflow-pv','branch':'treatment','workflowInputs':self.save('workflow.json',self.workflow),'workflowId':'w1','selectedGds':self.gds,'selectedLef':self.lef,'expected':{'master':'NAND','sourceGds':self.gds,'sourceLef':self.lef,'lefEvidence':self.evidence,'pvSummary':self.pv,'drcReports':self.reports,'drcDeckSha256':self.decks}}
        self.plan={'common':{'gds':self.gds},'branches':{'treatment':{'lef':self.lef}}}
        self.request={'kind':'workflow-physical.v1','records':['r1']}
    def save(self,name,value):
        file=self.root/name
        file.write_bytes(value if isinstance(value,bytes) else (value if isinstance(value,str) else json.dumps(value)).encode())
        return {'path':str(file),'sha256':hashlib.sha256(file.read_bytes()).hexdigest()}
    def registry(self):
        sources={k:{'path':str(Path(p.__file__).with_name(n)),'sha256':hashlib.sha256(Path(p.__file__).with_name(n).read_bytes()).hexdigest()} for k,n in p.SOURCES.items()}
        return self.save('registry.json',{'schemaVersion':'acg.platform-workflow-physical-registry.v1','parserSources':sources,'records':[self.record]})
    def run(self,masters=None):return p.selected_geometry(self.request,self.plan,'treatment',masters or ['NAND'],self.registry())
    def update_pv(self):
        self.pv=self.save('pv-changed.json',self.summary);self.record['expected']['pvSummary']=self.pv
        self.cell['evidence']['pv']=self.pv;self.record['workflowInputs']=self.save('workflow-updated.json',self.workflow)

@pytest.fixture
def f(tmp_path):return Fixture(tmp_path)

def test_complete_real_binary_and_reports(f):
    result=f.run();assert result['masters']==['NAND'] and result['records'][0]['facts']['drcMarkerCounts']==[0,0]

def test_missing_registry(f):
    with pytest.raises(p.MissingPhysical):p.selected_geometry(f.request,f.plan,'treatment',['NAND'],None)

def test_single_cell_not_full_library(f):
    lef=f.save('larger.lef',Path(f.lef['path']).read_text()+'MACRO OTHER\nEND OTHER\n')
    f.plan['branches']['treatment']['lef']=lef;f.record['selectedLef']=lef
    with pytest.raises(p.MissingPhysical,match='OTHER'):f.run(['NAND','OTHER'])

@pytest.mark.parametrize('change',('gds','lef','pv-gds','pv-top','ports','deck','report','markers','empty-rules','wrong-top','same-deck','identity','workflow','duplicate','source'))
def test_tamper_rejected(f,change):
    if change=='gds':
        ref=f.save('wrong.gds',library('NAND',point=2));f.plan['common']['gds']=ref;f.record['selectedGds']=ref
    if change=='lef':
        ref=f.save('wrong.lef',Path(f.lef['path']).read_text().replace('INPUT','INOUT'));f.plan['branches']['treatment']['lef']=ref;f.record['selectedLef']=ref
    if change=='pv-gds':f.summary['drc']['gds_sha256']='0'*64;f.update_pv()
    if change=='pv-top':f.summary['topcell']='OTHER';f.update_pv()
    if change=='ports':f.summary['lvs']['pin_bindings']['pairs'][0][1]='Y';f.update_pv()
    if change=='deck':f.record['expected']['drcDeckSha256'][0]='0'*64
    if change=='report':f.summary['drc']['decks'][0]['report_sha256']='0'*64;f.update_pv()
    if change in ('markers','empty-rules','wrong-top','same-deck'):
        xml = Path(f.reports[0]['path']).read_text()
        old,new = {'markers':('<items/>','<items><item/></items>'),
                   'empty-rules':('<category><name>nwell.1</name></category>',''),
                   'wrong-top':('<top-cell>NAND','<top-cell>NOR'),
                   'same-deck':('deck0','deck1')}[change]
        assert old in xml
        f.reports[0]=f.save('changed.xml',xml.replace(old,new))
        f.record['expected']['drcReports']=f.reports;f.cell['evidence']['drcReports']=f.reports
        f.summary['drc']['decks'][0]['report_sha256']=f.reports[0]['sha256'];f.update_pv()
    if change=='identity':f.cell['masterName']='OTHER';f.record['workflowInputs']=f.save('bad-workflow.json',f.workflow)
    if change=='workflow':f.record['workflowId']='different'
    if change=='duplicate':f.request['records']*=2
    if change=='source':
        registry=p.read_json(f.registry());registry['parserSources']['geometry']['sha256']='0'*64
        with pytest.raises(ValueError):p.selected_geometry(f.request,f.plan,'treatment',['NAND'],f.save('bad-registry.json',registry))
        return
    with pytest.raises(ValueError):f.run()

def test_published_copy_paths(f):
    for name in ('gds','lef'):f.cell[name]=f.save('published-'+name,Path(f.cell[name]['path']).read_bytes())
    f.record['workflowInputs']=f.save('published-workflow.json',f.workflow)
    assert f.run()['masters']==['NAND']

def official_fixture(f):
    lib=f.save('official.lib','library(base) {\nvoltage_unit : "1V";\nnom_voltage : 1.8;\nnom_temperature : 25;\ncell(NAND) { area : 1; }\n}')
    f.plan['branches']['treatment']['liberty']=lib
    f.record={k:v for k,v in f.record.items() if k not in ('workflowInputs','workflowId')}
    f.record.update(kind='official-library-provenance.v1',selectedLiberty=lib,expected={'masters':['NAND'],'sourceGds':[f.gds],'sourceLef':f.lef,'sourceLiberty':lib,
        'pdk':{'provider':'sky130','version':'v1','upstreamCommit':'a'*40,'inventory':f.save('inventory.json',{'version':'v1'})},
        'condition':{'processCorner':'tt','temperatureC':25,'vddV':1.8,'vssV':0}})
    registry=p.read_json(f.registry());q=Path(p.__file__).with_name('official_library_source_v1.py')
    registry['parserSources']['officialLibrary']={'path':str(q),'sha256':hashlib.sha256(q.read_bytes()).hexdigest()}
    return registry

def test_official_baseline_is_separate_fixed_origin(f):
    registry=official_fixture(f)
    result=p.selected_geometry(f.request,f.plan,'treatment',['NAND'],f.save('official-registry.json',registry),{'condition':f.record['expected']['condition']})
    assert result['records'][0]['facts']['measurementPerformed'] is False

def test_official_changed_liberty_cannot_inherit(f):
    registry=official_fixture(f)
    lib=f.save('changed.lib',Path(f.plan['branches']['treatment']['liberty']['path']).read_text().replace('area : 1','area : 2'))
    f.plan['branches']['treatment']['liberty']=lib;registry['records'][0]['selectedLiberty']=lib
    with pytest.raises(ValueError,match='official cell changed'):
        p.selected_geometry(f.request,f.plan,'treatment',['NAND'],f.save('changed-registry.json',registry),{'condition':f.record['expected']['condition']})
