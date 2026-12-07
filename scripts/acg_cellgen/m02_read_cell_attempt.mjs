// Read stage and worker states together from the retained M02 platform database.
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';

const [locationFile] = process.argv.slice(2);
const location = JSON.parse(await readFile(locationFile, 'utf8'));
const work = path.dirname(location.databasePath);
if (location.databasePath !== path.join(work, 'eda.sqlite') || location.storageRoot !== path.join(work, 'storage')) {
  throw new Error('Invalid M02 platform run directory');
}
const db = new DatabaseSync(location.databasePath, { readOnly: true });
try {
  db.exec('BEGIN');
  const workflow = db.prepare('SELECT status, identity_json, snapshot_sha256 FROM acg_cellgen_workflows WHERE id=?')
    .get(location.workflowId);
  if (!workflow || createHash('sha256').update(workflow.identity_json).digest('hex') !== workflow.snapshot_sha256) {
    throw new Error('Workflow identity differs from the recorded snapshot');
  }
  const snapshot = JSON.parse(workflow.identity_json);
  const stages = db.prepare(`
    SELECT s.kind, s.status AS stageStatus, j.status AS jobStatus
    FROM acg_cellgen_stages s LEFT JOIN jobs j ON j.id=s.job_id
    WHERE s.workflow_id=? ORDER BY s.ordinal
  `).all(location.workflowId);
  console.log(JSON.stringify({workflowId: location.workflowId, status: workflow.status, identity: snapshot.identity,
    configSha256: snapshot.configSha256, stages}));
} finally {
  db.close();
}
