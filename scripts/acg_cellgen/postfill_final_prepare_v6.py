"""Prepare an actual filled-ODB/GDS final audit, without authorizing native work."""
import argparse,json
from pathlib import Path
from paired_split_pdn_handoff_v5 import checked,sha
import physical_fill_provenance_v6 as fill
import postfill_merge_provenance_v8 as merge
import physical_continuation_closure_v1 as closure
HERE=Path(__file__).resolve().parent
SUP=Path('/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1/supervisor.py')
def ref(p):
 p=Path(p).resolve();return {'path':str(p),'sha256':sha(p)}
def prepare(config_ref,work):
 c=json.loads(checked(config_ref).read_text())
 if c.get('schema')!='acg.postfill-final-preparation-input.v1' or c.get('branch') not in ('reference','treatment'):raise ValueError('invalid preparation')
 f=fill.verify(**c['fillEvidence']);m=merge.verify(**c['mergeEvidence'])
 if f['candidate']!=m['inputOdb']:raise ValueError('filled ODB differs from GDS source')
 fill_request=json.loads(checked(c['fillEvidence']['request']).read_text())
 if fill_request['branch']!=c['branch'] or fill_request['fillerPolicy']!=c['fillerPolicy']:raise ValueError('branch/filler policy lineage differs')
 plan=json.loads(checked(fill_request['replay']['plan']).read_text());branch=plan['branches'][c['branch']]
 manifest={'branch':c['branch'],'closureAudit':{'customLefFiles':branch['lefs']+branch['additionalLefs']+list(fill_request['fillerLefs'].values()),'customLibertyFiles':[branch['library']]},'finalAllowedMasters':f['allowedMasters']}
 root=Path(work)
 if not root.is_absolute() or root.exists():raise ValueError('fresh absolute output required')
 if type(c.get('timeoutSeconds')) is not int or not 1<=c['timeoutSeconds']<=1200:raise ValueError('invalid timeout')
 root.mkdir(parents=True);mp=root/'manifest.json';mp.write_text(json.dumps(manifest,sort_keys=True,indent=2)+'\n')
 refs=[checked(config_ref),checked(c['openroad']),checked(f['candidate']),checked(c['fillerPolicy']),mp,SUP]
 refs += [checked(x) for x in list(c['fillEvidence'].values())+list(c['mergeEvidence'].values())+c.get('extraBindings',[])]
 bindings=closure.closure([HERE/'postfill_final_native_v9.py',HERE/'postfill_final_runner_v9.py'])
 for p in refs:bindings[str(p.resolve())]=sha(p)
 q={'schema':'acg.postfill-final-native-request.v2','branch':c['branch'],'eligibleForFlow':False,'timeoutSeconds':c['timeoutSeconds'],'openroad':c['openroad']['path'],'finalOdb':f['candidate'],'fillEvidence':c['fillEvidence'],'manifest':ref(mp),'fillerPolicy':c['fillerPolicy'],'output':str(root/'native'),'bindings':dict(sorted(bindings.items()))}
 for src,dst in [('request_ref','mergeRequest'),('result_ref','mergeResult'),('invocation_ref','mergeInvocation'),('process_ref','mergeProcess')]:q[dst]=c['mergeEvidence'][src]
 path=root/'request.json';path.write_text(json.dumps(q,sort_keys=True,indent=2)+'\n')
 return {'schema':'acg.postfill-final-prepared.v1','request':ref(path),'candidate':f['candidate'],'actualGds':m['candidate'],'eligibleForFlow':False,'eligibleForPpa':False}
def main():
 p=argparse.ArgumentParser();p.add_argument('--config',required=True);p.add_argument('--work',required=True);a=p.parse_args();print(json.dumps(prepare(ref(a.config),a.work),sort_keys=True))
if __name__=='__main__':main()
