"""Bind an independently prepared readback to its authenticated generation.

Preparation only: no native execution or change to the readback manifest.
"""
import argparse,json
from pathlib import Path
from physical_continuation_advance_v2 import checked,reference,generation_evidence
from pdn_landing_split_readback_v3 import check

def prepare(branch,generation_ref,manifest_ref,output):
 if branch not in ('reference','treatment'):raise ValueError('invalid branch')
 evidence=json.loads(checked(generation_ref).read_text());req=generation_evidence(evidence,branch)
 manifest=json.loads(checked(manifest_ref).read_text());check(manifest)
 if manifest.get('originalRequest')!=req['path'] or manifest.get('bindings',{}).get(req['path'])!=req['sha256']:raise ValueError('readback generation mismatch')
 out=Path(output)
 if not out.is_absolute() or out.exists():raise ValueError('fresh absolute output required')
 payload={'schema':'acg.physical-continuation-advanced.v1','stage':'pdn-readback','branch':branch,'request':manifest_ref,'predecessorEvidence':generation_ref,'nativeExecuted':False,'schedulerLeaseRequired':True,'eligibleForFlow':False,'eligibleForPpa':False}
 out.parent.mkdir(parents=True,exist_ok=True)
 with out.open('x') as f:json.dump(payload,f,sort_keys=True,indent=2);f.write('\n')
 return reference(out)
if __name__=='__main__':
 p=argparse.ArgumentParser()
 for n in ('branch','generation','manifest','output'):p.add_argument('--'+n,required=True)
 a=p.parse_args();print(json.dumps(prepare(a.branch,reference(a.generation),reference(a.manifest),a.output),sort_keys=True))
