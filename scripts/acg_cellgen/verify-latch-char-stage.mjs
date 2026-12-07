#!/usr/bin/env node
// Real LATCH_N characterization-stage verification (declared producer + deterministic stage parser).
//
// Runs the versioned latch producer over the real prior-session latch measurement request, then parses the
// output with the platform-side `parseLatchCharOutput` (self-checks result/liberty/manifest hashes, records,
// limitations and the bound producer/request) and publishes both the producer artifacts and the declared
// stage result as evidence. This is a declared assembly of real measurements: no new measurement, no
// qualification/Ibex/PPA is claimed.
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { parseLatchCharOutput } from '../../server/modules/acgCellgen/latchChar.ts';

const REPO = '/home/duhaochen/website-trial-v1';
const OUT = path.join(REPO, 'evidence/acg-m02-latch-char-stage-v1');
const REQUEST = path.join(REPO, 'evidence/acg-m02-latch-producer-v1/request.json');
const PRODUCER = path.join(REPO, 'scripts/acg_cellgen/latch_producer.py');
const sha = async (file) => createHash('sha256').update(await fs.readFile(file)).digest('hex');
const ref = async (file) => ({ path: file, sha256: await sha(file) });
const run = (command, args) => new Promise((resolve) => {
  const child = spawn(command, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stdout = '', stderr = '';
  child.stdout.on('data', (chunk) => { stdout += chunk.toString(); });
  child.stderr.on('data', (chunk) => { stderr += chunk.toString(); });
  child.on('close', (status) => resolve({ status, stdout, stderr }));
});

const work = await fs.mkdtemp('/tmp/acg-latch-char-');
await fs.mkdir(path.join(work, 'input'), { recursive: true });
await fs.mkdir(path.join(work, 'output'), { recursive: true });
const request = path.join(work, 'input/latch-request.json');
await fs.copyFile(REQUEST, request);
const started = Date.now();
const result = await run('python3', ['-B', PRODUCER, '--input', request, '--output', path.join(work, 'output/acg-char-bridge')]);
const elapsedSeconds = (Date.now() - started) / 1000;
if (result.status !== 0) {
  console.error(result.stderr.slice(-2000));
  process.exitCode = 1;
} else {
  const declared = await parseLatchCharOutput(work, { producerSha256: await sha(PRODUCER), requestSha256: await sha(request) });
  await fs.mkdir(OUT, { recursive: true });
  for (const [name, from, to] of [
    ['result', path.join(work, 'output/acg-char-bridge/result.json'), 'result.json'],
    ['liberty', path.join(work, 'output/acg-char-bridge/candidate.lib'), 'candidate.lib'],
    ['manifest', path.join(work, 'output/acg-char-bridge/manifest.json'), 'manifest.json'],
    ['declaredResult', path.join(work, 'output/acg-char-bridge/declared-result.json'), 'declared-result.json'],
  ]) await fs.copyFile(from, path.join(OUT, to));
  const receipt = {
    schemaVersion: 'acg.m02-latch-char-stage-evidence.v1',
    scope: 'Real LATCH_N characterization stage: the versioned latch producer assembles the scoped diagnostic Liberty from real prior-session measurements and the platform parser validates the stage output. Declared assembly, not a new measurement; no qualification/Ibex/PPA.',
    producer: await ref(PRODUCER),
    request: await ref(REQUEST),
    execution: { exitCode: result.status, elapsedSeconds, stdoutTail: result.stdout.slice(-1000), stderrTail: result.stderr.slice(-1000) },
    declared,
    outputs: {
      result: await ref(path.join(OUT, 'result.json')),
      liberty: await ref(path.join(OUT, 'candidate.lib')),
      manifest: await ref(path.join(OUT, 'manifest.json')),
      declaredResult: await ref(path.join(OUT, 'declared-result.json')),
    },
    createdAt: new Date().toISOString(),
  };
  const receiptPath = path.join(OUT, 'receipt.json');
  await fs.writeFile(receiptPath, JSON.stringify(receipt, null, 2) + '\n');
  console.log(JSON.stringify({ ok: true, records: declared.records, elapsedSeconds, liberty: declared.liberty, receipt: await sha(receiptPath) }, null, 2));
}
await fs.rm(work, { recursive: true, force: true }).catch(() => {});
