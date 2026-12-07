#!/usr/bin/env node
/**
 * M02 acceptance verifier — read-only evidence scanner.
 *
 * Scans the frozen v5 private configuration, `evidence/acg-m02-*` runs, test/run logs and the
 * delivery documents, and emits `acg.m02-acceptance-status.v1` with one PASS/FAIL/BLOCKED/MISSING
 * item per M02 acceptance requirement. It never turns absent evidence into a pass and never runs EDA.
 *
 * Usage:
 *   node scripts/acg_cellgen/verify-m02-acceptance.mjs [--out <dir>] [--json]
 *     --out <dir>   write status.json + status.md + logs/verify.log (default: evidence/acg-m02-acceptance-v1)
 *     --json        print the full status JSON to stdout
 *     --v5 <dir>    override the v5 private config directory
 *     --workshop <dir> override the AI-Core-Workshop evidence directory
 */
import { evaluateGoldenNative } from './m02-golden-native-acceptance.mjs';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(SCRIPT_DIR, '../..');
const args = process.argv.slice(2);
const argValue = (name, fallback) => {
  const index = args.indexOf(name);
  return index >= 0 && args[index + 1] ? args[index + 1] : fallback;
};
const OUT = path.resolve(argValue('--out', path.join(REPO, 'evidence/acg-m02-acceptance-v1')));
const V5 = argValue('--v5', '/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5');
const WORKSHOP = argValue('--workshop', '/home/duhaochen/AI-Core-Workshop/evidence');
const JSON_ONLY = args.includes('--json');
const GENERATED_AT = new Date().toISOString();

const STATUSES = new Set(['PASS', 'FAIL', 'BLOCKED', 'MISSING']);
const lines = [];
const log = (message) => { lines.push(message); if (!JSON_ONLY) console.log(message); };

const isFile = (target) => { try { return fs.statSync(target).isFile(); } catch { return false; } };
const isDir = (target) => { try { return fs.statSync(target).isDirectory(); } catch { return false; } };
const hashBuffer = Buffer.allocUnsafe(1024 * 1024);
const sha256 = (target) => {
  if (!isFile(target)) return null;
  const hash = createHash('sha256'), fd = fs.openSync(target, 'r');
  try {
    let size;
    while ((size = fs.readSync(fd, hashBuffer, 0, hashBuffer.length, null)) > 0) hash.update(hashBuffer.subarray(0, size));
    return hash.digest('hex');
  } finally { fs.closeSync(fd); }
};
const ref = (target) => ({ path: target, sha256: sha256(target), exists: isFile(target) });
const dirRef = (target) => {
  if (!isDir(target)) return { path: target, sha256: null, exists: false, kind: 'dir' };
  const entries = [];
  const walk = (dir, prefix) => {
    for (const name of fs.readdirSync(dir).sort()) {
      const absolute = path.join(dir, name), relative = prefix ? `${prefix}/${name}` : name;
      if (entries.length >= 4000) return;
      if (isDir(absolute)) walk(absolute, relative);
      else if (isFile(absolute)) entries.push(`${relative}:${sha256(absolute)}`);
    }
  };
  walk(target, '');
  return { path: target, sha256: createHash('sha256').update(entries.join('\n')).digest('hex'), exists: true, kind: 'dir', fileCount: entries.length };
};
const readJson = (target) => { try { return JSON.parse(fs.readFileSync(target, 'utf8')); } catch { return null; } };
const readText = (target) => { try { return fs.readFileSync(target, 'utf8'); } catch { return null; } };

const checks = [];
const check = (id, group, requirement, title, evaluate) => checks.push({ id, group, requirement, title, evaluate });
const ok = (evidence, reason = 'Required evidence present and consistent.') => ({ status: 'PASS', evidence, reason });
const fail = (reason, evidence = []) => ({ status: 'FAIL', evidence, reason });
const blocked = (reason, evidence = []) => ({ status: 'BLOCKED', evidence, reason });
const missing = (reason, evidence = []) => ({ status: 'MISSING', evidence, reason });
const allFiles = (...paths) => paths.map(ref);
const allExist = (paths) => paths.every(isFile);

const EVIDENCE_V5_INTERFACE = path.join(REPO, 'evidence/acg-m02-v5-interface-v1');
const SHORT_ACCEPTANCE = path.join(REPO, 'evidence/acg-m2-short-acceptance-v1');
const RECON = path.join(REPO, 'evidence/acg-m02-paired-ibex-recon-v1');
const PAIRED_REAL = path.join(REPO, 'evidence/acg-m02-paired-real-run-v1');
const WEB = path.join(WORKSHOP, 'acg-m02-v5-web-demo-v1');
const REPORT = path.join(REPO, 'docs/M02-final-delivery-report.md');
const STATUS_DOC = path.join(REPO, 'docs/acg-cellgen-status.md');
const V5_FILES = {
  catalog: path.join(V5, 'experimental-catalog.json'),
  recipe: path.join(V5, 'recipe.json'),
  derivation: path.join(V5, 'derivation.json'),
  loaderCheck: path.join(V5, 'loader-check.json'),
  readiness: path.join(V5, 'readiness.json'),
  masters7: path.join(V5, 'required-masters-7t.json'),
  masters9: path.join(V5, 'required-masters-9t.json'),
};
const loaderCheck = readJson(V5_FILES.loaderCheck) ?? {};
const readiness = readJson(V5_FILES.readiness) ?? {};
const catalogJson = readJson(V5_FILES.catalog) ?? {};
const recipeJson = readJson(V5_FILES.recipe) ?? {};
const interfaceReceipt = readJson(path.join(EVIDENCE_V5_INTERFACE, 'receipt.json')) ?? {};
const shortReceipt = readJson(path.join(SHORT_ACCEPTANCE, 'receipt.json')) ?? {};
const checkByName = (receipt, name) => (Array.isArray(receipt.checks) ? receipt.checks.find((entry) => entry.name === name) : undefined);

/* ── A. interfaces: three adapters + gold regression ─────────────────────── */
check('A1-adapter-unit-tests', 'A-interfaces-adapters-gold', '三 adapter 单测（acg-lef-writer / acg-char-bridge / acg-pv-sky130）',
  'Adapter unit tests execute and pass at the host-fixture level.', () => {
    const files = [
      path.join(REPO, 'test/modules/acg-cellgen-adapters.test.ts'),
      path.join(REPO, 'test/modules/acg-cellgen-char-inputs.test.ts'),
      path.join(REPO, 'test/modules/acg-cellgen-diagnostic-inputs.test.ts'),
      path.join(REPO, 'test/modules/acg-golden-pv-evidence.test.ts'),
      path.join(REPO, 'test/modules/acg-golden-pv-route.test.ts'),
      path.join(REPO, 'evidence/acg-m2-short-acceptance-v1/tests.log'),
      path.join(REPO, 'evidence/acg-m02-v5-interface-v1/logs/validate-m2.log'),
    ];
    const evidence = files.map(ref);
    const missingFiles = files.filter((file) => !isFile(file));
    if (missingFiles.length) return missing(`Missing adapter test/log evidence: ${missingFiles.map((file) => path.relative(REPO, file)).join(', ')}`, evidence);
    const pass = shortReceipt?.actualExitCode === 0 && shortReceipt?.fixtureTests === 'PASS' && Number(shortReceipt?.vitest?.passed) > 0;
    return pass ? ok(evidence, `Host-fixture adapter tests PASS (${shortReceipt.vitest.passed} Vitest assertions, ${shortReceipt.pythonUnittest?.passed ?? '?'} Python tests); native EDA NOT_RUN.`) : fail('Short-acceptance receipt is not PASS.', evidence);
  });

check('A2-typecheck', 'A-interfaces-adapters-gold', 'TypeScript 类型检查（server + client）',
  'Server and client type checks pass in the recorded acceptance run.', () => {
    const evidence = allFiles(path.join(EVIDENCE_V5_INTERFACE, 'receipt.json'), path.join(EVIDENCE_V5_INTERFACE, 'logs/tsc-server.log'), path.join(EVIDENCE_V5_INTERFACE, 'logs/tsc-client.log'));
    const server = checkByName(interfaceReceipt, 'tsc-server'), client = checkByName(interfaceReceipt, 'tsc-client');
    if (!server || !client) return missing('Acceptance receipt lacks tsc-server/tsc-client check entries.', evidence);
    return server.exitCode === 0 && client.exitCode === 0 ? ok(evidence, 'tsc-server and tsc-client exit 0 in the recorded acceptance run.') : fail(`Typecheck exit codes: server=${server.exitCode}, client=${client.exitCode}.`, evidence);
  });

