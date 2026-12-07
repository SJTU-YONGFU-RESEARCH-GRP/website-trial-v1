#!/usr/bin/env node
// Host/fixture acceptance only. This entry never schedules a workflow or runs EDA.
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
const root = fileURLToPath(new URL('../', import.meta.url));
const groups = {
  adapters: [
    'acg-cellgen-adapters', 'acg-cellgen-diagnostic-inputs',
    'acg-cellgen-char-inputs', 'acg-candidate-geometry-registry',
    'acg-candidate-characterization-registry', 'acg-cellgen-failure-artifacts',
    'acg-golden-pv-evidence', 'acg-golden-pv-route',
  ],
  paired: ['acg-paired-plan', 'acg-paired-reports', 'acg-library-comparison', 'acg-m2-readonly-evidence'],
  repeat: ['acg-candidate-repeat'],
  interaction: ['acg-cell-interaction', 'acg-interaction-summary',
    'acg-interaction-submission', 'acg-interaction-advancement',
    'acg-interaction-recipe-chain', 'acg-library-preparation', 'acg-experimental-catalog',
    'acg-library-requirements', 'acg-library-requirements-handoff',
    'acg-library-migration-compat',
    // M02 v5 cell-class increment: classification/admission/preflight for the five
    // additional required functions. Host-fixture only; native execution stays NOT_RUN.
    'acg-cell-class-semantics', 'acg-library-requirements-v3',
    'acg-library-preparation-v3', 'acg-research-recipe-preflight-v3',
    'acg-source-derivative-generation', 'acg-cellgen-derivative-generation',
    'acg-candidate-assembly-lef-site', 'acg-pin-label-normalization', 'acg-latch-char', 'acg-retained-layout', 'acg-retained-layout-catalog', 'acg-retained-layout-admission', 'acg-native-plan-latch', 'acg-native-plan-memory', 'acg-research-library-union', 'acg-research-library-preparation-api'],
  frontend: ['acg-paired-results-ui', 'dtco-cell-interaction-ui',
    'dtco-candidate-repeat', 'dtco-cell-matrix'],
};
const args = process.argv.slice(2);
const list = args.includes('--list');
const requested = args.filter(x => x !== '--list');
if (requested.length > 1 || requested.some(x => !(x in groups))) {
  console.error('Usage: node scripts/validate-m2-automation.mjs [--list] [adapters|paired|repeat|interaction|frontend]');
  process.exit(2);
}
const selected = requested.length ? requested : Object.keys(groups);
const files = [...new Set(selected.flatMap(g => groups[g]))]
  .map(name => 'test/modules/' + name + '.test.ts');
for (const file of [...files, 'node_modules/vitest/vitest.mjs']) {
  if (!existsSync(path.join(root, file))) throw new Error('Required acceptance file missing: ' + file);
}
const charTests = [
  'private_startup_conditions_bind_hash_and_threads_without_host_path',
  'symmetric_threshold_signed_energy_and_no_winner',
  'empty_missing_nonfinite_and_boolean_fail_closed',
  'measurement_parser_rejects_failed_missing_and_nonfinite',
  'liberty_parser_keeps_conditional_arcs_and_si_units',
  'failure_result_preserves_structured_diagnosis',
  'cli_failure_report_is_strict_json',
  'partial_failure_sanitizes_retained_nonfinite_metrics',
  'hash_binding_rejects_schematic_or_changed_gds',
  'preflight_reports_missing_interpreter_dependencies',
  'default_rejects_device_only_before_simulator_execution',
].map(name => 'test_char_bridge.BridgeTests.test_' + name);
const python = process.env.M2_ACCEPTANCE_PYTHON || 'python3';
const commands = [{ executable: process.execPath,
  argv: ['node_modules/vitest/vitest.mjs', 'run', ...files], cwd: root }];
if (selected.includes('adapters')) commands.push({ executable: python,
  argv: ['-B', '-m', 'unittest', '-v', ...charTests, 'test_pv_sky130',
    'test_ci_lef_golden', 'test_static_char',
    'test_source_derivative'], cwd: path.join(root, 'scripts/acg_cellgen') });
const description = { scope: 'host-fixture-only', groups: selected, files,
  commands, native: 'NOT_RUN', nativeQualified: false };
if (list) { console.log(JSON.stringify(description, null, 2)); process.exit(0); }
if (Number(process.versions.node.split('.')[0]) < 24) {
  console.error('Node 24+ is required by the real SQLite/auth test fixtures.');
  process.exit(2);
}
const start = Date.now(), results = [];
for (const command of commands) {
  const remaining = 180_000 - (Date.now() - start);
  if (remaining <= 0) { results.push({ status: 'FAILED', reason: 'host test budget exhausted' }); break; }
  const result = spawnSync(command.executable, command.argv, {
    cwd: command.cwd, stdio: 'inherit', timeout: remaining,
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1',
      PYTHONPATH: [root, path.join(root, 'scripts/acg_cellgen')].join(path.delimiter) },
  });
  results.push({ executable: command.executable, exitCode: result.status,
    signal: result.signal, error: result.error?.message ?? null });
  if (result.error || result.status !== 0) break;
}
const passed = results.length === commands.length && results.every(x => x.exitCode === 0);
console.log(JSON.stringify({ schemaVersion: 'acg.m2-short-acceptance.v1',
  scope: description.scope, groups: selected, elapsedSeconds: (Date.now() - start) / 1000,
  fixtureTests: passed ? 'PASS' : 'FAIL', native: 'NOT_RUN',
  nativeQualified: false, wholeChipAcceptance: 'NOT_EVALUATED', results }, null, 2));
process.exitCode = passed ? 0 : 1;
