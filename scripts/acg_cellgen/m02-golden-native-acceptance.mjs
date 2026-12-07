import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';

export function evaluateGoldenNative(directory) {
  const evidence = [];
  const read = (file, expected) => {
    const bytes = fs.readFileSync(file);
    const sha256 = createHash('sha256').update(bytes).digest('hex');
    evidence.push({ path: file, sha256, exists: true });
    if (expected && expected !== sha256) throw Error('Artifact changed: ' + file);
    return bytes;
  };
  const checked = (ok, message) => { if (!ok) throw Error(message); };
  try {
    const audit = JSON.parse(read(path.join(directory, 'independent-terminal-audit-v1.json')));
    checked(audit.status === 'RESOURCE_CLEANUP_VERIFIED' && audit.canonicalMarkerAbsent === true &&
      audit.activePids.length === 0 && audit.activeGroups.length === 0, 'Missing independent cleanup');
    const handoffPath = path.join(directory, 'actual-handoff.json');
    checked(audit.handoff.path === handoffPath, 'Audit belongs to a different handoff');
    const handoff = JSON.parse(read(handoffPath, audit.handoff.sha256));
    const files = {};
    for (const [key, reference] of Object.entries(handoff.refs)) {
      checked(audit.refs[key]?.sha256 === reference.sha256 && audit.refs[key]?.path === reference.path, 'Audit reference differs: '+key);
      files[key] = read(reference.path, reference.sha256);
    }
    const actual = JSON.parse(files.actualDefaultResult);
    const waits = JSON.parse(files.originalWaits).waits;
    const observation = JSON.parse(files.actualObservations);
    const view = actual.view;
    checked(actual.plan.sha256 === handoff.refs.plan.sha256 && observation.plan.sha256 === actual.plan.sha256,
      'Checker and observer plans differ');
    checked(actual.status === 'DEFAULT_GOLDEN_CHECKER_PASS' && actual.verified === true && view.available === true &&
      view.scope === 'checker-regression-official-controls' && actual.eligibleForCandidateQualification === false,
      'Official checker result unavailable or outside diagnostic scope');
    const names = ['sky130_fd_sc_hd__inv_1', 'sky130_fd_sc_hd__nand2_1', 'sky130_fd_sc_hd__xor3_1'];
    checked(view.cells.length === names.length && names.every(name => view.cells.some(c => c.cellName === name &&
      c.status === 'PASS' && c.namedPortsVerified && c.pinBindingsVerified &&
      ['lvs-database','sky130A_mr','sky130A_feol'].every(role => c.reports.some(r => r.role === role && /^[a-f0-9]{64}$/.test(r.sha256))))),
      'Official cell coverage is incomplete');
    checked(['runnerArgv','observerArgv'].every(key => waits.some(w => w.key === key && w.waitObserved === true && w.exitCode === 0)),
      'Original native completion records missing');
    const observed = new Set(observation.samples.filter(s => s.cpus === '11' && s.threads === 1 &&
      s.tasks.some(t => t.comm === 'klayout' && t.affinity === '11')).map(s => s.pid));
    checked(observation.status === 'OBSERVED' && observed.size >= names.length, 'Incomplete native KLayout observation');
    return {status:'PASS', evidence, reason:'Native golden checker replay passed for official INV, NAND2 and XOR3, with named ports and pin bindings verified. Uses retained DRC/LVS results and entry CPU affinity. No fresh DRC/LVS generation or candidate qualification.'};
  } catch (error) {
    return {status:'FAIL', evidence, reason:'Golden checker evidence verification failed: '+error.message};
  }
}
