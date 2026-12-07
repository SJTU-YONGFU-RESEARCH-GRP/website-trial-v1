import {describe,it,expect,vi} from 'vitest';
import Fastify from 'fastify';
import {mkdtemp,writeFile,truncate,rm} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import path from 'node:path';
import os from 'node:os';
import {registerDtcoPreviewRoutes,DtcoGdsPreviewService} from '../../server/modules/dtco/previewRoutes.ts';
import {readPairedRun} from '../../server/modules/acgCellgen/pairedReadModel.ts';
vi.mock('../../server/modules/acgCellgen/pairedReadModel.ts',()=>({readPairedRun:vi.fn()}));

describe('paired native GDS preview fence',()=>{
 it('keeps the larger preview bound exclusive to paired layouts',async()=>{
  const dir=await mkdtemp(path.join(os.tmpdir(),'paired-preview-limit-')),file=path.join(dir,'layout.gds');
  const bytes=Buffer.alloc(17*1024*1024,1);await writeFile(file,bytes);
  const base={relativePath:'layout.gds',sizeBytes:bytes.length,sha256:createHash('sha256').update(bytes).digest('hex')};
  const service=new DtcoGdsPreviewService({tools:{active:()=>[]}} as never,{resolveExisting:async()=>file} as never);
  try{
   await expect(service.preview({...base,moduleId:'dtco'} as never)).rejects.toMatchObject({statusCode:422});
   // 503 proves the paired input passed byte verification and reached renderer selection.
   await expect(service.preview({...base,moduleId:'acg-paired-ibex'} as never)).rejects.toMatchObject({statusCode:503});
   await truncate(file,32*1024*1024+1);
   await expect(service.preview({...base,moduleId:'acg-paired-ibex',sizeBytes:32*1024*1024+1} as never)).rejects.toMatchObject({statusCode:422});
  }finally{await service.close();await rm(dir,{recursive:true,force:true});}
 });
 it('requires an authenticated permitted owner and verified journal artifact',async()=>{
  const owner={id:'owner',enabled:true,deletedAt:null,allowedModules:['acg','dtco'],role:'user'};
  const artifact={id:'gds',moduleId:'acg-paired-ibex',ownerId:'owner',jobId:'job',role:'gds',sha256:'a'.repeat(64),sizeBytes:3,relativePath:'file.gds',visibility:'private'};
  const repos={artifacts:{get:()=>artifact},users:{get:()=>owner},database:{sqlite:{prepare:()=>({get:()=>({run_id:'pair'})})}},audit:{write:()=>{}}} as never;
  const storage={} as never,app=Fastify();app.decorateRequest('edaUser',null);app.decorateRequest('edaSessionId',null);
  app.addHook('onRequest',async req=>{req.edaUser=req.headers['x-owner']==='other'?{...owner,id:'other'} as never:owner as never;req.edaSessionId=req.headers['x-owner']==='anonymous'?null:'session';});
  vi.mocked(readPairedRun).mockResolvedValue({id:'pair',planSha256:'a'.repeat(64),status:'succeeded',createdAt:'',finishedAt:null,branches:[{kind:'reference',status:'succeeded',errorCode:null,result:{artifacts:[{id:'gds',role:'gds',sha256:'a'.repeat(64),sizeBytes:3}]} as never}]});
  const preview=vi.spyOn(DtcoGdsPreviewService.prototype,'preview').mockResolvedValue(Buffer.from('png'));
  registerDtcoPreviewRoutes(app,repos,storage);
  try{const url='/api/dtco/artifacts/gds/preview';expect((await app.inject({url,headers:{'x-owner':'anonymous'}})).statusCode).toBe(404);expect((await app.inject({url,headers:{'x-owner':'other'}})).statusCode).toBe(404);expect((await app.inject({url})).statusCode).toBe(200);vi.mocked(readPairedRun).mockResolvedValue(null);expect((await app.inject({url})).statusCode).toBe(404);expect(preview).toHaveBeenCalledTimes(1);
  vi.mocked(readPairedRun).mockResolvedValue({id:'pair',planSha256:'a'.repeat(64),status:'succeeded',createdAt:'',finishedAt:null,branches:[{kind:'reference',status:'succeeded',errorCode:null,result:{artifacts:[{id:'gds',role:'gds',sha256:'a'.repeat(64),sizeBytes:3}]} as never}]});
  preview.mockImplementationOnce(async()=>{artifact.relativePath='changed.gds';return Buffer.from('png');});expect((await app.inject({url})).statusCode).toBe(404);}finally{await app.close();vi.restoreAllMocks();}
 });
});