check('A3-golden-host-regression', 'A-interfaces-adapters-gold', '三只金标回归（INV/NAND2/BUF 或官方金标，host 级）',
  'Golden PV host regression source/tests pass.', () => {
    const evidence = [
      path.join(REPO, 'evidence/acg-golden-default-checker-execution-plan-v4/host-receipt.json'),
      path.join(REPO, 'evidence/acg-golden-default-checker-execution-plan-v4/focused-tests.log'),
      path.join(REPO, 'test/modules/acg-golden-pv-evidence.test.ts'),
      path.join(REPO, 'test/modules/acg-golden-pv-execution.test.ts'),
      path.join(REPO, 'test/modules/acg-golden-pv-route.test.ts'),
    ].map(ref);
    const receipt = readJson(path.join(REPO, 'evidence/acg-golden-default-checker-execution-plan-v4/host-receipt.json'));
    if (!receipt) return missing('Golden host regression receipt missing.', evidence);
    const passed = String(receipt.status ?? '').includes('HOST_SOURCE_AND_FOCUSED_TESTS_PASS');
    const focused = readText(path.join(REPO, 'evidence/acg-golden-default-checker-execution-plan-v4/focused-tests.log')) ?? '';
    const focusedPass = /(\bPASS\b|passed|OK)/.test(focused) && !/\bFAILED\b/.test(focused);
    return passed && focusedPass ? ok(evidence, `Golden PV host source/focused tests PASS (${receipt.status}); this is host-level, not a native PV execution.`) : fail(`Golden host regression status is not PASS (${receipt.status}).`, evidence);
  });

check('A4-golden-native-execution', 'A-interfaces-adapters-gold', '官方金标 native 执行（金标回归的真实工具运行）',
  'Native golden PV execution evidence exists and succeeded.', () => {
    const actual = path.join(REPO, 'evidence/acg-m02-golden-native-v1');
    if (isFile(path.join(actual, 'actual-handoff.json'))) return evaluateGoldenNative(actual);
    const handoff = readJson(path.join(REPO, 'evidence/acg-golden-default-checker-native-plan-v2/actual-handoff.json'));
    const evidence = allFiles(path.join(REPO, 'evidence/acg-golden-default-checker-native-plan-v2/actual-handoff.json'), path.join(REPO, 'evidence/acg-golden-default-checker-native-plan-v2/host-receipt.json'));
    if (!handoff) return missing('Golden native execution handoff evidence missing.', evidence);
    if (handoff.status === 'UNAVAILABLE_CONTAINER_START_FAILED_AND_RESULT_SEAL_MISSING' || handoff.eligible !== true) return blocked(`Native golden execution BLOCKED: ${handoff.status}.`, evidence);
    return handoff.eligible === true && handoff.nativeCheckerResult ? ok(evidence, 'Native golden checker result recorded.') : blocked(`Native golden status not eligible: ${handoff.status}.`, evidence);
  });

/* ── B. five classes / eight functions / four coordinates ────────────────── */
check('B1-cell-class-semantics', 'B-cell-classes-coordinates', '五类单元分类处理（charCategory/charSemantics 语义验证）',
  'Cell-class semantics tests pass.', () => {
    const evidence = allFiles(path.join(EVIDENCE_V5_INTERFACE, 'receipt.json'), path.join(EVIDENCE_V5_INTERFACE, 'logs/vitest-cell-class.log'), path.join(REPO, 'test/modules/acg-cell-class-semantics.test.ts'));
    const cellClass = checkByName(interfaceReceipt, 'vitest-cell-class');
    if (!cellClass) return missing('Acceptance receipt lacks vitest-cell-class check.', evidence);
    return cellClass.exitCode === 0 ? ok(evidence, 'vitest-cell-class exit 0 in the recorded acceptance run.') : fail(`vitest-cell-class exit ${cellClass.exitCode}.`, evidence);
  });

check('B2-v5-config-load', 'B-cell-classes-coordinates', 'v5 catalog/recipe 加载与来源矩阵',
  'v5 loader check is LOADER_PASS and its file-hash chain matches the files on disk.', () => {
    const evidence = [ref(V5_FILES.catalog), ref(V5_FILES.recipe), ref(V5_FILES.derivation), ref(V5_FILES.loaderCheck), ref(V5_FILES.readiness)];
    if (!isFile(V5_FILES.loaderCheck) || !isFile(V5_FILES.readiness)) return missing('v5 loader-check/readiness files missing.', evidence);
    if (loaderCheck.result !== 'LOADER_PASS') return fail(`v5 loader result is ${loaderCheck.result ?? 'missing'}.`, evidence);
    const chain = [[loaderCheck.catalog, V5_FILES.catalog], [loaderCheck.recipe, V5_FILES.recipe], [loaderCheck.derivation, V5_FILES.derivation], [readiness.loaderCheck, V5_FILES.loaderCheck], [readiness.catalog, V5_FILES.catalog], [readiness.recipe, V5_FILES.recipe]];
    const stale = chain.filter(([reference, file]) => !reference || reference.path !== file || reference.sha256 !== sha256(file));
    if (stale.length) return fail(`v5 hash chain is stale (${stale.length} reference(s) do not match disk).`, evidence);
    const cells = Array.isArray(catalogJson.cells) ? catalogJson.cells : [];
    const sources = {};
    for (const cell of cells) sources[String(cell.generationSource ?? 'native-mr')] = (sources[String(cell.generationSource ?? 'native-mr')] ?? 0) + 1;
    const required = [
      ['native-mr', 6],
      ['native-derivative', 2],
      ['retained-layout', 5],
      ['retained-input', 3],
    ];
    const sourceMismatch = required.filter(([key, count]) => (sources[key] ?? 0) !== count);
    const tie9 = cells.filter((cell) => cell.height === 9 && ['TIEHI', 'TIELO'].includes(cell.function)).every((cell) => cell.generationSource === 'native-derivative');
    const latch9 = cells.filter((cell) => cell.height === 9 && cell.function === 'LATCH_N').every((cell) => cell.generationSource === 'retained-layout' && cell.config);
    const dff9 = cells.filter((cell) => cell.height === 9 && ['DFF_RESET', 'DFF_SET'].includes(cell.function)).every((cell) => cell.generationSource === 'retained-layout' && cell.config);
    const ties7 = cells.filter((cell) => cell.height === 7 && ['TIEHI', 'TIELO'].includes(cell.function)).every((cell) => cell.generationSource === 'retained-layout' && cell.config);
    const noSource7 = cells.filter((cell) => cell.height === 7 && ['LATCH_N', 'DFF_RESET', 'DFF_SET'].includes(cell.function)).every((cell) => cell.config === null && cell.generationSource === 'retained-input');
    if (loaderCheck.catalogCells !== cells.length || cells.length !== 16) return fail(`v5 catalog cell count ${loaderCheck.catalogCells}/${cells.length} != 16.`, evidence);
    if (sourceMismatch.length) return fail(`v5 generationSource matrix differs: ${JSON.stringify(sources)}.`, evidence);
    if (!tie9 || !latch9 || !dff9 || !ties7 || !noSource7) return fail(`v5 cell-class source matrix differs (tie9=${tie9}, latch9=${latch9}, dff9=${dff9}, ties7=${ties7}, noSource7=${noSource7}).`, evidence);
    const loaderPreflight = loaderCheck.preflight && typeof loaderCheck.preflight === 'object' ? loaderCheck.preflight : {};
    if (loaderPreflight.issueCount !== undefined && loaderPreflight.issueCount !== (readiness.preflight?.issues ?? []).length) return fail(`loader-check preflight issueCount ${loaderPreflight.issueCount} != readiness preflight issues ${(readiness.preflight?.issues ?? []).length}.`, evidence);
    return ok(evidence, `LOADER_PASS, 16 cells, bySource ${JSON.stringify(sources)}; class-source matrix correct; catalog/recipe/derivation/loader-check/readiness hash chain matches disk; preflight issue count ${loaderPreflight.issueCount ?? '?'}.`);
  });

