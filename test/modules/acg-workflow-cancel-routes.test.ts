import {afterEach,beforeEach,describe,expect,it} from 'vitest';
import Fastify from 'fastify';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {AcgWorkflowRepository} from '../../server/modules/acgCellgen/workflowRepository.ts';
import {registerAcgCellgenRoutes} from '../../server/modules/acgCellgen/routes.ts';
import type {AcgCellgenIdentity} from '../../shared/contracts/acgCellgen.ts';
const h=(c:string)=>c.repeat(64);
const identity:AcgCellgenIdentity={profile:'sky130-legacy',cellName:'inv',variables:{cell_height_tracks:7,pin_access_count:1,pin_offset_phase:0,tx_arrangement:'fold',vth0Scale:1},controls:{cell_height_tracks:'unavailable',pin_access_count:'unavailable',pin_offset_phase:'unavailable',tx_arrangement:'unavailable',vth0Scale:'unavailable'},imageDigest:h('a'),nativeProfileSha256:h('b'),sourceHashes:{netlist:h('c')}};
function fixture(){
 const db=new EdaDatabase(':memory:');db.migrate();const repos=makeRepositories(db),workflows=new AcgWorkflowRepository(repos);
 const owner=repos.users.create({username:'cancel-owner',password:'test password',allowedModules:['acg']}),other=repos.users.create({username:'cancel-other',password:'test password',allowedModules:['acg']}),denied=repos.users.create({username:'cancel-denied',password:'test password',allowedModules:[]});
 const sessions=[owner,other,denied].map(user=>repos.sessions.create(user.id,1));
 const app=Fastify();app.decorateRequest('edaUser',null);app.decorateRequest('edaCsrfHash',null);
 app.addHook('onRequest',async request=>{const session=repos.sessions.resolve(String(request.headers['x-session']??''));request.edaUser=session?.user??null;request.edaCsrfHash=session?.csrfTokenHash??null;});
 registerAcgCellgenRoutes(app,repos);
 const reserve=(key='cancel-workflow-0001')=>workflows.reserve(owner.id,key,identity,h('d'));
 const headers=(index=0)=>({'x-session':sessions[index].sessionId,'x-csrf-token':sessions[index].csrfToken});
 const cancel=(id:string,hdr:Record<string,string>=headers())=>app.inject({method:'POST',url:`/api/acg-cellgen/workflows/${id}/cancel`,headers:hdr});
 return {db,repos,workflows,owner,app,reserve,headers,cancel};
}
describe('owner workflow cancellation API',()=>{
 let f:ReturnType<typeof fixture>;
 beforeEach(()=>{f=fixture();});
 afterEach(async()=>{await f.app.close();f.db.close();});
 it('cancels queued work once and never creates a child',async()=>{
  const id=f.reserve();expect((await f.cancel(id)).json().data).toEqual({id,status:'cancelled',cancelRequested:true});
  expect((await f.cancel(id)).json().data).toEqual({id,status:'cancelled',cancelRequested:true});
  expect(f.workflows.claim(f.owner.id,id)).toBeNull();expect(f.workflows.stages(f.owner.id,id).every(s=>s.status==='cancelled' && s.job_id===null)).toBe(true);
 });
 it.each(['queued','running'] as const)('propagates cancellation to an active %s child',async status=>{
  const id=f.reserve(),child=f.workflows.claim(f.owner.id,id)!;
  f.db.sqlite.prepare('UPDATE jobs SET status=? WHERE id=?').run(status,child.jobId);
  expect((await f.cancel(id)).json().data).toEqual({id,status:'cancelled',cancelRequested:true});
  expect(status==='queued'?f.repos.jobs.get(child.jobId)?.status==='cancelled':f.repos.jobs.isCancelRequested(child.jobId)).toBe(true);
  expect(f.workflows.claim(f.owner.id,id)).toBeNull();
 });
 it('fences cancellation during preparation against a late preparation failure',async()=>{
  const id=f.reserve(),child=f.workflows.claim(f.owner.id,id)!;await f.cancel(id);
  f.workflows.failPreparation(f.owner.id,id,child.stageId,'late error');
  expect(f.workflows.get(f.owner.id,id)?.status).toBe('cancelled');expect(f.workflows.stages(f.owner.id,id)[0].status).toBe('cancelled');
 });
 it.each(['failed','interrupted','awaiting-qualification'] as const)('preserves terminal %s without requesting cancellation',async status=>{
  const id=f.reserve();f.db.sqlite.prepare('UPDATE acg_cellgen_workflows SET status=? WHERE id=?').run(status,id);
  expect((await f.cancel(id)).json().data).toEqual({id,status,cancelRequested:false});
  expect((await f.cancel(id)).json().data).toEqual({id,status,cancelRequested:false});
 });
 it('rejects caller cancellation parameters and accepts an empty object',async()=>{
  const id=f.reserve();
  for(const payload of [{ownerId:'foreign'},{status:'cancelled'},{cancelRequested:false},[],null,'cancel']){
   const response=await f.app.inject({method:'POST',url:`/api/acg-cellgen/workflows/${id}/cancel`,headers:{...f.headers(),'content-type':'application/json'},payload:JSON.stringify(payload)});expect(response.statusCode).toBe(400);
   expect(f.workflows.get(f.owner.id,id)?.status).toBe('queued');
  }
  expect((await f.app.inject({method:'POST',url:`/api/acg-cellgen/workflows/${id}/cancel`,headers:f.headers(),payload:{}})).json().data).toEqual({id,status:'cancelled',cancelRequested:true});
 });
 it('hides foreign and absent workflows without modifying them',async()=>{
  const id=f.reserve();expect((await f.cancel(id,f.headers(1))).statusCode).toBe(404);
  expect((await f.cancel('missing')).statusCode).toBe(404);expect(f.workflows.get(f.owner.id,id)?.status).toBe('queued');
 });
 it('requires authentication, ACG permission and a valid session CSRF token',async()=>{
  const id=f.reserve();expect((await f.cancel(id,{})).statusCode).toBe(401);
  expect((await f.cancel(id,f.headers(2))).statusCode).toBe(403);
  expect((await f.cancel(id,{'x-session':f.headers()['x-session']})).statusCode).toBe(403);
  expect((await f.cancel(id,{...f.headers(),'x-csrf-token':'wrong'})).statusCode).toBe(403);
  expect(f.workflows.get(f.owner.id,id)?.status).toBe('queued');
 });
});
