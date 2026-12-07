import { afterAll, describe, expect, test } from 'vitest';
import { createHash } from 'node:crypto';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import {
  checkDeclaredStaticBridge,
  checkDeclaredStaticCharacterization,
  checkDeclaredStaticPvEvidence,
  checkLatchDeclaredCharacterization,
  checkRetainedLayoutGeneration,
  checkStaticDeclaredBridge,
  isStaticTieCharacterization,
  verifyDeclaredStaticCharacterizationEvidence,
} from '../../server/modules/acgCellgen/candidateWorkflowInputs.ts';
import { matchLibraryRequirements, type LibraryRequirements } from '../../server/modules/acgCellgen/libraryRequirements.ts';

const identity = { profile: 'sky130-legacy', cellName: 'research_hierarchical_latch', variables: {}, controls: {}, imageDigest: '', nativeProfileSha256: '', sourceHashes: {} } as never;
const generation = { schema_version: 1, mode: 'routed', topcell: 'research_hierarchical_latch', gdsSha256: 'a'.repeat(64), provenance: { nativeGeneration: false, producerSchema: 'acg.retained-layout.v1' } };
const verification = {
  schemaVersion: 'acg.retained-layout-verification.v1', master: 'research_hierarchical_latch', subckt: 'research_hierarchical_latch', hard_gate_pass: true, nativeGeneration: false,
  audits: { gdsHeaderValid: true, gdsConvertedFromDeclaredSource: true, netlistDeclaresSubckt: true, pvPass: true, lefEvidenceSubcktMatches: true, extractionScopeParasiticRcPass: true },
  limitations: ['Declared retained layout only.'],
};
const libertySha = 'b'.repeat(64);
const declared = {
  schemaVersion: 'acg.latch-char-result.v1', accepted: true, code: 'PASS', declared: true, kind: 'declared-latch-characterization',
  producer: {}, request: {}, records: 44, liberty: { path: '/lib', sha256: libertySha }, manifest: { path: '/m', sha256: 'c'.repeat(64) },
  limitations: ['The high-pulse threshold is censored at the tested value.', 'Not qualification.'],
};

const hash = (text: string) => createHash('sha256').update(text).digest('hex');
const hex = (c: string) => c.repeat(64);
const MASTER = 'seven_t_tiehi_inv_v1';
const STATIC_SCOPE = 'Constant function and unloaded settled supply leakage at fixed TT, scan/LibCharX-side static leakage kernel vs independent .meas. No native LibCharX timing invocation (no arcs), no dynamic power/input capacitance/drive/reliability qualification.';
/** The real shape published by scripts/acg_cellgen/static_char.py for a 7T tie (verified against evidence/acg-m02-7t-ties-v1). */
const staticBridge = (constant: 0 | 1, overrides: Record<string, unknown> = {}, master = MASTER) => {
  const canonical = JSON.stringify({
    characterizationKind: 'static-tie',
    constant,
    cells: [{ name: master, inputs: [], output: constant === 1 ? 'HI' : 'LO', power: 'VDD', ground: 'VSS', function: String(constant), truthTable: { '': constant } }],
    timingArcCount: 0,
    staticReplicaCount: 1,
  });
  return {
    schemaVersion: 'acg.char-bridge-result.v1', accepted: true, code: 'PASS', scope: STATIC_SCOPE,
    artifacts: {
      gds: { path: '/tmp/static/gds', sha256: hex('1') },
      extractedNetlist: { path: '/tmp/static/extracted.rc.spice', sha256: hex('2') },
      extractionEvidence: { path: '/tmp/static/extraction-evidence.json', sha256: hex('3') },
      extractionScope: 'parasitic-rc', parasiticsIncluded: true,
      scanLibcharLiberty: { path: '/tmp/static/libcharx/characterized.lib', sha256: hex('4') },
      scanLibcharManifest: { path: '/tmp/static/libcharx/manifest.json', sha256: hex('5') },
      directPathLiberty: { path: '/tmp/static/direct-characterized.lib', sha256: hex('6') },
      characterizationConditionsCanonicalJson: canonical, conditionsSha256: hash(canonical),
    },
    kpi_snapshot: { directMetrics: { leakage: 3.4e-12 }, libcharxMetrics: { leakage: 3.4e-12 }, diagnosis: { issues: [], mismatches: [], metricCount: 1, comparedMetrics: ['leakage'] } },
    conditions: { constant, timingArcCount: 0 },
    ...overrides,
  };
};
const STATIC_LIBERTY_SHA = (staticBridge(1).artifacts as { scanLibcharLiberty: { sha256: string } }).scanLibcharLiberty.sha256;
const realPv = (overrides: Record<string, unknown> = {}) => ({
  schema_version: 2, pdk: 'sky130', topcell: MASTER, pass: true, overall_status: 'PASS', checks: ['drc', 'lvs'],
  drc: { pass: true, status: 'PASS', marker_count: 0, coverage_schema: 'sky130.open-pdk-drc.v2', exit_code: 0 },
  lvs: {
    pass: true, status: 'PASS', exit_code: 0,
    named_ports: { pass: true, expected: ['HI', 'VDD', 'VSS'], missing: [], extra: [], disconnected: [] },
    pin_bindings: { pass: true, policy: 'exact top port correspondence; symmetric alternate mappings fail closed', mismatches: [], pairs: [['HI', 'HI', 'Match'], ['VDD', 'VDD', 'Match'], ['VSS', 'VSS', 'Match']] },
  },
  ...overrides,
});