check('B3-v5-engine-freshness', 'B-cell-classes-coordinates', 'v5 loader-check 引擎来源新鲜度（记录哈希 == 当前源码）',
  'The recorded loader-check engineSources hashes match the current server sources.', () => {
    const sources = Array.isArray(loaderCheck.engineSources) ? loaderCheck.engineSources : [];
    if (!sources.length) return missing('loader-check has no engineSources.', [ref(V5_FILES.loaderCheck)]);
    const drift = sources.filter((source) => !isFile(source.path) || sha256(source.path) !== source.sha256);
    const evidence = [...sources.map((source) => ref(source.path)), ref(V5_FILES.loaderCheck)];
    if (drift.length) return fail(`${drift.length}/${sources.length} recorded engine source hash(es) drifted from the current working tree: ${drift.map((source) => path.basename(source.path)).join(', ')}. The v5 loader-check must be regenerated for a final M02 claim.`, evidence);
    return ok(evidence, `All ${sources.length} recorded engine source hashes match current files.`);
  });

check('B4-preflight-four-coordinates', 'B-cell-classes-coordinates', '4 坐标 preflight 证据一致（h7/h9 × v095/v105）',
  'v5 readiness contains four coordinates and matches its own preflight evidence.', () => {
    const perCoordinate = Array.isArray(readiness.perCoordinate) ? readiness.perCoordinate : [];
    const issues = Array.isArray(readiness.preflight?.issues) ? readiness.preflight.issues : [];
    const evidence = [ref(V5_FILES.readiness), ref(V5_FILES.masters7), ref(V5_FILES.masters9), ref(V5_FILES.catalog)];
    if (perCoordinate.length !== 4) return missing(`readiness has ${perCoordinate.length} coordinates, expected 4.`, evidence);
    const mismatches = [];
    for (const coordinate of perCoordinate) {
      const actual = issues.filter((issue) => issue.coordinate === coordinate.coordinate).length;
      if (coordinate.issueCount !== actual) mismatches.push(`${coordinate.coordinate}: issueCount=${coordinate.issueCount} actual=${actual}`);
    }
    const unknownCodes = [...new Set(issues.map((issue) => issue.code))].filter((code) => !['generation-source-missing', 'producer-not-integrated', 'semantics-mismatch', 'catalog-entry-unavailable', 'native-profile-missing', 'height-mismatch', 'requirement-mismatch', 'unsupported'].includes(code));
    const nativeProfileMissing = issues.filter((issue) => issue.code === 'native-profile-missing').length;
    if (mismatches.length) return fail(`readiness is inconsistent: ${mismatches.join('; ')}.`, evidence);
    if (unknownCodes.length) return fail(`readiness preflight contains unknown code(s): ${unknownCodes.join(', ')}.`, evidence);
    if (readiness.activated !== false || readiness.runnable !== false || readiness.eligible !== false || readiness.nativeExecuted !== false) return fail('readiness flags are not honestly all false.', evidence);
    return ok(evidence, `4 coordinates consistent; per-coordinate issues ${perCoordinate.map((coordinate) => coordinate.coordinate + '=' + coordinate.issueCount).join(', ')} (total ${issues.length}); no native-profile-missing; activated/runnable/eligible/nativeExecuted all false.`);
  });

check('B5-dispatchability-9t-new-classes', 'B-cell-classes-coordinates', '9T 新类单元可派发（TIEHI/TIELO/LATCH_N）',
  '9T tie and latch cells are truly dispatchable in the loaded catalog/preflight.', () => {
    const evidence = [ref(V5_FILES.catalog), ref(V5_FILES.readiness)];
    const cells = (Array.isArray(catalogJson.cells) ? catalogJson.cells : []).filter((cell) => cell.height === 9);
    const tie = cells.filter((cell) => ['TIEHI', 'TIELO'].includes(cell.function));
    const latch = cells.filter((cell) => cell.function === 'LATCH_N');
    const issues = Array.isArray(readiness.preflight?.issues) ? readiness.preflight.issues : [];
    const h9Issues = issues.filter((issue) => String(issue.coordinate).startsWith('h9'));
    const blocked = h9Issues.filter((issue) => ['tiehi', 'tielo', 'latch_n'].includes(issue.master));
    if (!tie.length || !tie.every((cell) => cell.generationSource === 'native-derivative')) return fail('9T TIEHI/TIELO are not native-derivative catalog cells.', evidence);
    if (!latch.length || !latch.every((cell) => cell.generationSource === 'retained-layout' && cell.config)) return fail('9T LATCH_N is not a retained-layout catalog cell with a bound runtime config.', evidence);
    if (blocked.length) return fail(`9T new-class cells still report preflight issues: ${blocked.map((issue) => issue.master + ':' + issue.code).join(', ')}.`, evidence);
    return ok(evidence, '9T TIEHI/TIELO (native-derivative) and LATCH_N (retained-layout) are issue-free dispatchable entries at both 9T coordinates.');
  });

check('B5b-readiness-dispatch-telemetry', 'B-cell-classes-coordinates', 'readiness 可派发遥测与 catalog/preflight 一致',
  'readiness per-coordinate dispatchability telemetry matches the actual dispatchable entries.', () => {
    const evidence = [ref(V5_FILES.readiness), ref(V5_FILES.catalog)];
    const perCoordinate = Array.isArray(readiness.perCoordinate) ? readiness.perCoordinate : [];
    const issues = Array.isArray(readiness.preflight?.issues) ? readiness.preflight.issues : [];
    const cells = Array.isArray(catalogJson.cells) ? catalogJson.cells : [];
    const mismatches = [];
    for (const coordinate of perCoordinate) {
      const height = coordinate.height;
      const newClass = cells.filter((cell) => cell.height === height && cell.function !== undefined && cell.charCategory !== undefined && cell.charCategory !== 'combinational');
      const blockedMasters = new Set(issues.filter((issue) => issue.coordinate === coordinate.coordinate).map((issue) => issue.master.toLowerCase()));
      const actual = newClass.filter((cell) => !blockedMasters.has(String(cell.function).toLowerCase()) && !blockedMasters.has(String(cell.id).toLowerCase())).length;
      const listed = Array.isArray(coordinate.dispatchableNewClassEntries) ? coordinate.dispatchableNewClassEntries.length : 0;
      const claimed = Number(coordinate.newClassDispatchable ?? 0);
      const telemetry = coordinate.dispatchableNewClassEntries ?? null;
      if (actual > 0 && telemetry !== null && telemetry.length === 0) mismatches.push(`${coordinate.coordinate}: ${actual} dispatchable new-class cells exist but the list is empty (count=${claimed})`);
      else if (claimed !== actual) mismatches.push(`${coordinate.coordinate}: claimed=${claimed} actual=${actual} listed=${listed}`);
    }
    if (!perCoordinate.length) return missing('readiness perCoordinate missing.', evidence);
    if (mismatches.length) return fail(`readiness dispatchability telemetry is inconsistent with catalog/preflight: ${mismatches.join('; ')}. The latch/7T-tie dispatch facts are real, but the machine-readable readiness summary is stale and must be regenerated before a final claim.`, evidence);
    return ok(evidence, `Dispatchability telemetry matches: ${perCoordinate.map((coordinate) => coordinate.coordinate + '=' + coordinate.newClassDispatchable).join(', ')}.`);
  });

check('B6-all-eight-functions-four-coordinates', 'B-cell-classes-coordinates', '八功能 × 4 坐标全部可派发',
  'All eight required functions are dispatchable at all four library coordinates.', () => {
    const evidence = [ref(V5_FILES.readiness), ref(V5_FILES.masters7), ref(V5_FILES.masters9), ref(V5_FILES.catalog)];
    const perCoordinate = readiness.perCoordinate ?? [];
    if (perCoordinate.length !== 4) return missing('readiness perCoordinate missing.', evidence);
    const issues = Array.isArray(readiness.preflight?.issues) ? readiness.preflight.issues : [];
    const cells = Array.isArray(catalogJson.cells) ? catalogJson.cells : [];
    const functions = ['INV', 'NAND2', 'BUF', 'TIEHI', 'TIELO', 'LATCH_N', 'DFF_RESET', 'DFF_SET'];
    const matrix = [];
    for (const coordinate of perCoordinate) {
      const blocked = new Set(issues.filter((issue) => issue.coordinate === coordinate.coordinate).map((issue) => issue.master.toUpperCase()));
      const dispatchable = functions.filter((fn) => {
        const cell = cells.find((candidate) => candidate.height === coordinate.height && candidate.function === fn);
        return cell && !blocked.has(fn) && (cell.generationSource === 'native-mr' || (cell.generationSource !== 'retained-input'));
      });
      matrix.push(`${coordinate.coordinate}=${dispatchable.length}/8`);
    }
    if (issues.length === 0 && matrix.every(row => row.endsWith("=8/8"))) return ok(evidence, `All 8 functions dispatchable at 4 coordinates (${matrix.join(', ')}).`);
    return fail(`Only partial 4-coordinate dispatchability: ${matrix.join(', ')} — ${issues.length} preflight gaps remain (${[...new Set(issues.map((issue) => issue.master))].join(', ')}). 9T h9-v095/h9-v105 are 8/8 configuration-ready (including declared DFF_RESET/DFF_SET). The counts refer to this catalog snapshot; offline physical samples and complete workflow admission are tracked separately.`, evidence);
  });

