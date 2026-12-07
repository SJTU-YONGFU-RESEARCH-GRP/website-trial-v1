import { createHash } from 'node:crypto';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, test } from 'vitest';
import { parseSequentialCharOutput } from '../../server/modules/acgCellgen/sequentialChar.ts';
import { checkDffDeclaredCharacterization } from '../../server/modules/acgCellgen/candidateWorkflowInputs.ts';
import { checkDeclaredSequentialCharacterization } from '../../server/modules/acgCellgen/libraryRequirements.ts';

const sha = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const dirs: string[] = [];
afterEach(async () => { for (const dir of dirs.splice(0)) await rm(dir, { recursive: true, force: true }); });

const MASTER = 'research_dff_reset';
const LIBERTY = `library (acg_dff_declared) {
  time_unit : "1ns";
  voltage_unit : "1V";
  current_unit : "1mA";
  leakage_power_unit : "1nW";
  capacitive_load_unit (1, pf);
  nom_voltage : 1.8;
  nom_temperature : 25;
  cell (research_dff_reset) {
    area : 44.1;
    ff (IQ, IQN) {
      next_state : "D";
      clocked_on : "CLK";
      clear : "!RN";
    }
    cell_leakage_power : 0.02;
    leakage_power () { when : "!Q & !D & !CLK & RN"; value : 0.01; }
    leakage_power () { when : "Q & D & CLK & RN"; value : 0.02; }
    pin (D) { direction : input; }
    pin (CLK) { direction : input; }
    pin (RN) { direction : input; }
    pin (Q) { direction : output; function : "IQ"; related_power_pin : "VDD"; related_ground_pin : "VSS"; }
    pg_pin (VDD) { pg_type : primary_power; voltage_name : "VDD"; }
    pg_pin (VSS) { pg_type : primary_ground; voltage_name : "VSS"; }
    timing () {
      related_pin : "CLK";
      timing_type : rising_edge;
      timing_sense : positive_unate;
      cell_rise (scalar) { values ("0.218"); }
      cell_fall (scalar) { values ("0.2138"); }
    }
    timing () {
      related_pin : "CLK";
      timing_type : setup_rising;
      rise_constraint (scalar) { values ("0.03598"); }
      fall_constraint (scalar) { values ("0.07597"); }
    }
    timing () {
      related_pin : "CLK";
      timing_type : hold_rising;
      rise_constraint (scalar) { values ("-0.02145"); }
      fall_constraint (scalar) { values ("-0.03542"); }
    }
    timing () {
      related_pin : "RN";
      timing_type : recovery_rising;
      rise_constraint (scalar) { values ("-0.0795"); }
    }
    timing () {
      related_pin : "RN";
      timing_type : removal_rising;
      rise_constraint (scalar) { values ("0.1699"); }
    }
    timing () {
      related_pin : "RN";
      timing_type : min_pulse_width_low;
      fall_constraint (scalar) { values ("0.1064"); }
    }
  }
}
`;

const LIMITATIONS = [
  'Declared assembly of real prior sequential measurements; no new timing measurement run.',
  'Scoped diagnostic Liberty only; setup/hold/pulse records carry their recorded bracket/censoring policies.',
  'Not qualification, not Ibex, not PPA, not foundry signoff.',
];

const SETUP_HOLD = {
  setup_rise: { baselineClockToQSeconds: 2.181473416701408e-10, failOffsetSeconds: 3.5668945312500004e-11, passOffsetSeconds: 3.598632812500001e-11 },
  setup_fall: { baselineClockToQSeconds: 2.1383903651915121e-10, failOffsetSeconds: 7.56591796875e-11, passOffsetSeconds: 7.597656250000001e-11 },
  hold_rise: { baselineClockToQSeconds: 2.1811778239266718e-10, failOffsetSeconds: -3.57421875e-11, passOffsetSeconds: -3.54248046875e-11 },
  hold_fall: { baselineClockToQSeconds: 2.1384789514296067e-10, failOffsetSeconds: -2.1777343749999995e-11, passOffsetSeconds: -2.1459960937499993e-11 },
};
const LEAKAGE_STATES = Array.from({ length: 4 }, (_, index) => ({
  q: index >> 1, d: index & 1, clk: 0, leakageWatts: 1e-11 + index * 1e-13,
  sampleLeakageWatts: [1e-11, 1.1e-11, 1.2e-11], sampleOutputVolts: [0, 1.8, 1.8],
}));

