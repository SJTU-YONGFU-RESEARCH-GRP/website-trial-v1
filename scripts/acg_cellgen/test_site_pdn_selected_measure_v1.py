import hashlib, importlib.util, json, sys
from pathlib import Path
import pytest


def ref(p): return {'path':str(p), 'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}

def test_selected_measurement_covers_fixture_gds_and_rejects_missing(monkeypatch,tmp_path):
    source=Path(__file__).with_name('site_pdn_selected_measure_v1.py'); target=tmp_path/source.name; target.write_bytes(source.read_bytes())
    (tmp_path/'common_site_pdn.py').write_text('')
    (tmp_path/'support_role_resolver.py').write_text('')
    (tmp_path/'research_site_pdn_geometry_v1.py').write_text('''\nimport json\nfrom pathlib import Path\nPOLICY={'orientations':['R0'],'rowPitchHeights':2,'railPolicy':'continuous-followpin-bridges-gaps-v1'}\ndef checked(x): return Path(x['path']).read_bytes()\ndef hash_large(x): checked(x)\ndef derive(a,b,names):
 if names != ['cell']: raise ValueError('selected master inventory missing or invalid')
 return {'dbuPerUm':1000,'masters':[{'name':'cell','pg':[]}]}\n''')
    (tmp_path/'research_site_pdn_measure_v1.py').write_text('''\nMETAL=(68,20)\nLABELS={(68,5)}\nclass Region:\n def __sub__(self,x): return self\n def is_empty(self): return True\n def area(self): return 4\n def each(self): return [self]\n def inside(self,x): return True\ndef pin_regions(master,dbu,pya): return {'VDD':Region(),'VSS':Region()}\ndef geometry(layout,cell,pya): return {METAL:Region()},{((68,5),'VDD',1,1):1,((68,5),'VSS',2,2):1}\n''')
    pya=type('Pya',(),{'Layout':lambda self:type('Layout',(),{'read':lambda self,p:None,'cell':lambda self,n:type('Cell',(),{'flatten':lambda self,*x:None})() if n=='cell' else None})(),'Point':lambda self,x,y:(x,y)})()
    monkeypatch.setitem(sys.modules,'pya',pya)
    for n in ['common_site_pdn','support_role_resolver','research_site_pdn_geometry_v1','research_site_pdn_measure_v1']: monkeypatch.delitem(sys.modules,n,raising=False)
    # The producer populates sys.modules directly. Register cleanup even when
    # those names were absent at the beginning of this test.
    for module in ('common_site_pdn','support_role_resolver','research_site_pdn_geometry_v1','research_site_pdn_measure_v1'):
        monkeypatch.setitem(sys.modules,module,None)
        del sys.modules[module]
    def write(name,content): p=tmp_path/name;p.write_text(content);return ref(p)
    tech=write('tech','tech');lef=write('lef','lef');gds=write('gds','gds')
    fixture=write('fixture',json.dumps({'schemaVersion':'acg.common-site-pdn.v1','inputSha256':{'tech':tech['sha256'],'lef':lef['sha256']}}))
    policy={'orientations':['R0'],'rowPitchHeights':2,'railPolicy':'continuous-followpin-bridges-gaps-v1'}
    q={'schemaVersion':'acg.site-pdn-selected-measure-request.v1','technologyLef':tech,'selectedLef':lef,'commonGds':gds,'fixture':fixture,'placement':policy,'selectedMasters':['cell'],'sources':[ref(tmp_path/(n+'.py')) for n in ['common_site_pdn','support_role_resolver','research_site_pdn_geometry_v1','research_site_pdn_measure_v1']]}
    r=write('request',json.dumps(q)); spec=importlib.util.spec_from_file_location('selected_test',target);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    result=mod.run(r,str(tmp_path/'out')); assert result['masters']['cell']['pgGeometryVerified'] is True
    assert set(result['masters']['cell']['typedSupplies'])=={'VDD','VSS'}
    for n in ['common_site_pdn','support_role_resolver','research_site_pdn_geometry_v1','research_site_pdn_measure_v1']: monkeypatch.delitem(sys.modules,n,raising=False)
    q['selectedMasters']=['cell','absent']; r=write('request',json.dumps(q))
    with pytest.raises(ValueError,match='selected master inventory'): mod.run(r,str(tmp_path/'bad'))


def test_official_well_access_and_rail_polarity():
    db = pytest.importorskip('klayout.db')
    import research_site_pdn_measure_v1 as measure
    from site_pdn_selected_measure_v1 import sky130hd_supplies
    pins = [('VPWR','POWER','met1',12,(68,20),(68,5)),
            ('VGND','GROUND','met1',0,(68,20),(68,5)),
            ('VPB','POWER','nwell',9,(64,20),(64,5)),
            ('VNB','GROUND','pwell',2,(122,16),(64,59))]
    regions,labels = {},{}
    master = {'name':'sky130_fd_sc_hd__fixture','pg':[]}
    for name,kind,layer,y,gds,label in pins:
        rect = [0,y,2,y+2]
        master['pg'].append({'name':name,'kind':kind,'rectangles':[[layer,*rect]]})
        regions.setdefault(gds,db.Region()).insert(db.Box(*[v*4 for v in rect]))
        labels[label,name,4,(y+1)*4] = 1
    def run():
        return sky130hd_supplies(master,1000,regions,labels,measure,db)
    result = run()
    assert result['typedSupplies']['VSS']['pin']=='VGND'
    assert set(result['wellPins'])=={'VPB','VNB'}
    master['pg'][0]['kind']='GROUND'
    with pytest.raises(ValueError,match='ambiguous'):
        run()
    master['pg'][0]['kind']='POWER'
    regions[(122,16)]=regions[(122,16)].moved(1,0)
    with pytest.raises(ValueError,match='pwell outside'):
        run()