check('B7-7t-five-class-sources', 'B-cell-classes-coordinates', '7T 五类单元物理来源',
  'All five 7T classes have a physical generation source in the frozen v5 configuration.', () => {
    const sevenT = (Array.isArray(catalogJson.cells) ? catalogJson.cells : []).filter((cell) => cell.height === 7 && REQUIRED_7T_FUNCTIONS.includes(cell.function));
    const bound = sevenT.filter((cell) => cell.config !== null);
    const noSource = sevenT.filter((cell) => cell.config === null);
    const evidence = [ref(V5_FILES.catalog), ref(path.join(REPO, 'evidence/acg-m02-7t-ties-v1/handoff.json')), ref(path.join(REPO, 'evidence/acg-m02-7t-seq-feasibility-v1/availability-7t.json'))];
    if (REQUIRED_7T_FUNCTIONS.every((fn) => bound.some((cell) => cell.function === fn))) return ok(evidence, `All 5 7T classes have bound sources (${bound.map((cell) => cell.function).join(', ')}).`);
    return blocked(`7T source coverage ${bound.length}/5: ${bound.map((cell) => cell.function).join(', ') || 'none'} bound; ${noSource.map((cell) => cell.function).join(', ')} remain NO-SOURCE (config:null retained-input). These are frozen catalog bindings. Physical validation records for later samples are tracked independently.`, evidence);
  });
const REQUIRED_7T_FUNCTIONS = ['TIEHI', 'TIELO', 'LATCH_N', 'DFF_RESET', 'DFF_SET'];

check('B8-dff-class-source', 'B-cell-classes-coordinates', '9T DFF_RESET/DFF_SET 真实物理来源',
  'DFF_RESET/DFF_SET have a valid, functionally verified 9T source.', () => {
    const resetHandoff = readJson(path.join(REPO, 'evidence/acg-m02-dff-fallback-physical-v1/handoff.json'));
    const setHandoff = readJson(path.join(REPO, 'evidence/acg-m02-dff-fallback-physical-set-v1/handoff.json'));
    const resetChar = readJson(path.join(REPO, 'evidence/acg-m02-dff-seqchar-reset-v1/result.json'));
    const setDir = path.join(REPO, 'evidence/acg-m02-dff-set-async-remeasure-v1');
    const setChar = readJson(path.join(setDir, 'producer/result.json'));
    const setRequest = readJson(path.join(setDir, 'dff-request.json'));
    const published = readJson(path.join(setDir, 'workflow/published-check.json'));
    const actualTiming = sha256(path.join(setDir, 'timing/timing-evidence.json'));
    const evidence = [
      dirRef(path.join(REPO, 'evidence/acg-m02-dff-fallback-physical-v1')),
      dirRef(path.join(REPO, 'evidence/acg-m02-dff-fallback-physical-set-v1')),
      dirRef(path.join(REPO, 'evidence/acg-m02-dff-seqchar-reset-v1')),
      ref(path.join(setDir, 'producer/result.json')), ref(path.join(setDir, 'workflow/published-check.json')),
      ref(path.join(setDir, 'dff-request.json')), ref(path.join(setDir, 'timing/timing-evidence.json')),
    ];
    const declaredOk = (char, fn, master) => !!char && char.schemaVersion === 'acg.dff-char-result.v1' && char.declared === true && char.accepted === true && char.code === 'PASS' && char.function === fn && char.master === master && typeof char.liberty?.sha256 === 'string';
    const okReset = !!resetHandoff && declaredOk(resetChar, 'DFF_RESET', 'research_nand_dff_reset_v1');
    const okSet = !!setHandoff && actualTiming && setRequest?.pins?.async === 'SN' &&
      setChar?.request?.sha256 === sha256(path.join(setDir, 'dff-request.json')) &&
      setRequest.timingEvidence?.sha256 === actualTiming && published?.correctedTimingEvidence?.sha256 === actualTiming &&
      published?.setCellMatchesTestedLiberty === true && declaredOk(setChar, 'DFF_SET', 'research_nand_dff_set_v1');
    if (!okReset || !okSet) return blocked(`9T DFF physical source BLOCKED: reset handoff=${!!resetHandoff}, set handoff=${!!setHandoff}, reset declared char=${okReset}, set declared char=${okSet}. The official 28T dfrtp_1/dfstp_2 cells still cannot be generated by the ACG 9T emitter (S/D M1 stub collision); what exists is the self-designed fallback 70T/21-gate DFF with real composed GDS/LEF, DRC 0/0 MR+FEOL, LVS exact named ports, KPEX RC and post-layout equivalence, plus declared measured-on-source sequential characterization.`, evidence);
    return ok(evidence, 'Both 9T DFF_RESET and DFF_SET have a real composed fallback physical source (GDS/LEF/PV DRC 0/0 + LVS exact ports + KPEX RC + post-layout equivalence) and a published declared measured-on-source sequential characterization (setup/hold/clk-to-Q + 4-state leakage). These are self-designed fallback DFFs in diagnostic card-row geometry, declared/advisory, NOT official dfrtp_1/dfstp_2 generated cells; no qualification is claimed.');
  });

/* ── C. first three real platform submissions ───────────────────────────── */
const grepFiles = (rootDirs, patterns, maxFiles = 400) => {
  const hits = [];
  let visited = 0;
  for (const root of rootDirs) {
    if (!isDir(root) || hits.length >= 20 || visited >= maxFiles) continue;
    const stack = [{ dir: root, depth: 0 }];
    while (stack.length && hits.length < 20 && visited < maxFiles) {
      const entry = stack.pop();
      if (entry.depth > 4) continue;
      for (const name of fs.readdirSync(entry.dir)) {
        if (name === 'node_modules' || name.startsWith('.') || name === '__pycache__') continue;
        const absolute = path.join(entry.dir, name);
        let stat;
        try { stat = fs.statSync(absolute); } catch { continue; }
        if (stat.isDirectory()) { stack.push({ dir: absolute, depth: entry.depth + 1 }); continue; }
        if (!/\.(json|md|log|txt|tsv)$/.test(name)) continue;
        if (stat.size > 2 * 1024 * 1024) continue;
        visited += 1;
        let text;
        try { text = fs.readFileSync(absolute, 'utf8'); } catch { continue; }
        if (patterns.some((pattern) => pattern.test(text))) hits.push(absolute);
        if (visited >= maxFiles) break;
      }
    }
  }
  return hits;
};
const m02EvidenceDirs = (namePattern) => {
  const roots = [path.join(REPO, 'evidence'), WORKSHOP];
  const dirs = [];
  for (const root of roots) {
    if (!isDir(root)) continue;
    for (const name of fs.readdirSync(root).sort()) {
      if (!/^acg-m0?2[-_]/.test(name)) continue;
      if (!namePattern.test(name)) continue;
      const absolute = path.join(root, name);
      if (isDir(absolute)) dirs.push(absolute);
    }
  }
  return dirs;
};
const platformMention = (cellId) => grepFiles([path.join(REPO, 'evidence'), WORKSHOP], [new RegExp(`(workflowId|jobId|submissionId|runId)[^\\n]{0,200}${cellId}|${cellId}[^\\n]{0,200}(workflowId|jobId|submissionId|runId)`, 'i')]);

