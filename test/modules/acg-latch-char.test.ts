import { createHash } from 'node:crypto';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, test } from 'vitest';
import { parseLatchCharOutput, verifyLatchComparison } from '../../server/modules/acgCellgen/latchChar.ts';

const sha = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const dirs: string[] = [];
afterEach(async () => { for (const dir of dirs.splice(0)) await rm(dir, { recursive: true, force: true }); });

const LIBERTY = `library (research_latch_tt) {
 time_unit : "1ns";
 voltage_unit : "1V";
 current_unit : "1mA";
 capacitive_load_unit (1,pf);
 leakage_power_unit : "1nW";
 nom_voltage : 1.8;
 cell (research_hierarchical_latch) {
  area : 147.501;
  cell_leakage_power : 0.01;
  leakage_power () { value : 0.01; }
  pg_pin (VDD) { pg_type : primary_power; voltage_name : "VDD"; }
  pin (D) { direction : input; capacitance : 0.0048; related_power_pin : "VDD"; }
  pin (GATE_N) { direction : input; capacitance : 0.0046; related_power_pin : "VDD"; }
  pin (Q) { direction : output; function : "IQ"; related_power_pin : "VDD"; }
 }
}
`;

async function workspace(options: { producerSha: string; cellName?: string; wrongMaster?: boolean; tamperLiberty?: boolean; omitCensored?: boolean; badManifest?: boolean }) {
  const root = await mkdtemp(path.join(os.tmpdir(), 'acg-latch-char-test-'));
  dirs.push(root);
  const input = path.join(root, 'input');
  const output = path.join(root, 'output/acg-char-bridge');
  await mkdir(input, { recursive: true });
  await mkdir(output, { recursive: true });
  const request = path.join(input, 'latch-request.json');
  const cellName = options.cellName || 'research_hierarchical_latch';
  const liberty = LIBERTY.replace('research_hierarchical_latch', options.wrongMaster ? 'wrong_cell' : cellName);
  const requestBytes = Buffer.from(JSON.stringify({ schemaVersion: 'acg.latch-producer-request.v1', cellName }));
  await writeFile(request, requestBytes);
  const libertyBytes = Buffer.from(options.tamperLiberty ? liberty.replace('147.501', '147.502') : liberty);
  await writeFile(path.join(output, 'candidate.lib'), libertyBytes);
  const result = { status: 'SCOPED_DIAGNOSTIC_LIBERTY_READY', missing: [], records: { a: { value: 1 }, b: { value: 2 } }, liberty };
  const resultBytes = Buffer.from(JSON.stringify(result));
  await writeFile(path.join(output, 'result.json'), resultBytes);
  const manifest = {
    schemaVersion: 'acg.latch-producer-manifest.v1', cellName,
    outputs: {
      result: { path: path.join(output, 'result.json'), sha256: options.badManifest ? '0'.repeat(64) : sha(resultBytes) },
      liberty: { path: path.join(output, 'candidate.lib'), sha256: sha(libertyBytes) },
    },
    producer: { path: '/producer.py', sha256: options.producerSha },
    inputRequest: { path: request, sha256: sha(requestBytes) },
    limitations: [
      'Declared assembly of real latch measurements; no new measurement run.',
      options.omitCensored ? 'Scoped diagnostic Liberty only.' : 'The high-pulse threshold is censored at the tested value, not measured as a limit.',
      'Not qualification, not Ibex, not PPA, not foundry signoff.',
    ],
  };
  await writeFile(path.join(output, 'manifest.json'), JSON.stringify(manifest));
  return { root, request, producerSha: options.producerSha };
}

describe('latch characterization stage parser', () => {
  test('accepts a consistent declared producer output and writes the declared result', async () => {
    const fixture = await workspace({ producerSha: 'a'.repeat(64) });
    const declared = await parseLatchCharOutput(fixture.root, { producerSha256: 'a'.repeat(64), requestSha256: sha(await readFile(fixture.request)) });
    expect(declared.accepted).toBe(true);
    expect(declared.declared).toBe(true);
    expect(declared.records).toBe(2);
    expect(declared.schemaVersion).toBe('acg.latch-char-result.v1');
    const written = JSON.parse(await readFile(path.join(fixture.root, 'output/acg-char-bridge/declared-result.json'), 'utf8'));
    expect(written.liberty.sha256).toBe(declared.liberty.sha256);
  });

  test.each([false, true])('binds a 7T Liberty to the requested master, mismatch=%s', async (wrongMaster) => {
    const fixture = await workspace({ producerSha: 'f'.repeat(64), cellName: 'research_7t_latch_n_v1', wrongMaster });
    const parsed = parseLatchCharOutput(fixture.root, { producerSha256: fixture.producerSha, requestSha256: sha(await readFile(fixture.request)) });
    if (wrongMaster) await expect(parsed).rejects.toThrow(/requested latch cell/);
    else expect((await parsed).accepted).toBe(true);
  });

  test('rejects a liberty that differs from the producer result', async () => {
    const fixture = await workspace({ producerSha: 'b'.repeat(64), tamperLiberty: true });
    await expect(parseLatchCharOutput(fixture.root, { producerSha256: 'b'.repeat(64), requestSha256: sha(await readFile(fixture.request)) })).rejects.toThrow(/Liberty differs/);
  });

  test('rejects a producer output not bound to the configured producer hash', async () => {
    const fixture = await workspace({ producerSha: 'c'.repeat(64) });
    await expect(parseLatchCharOutput(fixture.root, { producerSha256: 'd'.repeat(64), requestSha256: sha(await readFile(fixture.request)) })).rejects.toThrow(/producer hash differs/);
  });

  test('requires the measured high-pulse comparison to match the bound source and both path values', () => {
    const pulse = { path: 'bracket.json', sha256: '2'.repeat(64) };
    const binding = { sha256: '1'.repeat(64) };
    const views = { direct: binding, independent: binding };
    const manifest = { pathComparison: { ...views, comparison: binding } };
    const hashes = { directLiberty: binding.sha256, independentLiberty: binding.sha256, pathComparison: binding.sha256 };
    const key = JSON.stringify(['constraint','pulse_G_high']);
    const keys = [...Array.from({length:43},(_,i)=>JSON.stringify(['other',i])),key];
    const records = Object.fromEntries(keys.map(k=>[k,{ unit:'s',value:2e-9 }]));
    const pair = { request:binding, views, measuredHighPulse:pulse, eligibleForFlow:false, unmeasuredLimits:[],
      pathRecords:{ direct:records, independent:records },relativeDifferences:Object.fromEntries(keys.map(k=>[k,0])) };
    expect(() => verifyLatchComparison(manifest,pair,hashes,binding.sha256,pulse)).not.toThrow();
    expect(() => verifyLatchComparison(manifest,pair,hashes,binding.sha256,{...pulse,path:'other.json'})).toThrow(/source differs/);
    expect(() => verifyLatchComparison(manifest,pair,hashes,binding.sha256)).toThrow(/scope/);
    pair.relativeDifferences[key] = 0.02;
    expect(() => verifyLatchComparison(manifest,pair,hashes,binding.sha256,pulse)).toThrow(/does not match/);
  });

  test('rejects missing limitation disclosures', async () => {
    const fixture = await workspace({ producerSha: 'e'.repeat(64), omitCensored: true });
    await expect(parseLatchCharOutput(fixture.root, { producerSha256: 'e'.repeat(64), requestSha256: sha(await readFile(fixture.request)) })).rejects.toThrow(/do not record censoring/);
  });
});
