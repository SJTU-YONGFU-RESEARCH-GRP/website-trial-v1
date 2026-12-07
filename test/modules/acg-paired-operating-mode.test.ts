import {describe,it,expect} from 'vitest';
import {pairedOperatingMode} from '../../server/modules/acgCellgen/pairedOperatingMode.ts';
import type {AcgPairedIbexPlan} from '../../shared/contracts/acgPairedIbex.ts';
function fixture(){
 const ref={path:'/private/policy',sha256:'a'.repeat(64)},pd='b'.repeat(64);
 const plan={common:{activity:ref}} as AcgPairedIbexPlan;
 const hashes={'scoped-activity-readback':'c'.repeat(64),'scoped-activity-policy':ref.sha256};
 const r={commonPolicy:ref,policyDigest:pd,scopedReadbackSatisfied:true,fullModeAvailable:false,fullAsyncModeAvailable:false,actualGraphInstances:[],observedAsyncPins:0,actualSequentialInventory:{},selectedLiberty:{sha256:'d'}};
 const e={activity:{kind:'scoped-async-inactive-v1',policy:ref,policyDigest:pd},scopedActivityReadback:r,selectedLibertySha256:'d',artifacts:Object.fromEntries(Object.entries(hashes).map(([k,sha256])=>[k,{sha256}]))};
 const scoped={readback:structuredClone(r) as Record<string,unknown>,policy:{schema:'acg.scoped-async-runtime-policy.v1',policy:{mode:'steady-state-async-inactive-startup-excluded-v1',activityModel:'input-default-and-consumer-propagation'}}};
 return {plan,e,hashes,scoped};
}
describe('authenticated scoped assumptions projection',()=>{
 it('does not invent an operating mode for historical outputs',()=>{expect(pairedOperatingMode({} as AcgPairedIbexPlan,{},{})).toBeUndefined();});
 it('projects only path-free scoped metadata',()=>{const f=fixture(),v=pairedOperatingMode(f.plan,f.e,f.hashes,f.scoped);expect(v?.notice).toBe('Normal operation: reset/set inactive; startup excluded');expect(JSON.stringify(v)).not.toContain('/private');});
 it.each(['policy','readback','artifact','constant','digest','liberty','inventory','mode'])('rejects %s mismatch',kind=>{
  const f=fixture();
  if(kind==='policy')f.plan.common.activity={...f.plan.common.activity,sha256:'0'.repeat(64)};
  if(kind==='readback')f.scoped.readback.observedAsyncPins=1;
  if(kind==='artifact')f.hashes['scoped-activity-readback']='0'.repeat(64);
  if(kind==='constant'){f.e.scopedActivityReadback.scopedReadbackSatisfied=false;f.scoped.readback=structuredClone(f.e.scopedActivityReadback);}
  if(kind==='digest')f.e.activity.policyDigest='invalid';
  if(kind==='liberty')f.e.selectedLibertySha256='other';
  if(kind==='inventory'){f.e.scopedActivityReadback.observedAsyncPins=1;f.scoped.readback=structuredClone(f.e.scopedActivityReadback);}
  if(kind==='mode')f.e.activity.kind='global';
  expect(()=>pairedOperatingMode(f.plan,f.e,f.hashes,f.scoped)).toThrow();
 });
});
