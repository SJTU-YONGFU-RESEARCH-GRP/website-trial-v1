import hashlib
import pytest
import staged_router_access_v1 as a
import router_access_policy_v2 as v

class Master:
    def __init__(self,name): self.name=name
    def getName(self): return self.name
class Inst:
    def __init__(self,name,master,orient,location): self.name,self.master,self.orient,self.location=name,master,orient,location
    def getName(self): return self.name
    def getMaster(self): return Master(self.master)
    def getOrient(self): return self.orient
    def getLocation(self): return self.location
class Block:
    def __init__(self,instances): self.instances=instances
    def getInsts(self): return self.instances

def entry(count=1,phase=0): return dict(count=count,phase=phase,normalizedSha256='a'*64)

def test_derive_vectors_only_for_actual_matching_masters():
    block=Block([Inst('x','A','R0',[0,0]),Inst('y','B','MX',[460,2700]),Inst('z','official','R0',[0,0])])
    result=a.vectors(block,{'A':entry(),'B':entry(2,1),'absent':entry()})
    assert set(result)=={'A','B'}
    assert result['B']['instances']=={'y':{'orientation':'MX','bboxLocationNm':[460,2700]}}
    assert a.vectors(block,{'absent':entry()})=={}

def test_bad_matching_instance_or_missing_policy_fails():
    with pytest.raises(ValueError): a.vectors(Block([Inst('x','A','R90',[0,0])]),{'A':entry()})
    with pytest.raises(ValueError): a.vectors(Block([Inst('x','A','R0',[0,0])]),{'A':{}})

def test_annotate_exact_pins_and_roundtrip():
    text='VERSION 5.8 ;\nMACRO A\n  PIN D\n  END D\nEND A\nEND LIBRARY\n'
    value={'schemaVersion':v.SCHEMA,'count':1,'phase':0,'globalGridNm':dict(v.GRID),'gdsSha256':'a'*64,'profileSha256':'b'*64,'vectorSha256':'c'*64,'masterGeometrySha256':'d'*64,'signalPins':['D'],'unannotatedLefSha256':hashlib.sha256(text.encode()).hexdigest(),'nativeAccessSha256':'e'*64,'selectionMode':'exact-native-centers','geometryProfile':v.GEOMETRY_PROFILE}
    annotated=a.annotate_lef(text,{'A':value})
    parsed=v.parse_lef_policies(annotated)
    assert v.decode_policy(parsed['A']['raw'])==value and parsed['A']['pins']=={'D':'signal'}
    assert v.unannotated_lef(annotated)==text
    with pytest.raises(ValueError): a.annotate_lef(text,{'B':value})
    with pytest.raises(ValueError): a.annotate_lef(text,{'A':dict(value,signalPins=['Z'])})

def test_filtered_checkpoint_is_sealed_before_fresh_process(monkeypatch, tmp_path):
    import fresh_detail_route_v1 as detail
    events=[]
    monkeypatch.setattr(detail, 'ref', lambda p: {'path':str(p),'sha256':'a'*64})
    monkeypatch.setattr(detail.flow, 'write_new', lambda p,v: events.append(('seal',v)))
    def execv(binary, argv):
        events.append(('exec',binary,argv))
        raise RuntimeError('mock fresh process')
    monkeypatch.setattr(detail.os, 'execv', execv)
    q={'effective':{'openroad':{'path':'/openroad'}},'source':{'path':'/detail.py'}}
    req={'path':'/request','sha256':'b'*64}
    prepared={'checkpoint':'/filtered.odb','annotatedCheckpoint':'/annotated.odb','report':'/filter.json','annotatedLef':'/annotated.lef','masters':['A']}
    with pytest.raises(RuntimeError,match='mock fresh process'):
        detail.exec_filtered(q,req,'treatment',tmp_path,prepared,{'path':'/global','sha256':'c'*64})
    assert [event[0] for event in events]==['seal','exec']
    assert events[0][1]['checkpoint']['path']=='/filtered.odb'
    assert events[1][2][-5:]==['native-filtered','/request','b'*64,'treatment',str(tmp_path)]

def test_existing_unrelated_property_definitions_roundtrip():
    text='PROPERTYDEFINITIONS\n  LIBRARY other STRING ;\nEND PROPERTYDEFINITIONS\nMACRO A\n  PIN D\n  END D\nEND A\n'
    p={'schemaVersion':v.SCHEMA,'count':1,'phase':0,'globalGridNm':dict(v.GRID),'gdsSha256':'a'*64,'profileSha256':'b'*64,'vectorSha256':'c'*64,'masterGeometrySha256':'d'*64,'signalPins':['D'],'unannotatedLefSha256':hashlib.sha256(text.encode()).hexdigest(),'nativeAccessSha256':'e'*64,'selectionMode':'exact-native-centers','geometryProfile':v.GEOMETRY_PROFILE}
    assert v.unannotated_lef(a.annotate_lef(text,{'A':p}))==text

def test_branch_independent_macro_source_matching(tmp_path):
    candidate='MACRO A\n PIN D\n  DIRECTION INPUT ;\n END D\nEND A\n'
    source=tmp_path/'source.lef'; source.write_text(candidate)
    branch=tmp_path/'branch.lef'; branch.write_text(candidate+'MACRO B\nEND B\n')
    policy={'A':{'lef':str(source)}}
    assert a.applicable_policies(policy,str(branch),lambda x:x)==policy
    branch.write_text(candidate.replace('INPUT','OUTPUT'))
    assert a.applicable_policies(policy,str(branch),lambda x:x)=={}
    branch.write_text('MACRO B\nEND B\n')
    assert a.applicable_policies(policy,str(branch),lambda x:x)=={}
    branch.write_text(candidate+candidate)
    with pytest.raises(ValueError,match='duplicate'): a.applicable_policies(policy,str(branch),lambda x:x)
