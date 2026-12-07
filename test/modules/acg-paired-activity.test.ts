import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {afterEach,describe,it,expect} from 'vitest';
import {verifyPairedActivityBinding,scopedHelperNames,SCOPED_ACTIVITY_KIND} from '../../server/modules/acgCellgen/pairedActivity.ts';
const dirs:string[]=[];
const hash=(s:string)=>createHash('sha256').update(s).digest('hex');
async function fixture(){
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'paired-activity-'));dirs.push(dir);
 const put=async(name:string,value:unknown)=>{const text=typeof value==='string'?value:JSON.stringify(value),file=path.join(dir,name);await fs.writeFile(file,text);return {path:file,sha256:hash(text)};};
 const helpers=await Promise.all(scopedHelperNames.map(n=>put(n,'# pinned helper '+n)));
 const policy={schema:'acg.scoped-async-runtime-policy.v1',helpers};
 const ref=await put('policy.json',policy);
 return {dir,put,helpers,policy,ref,request:{activity:{kind:SCOPED_ACTIVITY_KIND,policy:ref}}};
}
afterEach(async()=>{await Promise.all(dirs.splice(0).map(d=>fs.rm(d,{recursive:true,force:true})));});
describe('same-plan paired activity binding',()=>{
 it('retains exact historical global mode',async()=>{
  const f=await fixture(),ref=await f.put('activity.tcl','set_power_activity -global -activity 0.1 -duty 0.5\n');
  expect(await verifyPairedActivityBinding({activity:{kind:'global',activity:0.1,duty:0.5}},ref,f.dir)).toEqual([]);
  await expect(verifyPairedActivityBinding(f.request,ref,f.dir)).rejects.toThrow();
 });
 it('requires the scoped policy and every pre-import helper',async()=>{
  const f=await fixture();
  expect(await verifyPairedActivityBinding(f.request,f.ref,f.dir)).toEqual(f.helpers);
 });
 it.each(['policy','missing','order','changed','outside','extra'])('rejects %s mismatch',async(kind)=>{
  const f=await fixture();
  if(kind==='policy')f.request.activity.policy={...f.ref,sha256:'0'.repeat(64)};
  else if(kind==='changed')await fs.writeFile(f.helpers[0].path,'changed');
  else{
   if(kind==='missing')f.policy.helpers.pop();
   if(kind==='order')f.policy.helpers.reverse();
   if(kind==='outside')f.policy.helpers[0]={...f.helpers[0],path:'/tmp/untrusted.py'};
   if(kind==='extra')(f.request.activity as unknown as Record<string,unknown>).override=true;
   f.ref=await f.put('new-policy.json',f.policy);f.request.activity.policy=f.ref;
  }
  await expect(verifyPairedActivityBinding(f.request,f.ref,f.dir)).rejects.toThrow();
 });
 it('cannot use scoped JSON with legacy global metadata',async()=>{
  const f=await fixture();
  await expect(verifyPairedActivityBinding({activity:{kind:'global',activity:0.1,duty:0.5}},f.ref,f.dir)).rejects.toThrow();
 });
});
