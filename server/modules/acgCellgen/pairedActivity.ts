import path from 'node:path';
import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import {verifiedFile} from './diagnosticConfig.ts';
const obj=(x:unknown):x is Record<string,unknown>=>!!x&&typeof x==='object'&&!Array.isArray(x);
const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b);
export const SCOPED_ACTIVITY_KIND='scoped-async-inactive-v1';
export const SCOPED_ACTIVITY_NOTICE='Normal operation: reset/set inactive; startup excluded';
export const scopedHelperNames=['scoped_async_runtime_v1.py','scoped_async_operation_v1.py','support_role_resolver.py'];
/** Exact common policy identity and pre-import closure. Python validates scientific semantics. */
export async function verifyPairedActivityBinding(request:Record<string,unknown>,common:AcgPairFile,helperRoot:string):Promise<AcgPairFile[]>{
 const bytes=await verifiedFile(common),activity=request.activity;
 if(!obj(activity))throw Error('Native activity missing');
 if(activity.kind==='global'){
  const m=/^set_power_activity -global -activity ([0-9]+(?:\.[0-9]+)?) -duty ([0-9]+(?:\.[0-9]+)?)$/.exec(bytes.toString('utf8').trim());
  if(!m||activity.activity!==Number(m[1])||activity.duty!==Number(m[2]))throw Error('Native activity differs from locked activity');
  return [];
 }
 if(activity.kind!==SCOPED_ACTIVITY_KIND||Object.keys(activity).sort().join(',')!=='kind,policy'||!same(activity.policy,common))throw Error('Scoped activity differs from common plan');
 const data:unknown=JSON.parse(bytes.toString('utf8'));
 if(!obj(data)||data.schema!=='acg.scoped-async-runtime-policy.v1'||!Array.isArray(data.helpers)||data.helpers.length!==scopedHelperNames.length)throw Error('Scoped helper closure missing');
 const helpers:AcgPairFile[]=[];
 for(let i=0;i<scopedHelperNames.length;i++){
  const h=data.helpers[i];
  if(!obj(h)||Object.keys(h).sort().join(',')!=='path,sha256'||h.path!==path.join(helperRoot,scopedHelperNames[i])||typeof h.sha256!=='string')throw Error('Scoped helper import layout differs');
  const ref=h as unknown as AcgPairFile;await verifiedFile(ref);helpers.push(ref);
 }
 return helpers;
}
