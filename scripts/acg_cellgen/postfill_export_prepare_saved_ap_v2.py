"""Prepare a native export only from an authenticated actual filled ODB."""
import argparse,json
from pathlib import Path
from paired_split_pdn_handoff_v5 import checked,sha
import physical_fill_provenance_saved_ap_v1 as fill
import physical_continuation_closure_v1 as closure
HERE=Path(__file__).resolve().parent
SUP=Path('/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1/supervisor.py')
def ref(p):
 p=Path(p).resolve();return {'path':str(p),'sha256':sha(p)}
def prepare(config_ref,work):
 c=json.loads(checked(config_ref).read_text());branch=c.get('branch')
 if c.get('schema')!='acg.postfill-export-preparation-input.v1' or branch not in ('reference','treatment'):raise ValueError('invalid export preparation')
 proof=fill.verify(**c['fillEvidence']);candidate=proof['candidate'];checked(candidate)
 request=Path(c['fillEvidence']['request']['path']);fillq=json.loads(request.read_text())
 if fillq['branch']!=branch:raise ValueError('fill branch mismatch')
 tool=checked(c['openroad']);root=Path(work)
 if not root.is_absolute() or root.exists():raise ValueError('fresh absolute output required')
 root.mkdir(parents=True)
 bindings=closure.closure([HERE/'postfill_native_export_saved_ap_v1.py',HERE/'postfill_export_runner_saved_ap_v1.py',HERE/'postfill_export_provenance_saved_ap_v1.py',HERE/'postfill_gds_merge_saved_ap_v1.py',HERE/'postfill_merge_runner_saved_ap_v1.py',HERE/'postfill_merge_provenance_saved_ap_v1.py',HERE/'postfill_merge_prepare_saved_ap_v1.py',HERE/'postfill_merge_frame_binding_saved_ap_v1.py',HERE/'postfill_source_frame_audit_saved_ap_v1.py'])
 for p in [SUP,tool,checked(c['klayout']),checked(config_ref),checked(candidate)]+[checked(x) for x in list(c['fillEvidence'].values())+c.get('extraBindings',[])]:bindings[str(p.resolve())]=sha(p)
 q={'fillProtocol':'acg.saved-ap-fill.v1','schema':'acg.postfill-native-export-request.v2','branch':branch,'eligibleForFlow':False,'timeoutSeconds':c['timeoutSeconds'],'openroad':str(tool),'inputOdb':candidate['path'],'klayout':c['klayout'],'fillEvidence':c['fillEvidence'],'outputDir':str(root/'native'),'bindings':dict(sorted(bindings.items()))}
 if type(q['timeoutSeconds']) is not int or not 1<=q['timeoutSeconds']<=240:raise ValueError('invalid export timeout')
 request=root/'request.json';request.write_text(json.dumps(q,sort_keys=True,indent=2)+'\n')
 return {'schema':'acg.postfill-export-prepared.v1','request':ref(request),'config':config_ref,'candidate':candidate,'allowedMasters':proof['allowedMasters'],'eligibleForFlow':False,'eligibleForPpa':False}
def main():
 p=argparse.ArgumentParser();p.add_argument('--config',required=True);p.add_argument('--work',required=True);a=p.parse_args();print(json.dumps(prepare(ref(a.config),a.work),sort_keys=True))
if __name__=='__main__':main()
