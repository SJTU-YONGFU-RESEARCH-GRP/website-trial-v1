import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import Fastify from 'fastify';
import {afterEach,expect,it,vi} from 'vitest';
import {EdaDatabase} from '../../server/app/db/database';
import {makeRepositories} from '../../server/app/db/repositories';
import {registerResearchDiagnosticRoutes} from '../../server/modules/acgCellgen/researchDiagnosticRoutes';
import {researchDiagnostics} from '../../server/modules/acgCellgen/researchDiagnosticView';
import {diagnosticFixture} from './research-diagnostic-fixture';
const roots:string[]=[];
afterEach(async()=>{vi.unstubAllEnvs();await Promise.all(roots.splice(0).map(p=>fs.rm(p,{recursive:true,force:true})));});
async function fixture(owner:string) {
  const root=await fs.mkdtemp(path.join(os.tmpdir(),'diagnostic-test-'));roots.push(root);
  const f=await diagnosticFixture(root,owner), ref=await f.save();
  vi.stubEnv('EDA_ACG_RESEARCH_DIAGNOSTICS_PATH',ref.path);vi.stubEnv('EDA_ACG_RESEARCH_DIAGNOSTICS_SHA256',ref.sha256);return f;
}
it('defaults unavailable and never accepts a client path',async()=>{
  vi.stubEnv('EDA_ACG_RESEARCH_DIAGNOSTICS_PATH','');expect(await researchDiagnostics('owner')).toEqual({available:false,entries:[]});
});
it('projects only the allowed owner and preserves diagnostic scope without PPA',async()=>{
  await fixture('owner');const v=await researchDiagnostics('owner');expect(v.available).toBe(true);expect(v.entries[0]).toMatchObject({signals:6,eligibleForFlow:false,lvs:{exactPinBindings:true}});expect(v.entries[0]).not.toHaveProperty('metrics');
  expect(await researchDiagnostics('other-admin')).toEqual({available:false,entries:[]});expect(JSON.stringify(v)).not.toContain('/tmp/');
});
it('fails closed on mutated source bytes, recorded size and leaf symlinks',async()=>{
  const f=await fixture('owner');await fs.appendFile(f.entry.files.gds.path,'changed');expect((await researchDiagnostics('owner')).available).toBe(false);
  await fs.writeFile(f.entry.files.gds.path,'synthetic-gds-test-only');f.entry.files.gds.sizeBytes++;let ref=await f.save();vi.stubEnv('EDA_ACG_RESEARCH_DIAGNOSTICS_SHA256',ref.sha256);expect((await researchDiagnostics('owner')).available).toBe(false);
  await fs.rename(f.entry.files.gds.path,f.entry.files.gds.path+'.real');await fs.symlink(f.entry.files.gds.path+'.real',f.entry.files.gds.path);expect((await researchDiagnostics('owner')).available).toBe(false);
});
it('requires fresh authentication, denies cross-owner downloads and ignores arbitrary path queries',async()=>{
  const db=new EdaDatabase(':memory:');db.migrate();const repos=makeRepositories(db);
  const owner=repos.users.create({username:'diagnostic-owner',password:'test-only-password',role:'admin'});
  const other=repos.users.create({username:'diagnostic-other',password:'test-only-password',role:'admin'});
  await fixture(owner.id);const app=Fastify();app.decorateRequest('edaUser',null);
  app.addHook('onRequest',async req=>{req.edaUser=req.headers['x-user']==='owner'?owner:req.headers['x-user']==='other'?other:null;});
  registerResearchDiagnosticRoutes(app,repos);
  try {
    const url='/api/acg-cellgen/research-diagnostics', file=url+'/synthetic-test-only/artifacts/gds';
    expect((await app.inject({url})).statusCode).toBe(401);
    expect((await app.inject({url:file,headers:{'x-user':'other'}})).statusCode).toBe(404);
    expect((await app.inject({url,headers:{'x-user':'other'}})).json().data.entries).toEqual([]);
    const actual=await app.inject({url:file+'?path=/etc/passwd',headers:{'x-user':'owner'}});
    expect(actual.statusCode).toBe(200);expect(actual.body).toBe('synthetic-gds-test-only');
    expect((await app.inject({url:url+'/synthetic-test-only/artifacts/unknown',headers:{'x-user':'owner'}})).statusCode).toBe(404);
    expect((await app.inject({method:'POST',url,headers:{'x-user':'owner'}})).statusCode).toBe(404);
  } finally {await app.close();db.close();}
});
it('rejects a freshly hash-bound independent review with swapped exact pins',async()=>{
  const f=await fixture('owner'), ref=f.entry.files['independent-review'];
  const review=JSON.parse(await fs.readFile(ref.path,'utf8'));review.exactPinPairs[0]=['D0','D1','Match'];
  const bytes=Buffer.from(JSON.stringify(review));await fs.writeFile(ref.path,bytes);
  const {createHash}=await import('node:crypto');ref.sha256=createHash('sha256').update(bytes).digest('hex');ref.sizeBytes=bytes.length;
  const catalog=await f.save();vi.stubEnv('EDA_ACG_RESEARCH_DIAGNOSTICS_SHA256',catalog.sha256);
  expect(await researchDiagnostics('owner')).toEqual({available:false,entries:[],reason:'Research diagnostic evidence unavailable or unverified'});
});
it('renders only verified owner bytes and rechecks evidence after rendering',async()=>{
  const {DtcoGdsPreviewService}=await import('../../server/modules/dtco/previewRoutes');
  const db=new EdaDatabase(':memory:');db.migrate();const repos=makeRepositories(db);
  const owner=repos.users.create({username:'preview-catalog-owner',password:'test-only-password',role:'admin'});
  const f=await fixture(owner.id), png=Buffer.from('89504e470d0a1a0a','hex');
  const render=vi.spyOn(DtcoGdsPreviewService.prototype,'previewVerifiedSource').mockImplementation(async bytes=>{expect(bytes.toString()).toBe('synthetic-gds-test-only');return png;});
  const app=Fastify();app.decorateRequest('edaUser',null);app.addHook('onRequest',async req=>{req.edaUser=owner;});
  registerResearchDiagnosticRoutes(app,repos,{} as any);
  try {
    const url='/api/acg-cellgen/research-diagnostics/synthetic-test-only/preview';
    const response=await app.inject({url});expect(response.statusCode).toBe(200);expect(response.rawPayload).toEqual(png);
    render.mockImplementation(async()=>{await fs.appendFile(f.entry.files.gds.path,'mutation-during-render');return png;});
    expect((await app.inject({url})).statusCode).toBe(404);
  } finally {await app.close();db.close();render.mockRestore();}
});
