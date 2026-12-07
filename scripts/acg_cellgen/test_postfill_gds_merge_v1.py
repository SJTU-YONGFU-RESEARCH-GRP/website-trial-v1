import sys,types
sys.modules.setdefault('pya',types.ModuleType('pya'))
import pytest
from postfill_gds_merge_v1 import check_inventory,verified_frame,sha
import json

def valid():return {'masterCounts':{'m':1},'masterOrigins':{'m':[0,0]},'dbuPerMicron':1000,'instances':[['u','m',[10,20],'R0','PLACED',[10,20,30,40]]]}
def test_exact_master_and_origin():assert check_inventory(valid(),{'m':{'sourceOriginNm':[0,0]}})=={'m':1}
def test_missing_master_and_bad_frame_fail():
 with pytest.raises(ValueError):check_inventory(valid(),{})
 x=valid();x['masterOrigins']['m']=[1.5,0]
 with pytest.raises(ValueError):check_inventory(x,{'m':{}})
def test_unsupported_orientation_and_duplicates_fail():
 x=valid();x['instances'][0][3]='MX'
 with pytest.raises(ValueError):check_inventory(x,{'m':{'sourceOriginNm':[0,0]}})
 x=valid();x['instances'].append(x['instances'][0]);x['masterCounts']['m']=2
 with pytest.raises(ValueError):check_inventory(x,{'m':{'sourceOriginNm':[0,0]}})


def test_source_frame_binding_and_tampering(tmp_path):
 def file(name,content):
  p=tmp_path/name;p.write_text(content);return {'path':str(p),'sha256':sha(p)}
 lef=file('a.lef','LEF');gds=file('a.gds','GDS')
 evidence={'schemaVersion':'acg.lef.evidence.v1','gdsSha256':gds['sha256'],'lefSha256':lef['sha256'],'topcell':'m','boundaryDbu':[7560,13600,10000,20000],'dbuUm':'0.00025'}
 er=file('ev.json','placeholder'); request=file('request.json',json.dumps({'gds':gds['path'],'lef':lef['path'],'evidence':er['path'],'subckt':'m'})); argv=['klayout','request='+request['path']]; execution=file('execution.json',json.dumps({'exitCode':0,'argv':argv})); bindings=file('bindings.json',json.dumps({'argv':argv,'bindings':{request['path']:request['sha256'],'writer':'abc'}})); evidence.update(requestSha256=request['sha256'],writerSha256='abc');er=file('ev.json',json.dumps(evidence));m={'gds':gds,'lef':lef,'frameEvidence':er,'top':'m','frameProvenance':{'request':request,'execution':execution,'bindings':bindings}}
 assert verified_frame('m',m,[lef])==[1890,3400]
 with pytest.raises(ValueError):verified_frame('m',m,[])
 evidence['gdsSha256']='0'*64;er=file('ev.json',json.dumps(evidence));m['frameEvidence']=er
 with pytest.raises(ValueError):verified_frame('m',m,[lef])
