import { afterEach, describe, expect, it, vi } from 'vitest';
import Fastify from 'fastify';
import { EdaDatabase } from '../../server/app/db/database';
import { makeRepositories } from '../../server/app/db/repositories';
import { registerAcgCellgenRoutes } from '../../server/modules/acgCellgen/routes';
afterEach(() => vi.unstubAllEnvs());
describe('read-only golden checker inspection route', () => {
  it('returns unavailable with no paths for absent admin configuration and refuses unrelated module access', async () => {
    vi.stubEnv('EDA_ACG_GOLDEN_PV_RECEIPT_PATH', '');
    const db = new EdaDatabase(':memory:'); db.migrate(); const repos = makeRepositories(db);
    const owner = repos.users.create({ username: 'golden-reader', password: 'test-only-password', allowedModules: ['acg'] });
    const denied = repos.users.create({ username: 'golden-denied', password: 'test-only-password', allowedModules: ['digital'] });
    const app = Fastify(); app.decorateRequest('edaUser', null);
    app.addHook('onRequest', async request => { request.edaUser = request.headers['x-denied'] ? denied : owner; });
    registerAcgCellgenRoutes(app, repos);
    try {
      const response = await app.inject({ method: 'GET', url: '/api/acg-cellgen/golden-pv?path=/private/arbitrary' });
      expect(response.statusCode).toBe(200); expect(response.json().data).toMatchObject({ available: false, cells: [], eligibleForCandidateQualification: false });
      expect(response.body).not.toContain('/private');
      const forbidden = await app.inject({ method: 'GET', url: '/api/acg-cellgen/golden-pv', headers: { 'x-denied': 'yes' } });
      expect(forbidden.statusCode).toBe(403);
      expect((await app.inject({ method: 'POST', url: '/api/acg-cellgen/golden-pv' })).statusCode).toBe(404);
    } finally { await app.close(); db.close(); }
  });
});