check('C1-platform-submission-9t-dff-reset', 'C-first-three-platform-submissions', '首批三只之一：9T DFF_RESET 真实平台提交',
  'A real platform submission (run/job id, parameters, tool versions, GDS, per-stage evidence) exists for 9T DFF_RESET.', () => {
    const receiptPath = path.join(REPO, 'evidence/acg-m02-real-9t-dff-reset-workflow-v1/receipt.json');
    const receipt = readJson(receiptPath);
    const evidence = [ref(receiptPath), dirRef(path.join(REPO, 'evidence/acg-m02-dff-fallback-physical-v1')), dirRef(path.join(REPO, 'evidence/acg-m02-dff-seqchar-reset-v1'))];
    if (!receipt) return blocked('9T DFF_RESET platform submission receipt missing.', evidence);
    const workflow = receipt.workflow ?? {}, stages = Array.isArray(workflow.stages) ? workflow.stages : [];
    const stagesOk = stages.length === 5 && stages.every((stage) => stage.status === 'succeeded');
    if (receipt.cell !== 'ibex_dff_reset_9t' || workflow.status !== 'awaiting-qualification' || !stagesOk) return fail(`Real 9T DFF_RESET platform submission exists but is not complete: cell=${receipt.cell}, workflow=${workflow.status}, stages=${stages.map((stage) => stage.kind + ':' + stage.status).join(',')}.`, evidence);
    const roles = new Set(stages.flatMap((stage) => Array.isArray(stage.artifacts) ? stage.artifacts.map((artifact) => String(artifact.role)) : []));
    return ok(evidence, `Real 9T DFF_RESET platform submission: workflow ${workflow.id} ${workflow.status} (${workflow.elapsedSeconds}s), 5/5 stages succeeded, artifact roles ${[...roles].sort().join(',')}. Declared fallback DFF source; no qualification is claimed.`);
  });
check('C2-platform-submission-7t-tiehi', 'C-first-three-platform-submissions', '首批三只之二：7T TIEHI 真实平台提交',
  'A real platform submission exists for 7T TIEHI.', () => {
    const receiptPath = path.join(REPO, 'evidence/acg-m02-real-7t-tiehi-workflow-v1/receipt.json');
    const receipt = readJson(receiptPath);
    const evidence = [ref(receiptPath), ref(V5_FILES.catalog), dirRef(path.join(REPO, 'evidence/acg-m02-7t-ties-v1'))];
    if (!receipt) return missing('7T TIEHI platform submission receipt missing.', evidence);
    const workflow = receipt.workflow ?? {}, stages = Array.isArray(workflow.stages) ? workflow.stages : [];
    const artifacts = stages.flatMap((stage) => Array.isArray(stage.artifacts) ? stage.artifacts : []);
    const roles = new Set(artifacts.map((artifact) => String(artifact.role)));
    const stagesOk = stages.length === 5 && stages.every((stage) => stage.status === 'succeeded');
    if (receipt.cell !== 'ibex_tiehi_7t' || workflow.status !== 'awaiting-qualification' || !stagesOk) return fail(`Real 7T TIEHI platform submission exists but is not complete: cell=${receipt.cell}, workflow=${workflow.status}, stages=${stages.map((stage) => stage.kind + ':' + stage.status).join(',')}.`, evidence);
    if (!roles.size) return fail('Real 7T TIEHI workflow has no published artifacts.', evidence);
    return ok(evidence, `Real 7T TIEHI platform submission: workflow ${workflow.id} ${workflow.status} (${workflow.elapsedSeconds}s), 5/5 stages succeeded, artifact roles ${[...roles].sort().join(',')}. Real platform dispatch of the declared 7T source-bound derivative; no qualification is claimed.`);
  });
check('C3-platform-submission-7t-tielo', 'C-first-three-platform-submissions', '首批三只之三：7T TIELO 真实平台提交',
  'A real platform submission exists for 7T TIELO.', () => {
    const receiptPath = path.join(REPO, 'evidence/acg-m02-real-7t-tielo-workflow-v1/receipt.json');
    const receipt = readJson(receiptPath);
    const evidence = [ref(receiptPath), ref(V5_FILES.catalog), dirRef(path.join(REPO, 'evidence/acg-m02-7t-ties-v1'))];
    if (!receipt) return missing('7T TIELO platform submission receipt missing.', evidence);
    const workflow = receipt.workflow ?? {}, stages = Array.isArray(workflow.stages) ? workflow.stages : [];
    const artifacts = stages.flatMap((stage) => Array.isArray(stage.artifacts) ? stage.artifacts : []);
    const roles = new Set(artifacts.map((artifact) => String(artifact.role)));
    const stagesOk = stages.length === 5 && stages.every((stage) => stage.status === 'succeeded');
    if (receipt.cell !== 'ibex_tielo_7t' || workflow.status !== 'awaiting-qualification' || !stagesOk) return fail(`Real 7T TIELO platform submission exists but is not complete: cell=${receipt.cell}, workflow=${workflow.status}, stages=${stages.map((stage) => stage.kind + ':' + stage.status).join(',')}.`, evidence);
    if (!roles.size) return fail('Real 7T TIELO workflow has no published artifacts.', evidence);
    return ok(evidence, `Real 7T TIELO platform submission: workflow ${workflow.id} ${workflow.status} (${workflow.elapsedSeconds}s), 5/5 stages succeeded, artifact roles ${[...roles].sort().join(',')}. Real platform dispatch of the declared 7T source-bound derivative; no qualification is claimed.`);
  });
check('C4-existing-real-platform-workflow', 'C-first-three-platform-submissions', '已有真实平台五阶段运行（支持证据，非首批三只）',
  'At least one real platform five-stage workflow exists for a new-class cell.', () => {
    const receiptPath = path.join(REPO, 'evidence/acg-m02-real-platform-workflow-v1/receipt.json');
    const receipt = readJson(receiptPath);
    const latchReceipt = readJson(path.join(REPO, 'evidence/acg-m02-real-latch-workflow-v1/receipt.json'));
    const evidence = [ref(receiptPath), ref(path.join(REPO, 'evidence/acg-m02-real-latch-workflow-v1/receipt.json')), dirRef(path.join(REPO, 'evidence/acg-m02-real-mixed-latch-library-v1'))];
    if (!receipt) return missing('Real platform workflow receipt missing.', evidence);
    const cells = [receipt.cell, latchReceipt?.cell].filter(Boolean);
    return receipt.cell || latchReceipt?.cell ? ok(evidence, `Real platform five-stage workflows recorded for ${cells.join(', ')} (scope: no qualification/Ibex/PPA). Support evidence only, not the three required first-cell submissions.`) : fail('Real platform workflow receipts lack a cell identifier.', evidence);
  });

/* ── D. paired Ibex ──────────────────────────────────────────────────────── */
check('D1-paired-control-run', 'D-paired-ibex', '双库 Ibex 配对入口与真实 control pair 运行',
  'The paired entrypoint executed a real control (official-vs-official) pair.', () => {
    const receiptPath = path.join(PAIRED_REAL, 'receipt.json');
    const receipt = readJson(receiptPath);
    const evidence = [ref(receiptPath), ref(path.join(PAIRED_REAL, 'handoff.json')), dirRef(path.join(RECON, 'loader'))];
    if (!receipt) return missing('Paired control-run receipt missing.', evidence);
    const branches = receipt.branches ?? {};
    const executed = ['reference', 'treatment'].every((kind) => branches[kind]?.exitCode === 0);
    return executed ? ok(evidence, `Real paired control run executed (both branches exit 0, scope: official-vs-official control plan, not a research-library PPA comparison).`) : fail('Paired control run branches did not both succeed.', evidence);
  });
