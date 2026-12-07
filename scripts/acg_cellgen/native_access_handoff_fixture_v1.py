"""Host-only integration fixture: run real detail derivation from a staged plan."""
import json, sys, tempfile
from pathlib import Path
import fresh_detail_route_v1 as d

def main(plan):
    value=json.loads(Path(plan).read_text()); recipe=value['inputs']; policies=recipe['common']['nativeAccessPolicies']
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); stage=root/'detail-route'; stage.mkdir(); stage_input={'path':str(stage/'stage-input.json')}; runref={'path':'/run'}; prev={'path':'/previous'}
        intent={'run':runref}; prior={'producerRequest':{'path':'/req'},'producerReceipt':{'path':'/receipt'}}
        item={k:{'path':'/'+k} for k in ('checkpoint','guide','sdc','physical','specialWires','result','nativeLog','reservation')}
        pair={'status':'AUTHENTICATED_FRESH_GLOBAL_ROUTE_PAIR','eligibleForFlow':False,'eligibleForPpa':False,'effective':{'branches':{'treatment':{'lef':recipe['branches']['treatment']['lef']}}},'branches':{'reference':item,'treatment':item},'environment':{'reference':{},'treatment':{}},'request':{},'receipt':{},'common':{},'scripts':{},'platform':{}}
        d.read=lambda ref: intent if ref==stage_input else prior if ref==prev else {'stageInput':{}}
        d.checked=lambda ref:Path(ref['path'])
        d.flow.context=lambda _:({'runId':'fixture','recipe':{},'commonLockSha256':'a'*64},recipe,root)
        d.flow.predecessor=lambda *_:prev
        d.flow.identity=lambda *_:intent
        d.flow.stage_path=lambda r,s:root/s
        d.flow.verify_stage=lambda *_:prior
        d.proof.owned=lambda *_:None
        d.global_route.verify=lambda *_:pair
        d.validate_environment=lambda x:x
        d.global_route.compare_environments=lambda *_:None
        d.closure=lambda:[]
        assert d.derived(stage_input)['nativeAccessPolicies']==policies
        bad=root/'bad.lef';bad.write_text('MACRO foreign\nEND foreign\n')
        pair['effective']['branches']['treatment']['lef']={'path':str(bad)}
        try: d.derived(stage_input)
        except ValueError as e: assert 'macro differs' in str(e)
        else: raise AssertionError('missing treatment macro was accepted')
if __name__=='__main__': main(sys.argv[1])
