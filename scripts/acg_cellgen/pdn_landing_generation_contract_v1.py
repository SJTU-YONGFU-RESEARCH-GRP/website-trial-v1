"""Validate a generation checkpoint; this does not establish PG connectivity."""
import hashlib,json
from pathlib import Path
NAMES=("striped-checkpoint.odb","candidate.odb","ledger.json","stripe-extensions.json","edge-candidates.json","rejected-stripe-extensions.json","edge-operands-digest.json","inventory-diff.json","phase-times.jsonl")
def digest(p):
 h=hashlib.sha256()
 with open(p,"rb") as f:
  for block in iter(lambda:f.read(1048576),b""):h.update(block)
 return h.hexdigest()
def validate_checkpoint(request, request_sha):
 out=Path(request["outputDir"])
 result=json.loads((out/"generation-result.json").read_text())
 if result.get("schema")!="acg.placed-pdn-generation-result.v1" or result.get("status")!="CHECKPOINT_ONLY" or result.get("eligibleForFlow") is not False or result.get("diagnosticOnly") is not True or result.get("requestSha256")!=request_sha:raise ValueError("invalid checkpoint identity or scope")
 expected={str(out/n) for n in NAMES}
 artifacts=result.get("artifacts")
 if not isinstance(artifacts,dict) or set(artifacts)!=expected:raise ValueError("checkpoint artifact inventory mismatch")
 for name,sha in artifacts.items():
  if digest(name)!=sha:raise ValueError("checkpoint artifact changed: "+name)
 if result.get("candidateOdbSha256")!=artifacts[str(out/"candidate.odb")]:raise ValueError("candidate identity mismatch")
 return result