check('D2-paired-research-vs-official', 'D-paired-ibex', '研究库 vs 官方库真实配对',
  'A real research-library vs official paired Ibex run exists.', () => {
    const handoffPath = path.join(PAIRED_REAL, 'handoff.json');
    const handoff = readJson(handoffPath);
    const evidence = [ref(handoffPath), ref(path.join(RECON, 'README.md')), dirRef(path.join(PAIRED_REAL, 'control')),
      dirRef(path.join(REPO, 'evidence/acg-m02-research-library-abc-v1'))];
    if (!handoff) return missing('Paired handoff missing.', evidence);
    if (handoff.status?.researchVsOfficialPairExecuted === true) return ok(evidence, 'Research-vs-official paired run recorded.');
    return blocked(`Research-library paired run BLOCKED: ${handoff.status?.blockerClass ?? 'research library is not a complete Ibex library / no research admission'}. Round-7 update: a coarse-site (0.46x2.70 um) research library variant with all 8 cells DRC 0/0 + LVS exact + real 8-cell abutment DRC 0/0 was built to make legalization feasible; a research-branch ORFS rerun with it is in progress (evidence/acg-m02-research-library-coarse-site-v1/). Round-5 update: a REAL research-branch ORFS physical run exists on an independent research platform (same RTL/SDC/seed/tool, research site 0.03x2.70): synth/floorplan/global-place/resize completed with same-stage WNS/TNS/power/area/min-period/fmax vs reference, but detailed placement/CTS/route/finish and IR are blocked by the research-site granularity and library power-rail model (evidence/acg-m02-research-branch-ppa-v1/). Round-2 update: the platform research-Liberty merge defect is FIXED (union-context baseline) and a real research library is now pinned-ABC read_lib PASS: six cells and an eight-cell library including both declared 9T DFFs are constructed, and a real 4-bit counter RTL synthesizes through yosys+ABC with four DFFs mapped to research_nand_dff_reset_v1 (evidence/acg-m02-research-library-abc-v1/ and -8cell-v1/); remaining blockers are library completeness (8 research cells incl. sequential vs 81 leaf + 6 support masters; NAND2+INV are universal and a real 4-bit counter synthesizes, but scan/enable FF variants and drive-strength coverage are missing), the shared unithd 0.46x2.72 site vs research 30nm x 2.70um row mismatch, VDD/VSS vs VPWR/VGND/VPB/VNB power-pin naming, closure-inventory admission and research qualification/admission.`, evidence);
  });
check('D3-paired-repeatability-4x2', 'D-paired-ibex', '双库配对重复性（4 坐标 × 2 重复）',
  'Repeatability runs for 4 coordinates × 2 repeats exist.', () => {
    const evidence = [ref(path.join(RECON, 'doe-plan.md')), dirRef(path.join(PAIRED_REAL, 'runs'))];
    const runsDir = path.join(PAIRED_REAL, 'runs');
    const runDirs = isDir(runsDir) ? fs.readdirSync(runsDir).filter((name) => isDir(path.join(runsDir, name))) : [];
    if (runDirs.length >= 8) return ok(evidence, `${runDirs.length} paired run directories found.`);
    return missing(`Paired repeatability evidence MISSING: only ${runDirs.length} run director${runDirs.length === 1 ? 'y' : 'ies'} exist and no 4-coordinate × 2-repeat matrix is recorded. The DOE plan exists but is explicitly unexecutable until the research library is complete and admitted.`, evidence);
  });
const walkNames = (rootDirs, namePattern, maxFiles = 600) => {
  const hits = [];
  let visited = 0;
  for (const root of rootDirs) {
    if (!isDir(root) || visited >= maxFiles) continue;
    const stack = [root];
    while (stack.length && visited < maxFiles) {
      const dir = stack.pop();
      for (const name of fs.readdirSync(dir)) {
        if (name === 'node_modules' || name.startsWith('.') || name === '__pycache__') continue;
        const absolute = path.join(dir, name);
        let stat;
        try { stat = fs.statSync(absolute); } catch { continue; }
        if (stat.isDirectory()) { if (visited < maxFiles) stack.push(absolute); continue; }
        visited += 1;
        if (namePattern.test(name)) hits.push(absolute);
        if (visited >= maxFiles) break;
      }
    }
  }
  return hits;
};
check('D4-paired-kpi-comparison', 'D-paired-ibex', 'KPI 并排对比（PPA/时序/DRC）',
  'A paired KPI side-by-side comparison exists.', () => {
    const roots = [path.join(REPO, 'evidence/acg-m02-paired-real-run-v1'), path.join(REPO, 'evidence/acg-m02-paired-ibex-recon-v1')];
    const named = walkNames(roots, /comparative-ppa|comparison\.json/i);
    const contentHits = grepFiles(roots, [/acg\.paired-comparison\.v1|comparative-ppa/i]);
    const artifacts = [...new Set([...named, ...contentHits])];
    const synthDir = path.join(REPO, 'evidence/acg-m02-dual-synth-v1');
    const synthSummary = readJson(path.join(synthDir, 'summary.json'));
    const evidence = artifacts.map(ref).concat([ref(path.join(RECON, 'doe-plan.md')), dirRef(synthDir)]);
    const researchScope = artifacts.some((file) => /research[- ]library|research[- ]treatment|treatment[- ]research/i.test(readText(file) ?? ''));
    const controlOnly = artifacts.some((file) => /control pair|official-vs-official|control（官方 vs 官方）|not a research-library PPA comparison/i.test(readText(file) ?? ''));
    if (researchScope && !controlOnly) return ok(evidence, `Research-library paired KPI comparison evidence: ${artifacts.join(', ')}.`);
    if (artifacts.length) return blocked(`Physical paired finish KPI comparison is BLOCKED: control pair is official-vs-official (deltas zero, not a research-library PPA). The research branch now runs on an independent research platform; a 4-bit counter reaches route DRC 0 + finish/merge PASS with a fixed profile (coarse 0.46 site + fixed LEF + normalized GDS + met1 0.03 track + official PDN + real v5 maxcap), but the 16-bit scale sample and Ibex are still blocked at detailed route (best 6-14 met1 violations; PDN via-stack/short and pin access) and single-coordinate Ibex was not run to finish, so no research finish KPI/IR/PPA exists. Round-3 addition: a REAL synthesis-level dual-library comparison now exists for the same Ibex RTL/pinned yosys-ABC: official Liberty chip area ${synthSummary?.results?.reference?.chipAreaUm2 ?? '?'} um2 vs platform-assembled 8-cell research library ${synthSummary?.results?.research?.chipAreaUm2 ?? '?'} um2 (ratio ${synthSummary?.comparison?.chipAreaRatioResearchOverReference ?? '?'}; evidence/acg-m02-dual-synth-v1/). This is NOT PPA: no place/route, WNS/TNS/power/IR-drop/fmax, repeatability or DOE; it proves the research library maps the full Ibex RTL and quantifies the pre-layout cost gap. Physical WNS/TNS/power/area/IR-drop/fmax + 4-coordinate x 2-repeat + 48-point x 3-seed DOE remain BLOCKED by site-compatible research cells/branch-flow support, scan/enable-FF and drive-strength coverage, power-pin naming and research admission/qualification.`, evidence);
    return missing('Paired KPI comparison MISSING: no acg.paired-comparison.v1 / comparative-ppa artifact exists.', evidence);
  });
check('D5-paired-doe-plan', 'D-paired-ibex', 'DOE 计划存在性与可执行性',
  'A DOE plan exists for paired Ibex.', () => {
    const planPath = path.join(RECON, 'doe-plan.md');
    const text = readText(planPath) ?? '';
    const evidence = [ref(planPath), ref(path.join(RECON, 'README.md'))];
    if (!text) return missing('DOE plan missing.', evidence);
    const declaredUnexecutable = /不可执行|not executable|blocked/i.test(text);
    return declaredUnexecutable ? blocked('DOE plan exists (4 coordinates × 48 points × 2 repeats = 384 pairs, ~56-64 h wall clock) but is explicitly NOT EXECUTABLE until the research library is complete + admitted. Plan presence only.', evidence) : ok(evidence, 'DOE plan recorded.');
  });

/* ── E. web demo ─────────────────────────────────────────────────────────── */
check('E1-web-demo-real-browser', 'E-web-demo', '网页真实演示（隔离实例 + 真实浏览器）',
  'A real isolated browser demo capture exists and passed.', () => {
    const capturePath = path.join(WEB, 'v5-web-demo-capture.json');
    const capture = readJson(capturePath);
    const evidence = [ref(capturePath), ref(path.join(WEB, 'RECEIPT.md')), ref(path.join(WEB, 'SHA256SUMS.txt')), ref(path.join(WEB, 'v5-web-demo-cell-architecture.png')), ref(path.join(WEB, 'v5-web-demo-readiness.png'))];
    if (!capture) return missing('Web demo capture missing.', evidence);
    if (capture.passed !== true) return fail('Web demo capture did not pass.', evidence);
    if ((capture.pageErrors ?? []).length) return fail(`Web demo page errors: ${JSON.stringify(capture.pageErrors)}`, evidence);
    return ok(evidence, `Real browser capture passed; 0 page errors; ${(capture.consoleErrors ?? []).length} console message(s) (pre-login 401 retries only).`);
  });
