import type { FastifyInstance, FastifyRequest } from 'fastify';
import type { Repositories } from '../../app/db/repositories.ts';
import type { StorageService } from '../../app/storage/storage.ts';
import { requireUser } from '../../app/auth/guards.ts';
import { ApiError } from '../../app/api/errors.ts';
import { success } from '../../app/api/http.ts';
import { DtcoGdsPreviewService } from '../dtco/previewRoutes.ts';
import { researchDiagnostics, researchDiagnosticFile } from './researchDiagnosticView.ts';
export function registerResearchDiagnosticRoutes(app:FastifyInstance,repositories:Repositories,storage?:StorageService):void {
  const preview = storage ? new DtcoGdsPreviewService(repositories,storage) : null;
  app.addHook('onClose',async()=>preview?.close());
  const owner = (request:FastifyRequest) => {
    const user = request.edaUser && repositories.users.get(request.edaUser.id);
    if (!user || !user.enabled || user.deletedAt) throw new ApiError(401,'AUTH_REQUIRED','Authentication is required.');
    if (user.role !== 'admin' && !user.allowedModules.includes('dtco')) throw new ApiError(403,'MODULE_FORBIDDEN','DTCO access is required.');
    return user.id;
  };
  const base = '/api/acg-cellgen/research-diagnostics';
  app.get(base,{preHandler:[requireUser]},async(request,reply)=>{const id=owner(request),view=await researchDiagnostics(id);owner(request);return reply.header('Cache-Control','private, no-store').send(success(view));});
  app.get(base+'/:id/artifacts/:role',{preHandler:[requireUser]},async(request,reply)=>{
    const id = owner(request), params = request.params as {id:string;role:string};
    try {
      const result = await researchDiagnosticFile(id,params.id,params.role);
      if (owner(request) !== id) throw new Error('Owner changed');
      const ext = params.role === 'gds' ? 'gds' : params.role === 'source-reference' ? 'sp' : params.role === 'lvs-database' ? 'lvsdb' : params.role.startsWith('sky130A_') ? 'lyrdb' : 'json';
      return reply.type('application/octet-stream').header('Cache-Control','private, no-store').header('Content-Disposition',`attachment; filename="${params.id}-${params.role}.${ext}"`).send(result.bytes);
    } catch { throw new ApiError(404,'NOT_FOUND','Verified research diagnostic not found.'); }
  });
  app.get(base+'/:id/preview',{preHandler:[requireUser]},async(request,reply)=>{
    const id = owner(request), params = request.params as {id:string};
    try {
      if (!preview) throw new Error('Preview unavailable');
      const result = await researchDiagnosticFile(id,params.id,'gds');
      const png = await preview.previewVerifiedSource(result.bytes,result.view.gdsSha256);
      const final = await researchDiagnosticFile(id,params.id,'gds');
      if (owner(request) !== id || final.view.gdsSha256 !== result.view.gdsSha256) throw new Error('Evidence changed');
      return reply.type('image/png').header('Cache-Control','private, no-store').send(png);
    } catch { throw new ApiError(404,'NOT_FOUND','Verified research diagnostic preview unavailable.'); }
  });
}
