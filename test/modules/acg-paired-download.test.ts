import {describe,it,expect,vi} from 'vitest';
import Fastify from 'fastify';
import {mkdtemp,writeFile,rm} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import path from 'node:path';
import os from 'node:os';
import {registerJobRoutes} from '../../server/app/api/jobRoutes.ts';
import {registerAdminRoutes} from '../../server/app/api/adminRoutes.ts';
import {registerResultRoutes} from '../../server/app/api/resultRoutes.ts';
import {readPairedRun} from '../../server/modules/acgCellgen/pairedReadModel.ts';
vi.mock('../../server/modules/acgCellgen/pairedReadModel.ts',()=>({readPairedRun:vi.fn()}));

describe('paired-only direct access fences',()=>{
 it('checks live owner and binding after asynchronous download preparation and denies raw surfaces',async()=>{
  const dir=await mkdtemp(path.join(os.tmpdir(),'paired-download-'));
  const file=path.join(dir,'a.gds'), bytes=Buffer.from('genuine-gds');await writeFile(file,bytes);
  const owner={id:'owner',enabled:true,deletedAt:null,allowedModules:['acg','dtco'],role:'user'};
  const artifact={id:'gds',moduleId:'acg-paired-ibex',ownerId:'owner',jobId:'job',resultId:'result',role:'gds',relativePath:'a.gds',visibility:'published',mediaType:'application/octet-stream',sizeBytes:bytes.length,sha256:createHash('sha256').update(bytes).digest('hex')};
  let change:undefined|(()=>void);
  const repos={artifacts:{get:()=>({...artifact}),listJob:()=>[artifact]},users:{get:()=>owner},jobs:{get:()=>({id:'job',ownerId:'owner',moduleId:'acg-paired-ibex'}),list:()=>[{id:'job',ownerId:'owner',moduleId:'acg-paired-ibex'}]},database:{sqlite:{prepare:()=>({get:()=>({run_id:'pair'})})}},audit:{write:()=>{}}} as never;
  const storage={resolveExisting:async()=>{change?.();return file;}} as never;
  vi.mocked(readPairedRun).mockResolvedValue({id:'pair',planSha256:'a'.repeat(64),status:'succeeded',createdAt:'',finishedAt:null,branches:[{kind:'reference',status:'succeeded',errorCode:null,result:{artifacts:[artifact]} as never}]});
  const app=Fastify();app.decorateRequest('edaUser',null);app.decorateRequest('edaSessionId',null);
  app.addHook('onRequest',async req=>{req.edaUser=owner as never;req.edaSessionId=req.headers['x-anon']?null:'session';});
  registerJobRoutes(app,repos,storage,null);registerResultRoutes(app,repos,storage);registerAdminRoutes(app,repos,{} as never,storage,null);
  try{
   const url='/api/artifacts/gds/download';
   expect((await app.inject({url,headers:{'x-anon':'1'}})).statusCode).toBe(404);
   const good=await app.inject({url});expect(good.statusCode).toBe(200);expect(good.rawPayload.equals(bytes)).toBe(true);
   for(const role of ['shared-lock','comparative-ppa']){artifact.role=role;expect((await app.inject({url})).statusCode).toBe(200);artifact.ownerId='foreign-owner';expect((await app.inject({url})).statusCode).toBe(404);artifact.ownerId='owner';}artifact.role='gds';
   change=()=>{owner.allowedModules=['acg'];};expect((await app.inject({url})).statusCode).toBe(404);owner.allowedModules=['acg','dtco'];
   change=()=>{artifact.relativePath='other.gds';};expect((await app.inject({url})).statusCode).toBe(404);artifact.relativePath='a.gds';change=undefined;
   await writeFile(file,'not-genuine');expect((await app.inject({url})).statusCode).not.toBe(200);
   owner.role='admin';
   expect((await app.inject({url:'/api/admin/jobs/job/diagnostics.zip'})).statusCode).toBe(404);
   expect((await app.inject({url:'/api/admin/results?moduleId=acg-paired-ibex'})).body).not.toContain('result');
   expect((await app.inject({url:'/api/admin/jobs?moduleId=acg-paired-ibex'})).body).not.toContain('job');
   for(const denied of ['/api/jobs/job','/api/jobs/job/artifacts','/api/jobs/job/artifacts.zip','/api/acg-paired-ibex/results','/api/results/acg-paired-ibex/result'])expect((await app.inject({url:denied})).statusCode).toBe(404);
  }finally{await app.close();await rm(dir,{recursive:true,force:true});vi.restoreAllMocks();}
 });
});