describe('retained-layout generation admission', () => {
  test('binds an unconverted exact copy to the published GDS, declared source and frozen identity', () => {
    const digest=hex('3');
    const id={cellName:verification.master,sourceHashes:{gds:digest}} as never;
    const manifest={...generation,provenance:{...generation.provenance,sources:{gds:{sha256:digest}}}};
    const {gdsConvertedFromDeclaredSource:_,...audits}=verification.audits;
    const report={...verification,audits};
    expect(()=>checkRetainedLayoutGeneration(manifest,report,id,digest)).not.toThrow();
    expect(()=>checkRetainedLayoutGeneration(manifest,report,id,hex('4'))).toThrow(/audits/);
    expect(()=>checkRetainedLayoutGeneration(generation,report,id,digest)).toThrow(/audits/);
    expect(()=>checkRetainedLayoutGeneration(manifest,{...report,audits:{...audits,pvPass:false}},id,digest)).toThrow(/audits/);
  });

  test('accepts non-native declared provenance with the full declared audit set', () => {
    expect(() => checkRetainedLayoutGeneration(generation as never, verification as never, identity)).not.toThrow();
  });

  test('rejects a native synthesis claim or a failed audit', () => {
    expect(() => checkRetainedLayoutGeneration({ ...generation, provenance: { nativeGeneration: true, producerSchema: 'acg.retained-layout.v1' } } as never, verification as never, identity)).toThrow(/provenance/);
    expect(() => checkRetainedLayoutGeneration(generation as never, { ...verification, audits: { ...verification.audits, pvPass: false } } as never, identity)).toThrow(/audits/);
    expect(() => checkRetainedLayoutGeneration(generation as never, null, identity)).toThrow(/verification/);
  });
});

describe('declared latch characterization admission', () => {
  test('accepts a declared PASS whose Liberty hash is bound', () => {
    expect(() => checkLatchDeclaredCharacterization(declared as never, libertySha)).not.toThrow();
  });

  test('rejects undeclared results, wrong Liberty and missing censoring disclosure', () => {
    expect(() => checkLatchDeclaredCharacterization({ ...declared, declared: false } as never, libertySha)).toThrow(/Declared latch/);
    expect(() => checkLatchDeclaredCharacterization({ ...declared, liberty: { sha256: 'd'.repeat(64) } } as never, libertySha)).toThrow(/Liberty/);
    expect(() => checkLatchDeclaredCharacterization({ ...declared, limitations: ['Not qualification.'] } as never, libertySha)).toThrow(/limitations/);
  });
});

