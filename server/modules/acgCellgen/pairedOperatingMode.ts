import type {AcgPairedIbexPlan,AcgPairedReadBranch} from '../../../shared/contracts/acgPairedIbex.ts';
import {SCOPED_ACTIVITY_KIND,SCOPED_ACTIVITY_NOTICE} from './pairedActivity.ts';
type Row=Record<string,unknown>;
const obj=(v:unknown):v is Row=>!!v&&typeof v==='object'&&!Array.isArray(v);
const sameRef=(a:unknown,b:{sha256:string;path:string})=>obj(a)&&a.sha256===b.sha256&&a.path===b.path;
/** Projection only after native provenance and both retained scoped artifacts are authenticated. */
export function pairedOperatingMode(plan:AcgPairedIbexPlan,e:Row,hashes:Record<string,string>,scoped?:{readback:Row;policy:Row}):NonNullable<AcgPairedReadBranch['result']>['operatingMode']{
 const a=e.activity;
 if(!obj(a)||a.kind!==SCOPED_ACTIVITY_KIND){
  if(scoped||hashes['scoped-activity-readback']||hashes['scoped-activity-policy'])throw Error('Scoped artifacts lack matching operating mode');
  return undefined;
 }
 const r=e.scopedActivityReadback,outputs=e.artifacts;
 if(!scoped||!obj(r)||!obj(outputs)||JSON.stringify(r)!==JSON.stringify(scoped.readback)||!sameRef(a.policy,plan.common.activity)||!sameRef(r.commonPolicy,plan.common.activity))throw Error('Scoped operating evidence differs from common plan');
 for(const role of ['scoped-activity-readback','scoped-activity-policy'])if(!hashes[role]||!obj(outputs[role])||outputs[role].sha256!==hashes[role])throw Error('Scoped artifact identity differs');
 if(hashes['scoped-activity-policy']!==plan.common.activity.sha256||scoped.policy.schema!=='acg.scoped-async-runtime-policy.v1'||!obj(scoped.policy.policy)||scoped.policy.policy.mode!=='steady-state-async-inactive-startup-excluded-v1'||scoped.policy.policy.activityModel!=='input-default-and-consumer-propagation')throw Error('Scoped policy identity differs');
 if(r.scopedReadbackSatisfied!==true||r.fullModeAvailable!==false||r.fullAsyncModeAvailable!==false||typeof a.policyDigest!=='string'||!/^[a-f0-9]{64}$/.test(a.policyDigest)||r.policyDigest!==a.policyDigest||!obj(r.selectedLiberty)||r.selectedLiberty.sha256!==e.selectedLibertySha256||!obj(r.actualSequentialInventory)||!Array.isArray(r.actualGraphInstances)||r.observedAsyncPins!==r.actualGraphInstances.length)throw Error('Scoped actual graph proof missing');
 return {notice:SCOPED_ACTIVITY_NOTICE,activityModel:'input-default-and-consumer-propagation',activityPolicySha256:plan.common.activity.sha256,fullAsyncModeAvailable:false};
}
