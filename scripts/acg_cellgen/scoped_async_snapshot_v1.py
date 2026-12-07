"""Rebind only byte-identical scoped helper paths for an isolated execution."""
import copy,json
from pathlib import Path
import scoped_async_runtime_v1 as scoped
from paired_physical_flow_v1 import checked,reference

def rebind_helpers(policy,targets):
 original=policy['helpers']
 if len(original)!=len(scoped.HELPERS) or len(targets)!=len(original):
  raise ValueError('complete scoped closure required')
 for source,target,name in zip(original,targets,scoped.HELPERS):
  checked(source);checked(target)
  if Path(source['path']).name!=name or Path(target['path']).name!=name:
   raise ValueError('scoped helper order/name differs')
  if source['sha256']!=target['sha256']:
   raise ValueError('scoped helper bytes differ')
 derived=copy.deepcopy(policy);derived['helpers']=targets
 return derived

def execution_manifest(manifest,output):
 original_ref=manifest['activity']['policy']
 original=json.loads(checked(original_ref).read_text())
 if original!=scoped.policy_payload(original['sourceMapping'],original['helpers']):
  raise ValueError('original scoped policy semantics differ')
 root=Path(scoped.__file__).resolve().parent
 targets=[reference(root/name) for name in scoped.HELPERS]
 derived=rebind_helpers(original,targets)
 if derived!=scoped.policy_payload(original['sourceMapping'],targets):
  raise ValueError('derived scoped policy semantics differ')
 path=Path(output)/'execution-operating-policy.json'
 if path.exists():raise ValueError('fresh execution policy required')
 path.write_text(json.dumps(derived,indent=2)+'\n')
 result=copy.deepcopy(manifest);result['activity']['policy']=reference(path)
 scoped.validate(result) # Original path guard now authenticates the actual import closure.
 semantic=copy.deepcopy(original);semantic.pop('helpers')
 proof=dict(schemaVersion='acg.scoped-helper-snapshot-rebind.v1',
  originalPolicy=original_ref,executionPolicy=reference(path),
  semanticDigest=scoped.digest(semantic),sourceHelpers=original['helpers'],
  executionHelpers=targets,byteIdenticalHelpers=True,scientificPolicyUnchanged=True)
 return result,proof