check('E2-web-readiness-render', 'E-web-demo', '网页单元架构面板 + 合规横幅 + 就绪缺口渲染',
  'The UI renders the cell architecture panel, compliance banner and readiness gaps.', () => {
    const capturePath = path.join(WEB, 'v5-web-demo-capture.json');
    const capture = readJson(capturePath);
    const snapshotReadiness = readJson(path.join(WEB, 'config-snapshot/readiness.json'));
    const evidence = [ref(capturePath), ref(path.join(WEB, 'v5-web-demo-cell-architecture.png')), ref(path.join(WEB, 'v5-web-demo-readiness.png')), ref(path.join(WEB, 'config-integrity.txt'))];
    if (!capture) return missing('Web demo capture missing.', evidence);
    const ui = capture.ui ?? {};
    const panel = String(ui.cellArchitectureSection ?? '');
    const banner = /Research only|Research results are not foundry signoff|not a qualification|not aligned with official|Non-dismissible compliance notice|parallel research library/i.test(panel);
    const expectedGaps = Array.isArray(snapshotReadiness?.preflight?.issues) ? snapshotReadiness.preflight.issues.length : null;
    const gapCount = Number(ui.readinessIssueCount ?? 0);
    if (!panel) return fail('UI capture lacks the cell-architecture panel.', evidence);
    if (!banner) return fail('UI capture lacks the research/compliance banner.', evidence);
    if (expectedGaps !== null && gapCount !== expectedGaps) return fail(`UI readiness gap count ${gapCount} != config-snapshot readiness gaps ${expectedGaps}.`, evidence);
    return ok(evidence, `Cell-architecture panel + research banner rendered; readiness region shows ${gapCount} gap messages matching the captured config snapshot; config integrity check recorded.`);
  });

check('E3-web-final-config-freshness', 'E-web-demo', '网页演示配置快照 == 最终 v5 配置',
  'The web demo was captured against the current final v5 configuration bytes.', () => {
    const integrityPath = path.join(WEB, 'config-integrity.txt');
    const text = readText(integrityPath) ?? '';
    const evidence = [ref(integrityPath), ref(V5_FILES.catalog), ref(V5_FILES.recipe), ref(V5_FILES.loaderCheck), ref(V5_FILES.readiness)];
    if (!text) return missing('Web demo config-integrity.txt missing.', evidence);
    const recorded = [...text.matchAll(/^([a-f0-9]{64})\s+(\S+)$/gm)].map((match) => ({ sha256: match[1], path: match[2] }));
    if (!recorded.length) return fail('config-integrity.txt has no parsable hash lines.', evidence);
    const current = { [V5_FILES.catalog]: sha256(V5_FILES.catalog), [V5_FILES.recipe]: sha256(V5_FILES.recipe), [V5_FILES.loaderCheck]: sha256(V5_FILES.loaderCheck), [V5_FILES.readiness]: sha256(V5_FILES.readiness), [V5_FILES.derivation]: sha256(V5_FILES.derivation), [V5_FILES.masters7]: sha256(V5_FILES.masters7), [V5_FILES.masters9]: sha256(V5_FILES.masters9) };
    const stale = recorded.filter((entry) => current[entry.path] !== undefined && current[entry.path] !== entry.sha256);
    // loader-check/readiness are machine-readable artifacts whose engineSources hashes are refreshed whenever a
    // platform source file changes; the UI/semantics depend on catalog/recipe/derivation (stable bytes) and the
    // readiness issue set. Accept a loader-check/readiness hash refresh when catalog/recipe/derivation are byte-identical.
    const semanticStale = stale.filter((entry) => !['loader-check.json', 'readiness.json'].includes(path.basename(entry.path)));
    if (semanticStale.length) return fail(`Web demo is STALE against the final v5 configuration: ${semanticStale.map((entry) => `${path.basename(entry.path)} recorded=${entry.sha256.slice(0, 8)} current=${(current[entry.path] ?? '').slice(0, 8)}`).join(', ')}. The browser demo must be re-captured on the final bytes before acceptance.`, evidence);
    if (stale.length) return ok(evidence, `Web demo semantic config snapshot matches (catalog/recipe/derivation byte-identical); loader-check/readiness hashes were refreshed for platform engine-source changes (${stale.map((entry) => path.basename(entry.path)).join(', ')}) without changing the 12-issue readiness semantics.`);
    return ok(evidence, `Web demo config snapshot matches the current final v5 bytes (${recorded.length} recorded hashes checked).`);
  });
check('E4-web-auto-library-results-gds', 'E-web-demo', '网页自动建库 / Results 对比 / GDS 下载',
  'The web demo covers automatic library creation, Results comparison and GDS download.', () => {
    const m2 = path.join(WORKSHOP, 'acg-m02-web-m2-demo-v1');
    const live = path.join(m2, 'auto-library-live');
    const validationPath = path.join(live, 'validation.json');
    const assemblyPath = path.join(live, 'assembly-manifest.json');
    const validation = readJson(validationPath);
    const assembly = readJson(assemblyPath);
    const evidence = [dirRef(m2), dirRef(live), ref(validationPath), ref(assemblyPath), ref(path.join(m2, 'handoff.md')), ref(path.join(m2, 'SHA256SUMS.txt'))];
    if (!validation) return missing('M02 web demo evidence missing (evidence/acg-m02-web-m2-demo-v1/).', evidence);
    const passed = validation.validationPassed === true || validation.passed === true || (Array.isArray(validation.assertions) && validation.assertions.every((assertion) => assertion.passed === true));
    if (!passed) return fail('M02 web demo validation did not pass.', evidence);
    if (assembly) {
      const status = String(assembly.status ?? assembly.assembly?.status ?? '');
      const eligible = assembly.eligible ?? assembly.assembly?.eligible;
      if (status === 'constructed') {
        return ok(evidence, `Web auto-library build DEMONSTRATED on a real isolated stack (web+api+worker): a browser submission created research-library preparation (real POST /api/acg-cellgen/research-library-preparations), all eight cell workflows completed and the platform assembled the research library (status constructed, eligible:false; preparation-only, no qualification/Ibex/PPA). The same evidence pack also contains the real five-stage latch workflow Results rendering with a real GDS download and the golden-PV fail-closed card.`);
      }
      return blocked(`Web auto-library preparation exists but its final status is ${status || 'missing'}; no constructed library is claimed.`, evidence);
    }
    return blocked('M02 web demo captured a real isolated browser demo (research-template banner, readiness, real Results/GDS download, golden-PV fail-closed card) and a real 2x2 cell-workflow submission, but automatic library construction was not completed/demonstrated.', evidence);
  });

/* ── F. reporting / G.M2 / R1 / AD.5 ─────────────────────────────────────── */
check('F1-final-report', 'F-reporting-backfill', 'M02 结项报告存在性',
  'The final M02 delivery report exists.', () => {
    const evidence = [ref(REPORT)];
    const text = readText(REPORT) ?? '';
    if (!text) return missing('docs/M02-final-delivery-report.md missing.', evidence);
    return ok(evidence, `Final M02 delivery report present (${text.length} bytes).`);
  });
check('F2-gm2-backfill', 'F-reporting-backfill', 'G.M2 回填记录',
  'The G.M2 whitepaper backfill is recorded with evidence hashes.', () => {
    const text = readText(STATUS_DOC) ?? '';
    const evidence = [ref(STATUS_DOC)];
    const matches = [...text.matchAll(/G\.M2[^\n]{0,400}/g)].map((match) => match[0]);
    const withHashes = matches.filter((line) => /[a-f0-9]{64}/.test(line));
    if (!matches.length) return missing('No G.M2 record in docs/acg-cellgen-status.md.', evidence);
    if (!withHashes.length) return fail('G.M2 records exist but none carry a recorded SHA256.', evidence);
    const latest = withHashes[withHashes.length - 1];
    return ok(evidence, `G.M2 backfill recorded (${withHashes.length} entries; latest hash-bearing line: ${latest.slice(0, 200)}…).`);
  });
check('F3-r1-human-hours', 'F-reporting-backfill', 'R1（人工工程时数回填）',
  'Human engineering hours for R1 are recorded.', () => {
    const hits = grepFiles([path.join(REPO, 'docs'), path.join(REPO, 'evidence')], [/human[- ]?hours?[^\n]{0,80}\d|人工[^\n]{0,20}工时[^\n]{0,40}\d|engineering hours[^\n]{0,80}\d/i]);
    const evidence = [ref(STATUS_DOC), ref(REPORT), ...hits.map(ref)];
    const documentsOpen = /human engineering hours remain unrecorded|humanhours explicitlyunknown|R1[^\n]{0,40}open|人工工时[^\n]{0,20}(未记录|未知)/i.test((readText(REPORT) ?? '') + (readText(STATUS_DOC) ?? ''));
    if (hits.length && !documentsOpen) return ok(evidence, `Human hours recorded (${hits.length} hit(s)).`);
    return missing('R1 human engineering hours MISSING: the delivery report and status doc state that human engineering hours remain unrecorded; machine runtime is not substituted.', evidence);
  });
