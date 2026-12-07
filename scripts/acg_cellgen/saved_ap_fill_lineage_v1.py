"""Authenticate saved-AP detail and its exact common replay ancestry."""
import json
from paired_split_pdn_handoff_v5 import checked
import saved_ap_detail_request_v1 as detail

def verify(evidence, branch, replay, candidate=None):
 if branch not in ('reference','treatment'): raise ValueError('invalid branch')
 result=detail.verify(**evidence)
 if result.get('schema')!='acg.saved-ap-detail-result.v1' or result.get('branch')!=branch: raise ValueError('wrong saved-AP detail predecessor')
 if candidate is not None and result.get('candidate')!=candidate: raise ValueError('detail candidate mismatch')
 checked(result['candidate'])
 request=json.loads(checked(evidence['request_ref']).read_text())
 base=json.loads(checked(request['baseRequest']).read_text())
 glob=json.loads(checked(base['previousRequest']).read_text())
 if base.get('stage')!='detail' or base.get('branch')!=branch or glob.get('stage')!='global' or glob.get('branch')!=branch or glob.get('splitEvidence',{}).get('cts')!=replay: raise ValueError('saved-AP replay ancestry mismatch')
 return result
