import path from 'node:path';
import { realpath } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import type { FastifyInstance, FastifyRequest } from 'fastify';
import type { DtcoSampledLayout } from '../../../shared/contracts/dtcoSampledLayout.ts';
import type { Repositories } from '../../app/db/repositories.ts';
import { requireUser } from '../../app/auth/guards.ts';
import { ApiError } from '../../app/api/errors.ts';
import { success } from '../../app/api/http.ts';
import { readBoundedPreviewFile } from './previewRoutes.ts';

const defaultRoot = fileURLToPath(new URL('../../../evidence/acg-m02-architecture-doe-v1/', import.meta.url));
const fixedRoot = fileURLToPath(new URL('../../../evidence/acg-m02-four-coordinate-release-v1/', import.meta.url));
interface FileRef { file: string; sha256: string; sizeBytes: number }
interface Entry extends Pick<DtcoSampledLayout, 'point' | 'seed' | 'branch' | 'stage' | 'metrics' | 'bufferGrid' | 'candidate' | 'routingPolicy' | 'peerFailure'> { gds: FileRef; preview: FileRef; comparison?: FileRef }
const idOf = (entry: Entry) => [entry.point, entry.seed, entry.branch].join('-') + (entry.bufferGrid ? '-grid-' + entry.bufferGrid.sha256 : '') + (entry.routingPolicy && entry.routingPolicy !== 'default' ? '-' + entry.routingPolicy : '');

async function catalogDigest(root: string, fixed: boolean): Promise<string> {
  let digest = fixed ? process.env.EDA_DTCO_FIXED_LAYOUT_CATALOG_SHA256 : process.env.EDA_DTCO_SAMPLED_LAYOUT_CATALOG_SHA256;
  if (digest === undefined) {
    try {
      digest = (await readBoundedPreviewFile(path.join(root, 'web-layouts-current.sha256'), 65)).toString('ascii').trimEnd();
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
      digest = (await readBoundedPreviewFile(path.join(root, 'web-layouts-base.sha256'), 65)).toString('ascii').trimEnd();
    }
  }
  if (!/^[a-f0-9]{64}$/.test(digest)) throw new Error('Invalid sampled layout catalog digest');
  return digest;
}

async function entries(root: string, digest: string): Promise<Entry[]> {
  const bytes = await readBoundedPreviewFile(path.join(root, 'web-layouts-' + digest + '.json'), 512 * 1024, undefined, digest);
  return JSON.parse(bytes.toString('utf8'));
}

export function registerSampledLayouts(app: FastifyInstance, repositories: Repositories, root = defaultRoot, fixed = false): void {
  const base = fixed ? '/api/dtco/fixed-layouts' : '/api/dtco/sampled-layouts';
  const owners = fixed ? 'EDA_DTCO_FIXED_LAYOUT_OWNER_IDS' : 'EDA_DTCO_SAMPLED_LAYOUT_OWNER_IDS';
  function authorized(request: FastifyRequest): boolean {
    const user = request.edaUser && repositories.users.get(request.edaUser.id);
    return !!user?.enabled && !user.deletedAt && (user.role === 'admin' ||
      (user.allowedModules.includes('dtco') && (process.env[owners] ?? '').split(',').includes(user.id)));
  }
  app.get(base, { preHandler: [requireUser] }, async (request, reply) => {
    if (!authorized(request)) return reply.header('Cache-Control', 'private, no-store').send(success([]));
    const digest = await catalogDigest(root, fixed);
    const rows = authorized(request) ? await entries(root, digest) : [];
    const layouts: DtcoSampledLayout[] = rows.map(entry => {
      const {point, seed, branch, stage} = entry;
      const id = idOf(entry);
      return {id, point, seed, branch, stage, ...(entry.bufferGrid ? {bufferGrid: entry.bufferGrid} : {}), ...(fixed ? {candidate: entry.candidate, routingPolicy: entry.routingPolicy, peerFailure: entry.peerFailure} : {}), ...(stage === 'finish' && entry.comparison ? {comparisonUrl: base + '/' + digest + '/' + id + '/comparison'} : {}), ...(stage === 'finish' && entry.metrics ? {metrics: entry.metrics} : {}), previewUrl: base + '/' + digest + '/' + id + '/preview', downloadUrl: base + '/' + digest + '/' + id + '/gds'};
    });
    return reply.header('Cache-Control', 'private, no-store').send(success(authorized(request) ? layouts : []));
  });
  app.get(base + '/:digest/:id/:role', { preHandler: [requireUser] }, async (request, reply) => {
    const {digest, id, role} = request.params as {digest: string; id: string; role: string};
    const missing = () => new ApiError(404, 'NOT_FOUND', 'Sampled layout unavailable.');
    if (!authorized(request) || digest !== await catalogDigest(root, fixed) || (role !== 'gds' && role !== 'preview' && role !== 'comparison')) throw missing();
    const entry = (await entries(root, digest)).find(row => idOf(row) === id);
    if (!entry || (role === 'comparison' && entry.stage !== 'finish')) throw missing();
    const ref = entry[role];
    if (!ref) throw missing();
    try {
      const filename = await realpath(path.resolve(root, ref.file));
      if (!filename.startsWith((await realpath(root)) + path.sep)) throw missing();
      const bytes = await readBoundedPreviewFile(filename, (role === 'gds' ? 32 : 4) * 1024 * 1024, ref.sizeBytes, ref.sha256);
      if (!authorized(request)) throw missing();
      if (role === 'comparison') {
        return reply.type('application/json').header('Cache-Control', 'private, no-store')
          .header('Content-Disposition', 'attachment; filename="' + entry.point + '-seed-' + entry.seed + '-ppa.json"').send(bytes);
      }
      if (role === 'gds') reply.header('Content-Disposition', 'attachment; filename="' + id + '.gds"');
      return reply.type(role === 'preview' ? 'image/png' : 'application/octet-stream').header('Cache-Control','private, no-store').send(bytes);
    } catch { throw missing(); }
  });
}

export function registerFixedLayouts(app: FastifyInstance, repositories: Repositories): void {
  registerSampledLayouts(app, repositories, fixedRoot, true);
}