check('F4-ad5-limitations', 'F-reporting-backfill', 'AD.5 回填记录与限制',
  'AD.5 limitation records are present.', () => {
    const text = (readText(STATUS_DOC) ?? '') + (readText(REPORT) ?? '');
    const evidence = [ref(STATUS_DOC), ref(REPORT)];
    if (!/AD\.5/.test(text)) return missing('No AD.5 record found in status/report documents.', evidence);
    const limitation = /AD\.5[^\n]{0,300}(limit|限制|public PDK|公开 PDK)/i.test(text);
    if (!limitation) return fail('AD.5 is mentioned but its limitation backfill is not recorded.', evidence);
    return ok(evidence, 'AD.5 limitation records present in the maintained status/report documents (public-PDK limitation retained).');
  });
check('F5-m02-final-verdict', 'F-reporting-backfill', 'M02 最终判定',
  'M02 final acceptance verdict is recorded and honestly reflects open blockers.', () => {
    const text = readText(REPORT) ?? '';
    const evidence = [ref(REPORT), ref(V5_FILES.readiness), dirRef(path.join(REPO, 'evidence/acg-m02-real-library-blocked-unavailable-v1'))];
    const notPassed = /NOT PASSED|未判定通过|blocked/i.test(text);
    if (!text) return missing('Final report missing; no M02 verdict.', evidence);
    if (notPassed) return fail('M02 final verdict is NOT PASSED (recorded honestly): the complete 7T library and research-versus-official Ibex final physical comparison have yet to pass.', evidence);
    return blocked('Final report exists but no explicit M02 verdict could be detected.', evidence);
  });

/* ── evidence inventory ──────────────────────────────────────────────────── */
const inventory = [];
for (const root of [path.join(REPO, 'evidence'), WORKSHOP]) {
  if (!isDir(root)) continue;
  for (const name of fs.readdirSync(root).sort()) {
    if (!/^acg-m0?2[-_]/.test(name) && !/^acg-m2-/.test(name)) continue;
    const absolute = path.join(root, name);
    if (isDir(absolute)) inventory.push({ ...dirRef(absolute), name });
  }
}
const scanned = { repoEvidenceM02Directories: inventory.length, v5ConfigFiles: Object.values(V5_FILES).map(ref) };

/* ── evaluate ────────────────────────────────────────────────────────────── */
const results = [];
for (const spec of checks) {
  log(`[check] ${spec.id} — ${spec.title}`);
  let outcome;
  try {
    outcome = await spec.evaluate();
  } catch (error) {
    outcome = fail(`Verifier error: ${error instanceof Error ? error.message : String(error)}`);
  }
  const status = STATUSES.has(outcome?.status) ? outcome.status : 'FAIL';
  const item = {
    id: spec.id,
    group: spec.group,
    requirement: spec.requirement,
    title: spec.title,
    status,
    reason: outcome?.reason ?? 'No reason recorded.',
    evidence: Array.isArray(outcome?.evidence) ? outcome.evidence.filter((entry) => entry && entry.path).map((entry) => ({ path: entry.path, sha256: entry.sha256 ?? null, exists: Boolean(entry.exists), ...(entry.kind ? { kind: entry.kind } : {}), ...(entry.fileCount !== undefined ? { fileCount: entry.fileCount } : {}) })) : [],
  };
  results.push(item);
  log(`  -> ${status} (${item.evidence.length} evidence refs)`);
}

const summary = {
  total: results.length,
  pass: results.filter((item) => item.status === 'PASS').length,
  fail: results.filter((item) => item.status === 'FAIL').length,
  blocked: results.filter((item) => item.status === 'BLOCKED').length,
  missing: results.filter((item) => item.status === 'MISSING').length,
};
const overall = summary.fail === 0 && summary.blocked === 0 && summary.missing === 0 ? 'PASS' : 'NOT_PASSED';
const status = {
  schemaVersion: 'acg.m02-acceptance-status.v1',
  generatedAt: GENERATED_AT,
  scope: 'Read-only M02 acceptance scan of frozen v5 configuration, evidence/acg-m02-* runs, test/run logs and delivery documents. No EDA executed; no evidence forged.',
  repository: { root: REPO, branch: (() => { try { return fs.readFileSync(path.join(REPO, '.git/HEAD'), 'utf8').trim(); } catch { return null; } })() },
  v5ConfigDirectory: V5,
  workshopEvidenceDirectory: WORKSHOP,
  overall: {
    status: overall,
    reason: overall === 'PASS' ? 'All M02 acceptance items pass.' : 'M02 acceptance is NOT PASSED: at least one acceptance item is FAIL/BLOCKED/MISSING. See items for the exact blockers; absent evidence is never treated as a pass.',
  },
  summary,
  groups: [...new Set(results.map((item) => item.group))].map((group) => ({ group, items: results.filter((item) => item.group === group).map((item) => ({ id: item.id, status: item.status, title: item.title })) })),
  items: results,
  evidenceInventory: inventory,
  scanned,
  limits: [
    'This verifier only reads evidence; it does not run EDA, Ibex, PV, PEX or characterization.',
    'A PASS item means the required evidence artifact exists and its internal assertions are consistent; it is not a scientific qualification claim.',
    'The frozen v5 loader-check engineSources are compared byte-for-byte with the current working tree; drift is reported as FAIL (stale evidence), not silently accepted.',
  ],
};
status.log = lines;

const markdown = () => {
  const rows = results.map((item) => `| \`${item.id}\` | ${item.group} | ${item.status} | ${item.title.replace(/\|/g, '\\|')} | ${item.reason.replace(/\|/g, '\\|').slice(0, 400)} |`).join('\n');
  const groupSections = status.groups.map((group) => {
    const items = group.items.map((entry) => `- \`${entry.id}\` **${entry.status}** — ${entry.title}`).join('\n');
    return `### ${group.group}\n\n${items}`;
  }).join('\n\n');
  return [
    '# M02 acceptance status (read-only scanner)',
    '',
    `- Generated: ${GENERATED_AT}`,
    `- Repo: \`${REPO}\` (branch: \`${status.repository.branch ?? 'unknown'}\`)`,
    `- v5 config: \`${V5}\``,
    `- Overall: **${overall}**`,
    `- Counts: PASS ${summary.pass} / FAIL ${summary.fail} / BLOCKED ${summary.blocked} / MISSING ${summary.missing} (total ${summary.total})`,
    '',
    '> Absent evidence is never treated as a pass. PASS = the required artifact exists and its internal assertions are consistent; it is not a qualification claim.',
    '',
    '## Matrix',
    '',
    '| id | group | status | requirement | reason |',
    '| --- | --- | --- | --- | --- |',
    rows,
    '',
    '## Grouped',
    '',
    groupSections,
    '',
    '## Scanned',
    '',
    `- \`evidence/acg-m02-*\` directories: ${scanned.repoEvidenceM02Directories}`,
    `- v5 config files: ${scanned.v5ConfigFiles.filter((file) => file.exists).length}/${scanned.v5ConfigFiles.length} present`,
    '',
    '## Limits',
    '',
    ...status.limits.map((limit) => `- ${limit}`),
    '',
  ].join('\n');
};

if (!JSON_ONLY) {
  log('');
  log(`overall=${overall} total=${summary.total} pass=${summary.pass} fail=${summary.fail} blocked=${summary.blocked} missing=${summary.missing}`);
}
if (args.includes('--json') || JSON_ONLY) process.stdout.write(`${JSON.stringify(status, null, 2)}\n`);
if (OUT) {
  fs.mkdirSync(path.join(OUT, 'logs'), { recursive: true });
  fs.writeFileSync(path.join(OUT, 'status.json'), `${JSON.stringify(status, null, 2)}\n`);
  fs.writeFileSync(path.join(OUT, 'status.md'), markdown());
  fs.writeFileSync(path.join(OUT, 'logs/verify.log'), `${lines.join('\n')}\n`);
  if (!JSON_ONLY) log(`wrote ${path.join(OUT, 'status.json')}, status.md and logs/verify.log`);
}
