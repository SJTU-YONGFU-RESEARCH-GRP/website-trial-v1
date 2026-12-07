#!/usr/bin/env node
// Real-artifact library admission check for the native-derivative tie cells.
//
// Takes the real five-stage pipeline outputs (evidence/acg-m02-derivative-pipeline-v1) and drives the
// production admission functions with them:
//   candidateLibertyProjection -> verifyResearchCell (via matchLibraryRequirements)
//   matchLibraryRequirements  -> official anchor semantics, catalog binding, evidence PASS + 5% gate,
//                                scanLibcharLiberty sha == candidate Liberty sha
//   assembleCandidate         -> real Liberty/LEF merge of the tie master into a library
// Scope: host-side admission/assembly over real measured artifacts. No qualification, Ibex or PPA.
import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import {
  candidateLibertyProjection,
  assembleCandidate,
} from '../../server/modules/acgCellgen/candidateAssembly.ts';
import { matchLibraryRequirements } from '../../server/modules/acgCellgen/libraryRequirements.ts';

const REPO = '/home/duhaochen/website-trial-v1';
const PIPELINE = path.join(REPO, 'evidence/acg-m02-derivative-pipeline-v1');
const OUT = path.join(REPO, 'evidence/acg-m02-tie-library-admission-v1');
const OFFICIAL = '/home/duhaochen/dtco-m0-inputs/sky130-bundle/physical/orfs_sky130_fd_sc_hd__tt_025C_1v80.lib';
const sha = async (file) => createHash('sha256').update(await fs.readFile(file)).digest('hex');
const ref = async (file) => ({ path: file, sha256: await sha(file) });
const CASES = [
  { cell: 'tiehi', master: 'research_tiehi_inv_v1', function: 'TIEHI', official: 'sky130_fd_sc_hd__conb_1' },
  { cell: 'tielo', master: 'research_tielo_inv_v1', function: 'TIELO', official: 'sky130_fd_sc_hd__conb_1' },
];

async function officialCells() {
  const text = await fs.readFile(OFFICIAL, 'utf8');
  const blocks = {};
  const index = (name) => {
    const marker = `cell ("${name}")`;
    const i = text.indexOf(marker);
    if (i < 0) throw new Error('missing official cell ' + name);
    let depth = 0;
    for (let k = text.indexOf('{', i); k < text.length; k++) {
      if (text[k] === '{') depth++;
      else if (text[k] === '}') {
        depth--;
        if (depth === 0) return text.slice(i, k + 1);
      }
    }
    throw new Error('unbalanced official cell ' + name);
  };
  for (const name of ['sky130_fd_sc_hd__conb_1']) blocks[name] = index(name);
  return blocks;
}

function evidenceBase(cell) {
  return cell === 'tiehi' ? PIPELINE : path.join(PIPELINE, 'tielo');
}

async function stage(cell, key) {
  const receiptPath = path.join(evidenceBase(cell), 'receipt.json');
  const receipt = JSON.parse(await fs.readFile(receiptPath, 'utf8'));
  return { receipt, entry: receipt.stages[key] };
}

/** Published per-stage outputs are copied under the evidence tree; receipt artifact paths point at the discarded temp workspace. */
async function publishedArtifacts(cell, master) {
  const base = evidenceBase(cell);
  return {
    liberty: path.join(base, 'stages/char/output/acg-char-bridge/libcharx/characterized.lib'),
    characterization: path.join(base, 'stages/char/output/acg-char-bridge/result.json'),
    directLiberty: path.join(base, 'stages/char/output/acg-char-bridge/direct-characterized.lib'),
    charManifest: path.join(base, 'stages/char/output/acg-char-bridge/libcharx/manifest.json'),
    extractedNetlist: path.join(base, 'stages/char/output/pex/extracted.rc.spice'),
    extractionEvidence: path.join(base, 'stages/char/output/pex/extraction-evidence.json'),
    lef: path.join(base, 'stages/lef/output/cell.lef'),
    lefEvidence: path.join(base, 'stages/lef/output/evidence.json'),
    pv: path.join(base, 'stages/pv/output/pv_summary.json'),
    modelVariant: path.join(base, 'stages/model-variant/output/variant-manifest.json'),
    gds: path.join(base, 'stages/generate/output', master, 'candidate.gds'),
    generation: path.join(base, 'stages/generate/output', master, 'manifest.json'),
    generationVerification: path.join(base, 'stages/generate/output', master, 'generation-verification.json'),
  };
}

