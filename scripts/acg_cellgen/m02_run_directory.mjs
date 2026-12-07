import { randomUUID } from 'node:crypto';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';

export async function createM02RunDirectory(prefix, retain) {
  const root = retain ? path.join(os.homedir(), 'dtco-m2-inputs', 'platform-runs') : os.tmpdir();
  if (retain) await fs.mkdir(root, {recursive: true, mode: 0o700});
  return fs.mkdtemp(path.join(root, prefix));
}

export async function publishM02Receipt(outputPath, receipt) {
  const temporaryPath = outputPath + '.' + randomUUID();
  const payload = JSON.stringify(receipt, null, 2) + '\n';
  const file = await fs.open(temporaryPath, 'wx');
  try {
    try {
      await file.writeFile(payload);
    } finally {
      await file.close();
    }
    await fs.rename(temporaryPath, outputPath);
  } finally {
    await fs.rm(temporaryPath, { force: true });
  }
}

// Keep the monitor alive through the worker's bounded native step and its terminal receipt.
export function m02StepObservationDeadline(deadline, job, steps) {
  if (job?.status !== 'running') return deadline;
  const row = steps.find(step => step.id === job.currentStepId && step.status === 'running');
  if (!row) return deadline;
  const planned = job.plan.steps.find(step => step.id === row.stepKey);
  const seconds = planned?.process?.timeoutSeconds;
  const started = Date.parse(row.startedAt);
  if (!Number.isFinite(started) || !Number.isSafeInteger(seconds) || seconds <= 0 || seconds > 3600) return deadline;
  return Math.max(deadline, started + (seconds + 60) * 1000);
}
