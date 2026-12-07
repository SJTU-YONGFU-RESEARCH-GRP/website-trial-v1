import type {FastifyInstance,FastifyRequest} from 'fastify';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import {DtcoGdsPreviewService} from '../dtco/previewRoutes.ts';
import {createHash} from 'node:crypto';
import {requireUser} from '../../app/auth/guards.ts';
import {ApiError} from '../../app/api/errors.ts';
import {success} from '../../app/api/http.ts';
import {cellInteractions,cellInteractionFile} from './cellInteractionView.ts';
export function registerCellInteractionRoutes(app:FastifyInstance,repositories:Repositories,storage?:StorageService):void{
  const preview=storage?new DtcoGdsPreviewService(repositories,storage):null;
  app.addHook('onClose',async()=>preview?.close());
  const owner=(request:FastifyRequest)=>{const u=request.edaUser&&repositories.users.get(request.edaUser.id);if(!u||!u.enabled||u.deletedAt)throw new ApiError(401,'AUTH_REQUIRED','Authentication is required.');if(u.role!=='admin'&&!u.allowedModules.includes('dtco'))throw new ApiError(403,'MODULE_FORBIDDEN','DTCO access is required.');return u.id;};
  const base='/api/acg-cellgen/cell-interactions';
  app.get(base,{preHandler:[requireUser]},async(request,reply)=>{const id=owner(request),view=await cellInteractions(id);if(owner(request)!==id)throw new ApiError(401,'AUTH_REQUIRED','Authentication changed.');return reply.header('Cache-Control','private, no-store').send(success(view));});
  app.get(base+'/:id/artifacts/:role',{preHandler:[requireUser]},async(request,reply)=>{const id=owner(request),p=request.params as {id:string;role:string};try{const bytes=await cellInteractionFile(id,p.id,p.role);if(owner(request)!==id)throw new Error('Owner changed');return reply.header('Cache-Control','private, no-store').header('Content-Disposition',`attachment; filename="${p.id}-${p.role}.${p.role.startsWith('gds-')?'gds':p.role==='report'?'md':'json'}"`).type('application/octet-stream').send(bytes);}catch{throw new ApiError(404,'NOT_FOUND','Verified cell interaction evidence not found.');}});
  app.get(base+'/:id/layouts/:height/preview',{preHandler:[requireUser]},async(request,reply)=>{const id=owner(request),p=request.params as {id:string;height:string};try{if(!preview||!['7','9'].includes(p.height))throw new Error('Preview unavailable');const role='gds-'+p.height+'t',bytes=await cellInteractionFile(id,p.id,role),digest=createHash('sha256').update(bytes).digest('hex');const png=await preview.previewVerifiedSource(bytes,digest);const final=await cellInteractionFile(id,p.id,role);if(owner(request)!==id||createHash('sha256').update(final).digest('hex')!==digest)throw new Error('Evidence changed');return reply.header('Cache-Control','private, no-store').type('image/png').send(png);}catch{throw new ApiError(404,'NOT_FOUND','Verified cell interaction layout unavailable.');}});
}
