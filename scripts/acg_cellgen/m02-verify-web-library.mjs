import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { backup, DatabaseSync } from 'node:sqlite';
import Fastify from 'fastify';
import { EdaDatabase } from '../../server/app/db/database.ts';
import { makeRepositories } from '../../server/app/db/repositories.ts';
import { registerResearchLibraryPreparationRoutes } from '../../server/modules/acgCellgen/researchLibraryPreparationRoutes.ts';

const [library, output] = process.argv.slice(2);
assert(library && output, 'Supply the exported library directory and output receipt path');
const receipt = JSON.parse(await readFile(path.join(library, 'receipt.json'), 'utf8'));
const preparation = receipt.preparation;
const temp = await mkdtemp(path.join(tmpdir(), 'm02-web-readback-'));
const app = Fastify();
let db;
try {
  const copy = path.join(temp, 'eda.sqlite');
  const source = new DatabaseSync(receipt.databasePath, { readOnly: true });
  try { await backup(source, copy); } finally { source.close(); }
  db = new EdaDatabase(copy);
  const repos = makeRepositories(db);
  const owner = db.sqlite.prepare('SELECT owner_id FROM acg_library_preparations WHERE id=?').get(preparation.id);
  assert(owner);
  process.env.EDA_ACG_EXPERIMENTAL_OWNER_IDS = owner.owner_id;
  app.decorateRequest('edaUser', null);
  app.addHook('onRequest', async request => { request.edaUser = repos.users.get(owner.owner_id); });
  registerResearchLibraryPreparationRoutes(app, repos);
  const response = await app.inject({ method: 'GET', url: '/api/acg-cellgen/research-library-preparations/' + preparation.id });
  assert.equal(response.statusCode, 200, response.body);
  const view = response.json().data;
  assert.equal(view.id, preparation.id);
  assert.equal(view.status, 'constructed');
  assert.equal(view.settled, true);
  assert.equal(view.assembly.eligible, false);
  assert.equal(view.items.length, 8);
  const expected = Object.fromEntries(preparation.items.map(item => [item.master, item.actualMaster]));
  const actual = Object.fromEntries(view.items.map(item => {
    assert.equal(item.status, 'complete');
    assert(item.actualMaster);
    return [item.master, item.actualMaster];
  }));
  assert.equal(Object.keys(actual).length, 8);
  assert.deepEqual(actual, expected);
  const outputs = {};
  for (const [role, name] of Object.entries({ liberty: 'merged.lib', lef: 'merged.lef', commonGds: 'common.gds', masterList: 'masters.json' })) {
    const ref = view.assembly.outputs[role];
    assert.deepEqual(ref, preparation.assembly[role]);
    for (const file of [ref.path, path.join(library, 'export', name)]) {
      assert.equal(createHash('sha256').update(await readFile(file)).digest('hex'), ref.sha256, file);
    }
    outputs[role] = { name, sha256: ref.sha256 };
  }
  await writeFile(output, JSON.stringify({ coordinate: receipt.coordinate, preparationId: view.id, status: view.status, eligible: view.assembly.eligible, masters: actual, outputs }, null, 2) + '\n');
  console.log(receipt.coordinate, 'verified', output);
} finally {
  await app.close();
  db?.close();
  await rm(temp, { recursive: true, force: true });
}