async function workspace(options: { producerSha: string; tamperLiberty?: boolean; missingSetup?: boolean; badManifest?: boolean; omitLimitations?: boolean; wrongMaster?: boolean }) {
  const root = await mkdtemp(path.join(os.tmpdir(), 'acg-seq-char-test-'));
  dirs.push(root);
  const input = path.join(root, 'input');
  const output = path.join(root, 'output/acg-char-bridge');
  await mkdir(input, { recursive: true });
  await mkdir(output, { recursive: true });
  const request = path.join(input, 'dff-request.json');
  const requestBytes = Buffer.from(JSON.stringify({ schemaVersion: 'acg.dff-producer-request.v1', cellName: MASTER, master: MASTER, function: 'DFF_RESET' }));
  await writeFile(request, requestBytes);
  const libertyBytes = Buffer.from(options.tamperLiberty ? LIBERTY.replace('44.1', '44.2') : LIBERTY);
  const referenceLibertyBytes = Buffer.from(LIBERTY);
  await writeFile(path.join(output, 'candidate.lib'), libertyBytes);
  const result = {
    schemaVersion: 'acg.dff-char-result.v1', declared: true, accepted: true, code: 'PASS',
    kind: 'declared-sequential-characterization', cellName: options.wrongMaster ? 'other_master' : MASTER,
    master: MASTER, function: 'DFF_RESET', charCategory: 'sequential', records: 13,
    producer: { path: '/producer.py', sha256: options.producerSha },
    request: { path: request, sha256: sha(requestBytes) },
    conditions: { vddV: 1.8, temperatureC: 25, corner: 'tt' },
    asyncControl: { pin: 'RN', kind: 'reset', activeLevel: 'low' },
    measurement: {
      schemaVersion: 'acg.dff-measurement-records.v1',
      officialMaster: 'sky130_fd_sc_hd__dfrtp_1',
      timing: {
        evidence: { path: '/tmp/timing.json', sha256: 'b'.repeat(64) }, schemaVersion: 'acg.sequential-diagnostic.v1',
        setupHold: options.missingSetup ? { setup_rise: SETUP_HOLD.setup_rise } : SETUP_HOLD,
        dataDirection: { setup_rise: 'rise', setup_fall: 'fall', hold_rise: 'fall', hold_fall: 'rise' }, trialCount: 68,
      },
      crosscheck: { evidence: { path: '/tmp/crosscheck.json', sha256: 'c'.repeat(64) }, schemaVersion: 'acg.sequential-libchar-crosscheck.v1' },
      functional: { evidence: { path: '/tmp/functional.json', sha256: 'd'.repeat(64) }, schemaVersion: 'acg.directed-sequential.evidence.v1', officialControl: 'sky130_fd_sc_hd__dfrtp_1', sampleCount: 11 },
      async: { evidence: { path: '/tmp/async.json', sha256: 'e'.repeat(64) }, schemaVersion: 'acg.async-api-diagnostic.v1', results: { recovery: { status: 'bracketed' }, removal: { status: 'bracketed' } } },
      leakage: { evidence: { path: '/tmp/leakage.json', sha256: 'f'.repeat(64) }, schemaVersion: 'acg.dff-leakage-evidence.v1', states: LEAKAGE_STATES, cellLeakagePowerWatts: 1.07e-11 },
    },
    liberty: { path: path.join(output, 'candidate.lib'), sha256: sha(referenceLibertyBytes) },
    limitations: options.omitLimitations ? ['Scoped diagnostic Liberty only.'] : LIMITATIONS,
  };
  const resultBytes = Buffer.from(JSON.stringify(result));
  await writeFile(path.join(output, 'result.json'), resultBytes);
  const manifest = {
    schemaVersion: 'acg.dff-producer-manifest.v1',
    outputs: {
      result: { path: path.join(output, 'result.json'), sha256: options.badManifest ? '0'.repeat(64) : sha(resultBytes) },
      liberty: { path: path.join(output, 'candidate.lib'), sha256: sha(libertyBytes) },
    },
    producer: { path: '/producer.py', sha256: options.producerSha },
    inputRequest: { path: request, sha256: sha(requestBytes) },
    limitations: LIMITATIONS,
  };
  await writeFile(path.join(output, 'manifest.json'), JSON.stringify(manifest));
  return { root, request, result };
}

