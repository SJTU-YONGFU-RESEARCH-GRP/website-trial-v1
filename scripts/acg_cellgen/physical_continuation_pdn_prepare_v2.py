"""Prepare split-PDN generation from an authenticated fresh reconnect; no native work."""
import argparse,json
from pathlib import Path
from paired_split_pdn_handoff_v4 import checked,sha
import paired_reconnect_provenance_v4 as reconnect
import pdn_landing_generation_prepare_v1 as generation

def ref(p):
 p=Path(p).resolve();return {'path':str(p),'sha256':sha(p)}

def prepare(evidence_ref,source_ref,technology_ref,openroad_ref,work):
 evidence=json.loads(checked(evidence_ref).read_text());source=json.loads(checked(source_ref).read_text())
 checked(technology_ref);checked(openroad_ref)
 actual=reconnect.verify(**evidence);candidate=actual['candidate'];checked(candidate)
 bindings=source.get('bindings')
 if not isinstance(bindings,dict) or not bindings:raise ValueError('source closure missing')
 for p,h in bindings.items():
  if not Path(p).is_absolute() or sha(p)!=h:raise ValueError('source closure changed')
 if bindings.get(technology_ref['path'])!=technology_ref['sha256']:raise ValueError('technology not source bound')
 root=Path(work)
 if not root.is_absolute() or root.exists():raise ValueError('fresh absolute output required')
 root.mkdir(parents=True)
 bindings=dict(bindings);bindings[candidate['path']]=candidate['sha256']
 for r in (evidence_ref,source_ref,technology_ref,openroad_ref):bindings[r['path']]=r['sha256']
 derived=root/'source-manifest.json';derived.write_text(json.dumps({'schema':'acg.pdn-reconnect-source-closure.v1','reconnectEvidence':evidence_ref,'reconnectCandidate':candidate,'bindings':dict(sorted(bindings.items()))},indent=2,sort_keys=True)+'\n')
 req=root/'generation-request.json';out=root/'native'
 generation.prepare(candidate['path'],technology_ref['path'],str(derived),openroad_ref['path'],str(out),str(req),250000,1200)
 result={'schema':'acg.authenticated-split-pdn-preparation.v1','reconnectEvidence':evidence_ref,'candidate':candidate,'derivedSource':ref(derived),'generationRequest':ref(req),'eligibleForFlow':False,'eligibleForPpa':False}
 path=root/'preparation.json';path.write_text(json.dumps(result,indent=2,sort_keys=True)+'\n');return ref(path)

def main():
 p=argparse.ArgumentParser()
 for n in ('reconnect-evidence','source-manifest','technology','openroad','work'):p.add_argument('--'+n,required=True)
 a=p.parse_args();print(json.dumps(prepare(ref(a.reconnect_evidence),ref(a.source_manifest),ref(a.technology),ref(a.openroad),a.work),sort_keys=True))
if __name__=='__main__':main()
