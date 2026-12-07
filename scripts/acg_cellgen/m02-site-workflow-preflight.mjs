// Read-only comparison of a release's archived candidate inputs with a target site.
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import assert from 'node:assert/strict';

function readReference(ref) {
  const bytes = readFileSync(ref.path);
  assert.equal(createHash('sha256').update(bytes).digest('hex'), ref.sha256, ref.path);
  return JSON.parse(bytes);
}

const args = process.argv.slice(2);
let ownerId;
if (args[0] === '--owner') {
  args.shift();
  ownerId = args.shift();
  assert.ok(ownerId, 'Expected --owner OWNER_ID');
}
const [sitePath, ...releaseFiles] = args;
assert.ok(sitePath && releaseFiles.length, 'Expected site.sqlite and one or more web-qualification.json paths');
const site = new DatabaseSync(sitePath, { readOnly: true });
site.exec('BEGIN');
try {
  const byId = site.prepare('SELECT status, snapshot_sha256 FROM acg_cellgen_workflows WHERE id=?');
  const bySnapshot = site.prepare('SELECT count(*) AS n FROM acg_cellgen_workflows WHERE snapshot_sha256=?');
  const byCandidate = site.prepare('SELECT count(*) AS n FROM acg_candidate_preparations WHERE id=?');
  const reusable = ownerId && site.prepare(
    "SELECT id FROM acg_cellgen_workflows WHERE owner_id=? AND snapshot_sha256=? AND identity_json=? " +
    "AND status='awaiting-qualification' AND cancel_requested=0 ORDER BY finished_at DESC,id LIMIT 1"
  );
  const ownedCandidate = ownerId && site.prepare('SELECT id FROM acg_candidate_preparations WHERE id=? AND owner_id=?');
  const results = releaseFiles.map(file => {
    const release = JSON.parse(readFileSync(file));
    const chain = readReference(release.chain);
    const library = readReference(release.library);
    const view = chain.view.data;
    assert.equal(view.id, release.candidate);
    assert.equal(chain.coordinate, release.coordinate);
    const items = library.preparation.items;
    assert.deepEqual([...view.workflowIds].sort(), items.map(item => item.childWorkflowId).sort());
    const archive = new DatabaseSync(join(dirname(release.chain.path), 'isolated.sqlite'), { readOnly: true });
    try {
      const archived = archive.prepare('SELECT status, snapshot_sha256, identity_json FROM acg_cellgen_workflows WHERE id=?');
      const workflows = items.map(({ master, childWorkflowId }) => {
        const source = archived.get(childWorkflowId);
        assert.equal(source?.status, 'awaiting-qualification', childWorkflowId);
        assert.equal(createHash('sha256').update(source.identity_json).digest('hex'), source.snapshot_sha256);
        const target = byId.get(childWorkflowId);
        return { master, childWorkflowId, exactWorkflowPresent: !!target,
          exactWorkflowMatches: target?.status === source.status && target.snapshot_sha256 === source.snapshot_sha256,
          workflowsWithSameSnapshot: bySnapshot.get(source.snapshot_sha256).n,
          ...(ownerId ? { reusableWorkflowId: reusable.get(ownerId, source.snapshot_sha256, source.identity_json)?.id ?? null } : {}) };
      });
      return { coordinate: release.coordinate, templateId: view.templateId, candidate: view.id,
        candidatePresent: !!byCandidate.get(view.id).n, workflows,
        ...(ownerId ? { candidateOwned: !!ownedCandidate.get(view.id, ownerId),
          reusableWorkflowCount: workflows.filter(item => item.reusableWorkflowId).length } : {}) };
    } finally { archive.close(); }
  });
  console.log(JSON.stringify({ checkedAt: new Date().toISOString(), sitePath, results }, null, 2));
} finally { site.close(); }
