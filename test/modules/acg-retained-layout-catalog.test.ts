import { createHash } from 'node:crypto';
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, test } from 'vitest';
import { loadAcgRetainedCellConfig } from '../../server/modules/acgCellgen/experimentalCatalog.ts';

const sha = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const dirs: string[] = [];
afterEach(async () => { for (const dir of dirs.splice(0)) await rm(dir, { recursive: true, force: true }); });

async function fixture(options: { tamperRequest?: boolean } = {}) {
  const root = await mkdtemp(path.join(os.tmpdir(), 'acg-retained-layout-catalog-'));
  dirs.push(root);
  const write = async (name: string, content: Buffer | string) => {
    const target = path.join(root, name);
    await mkdir(path.dirname(target), { recursive: true });
    await writeFile(target, content);
    return { path: target, sha256: sha(content) };
  };
  const netlist = await write('cell.sp', '.subckt research_hierarchical_latch D GATE_N Q VDD VSS\n.ends\n');
  const gds = await write('normalized.gds', Buffer.concat([Buffer.from([0, 6, 0, 2, 0, 0, 0, 0]), Buffer.alloc(160)]));
  const lef = await write('candidate.lef', 'VERSION 5.8 ;\nEND LIBRARY\n');
  const lefEvidence = await write('lef-evidence.json', JSON.stringify({ schemaVersion: 'acg.lef.evidence.v1', subckt: 'research_hierarchical_latch', gdsSha256: gds.sha256, topcell: 'research_hierarchical_latch' }));
  const pv = await write('pv.json', JSON.stringify({ status: 'PASS', drcMarkers: { sky130A_mr: 0 }, lvs: 'PASS', pinBindings: { pass: true } }));
  const pex = await write('extracted.rc.spice', 'R1 a b 1\n');
  const extractionEvidence = await write('extraction-evidence.json', JSON.stringify({ status: 'PASS', extractionScope: 'parasitic-rc' }));
  const lefProfile = await write('lef-profile.json', JSON.stringify({ pins: { D: 'INPUT', GATE_N: 'INPUT', Q: 'OUTPUT', VDD: 'POWER', VSS: 'GROUND' }, rowCount: 1, schemaVersion: 'acg.lef.diagnostic-profile.v1', scope: 'research', siteHeightNm: 2700, siteWidthNm: 30, subckt: 'research_hierarchical_latch' }));
  const provenance = await write('provenance.json', JSON.stringify({ schemaVersion: 'acg.retained-cell-provenance.v1', sources: [{ role: 'gds', path: gds.path, sha256: gds.sha256 }] }));
  const producer = await write('latch_layout_producer.py', '#!/usr/bin/env python3\n');
  const cell = { master: 'research_hierarchical_latch', subckt: 'research_hierarchical_latch', height: 9, charCategory: 'transparent-latch', netlist, gds, lef, lefEvidence, pv, pex, extractionEvidence, liberty: null };
  const requestCell = options.tamperRequest ? { ...cell, gds: { ...gds, sha256: '0'.repeat(64) } } : cell;
  const request = await write('layout-request.json', JSON.stringify({ schemaVersion: 'acg.retained-layout-generation.v1', request: provenance, cell: requestCell }));
  const config = {
    schemaVersion: 'acg.retained-cell-config.v1', status: 'diagnostic-ineligible', publicRuntimeEnabled: false,
    cell, lefProfile, provenance, parentGeneration: null, charRuntime: null,
    layoutGeneration: { producer, request },
    limitations: ['Declared retained layout only.'],
  };
  const configRef = await write('diagnostic-config.json', JSON.stringify(config));
  const entry = { master: cell.master, subckt: cell.subckt, height: 9 as const, function: 'LATCH_N', charCategory: 'transparent-latch' as const, charSemantics: { dataPin: 'D', enablePin: 'GATE_N', enablePolarity: 'low', groundPin: 'VSS', outputPin: 'Q', powerPin: 'VDD' } };
  return { configRef, entry, provenance, producer, request };
}

describe('retained-layout catalog configuration', () => {
  test('loads a declared retained-layout binding and records the producer/request hashes', async () => {
    const { configRef, entry, producer, request } = await fixture();
    const kept = await loadAcgRetainedCellConfig(configRef, entry);
    expect(kept.config.layoutGeneration?.producer.sha256).toBe(producer.sha256);
    expect(kept.config.layoutGeneration?.request.sha256).toBe(request.sha256);
    expect(kept.sourceHashes.retainedLayoutProducer).toBe(producer.sha256);
    expect(kept.sourceHashes.retainedLayoutRequest).toBe(request.sha256);
  });

  test('rejects a declared layout request whose cell source differs', async () => {
    const { configRef, entry } = await fixture({ tamperRequest: true });
    await expect(loadAcgRetainedCellConfig(configRef, entry)).rejects.toThrow(/request gds differs/);
  });
});