async function admissionFor(entry) {
  const { cell, master, function: fn, official } = entry;
  const { entry: charStage } = await stage(cell, 'char');
  if (charStage.charPassed !== true) throw new Error('published char stage did not pass for ' + cell);
  const published = await publishedArtifacts(cell, master);
  const liberty = await ref(published.liberty);
  const characterization = await ref(published.characterization);
  const result = JSON.parse(await fs.readFile(published.characterization, 'utf8'));
  const officialBlocks = await officialCells();
  const manifest = {
    schemaVersion: 'acg.research-library-requirements.v3',
    height: 9,
    items: [{ id: cell, function: fn, sourceOfficialMaster: official, catalogEntry: 'ibex_' + cell + '_9t' }],
    unsupported: [],
  };
  const binding = {
    requirementId: cell,
    catalogEntry: 'ibex_' + cell + '_9t',
    cell: { workflowId: 'pipeline-' + cell, masterName: master, liberty, evidence: { characterization } },
  };
  const proof = await matchLibraryRequirements(manifest, [binding], officialBlocks);
  // Independent recomputation of the characterization comparison from the real result file.
  const compared = result.kpi_snapshot.diagnosis.comparedMetrics;
  const deltas = compared.map((metric) => {
    const direct = result.kpi_snapshot.directMetrics[metric];
    const libcharx = result.kpi_snapshot.libcharxMetrics[metric];
    const scale = Math.max(Math.abs(direct), Math.abs(libcharx));
    return { metric, direct, libcharx, relativeDifference: scale ? Math.abs(direct - libcharx) / scale : 0 };
  });
  // Real Liberty/LEF merge of the same master (replace-self over the measured pair).
  const lef = await ref(published.lef);
  const gds = await ref(published.gds);
  const lefText = await fs.readFile(lef.path, 'utf8');
  const siteMatch = lefText.match(/^\s*SITE\s+(\S+)\s*;/m);
  if (!siteMatch) throw new Error('LEF lacks SITE');
  const outputParent = path.join(OUT, cell + '-assembly');
  // Previous assembly publications are read-only by design; make the tree writable before replacing it.
  const makeWritable = async (target) => {
    const stat = await fs.lstat(target).catch(() => null);
    if (!stat) return;
    if (stat.isDirectory()) {
      await fs.chmod(target, 0o700).catch(() => {});
      for (const entry of await fs.readdir(target).catch(() => [])) await makeWritable(path.join(target, entry));
    }
  };
  await makeWritable(outputParent);
  await fs.rm(outputParent, { recursive: true, force: true });
  await fs.mkdir(outputParent, { recursive: true, mode: 0o700 });
  const assembled = await assembleCandidate({
    baseline: { liberty, lef, profile: 'sky130-legacy' },
    candidates: [{ liberty, lef, profile: 'sky130-legacy', master, operation: 'replace' }],
    requiredMasters: [master],
    expectedSite: siteMatch[1],
    commonGds: gds,
    outputParent,
    outputName: cell + '-library',
  });
  const projection = await candidateLibertyProjection(assembled.liberty);
  const assembledLiberty = await fs.readFile(assembled.liberty.path, 'utf8');
  return {
    cell,
    master,
    requirement: manifest.items[0],
    proof: proof[0],
    characterization: {
      accepted: result.accepted,
      code: result.code,
      metrics: deltas,
      maxRelativeDifference: deltas.reduce((max, item) => Math.max(max, item.relativeDifference), 0),
    },
    libertyReadback: {
      cells: Object.keys(projection.cells),
      hasConstantFunction: /function\s*:\s*"\s*[01]\s*"/.test(assembledLiberty),
      hasCellLeakagePower: /cell_leakage_power/.test(assembledLiberty),
      hasTimingArc: /\btiming\s*\(/.test(assembledLiberty),
    },
    assembly: {
      outputName: assembled.outputName ?? path.basename(assembled.directory),
      directory: assembled.directory,
      liberty: assembled.liberty,
      lef: assembled.lef,
      masterList: assembled.masterList,
      requiredMasters: assembled.requiredMasters ?? [master],
    },
    stageEvidence: {
      generation: await ref(published.generation),
      generationVerification: await ref(published.generationVerification),
      lef,
      lefEvidence: await ref(published.lefEvidence),
      pv: await ref(published.pv),
      characterization: { result: characterization, liberty, directLiberty: await ref(published.directLiberty), charManifest: await ref(published.charManifest), extractedNetlist: await ref(published.extractedNetlist), extractionEvidence: await ref(published.extractionEvidence) },
      modelVariant: await ref(published.modelVariant),
    },
  };
}

async function main() {
  await fs.mkdir(OUT, { recursive: true });
  const results = [];
  for (const entry of CASES) results.push(await admissionFor(entry));
  const receipt = {
    schemaVersion: 'acg.m02-tie-library-admission-evidence.v1',
    scope: 'Host-side admission and Liberty/LEF assembly over real measured tie pipeline artifacts; no qualification, paired Ibex, candidate reservation or PPA is claimed.',
    pipelineEvidence: { path: path.join(PIPELINE, 'index.json'), sha256: await sha(path.join(PIPELINE, 'index.json')) },
    officialReferenceLiberty: { path: OFFICIAL, sha256: await sha(OFFICIAL) },
    admissionFunctions: ['candidateLibertyProjection', 'matchLibraryRequirements', 'assembleCandidate'],
    cases: results,
    createdAt: new Date().toISOString(),
  };
  const outPath = path.join(OUT, 'receipt.json');
  await fs.writeFile(outPath, JSON.stringify(receipt, null, 2) + '\n');
  const ok = results.every((r) => r.characterization.accepted && r.characterization.maxRelativeDifference <= 0.05 && r.libertyReadback.cells.length === 1 && r.libertyReadback.hasConstantFunction && !r.libertyReadback.hasTimingArc);
  console.log(JSON.stringify({ ok, cases: results.map((r) => ({ cell: r.cell, accepted: r.characterization.accepted, maxRel: r.characterization.maxRelativeDifference, holes: r.libertyReadback.hasTimingArc, assembledCells: r.libertyReadback.cells })) }, null, 2));
  console.log('receipt', outPath, await sha(outPath));
  if (!ok) process.exitCode = 1;
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