describe('declared retained static-tie admission (schema kept consistent with acg.char-bridge-result.v1)', () => {
  test('accepts the real 7T tiehi static characterization shape with constant 1', () => {
    const result = checkStaticDeclaredBridge(staticBridge(1) as Record<string, unknown>, STATIC_LIBERTY_SHA, MASTER, 'TIEHI');
    expect(result).toEqual({ constant: 1, ports: { output: 'HI', power: 'VDD', ground: 'VSS' } });
    expect(isStaticTieCharacterization(staticBridge(1) as Record<string, unknown>)).toBe(true);
    expect(isStaticTieCharacterization({ schemaVersion: 'acg.char-bridge-result.v1', artifacts: {} } as Record<string, unknown>)).toBe(false);
  });

  test('accepts the tielo mirror and rejects a requirement/constant mismatch', () => {
    const tielo = checkStaticDeclaredBridge(staticBridge(0) as Record<string, unknown>, STATIC_LIBERTY_SHA, MASTER, 'TIELO');
    expect(tielo.constant).toBe(0);
    expect(tielo.ports.output).toBe('LO');
    expect(() => checkStaticDeclaredBridge(staticBridge(0) as Record<string, unknown>, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/function differs/);
  });

  test('rejects non-PASS decisions, wrong Liberty binding and invented timing/replica claims', () => {
    expect(() => checkStaticDeclaredBridge({ ...staticBridge(1), accepted: false, code: 'TOOL_CRASH' } as Record<string, unknown>, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/Declared static bridge result differs/);
    expect(() => checkStaticDeclaredBridge(staticBridge(1) as Record<string, unknown>, hex('9'), MASTER, 'TIEHI')).toThrow(/Liberty differs/);
    expect(() => checkStaticDeclaredBridge({ ...staticBridge(1), artifacts: { ...staticBridge(1).artifacts, extractionScope: 'none' } } as Record<string, unknown>, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/extraction evidence/);
    const withArc = JSON.stringify({ ...JSON.parse((staticBridge(1).artifacts as { characterizationConditionsCanonicalJson: string }).characterizationConditionsCanonicalJson), timingArcCount: 1 });
    expect(() => checkStaticDeclaredBridge({ ...staticBridge(1), artifacts: { ...staticBridge(1).artifacts, characterizationConditionsCanonicalJson: withArc, conditionsSha256: hash(withArc) }, conditions: { constant: 1, timingArcCount: 1 } } as Record<string, unknown>, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/timing or replica/);
    const twoReplicas = JSON.stringify({ ...JSON.parse((staticBridge(1).artifacts as { characterizationConditionsCanonicalJson: string }).characterizationConditionsCanonicalJson), staticReplicaCount: 2 });
    expect(() => checkStaticDeclaredBridge({ ...staticBridge(1), artifacts: { ...staticBridge(1).artifacts, characterizationConditionsCanonicalJson: twoReplicas, conditionsSha256: hash(twoReplicas) } } as Record<string, unknown>, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/timing or replica/);
  });

  test('rejects input pins, wrong constant function/truth table, wrong identity and missing disclosures', () => {
    const canonicalOf = (result: Record<string, unknown>) => (result.artifacts as { characterizationConditionsCanonicalJson: string }).characterizationConditionsCanonicalJson;
    const mutate = (patch: (value: Record<string, unknown>) => void) => {
      const result = staticBridge(1) as Record<string, unknown>;
      const canonical = JSON.parse(canonicalOf(result)) as Record<string, unknown>;
      const cells = canonical.cells as Array<Record<string, unknown>>;
      patch(cells[0]!);
      const text = JSON.stringify(canonical);
      return { ...result, artifacts: { ...(result.artifacts as Record<string, unknown>), characterizationConditionsCanonicalJson: text, conditionsSha256: hash(text) } };
    };
    expect(() => checkStaticDeclaredBridge(mutate(cell => { cell.inputs = ['A']; }) as Record<string, unknown>, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/input pins/);
    expect(() => checkStaticDeclaredBridge(mutate(cell => { cell.function = '0'; }) as Record<string, unknown>, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/constant function/);
    expect(() => checkStaticDeclaredBridge(mutate(cell => { cell.truthTable = { '': 0 }; }) as Record<string, unknown>, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/truth table/);
    expect(() => checkStaticDeclaredBridge(mutate(cell => { cell.name = 'other_master'; }) as Record<string, unknown>, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/identity differs/);
    expect(() => checkStaticDeclaredBridge(mutate(cell => { delete cell.output; }) as Record<string, unknown>, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/pins differ/);
    expect(() => checkStaticDeclaredBridge({ ...staticBridge(1), scope: 'Constant leakage only.' } as Record<string, unknown>, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/limitations differ/);
    const noLiberty = { ...staticBridge(1), artifacts: { ...staticBridge(1).artifacts, scanLibcharLiberty: undefined } } as Record<string, unknown>;
    expect(() => checkStaticDeclaredBridge(noLiberty, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/evidence differs/);
  });

  test('real LVS/DRC evidence must pass with the exact three named ports', () => {
    expect(() => checkDeclaredStaticPvEvidence(realPv() as never, [MASTER], ['HI', 'VDD', 'VSS'])).not.toThrow();
    expect(() => checkDeclaredStaticPvEvidence({ ...realPv(), lvs: { ...realPv().lvs, pass: false } } as never, [MASTER], ['HI', 'VDD', 'VSS'])).toThrow(/LVS evidence/);
    expect(() => checkDeclaredStaticPvEvidence({ ...realPv(), drc: { ...realPv().drc, marker_count: 2 } } as never, [MASTER], ['HI', 'VDD', 'VSS'])).toThrow(/DRC evidence/);
    expect(() => checkDeclaredStaticPvEvidence(realPv() as never, [MASTER], ['HI', 'VDD', 'OTHER'])).toThrow(/named ports/);
    expect(() => checkDeclaredStaticPvEvidence({ ...realPv(), topcell: 'other' } as never, [MASTER], ['HI', 'VDD', 'VSS'])).toThrow(/topcell/);
    expect(() => checkDeclaredStaticPvEvidence({ ...realPv(), lvs: { ...realPv().lvs, pin_bindings: { ...realPv().lvs.pin_bindings, pass: false } } } as never, [MASTER], ['HI', 'VDD', 'VSS'])).toThrow(/pin binding/);
  });
});

describe('explicit acg.declared-static-char.v1 document admission', () => {
  const dir = mkdtempSync(join(tmpdir(), 'declared-static-'));
  afterAll(() => rmSync(dir, { recursive: true, force: true }));
  const write = (name: string, text: string) => { const path = join(dir, name); writeFileSync(path, text); return { path, sha256: hash(text) }; };
  const build = () => {
    const extraction = write('extraction-evidence.json', JSON.stringify({ schemaVersion: 'acg.extracted-spice.v1', status: 'PASS', extractionScope: 'parasitic-rc', parasiticsIncluded: true }));
    const bridge = staticBridge(1) as Record<string, unknown>;
    const artifacts = bridge.artifacts as Record<string, unknown>;
    artifacts.extractionEvidence = extraction;
    const bridgeFile = write('static-result.json', JSON.stringify(bridge));
    const pvFile = write('pv_summary.json', JSON.stringify(realPv()));
    const document = {
      schemaVersion: 'acg.declared-static-char.v1', declared: true, accepted: true, code: 'PASS', kind: 'declared-static-characterization',
      cellName: MASTER, master: MASTER, charCategory: 'static-tie', function: 'TIEHI', constant: 1,
      liberty: { path: join(dir, 'characterized.lib'), sha256: STATIC_LIBERTY_SHA },
      pins: { output: 'HI', power: 'VDD', ground: 'VSS' },
      evidence: { staticResult: bridgeFile, extractionEvidence: extraction, pv: pvFile },
      limitations: ['Declared retained static-tie from a real 7T derived layout; declared leakage only.', 'Not qualification or signoff.'],
    };
    return { document, bridgeFile };
  };

  test('accepts declared/accepted/PASS with real evidence refs and declared/qualification limitations', async () => {
    const { document } = build();
    const checked = checkDeclaredStaticCharacterization(document as never, STATIC_LIBERTY_SHA, MASTER, 'TIEHI', MASTER);
    expect(checked).toEqual({ constant: 1, ports: { output: 'HI', power: 'VDD', ground: 'VSS' } });
    await expect(verifyDeclaredStaticCharacterizationEvidence(document as never, STATIC_LIBERTY_SHA, MASTER, 'TIELO')).rejects.toThrow(/function differs/);
    await expect(verifyDeclaredStaticCharacterizationEvidence(document as never, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).resolves.toBeUndefined();
  });

  test('rejects undeclared/wrong-constant/missing-limitation documents', () => {
    const base = build().document as Record<string, unknown>;
    expect(() => checkDeclaredStaticCharacterization({ ...base, declared: false } as never, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/Declared static characterization differs/);
    expect(() => checkDeclaredStaticCharacterization({ ...base, constant: 0 } as never, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/function differs/);
    expect(() => checkDeclaredStaticCharacterization({ ...base, function: 'TIELO' } as never, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/function differs/);
    expect(() => checkDeclaredStaticCharacterization({ ...base, liberty: { sha256: hex('9') } } as never, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/Liberty differs/);
    expect(() => checkDeclaredStaticCharacterization({ ...base, limitations: ['Not qualification.'] } as never, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/limitations differ/);
    expect(() => checkDeclaredStaticCharacterization({ ...base, pins: { output: 'HI', power: 'VDD', ground: 'VDD' } } as never, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/pins differ/);
    expect(() => checkDeclaredStaticCharacterization({ ...base, evidence: { ...(base.evidence as Record<string, unknown>), pv: undefined } } as never, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).toThrow(/evidence differs/);
  });

  test('rejects tampered evidence bytes and an embedded non-PASS bridge result', async () => {
    const { document, bridgeFile } = build();
    writeFileSync(bridgeFile.path, JSON.stringify({ ...JSON.parse(readFileSync(bridgeFile.path, 'utf8')), accepted: false, code: 'TOOL_CRASH' }));
    await expect(verifyDeclaredStaticCharacterizationEvidence(document as never, STATIC_LIBERTY_SHA, MASTER, 'TIEHI')).rejects.toThrow(/Administrator asset hash differs|changed|Declared static/);
  });
});

describe('library requirements declared static-tie admission (no official anchor required)', () => {
  const dir = mkdtempSync(join(tmpdir(), 'static-admission-'));
  afterAll(() => rmSync(dir, { recursive: true, force: true }));
  const write = (name: string, text: string) => { const path = join(dir, name); writeFileSync(path, text); return { path, sha256: hash(text) }; };
  const libertyBlock = (master: string, constant: 0 | 1) => `library(test) { time_unit : "1ns"; capacitive_load_unit(1,pf); voltage_unit : "1V"; current_unit : "1mA";
    cell ("${master}") {
      area : 3.7536;
      cell_leakage_power : 0.0032;
      pg_pin ("VDD") { pg_type : "primary_power"; voltage_name : "VDD"; }
      pg_pin ("VSS") { pg_type : "primary_ground"; voltage_name : "VSS"; }
      pin ("${constant === 1 ? 'HI' : 'LO'}") { direction : "output"; function : "${constant}"; }
    } }`;
  const cell = (master: string, constant: 0 | 1, retained: boolean) => {
    const liberty = write(master + '.lib', libertyBlock(master, constant));
    const bridge = staticBridge(constant, {}, master) as Record<string, unknown>;
    const artifacts = bridge.artifacts as Record<string, unknown>;
    artifacts.scanLibcharLiberty = liberty;
    const bridgeText = JSON.stringify(bridge);
    const characterization = write(master + '-char.json', bridgeText);
    return {
      workflowId: 'workflow-' + master,
      masterName: master,
      liberty,
      evidence: { characterization },
      identity: { cellName: master, sourceHashes: retained ? { retainedLayoutProducer: hex('7'), retainedLayoutRequest: hex('8') } : {} },
    };
  };
  const manifest = (fn: 'TIEHI' | 'TIELO'): LibraryRequirements => ({ schemaVersion: 'acg.research-library-requirements.v3', height: 7, items: [{ id: 'tie', function: fn, sourceOfficialMaster: 'sky130_fd_sc_hd__conb_1', catalogEntry: 'catalog_tie' }], unsupported: [] } as LibraryRequirements);
  const bind = (cellValue: ReturnType<typeof cell>) => [{ requirementId: 'tie', catalogEntry: 'catalog_tie', cell: cellValue as never }];

  test('admits a declared retained static-tie without any official anchor cell', async () => {
    const matches = await matchLibraryRequirements(manifest('TIEHI'), bind(cell('seven_t_tiehi_inv_v1', 1, true)), {});
    expect(matches[0]).toMatchObject({ requirementId: 'tie', masterName: 'seven_t_tiehi_inv_v1', declared: true });
    const tielo = await matchLibraryRequirements(manifest('TIELO'), bind(cell('seven_t_tielo_inv_v1', 0, true)), {});
    expect(tielo[0]).toMatchObject({ masterName: 'seven_t_tielo_inv_v1', declared: true });
  });

  test('the declared path still enforces constant semantics and the requirement function', async () => {
    await expect(matchLibraryRequirements(manifest('TIELO'), bind(cell('seven_t_tiehi_inv_v1', 1, true)), {})).rejects.toThrow(/function differs/);
    // research Liberty says constant 0 while its declared bridge claims constant 1 -> the built cell is rejected
    const mismatched = cell('seven_t_tie_wrong_lib', 0, true) as ReturnType<typeof cell> & { liberty: { path: string; sha256: string } };
    const bridge = staticBridge(1, {}, mismatched.masterName) as Record<string, unknown>;
    (bridge.artifacts as Record<string, unknown>).scanLibcharLiberty = mismatched.liberty;
    const characterization = write('seven_t_tie_wrong_lib-char2.json', JSON.stringify(bridge));
    await expect(matchLibraryRequirements(manifest('TIEHI'), [{ requirementId: 'tie', catalogEntry: 'catalog_tie', cell: { ...mismatched, evidence: { characterization } } as never }], {})).rejects.toThrow(/not constant 1/);
  });

  test('non-retained cells keep the official-anchor requirement', async () => {
    await expect(matchLibraryRequirements(manifest('TIEHI'), bind(cell('research_tie_no_anchor', 1, false)), {})).rejects.toThrow(/Invalid or conflicting master/);
  });
});