const expected = (producerSha: string, requestSha: string) => ({ producerSha256: producerSha, requestSha256: requestSha, master: MASTER, function: 'DFF_RESET' as const });

describe('declared sequential characterization parser', () => {
  test('accepts a consistent declared producer output and writes the declared result', async () => {
    const fixture = await workspace({ producerSha: 'a'.repeat(64) });
    const declared = await parseSequentialCharOutput(fixture.root, expected('a'.repeat(64), sha(await readFile(fixture.request))));
    expect(declared.accepted).toBe(true);
    expect(declared.declared).toBe(true);
    expect(declared.records).toBe(13);
    expect(declared.schemaVersion).toBe('acg.dff-char-result.v1');
    expect(declared.function).toBe('DFF_RESET');
    const written = JSON.parse(await readFile(path.join(fixture.root, 'output/acg-char-bridge/declared-result.json'), 'utf8'));
    expect(written.liberty.sha256).toBe(declared.liberty.sha256);
  });

  test('rejects a liberty that differs from the producer result', async () => {
    const fixture = await workspace({ producerSha: 'b'.repeat(64), tamperLiberty: true });
    await expect(parseSequentialCharOutput(fixture.root, expected('b'.repeat(64), sha(await readFile(fixture.request))))).rejects.toThrow(/Liberty hash differs/);
  });

  test('rejects a producer output not bound to the configured producer hash', async () => {
    const fixture = await workspace({ producerSha: 'c'.repeat(64) });
    await expect(parseSequentialCharOutput(fixture.root, expected('d'.repeat(64), sha(await readFile(fixture.request))))).rejects.toThrow(/producer hash differs/);
  });

  test('rejects an incomplete setup/hold record set', async () => {
    const fixture = await workspace({ producerSha: 'e'.repeat(64), missingSetup: true });
    await expect(parseSequentialCharOutput(fixture.root, expected('e'.repeat(64), sha(await readFile(fixture.request))))).rejects.toThrow(/setup\/hold record set/);
  });

  test('rejects a result whose master differs from the bound identity', async () => {
    const fixture = await workspace({ producerSha: '1'.repeat(64), wrongMaster: true });
    await expect(parseSequentialCharOutput(fixture.root, expected('1'.repeat(64), sha(await readFile(fixture.request))))).rejects.toThrow(/master differs/);
  });

  test('rejects missing declared/qualification limitation disclosures', async () => {
    const fixture = await workspace({ producerSha: '2'.repeat(64), omitLimitations: true });
    await expect(parseSequentialCharOutput(fixture.root, expected('2'.repeat(64), sha(await readFile(fixture.request))))).rejects.toThrow(/declared\/qualification/);
  });

  test('rejects a stale manifest result hash', async () => {
    const fixture = await workspace({ producerSha: '3'.repeat(64), badManifest: true });
    await expect(parseSequentialCharOutput(fixture.root, expected('3'.repeat(64), sha(await readFile(fixture.request))))).rejects.toThrow(/manifest result hash differs/);
  });
});

describe('declared sequential characterization admission', () => {
  const result = async () => (await workspace({ producerSha: '4'.repeat(64) })).result as unknown as Record<string, unknown>;

  test('admits a consistent declared sequential result', async () => {
    const value = await result();
    const libertySha = (value.liberty as { sha256: string }).sha256;
    expect(() => checkDffDeclaredCharacterization(value, libertySha, MASTER, MASTER)).not.toThrow();
    expect(() => checkDeclaredSequentialCharacterization(value, libertySha, MASTER, 'DFF_RESET')).not.toThrow();
  });

  test('rejects a Liberty hash mismatch in the candidate admission', async () => {
    const value = await result();
    expect(() => checkDffDeclaredCharacterization(value, '0'.repeat(64), MASTER, MASTER)).toThrow(/Liberty differs/);
  });

  test('rejects a non-declared result in the library admission', async () => {
    const value = JSON.parse(JSON.stringify(await result()));
    value.declared = false;
    expect(() => checkDeclaredSequentialCharacterization(value, (value.liberty as { sha256: string }).sha256, MASTER, 'DFF_RESET')).toThrow(/Declared sequential characterization differs/);
  });

  test('rejects a function mismatch in the library admission', async () => {
    const value = await result();
    expect(() => checkDeclaredSequentialCharacterization(value, (value.liberty as { sha256: string }).sha256, MASTER, 'DFF_SET')).toThrow(/identity differs/);
  });
});
