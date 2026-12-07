import {afterEach,describe,expect,it,vi} from 'vitest';
import {createHash} from 'node:crypto';
import {mkdtempSync,mkdirSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {StagedPlatformRuntime} from '../../server/modules/acgCellgen/stagedPlatformRuntime.ts';
const roots:string[]=[];afterEach(()=>{for(const root of roots.splice(0))rmSync(root,{recursive:true,force:true});});
const hash=(b:Buffer|string)=>createHash('sha256').update(b).digest('hex');
function setup(binding:()=>boolean=()=>true,cleanupBinding:()=>boolean=binding){
 const root=mkdtempSync(path.join(tmpdir(),'staged-runtime-'));roots.push(root);const folder=path.join(root,'00-rtl-map');mkdirSync(folder);
 const run={path:path.join(root,'run.json'),sha256:hash('run')};writeFileSync(run.path,'run');
 const intent={path:path.join(folder,'intent.json'),sha256:hash('intent')};writeFileSync(intent.path,'intent');
 const cleanup={path:path.join(folder,'cleanup.json'),sha256:hash('cleanup')};writeFileSync(cleanup.path,'cleanup');
 let allowed=true,attempted=false;
 const journal={ownsFence:()=>true,pair:{get:()=>({status:'queued',cancel_requested:0}),authorized:()=>allowed},get:()=>({run_ref_json:JSON.stringify(run),current_stage:'rtl-map',state:attempted?'attempted':'ready'}),attempt:()=>attempted?{state:'attempted',intent_json:JSON.stringify(intent)}:null};
 const bytes=Buffer.from('seal\n');
 const command=vi.fn(async(op:string,_args:unknown,live:()=>boolean)=>{if(!live())throw Error('not live');if(op==='prepare_stage')return intent;if(op==='cleanup')return cleanup;if(op==='check_stage')return {path:path.join(folder,'verified.json'),sha256:hash(bytes),bytesBase64:bytes.toString('base64')};return {};});
 const runtime=new StagedPlatformRuntime(journal as never,{initialize:vi.fn()} as never,{command} as never,binding,cleanupBinding);
 return {runtime,command,run,intent,cleanup,allow:(value:boolean)=>{allowed=value;},attempt:()=>{attempted=true;}};
}
describe('staged platform runtime',()=>{
 it('requires durable attempt and exact intent before dispatch',async()=>{const x=setup();await expect(x.runtime.dispatch('owner','run','rtl-map')).rejects.toThrow(/durable/);expect(x.command).not.toHaveBeenCalled();x.attempt();await x.runtime.dispatch('owner','run','rtl-map');expect(x.command).toHaveBeenCalledWith('dispatch_stage',{run_ref:x.run,stage:'rtl-map'},expect.any(Function));});
 it('checks prepared and cleanup outputs and keeps cancellation available after revocation',async()=>{const x=setup();expect(await x.runtime.prepare('owner','run','rtl-map')).toEqual({intent:x.intent});x.allow(false);await expect(x.runtime.prepare('owner','run','rtl-map')).rejects.toThrow();await x.runtime.requestCancel('owner','run');expect(await x.runtime.verifyCleanup('owner','run','rtl-map')).toEqual(x.cleanup);});
 it('rejects tampered candidate bytes without publication',async()=>{const x=setup();const candidate=await x.runtime.verifyStage('owner','run','rtl-map');expect(candidate.bytesBase64).toBe(Buffer.from('seal\n').toString('base64'));x.command.mockResolvedValueOnce({...candidate,bytesBase64:Buffer.from('bad').toString('base64')});await expect(x.runtime.verifyStage('owner','run','rtl-map')).rejects.toThrow(/candidate/);});
});

it('blocks a resumed different configuration, including cleanup by the wrong identity',async()=>{const x=setup(()=>false);x.attempt();await expect(x.runtime.prepare('owner','run','rtl-map')).rejects.toThrow(/binding/);await expect(x.runtime.dispatch('owner','run','rtl-map')).rejects.toThrow(/binding/);await expect(x.runtime.verifyStage('owner','run','rtl-map')).rejects.toThrow(/binding/);await expect(x.runtime.requestCancel('owner','run')).rejects.toThrow();await expect(x.runtime.verifyCleanup('owner','run','rtl-map')).rejects.toThrow();});

it('allows original owned cleanup after config bytes change while blocking new work',async()=>{const x=setup(()=>false,()=>true);x.attempt();await expect(x.runtime.prepare('owner','run','rtl-map')).rejects.toThrow(/binding/);await expect(x.runtime.dispatch('owner','run','rtl-map')).rejects.toThrow(/binding/);await expect(x.runtime.verifyStage('owner','run','rtl-map')).rejects.toThrow(/binding/);await x.runtime.requestCancel('owner','run');expect(await x.runtime.verifyCleanup('owner','run','rtl-map')).toEqual(x.cleanup);});
