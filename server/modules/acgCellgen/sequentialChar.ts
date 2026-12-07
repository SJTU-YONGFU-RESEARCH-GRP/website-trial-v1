import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import {candidateLibertyProjection} from './candidateAssembly.ts';
import { latchPairedFiles } from './latchChar.ts';
import { isDeepStrictEqual } from 'node:util';

/**
 * Declared sequential (DFF_RESET / DFF_SET) characterization-stage output.
 *
 * The platform has no LibCharX sequential flow. The sequential class therefore uses the versioned
 * `dff_producer.py` (declared assembly of real prior sequential measurements plus the real measured
 * static leakage of the new extracted source); this parser turns its output into a deterministic,
 * self-checked stage result. Nothing here is a new timing measurement: the result explicitly carries
 * `declared: true`, the producer/request hashes, the measured setup/hold/clk-to-Q records, the
 * measured leakage records and the producer's limitations (scoped diagnostic Liberty, no qualification).
 */
export interface DffDeclaredResult {
  schemaVersion: 'acg.dff-char-result.v1';
  declared: true;
  pairedViews?: true;
  accepted: true;
  code: 'PASS';
  kind: 'declared-sequential-characterization';
  cellName: string;
  master: string;
  function: 'DFF_RESET' | 'DFF_SET';
  charCategory: 'sequential';
  producer: { path: string; sha256: string };
  request: { path: string; sha256: string };
  records: number;
  liberty: { path: string; sha256: string };
  manifest: { path: string; sha256: string };
  measurement: Record<string, unknown>;
  asyncControl?: unknown;
  conditions?: unknown;
  limitations: string[];
}

const sha = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
const object = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value);
function check(value: unknown, message: string): asserts value { if (!value) throw new Error(message); }
const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);

export function verifyDffQuietComparison(manifest: Record<string, unknown>, comparison: Record<string, unknown>,
  measurement: Record<string, unknown>, source: unknown, fn: string) {
  if (source !== undefined || measurement.selectedQuiet !== undefined || comparison.selectedQuiet !== undefined) {
    const quiet = measurement.selectedQuiet, leakage = measurement.leakage;
    check(object(leakage) && Array.isArray(leakage.states),'DFF leakage state records incomplete');
    check(object(source) && object(quiet) && isDeepStrictEqual(quiet.source, source)
      && object(manifest.measurementSources) && isDeepStrictEqual(manifest.measurementSources.selectedQuiet, quiet.source)
      && isDeepStrictEqual(comparison.selectedQuiet, quiet) && object(quiet.watts),
    'DFF selected quiet-state source differs');
    const {direct, independent} = quiet.watts;
    check(object(direct) && object(independent) && Object.keys(direct).length===12 && Object.keys(independent).length===12
      && isDeepStrictEqual(leakage.evidence, quiet.source) && leakage.states.length===12,
    'Incomplete DFF quiet-state coverage');
    const forced = Number(fn==='DFF_SET');
    let maximum=0;
    for (const C of [0,1]) for (const D of [0,1]) for (const Q of [0,1]) for (const A of [0,1]) {
      if (!A && Q!==forced) continue;
      const key='C'+C+'D'+D+'Q'+Q+(forced?'S':'R')+A;
      const a=direct[key], b=independent[key];
      const state={C,D,Q,[forced?'S':'R']:A};
      check(finite(a) && finite(b) && a>=0 && b>=0 && Math.abs(a-b)<=.05*Math.max(a,b)
        && leakage.states.some(row=>object(row) && row.stateId===key && row.leakageWatts===a && isDeepStrictEqual(row.state,state)),
      'DFF quiet-state measurements differ at '+key);
      maximum=Math.max(maximum,a);
    }
    check(leakage.cellLeakagePowerWatts===maximum,'DFF default leakage differs from measured maximum');
  }
}

export function verifyDffPowerComparison(manifest: Record<string, unknown>, comparison: Record<string, unknown>,
  hashes: Record<string,string>, request: string, master: string, fn: string, loadSource: unknown, library: string) {
  const bindings=manifest.pathComparison, views=comparison.views, records=comparison.pathRecords;
  check(object(bindings) && object(views) && object(records) && object(records.direct) && object(records.independent)
    && object(comparison.relativeDifferences) && comparison.schemaVersion==='acg.dff-event-power-comparison.v1'
    && comparison.requestSha256===request && comparison.master===master && comparison.eligibleForFlow===false
    && comparison.selectedLibertySha256===library && object(loadSource) && comparison.loadEvidenceSha256===loadSource.sha256,
    'DFF event-power identity differs');
  for (const [role,key] of latchPairedFiles) {
    const binding=bindings[key], view=views[key];
    check(object(binding) && binding.sha256===hashes[role] && (key==='comparison' || object(view) && view.sha256===hashes[role]),
      'DFF event-power artifact differs');
  }
  check(fn==='DFF_SET' || fn==='DFF_RESET','Unexpected DFF function');
  const forced=Number(fn==='DFF_SET'), control=forced?'S':'R';
  const expected=new Set<string>();
  for (const C of [0,1]) for (const D of [0,1]) for (const Q of [0,1]) for (const A of [0,1]) {
    if (!A && Q!==forced) continue;
    for (const [signal,value] of Object.entries({C,D,[control]:A}))
      expected.add(`C${C},D${D},Q${Q},${control}${A}/${signal}_${value?'fall':'rise'}`);
  }
  for (const map of [records.direct, records.independent, comparison.relativeDifferences])
    check(Object.keys(map).length===expected.size && Object.keys(map).every(key=>expected.has(key)), 'Incomplete DFF event domain');
  for (const id of expected) {
    const a=records.direct[id], b=records.independent[id], delta=comparison.relativeDifferences[id];
    check(finite(a) && finite(b) && finite(delta) && delta<=0.05
      && delta===Math.abs(a-b)/Math.max(Math.abs(a),Math.abs(b),1e-30),'DFF event energy comparison differs');
  }
}

async function boundBytes(binding: unknown) {
  check(object(binding) && typeof binding.path === 'string' && path.isAbsolute(binding.path), 'Invalid state measurement reference');
  const bytes = await fs.readFile(binding.path);
  check(sha(bytes) === binding.sha256, 'State measurement digest differs');
  return bytes;
}

async function boundRecord(binding: unknown): Promise<Record<string,unknown>> {
  const data: unknown = JSON.parse((await boundBytes(binding)).toString('utf8'));
  check(object(data), 'Invalid state measurement document');
  return data;
}

/** The release producer edits only the scalar values in its measured asynchronous timing arcs. */
export function verifyReleaseView(parent: Buffer, revised: Buffer, seconds: Record<string,number>) {
  const before = parent.toString('utf8');
  let restored = revised.toString('utf8');
  for (const [kind,value] of Object.entries(seconds)) {
    check(kind==='recovery' || kind==='removal','Unexpected release timing arc');
    const pattern = new RegExp('(\\btiming_type\\s*:\\s*'+kind+'_rising\\s*;\\s*rise_constraint\\s*\\(scalar\\)\\s*\\{\\s*values\\s*\\(\\s*")([-+.0-9eE]+)(")','g');
    const original = [...before.matchAll(pattern)];
    const updated = [...restored.matchAll(pattern)];
    check(original.length===1 && updated.length===1, 'Missing or ambiguous release constraint');
    const arc = updated[0]!;
    const measured = Number(arc[2])*1e-9;
    check(Number.isFinite(measured) && Math.abs(measured-value)<=Math.max(1e-24,Math.abs(value)*1e-12),
      'Release table differs from measured endpoint');
    const offset = arc.index!+arc[1]!.length;
    restored = restored.slice(0,offset)+original[0]![2]+restored.slice(offset+arc[2]!.length);
  }
  check(restored===before, 'Release publication changed an unrelated Liberty field');
}

async function updatedStateViews(views: Record<string,unknown>, request: Record<string,unknown>,
  measurement: Record<string,unknown>, sources: Record<string,unknown>) {
  const {clockStateEvidence: clocks, releaseStateEvidence: release, ...clockParent} = request;
  const sides = ['selected','direct','independent'];
  const current: Record<string,Buffer> = {};
  const originals: Record<string,string[]> = {};
  for (const side of sides) {
    const view = views[side];
    check(object(view), 'Missing parent state view');
    current[side] = await boundBytes(view.liberty);
    originals[side] = current[side]!.toString('utf8').split('\n');
  }
  if (clocks !== undefined || measurement.clockState !== undefined || sources.clockStateEvidence !== undefined) {
    const values = measurement.clockState;
    check(object(clocks) && object(values) && Object.keys(clocks).length > 0 &&
      isDeepStrictEqual(clocks,sources.clockStateEvidence) &&
      isDeepStrictEqual(Object.keys(clocks).sort(),Object.keys(values).sort()), 'Clock evidence coverage differs');
    for (const [level,binding] of Object.entries(clocks)) {
      const proof = await boundRecord(binding);
      const report = await boundRecord(proof.measurement);
      const b = report.bracket;
      check((level==='high' || level==='low') && report.level===level && object(proof.views) && object(b) &&
        b.status==='verified' && finite(b.failPs) && finite(b.passPs) && b.failPs>0 && b.passPs>b.failPs &&
        b.passPs-b.failPs<=20 && b.distinctRuns===8 && isDeepStrictEqual(await boundRecord(report.request),clockParent) &&
        isDeepStrictEqual(values[level],{source:binding,boundsPs:[b.failPs,b.passPs]}),'Clock state endpoints differ');
      for (const side of sides) {
        const revised = proof.views[side];
        const base = views[side];
        check(object(base) && object(base.liberty) && object(revised) && object(revised.parent) &&
          revised.parent.sha256===base.liberty.sha256 && object(revised.openstaPs) && revised.openstaPs[level]===b.passPs,
          'Clock view differs from parent or measured limit');
        const lines = (await boundBytes(revised.liberty)).toString('utf8').split('\n');
        const original = originals[side]!;
        check(lines.length===original.length,'Clock view structure differs');
        const combined = current[side]!.toString('utf8').split('\n');
        const changed = lines.map((line,i)=>line!==original[i]?i:-1).filter(i=>i>=0);
        check(changed.length<=1,'Unexpected changes to clock view');
        for (const i of changed) {
          const re = new RegExp('(^|[;{])([ \\t]*min_pulse_width_'+level+'\\s*:\\s*)([-+.0-9eE]+)(?=\\s*;)','g');
          const old = [...original[i]!.matchAll(re)];
          const next = [...lines[i]!.matchAll(re)];
          check(old.length===1 && next.length===1,'Ambiguous clock width attribute');
          const value = next[0]![3]!;
          const replaceValue = (text: string) => text.replace(re,(_match,delimiter,prefix)=>delimiter+prefix+value);
          check(replaceValue(original[i]!)===lines[i]! && Math.abs(Number(value)*1000-b.passPs)<1e-6,
            'Clock view changes another attribute or value');
          combined[i] = replaceValue(combined[i]!);
        }
        current[side] = Buffer.from(combined.join('\n'));
      }
    }
  }
  if (release !== undefined || measurement.releaseState !== undefined || sources.releaseStateEvidence !== undefined) {
    const proof = await boundRecord(release);
    const {releaseStateEvidence: ignored,...parent} = request;
    check(isDeepStrictEqual(release,sources.releaseStateEvidence) && isDeepStrictEqual(await boundRecord(proof.request),parent)
      && object(proof.measurements) && Object.keys(proof.measurements).length>0 && object(proof.views),'Release evidence differs from parent');
    const passSeconds: Record<string,number> = {};
    const sideSeconds: Record<string,Record<string,number>> = {selected:passSeconds,direct:{},independent:{}};
    for (const [kind,binding] of Object.entries(proof.measurements)) {
      const bracket = await boundRecord(binding);
      check((kind==='recovery' || kind==='removal') && object(bracket.metric) &&
        bracket.metric.identity===kind+'_'+(parent.function==='DFF_SET'?'S':'R') &&
        isDeepStrictEqual(bracket.request,proof.request) && isDeepStrictEqual(bracket.qualification,proof.qualification) &&
        object(bracket.paths) && object(bracket.paths.direct) && object(bracket.paths.independent) &&
        finite(bracket.paths.direct.value) && finite(bracket.paths.independent.value),'Wrong release-state arc');
      sideSeconds.direct![kind] = bracket.paths.direct.value;
      sideSeconds.independent![kind] = bracket.paths.independent.value;
      passSeconds[kind] = Math.max(bracket.paths.direct.value,bracket.paths.independent.value);
    }
    check(isDeepStrictEqual(measurement.releaseState,{source:release,passSeconds}),'Release state limits differ');
    for (const side of sides) {
      const view = proof.views[side];
      check(object(view) && object(view.source) && view.source.sha256===sha(current[side]!), 'Release view parent differs');
      const revised = await boundBytes(view.liberty);
      verifyReleaseView(current[side]!,revised,sideSeconds[side]!);
      current[side] = revised;
    }
  }
  return Object.fromEntries(sides.map(side=>[side,sha(current[side]!)]));
}

/** Validate one declared DFF producer workspace and write the declared stage result. */
export async function parseSequentialCharOutput(
  workspace: string,
  expected: { clockStateEvidence?: unknown; releaseStateEvidence?: unknown; producerPath?: string; asyncStateEvidence?: unknown; stateDataEvidence?: unknown; selectedQuietEvidence?: unknown; fullEventLoadEvidence?: unknown; releaseEvidence?: unknown; extractedPulseEvidence?: unknown; producerSha256: string; requestSha256: string; master: string; function: 'DFF_RESET' | 'DFF_SET' },
): Promise<DffDeclaredResult> {
  const root = path.join(workspace, 'output/acg-char-bridge');
  for (const file of ['result.json', 'candidate.lib', 'manifest.json']) await fs.access(path.join(root, file));
  const resultBytes = await fs.readFile(path.join(root, 'result.json'));
  const result: unknown = JSON.parse(resultBytes.toString('utf8'));
  check(object(result), 'Invalid DFF producer result');
  check(result.schemaVersion === 'acg.dff-char-result.v1', 'Invalid DFF producer result schema');
  check(result.declared === true && result.accepted === true && result.code === 'PASS', 'DFF producer result is not declared/accepted/PASS');
  check(result.kind === 'declared-sequential-characterization', 'Invalid DFF declaration kind');
  check(result.charCategory === 'sequential', 'DFF result is not sequential');
  check(result.master === expected.master && result.cellName === expected.master,
    'DFF result master differs from the bound catalog identity');
  check(result.function === expected.function, 'DFF result function differs from the bound catalog identity');
  check(typeof result.records === 'number' && Number.isSafeInteger(result.records) && result.records > 0, 'DFF result has no records');

  const producer = result.producer as Record<string, unknown> | undefined;
  const request = result.request as Record<string, unknown> | undefined;
  check(object(producer) && producer.sha256 === expected.producerSha256, 'DFF producer hash differs from the bound producer');
  check(object(request) && request.sha256 === expected.requestSha256, 'DFF request hash differs from the bound request');

  const measurement = result.measurement as Record<string, unknown> | undefined;
  check(object(measurement), 'DFF result lacks measurement records');
  check(measurement.schemaVersion === 'acg.dff-measurement-records.v1', 'Invalid DFF measurement schema');
  if (expected.releaseEvidence !== undefined || measurement.extractedRelease !== undefined) {
    const release = measurement.extractedRelease;
    check(object(expected.releaseEvidence) && object(release) &&
      isDeepStrictEqual(release.evidence, expected.releaseEvidence) && object(release.passSeconds) &&
      finite(release.passSeconds.recovery) && finite(release.passSeconds.removal),
    'DFF release constraints differ from the frozen measurement request');
  }
  if (expected.extractedPulseEvidence !== undefined || measurement.extractedPulse !== undefined) {
    const pulse = measurement.extractedPulse;
    check(object(expected.extractedPulseEvidence) && object(pulse) &&
      isDeepStrictEqual(pulse.evidence, expected.extractedPulseEvidence) &&
      isDeepStrictEqual(pulse.control, result.asyncControl) && finite(pulse.passPs) && finite(pulse.failPs) &&
      pulse.failPs > 0 && pulse.passPs > pulse.failPs && pulse.passPs - pulse.failPs <= 10,
    'DFF async pulse differs from the frozen measurement request');
  }
  const timing = measurement.timing as Record<string, unknown> | undefined;
  check(object(timing), 'DFF result lacks timing records');
  const setupHold = timing.setupHold as Record<string, unknown> | undefined;
  check(object(setupHold) && Object.keys(setupHold).sort().join(',') === 'hold_fall,hold_rise,setup_fall,setup_rise',
    'DFF result lacks the complete setup/hold record set');
  for (const name of ['setup_rise', 'setup_fall', 'hold_rise', 'hold_fall']) {
    const record = setupHold[name] as Record<string, unknown> | undefined;
    check(object(record) && finite(record.passOffsetSeconds) && finite(record.failOffsetSeconds) && finite(record.baselineClockToQSeconds),
      'DFF ' + name + ' record is incomplete');
    check((record.failOffsetSeconds as number) < (record.passOffsetSeconds as number), 'DFF ' + name + ' bracket order differs');
  }
  const timingSource = (measurement as Record<string, unknown>).timingSource ?? timing.timingSource;
  const crosscheck = measurement.crosscheck as Record<string, unknown> | null | undefined;
  if (timingSource === 'measured-on-source') {
    check(crosscheck === null || crosscheck === undefined || object(crosscheck), 'DFF measured timing record differs');
  } else {
    check(object(crosscheck) && object(crosscheck.evidence) && typeof crosscheck.evidence.sha256 === 'string', 'DFF crosscheck evidence missing');
  }
  const functional = measurement.functional as Record<string, unknown> | undefined;
  const functionalRecorded = object(functional) && (
    (typeof functional.officialControl === 'string' && Number(functional.sampleCount) > 0) ||
    (functional.schemaVersion === 'acg.m02-dff-official-functional.v1' && functional.status === 'PASS' && Number(functional.convertedSamples) > 0) ||
    (functional.schemaVersion === 'acg.m02-dff-fallback-functional.v1' && functional.status === 'PASS' &&
      Number(functional.sampleCount) > 0 && functional.negativeControlsCaught === true)
  );
  check(functionalRecorded, 'DFF functional control record missing');
  const asyncRecords = measurement.async as Record<string, unknown> | null | undefined;
  check(asyncRecords === null || asyncRecords === undefined || (object(asyncRecords) && object(asyncRecords.results)),
    'DFF async constraint records differ');
  const leakage = measurement.leakage as Record<string, unknown> | undefined;
  check(object(leakage) && Array.isArray(leakage.states) && leakage.states.length >= 4, 'DFF leakage state records incomplete');
  for (const state of leakage.states as unknown[]) {
    check(object(state) && finite(state.leakageWatts) && (state.leakageWatts as number) >= 0, 'DFF leakage value invalid');
  }
  check(finite(leakage.cellLeakagePowerWatts), 'DFF cell leakage record invalid');

  const libertyBytes = await fs.readFile(path.join(root, 'candidate.lib'));
  const liberty: unknown = result.liberty as Record<string, unknown> | undefined;
  check(object(liberty) && liberty.sha256 === sha(libertyBytes), 'DFF Liberty hash differs from the producer result');
  const libertyText = libertyBytes.toString('utf8');
  check(new RegExp('cell\\s*\\(\\s*' + expected.master.replace(/[$]/g, '\\$&') + '\\s*\\)').test(libertyText),
    'DFF Liberty does not declare the expected master');
  check(/ff\s*\(\s*IQ\s*,\s*IQN\s*\)\s*\{/.test(libertyText), 'DFF Liberty lacks the ff state group');
  check(/clocked_on\s*:\s*"/.test(libertyText) && /next_state\s*:\s*"/.test(libertyText), 'DFF Liberty ff state is incomplete');
  check(new RegExp('\\b' + (expected.function === 'DFF_RESET' ? 'clear' : 'preset') + '\\s*:').test(libertyText),
    'DFF Liberty async control state is missing');
  check(/timing_type\s*:\s*setup_rising/.test(libertyText) && /timing_type\s*:\s*hold_rising/.test(libertyText),
    'DFF Liberty lacks measured setup/hold constraints');
  check(/cell_rise\s*\(\s*scalar\s*\)/.test(libertyText) && /cell_fall\s*\(\s*scalar\s*\)/.test(libertyText),
    'DFF Liberty lacks the measured clk-to-Q timing');
  check(/cell_leakage_power/.test(libertyText) && /leakage_power\s*\(\s*\)/.test(libertyText),
    'DFF Liberty lacks the measured leakage power');
  check(Array.isArray(result.limitations) && result.limitations.length > 0 &&
    result.limitations.every((item) => typeof item === 'string'), 'DFF result lacks limitations');
  check((result.limitations as string[]).some((item) => /declared/i.test(item)) &&
    (result.limitations as string[]).some((item) => /qualification/i.test(item)),
    'DFF result limitations do not record the declared/qualification scope');

  const manifestPath = path.join(root, 'manifest.json');
  const manifestBytes = await fs.readFile(manifestPath);
  const manifest: unknown = JSON.parse(manifestBytes.toString('utf8'));
  check(object(manifest) && manifest.schemaVersion === 'acg.dff-producer-manifest.v1', 'Invalid DFF producer manifest');
  check(object(manifest.outputs) && object(manifest.outputs.liberty) && object(manifest.outputs.result), 'DFF manifest lacks outputs');
  const outputs = manifest.outputs as Record<string, { sha256?: unknown }>;
  check(outputs.liberty.sha256 === sha(libertyBytes), 'DFF manifest Liberty hash differs');
  check(outputs.result.sha256 === sha(resultBytes), 'DFF manifest result hash differs');
  check(object(manifest.producer) && manifest.producer.sha256 === expected.producerSha256,
    'DFF manifest producer hash differs from the bound producer');
  check(object(manifest.inputRequest) && manifest.inputRequest.sha256 === expected.requestSha256,
    'DFF manifest request hash differs from the bound request');
  check(Array.isArray(manifest.limitations) && manifest.limitations.length > 0 &&
    manifest.limitations.every((item) => typeof item === 'string'), 'DFF manifest lacks limitations');
  const limitations = manifest.limitations as string[];
  check(limitations.some((item) => /declared/i.test(item)) && limitations.some((item) => /qualification/i.test(item)),
    'DFF limitations do not record the declared/qualification scope');

  check(typeof producer.path === 'string' && path.isAbsolute(producer.path) &&
    producer.path === manifest.producer.path && (!expected.producerPath || producer.path === expected.producerPath),
    'DFF producer path differs from the bound producer');
  const paired = manifest.pathComparison !== undefined || measurement.pairedEventPower !== undefined;
  if (expected.selectedQuietEvidence !== undefined || measurement.selectedQuiet !== undefined) check(paired, 'Selected quiet states require paired views');
  if(measurement.selectedEventPower!==undefined){
    check(paired && isDeepStrictEqual(measurement.selectedEventPower,{source:expected.fullEventLoadEvidence,events:36,path:'direct'}),
      'Selected DFF event power does not match the measurement source');
  }
  const usesAsyncState = expected.asyncStateEvidence !== undefined || measurement.asyncState !== undefined;
  const revisedState = [expected.clockStateEvidence,expected.releaseStateEvidence,measurement.clockState,measurement.releaseState].some(x=>x!==undefined);
  if (revisedState) check(usesAsyncState && paired,'Updated state views require paired parent measurements');
  if (usesAsyncState) check(paired && expected.stateDataEvidence !== undefined, 'Async state requires measured data and paired views');
  if (expected.stateDataEvidence !== undefined || measurement.stateData !== undefined) check(paired, 'State data requires paired Liberty views');
  if (paired) {
    check(object(measurement.pairedEventPower) && measurement.pairedEventPower.events===36
      && isDeepStrictEqual(measurement.pairedEventPower.source,expected.fullEventLoadEvidence),'DFF event-power source differs');
    const hashes: Record<string,string> = {};
    let comparison: Record<string,unknown> = {};
    for (const [role,key,file] of latchPairedFiles) {
      const bytes=await fs.readFile(path.join(root,'paired',file));
      hashes[role]=sha(bytes);
      if(key==='comparison') comparison=JSON.parse(bytes.toString('utf8'));
    }
    if (expected.stateDataEvidence !== undefined || measurement.stateData !== undefined) {
      const binding = expected.stateDataEvidence;
      check(object(binding) && typeof binding.path === 'string' && path.isAbsolute(binding.path)
        && object(manifest.measurementSources) && isDeepStrictEqual(binding, manifest.measurementSources.stateDataEvidence),
        'Unbound DFF state-data evidence');
      const bytes = await fs.readFile(binding.path);
      check(sha(bytes) === binding.sha256, 'DFF state-data evidence hash differs');
      const proof: unknown = JSON.parse(bytes.toString('utf8'));
      check(object(proof) && proof.master === expected.master && object(proof.boundsPs) && object(proof.views)
        && isDeepStrictEqual(measurement.stateData, {source:binding, boundsPs:proof.boundsPs}),
        'DFF state-data measurements differ from the selected proof');
      const arcs = ['setup-rise','setup-fall','hold-rise','hold-fall'];
      check(Object.keys(proof.boundsPs).length === arcs.length && arcs.every(arc => {
        const bounds = (proof.boundsPs as Record<string,unknown>)[arc];
        return Array.isArray(bounds) && bounds.length === 2 && bounds.every(finite)
          && bounds[0] < bounds[1] && bounds[1] - bounds[0] <= 20;
      }), 'DFF state-data boundaries are incomplete or unresolved');
      let finalViews = proof.views;
      if (usesAsyncState) {
        const pulseBinding = expected.asyncStateEvidence;
        check(object(pulseBinding) && typeof pulseBinding.path === 'string' && path.isAbsolute(pulseBinding.path)
          && isDeepStrictEqual(pulseBinding, manifest.measurementSources.asyncStateEvidence), 'Unbound async state evidence');
        const pulseBytes = await fs.readFile(pulseBinding.path);
        check(sha(pulseBytes) === pulseBinding.sha256, 'Async state evidence hash differs');
        const pulse: unknown = JSON.parse(pulseBytes.toString('utf8'));
        check(object(pulse) && pulse.master === expected.master && isDeepStrictEqual(pulse.stateData,binding)
          && object(pulse.views) && object(pulse.boundsPs) && finite(pulse.boundsPs.failPs) && finite(pulse.boundsPs.passPs)
          && pulse.boundsPs.failPs > 0 && pulse.boundsPs.passPs > pulse.boundsPs.failPs
          && pulse.boundsPs.passPs - pulse.boundsPs.failPs <= 20
          && isDeepStrictEqual(measurement.asyncState,{source:pulseBinding,boundsPs:pulse.boundsPs}),
          'DFF async state boundary differs from the measured proof');
        for (const side of ['selected','direct','independent']) {
          const revised = pulse.views[side];
          const parent = proof.views[side];
          check(object(revised) && object(parent) && isDeepStrictEqual(revised.source,parent.liberty)
            && isDeepStrictEqual(revised.dataPs,parent.picoseconds), 'Async state uses different data timing');
        }
        finalViews = pulse.views;
      }
      let updated: Record<string,string> | undefined;
      if (revisedState) {
        const frozen = await boundRecord(request);
        check(isDeepStrictEqual(frozen.clockStateEvidence,expected.clockStateEvidence)
          && isDeepStrictEqual(frozen.releaseStateEvidence,expected.releaseStateEvidence),'Bound state request differs');
        updated = await updatedStateViews(finalViews,frozen,measurement,manifest.measurementSources);
      }
      for (const [side, digest] of Object.entries({selected:sha(libertyBytes), direct:hashes.directLiberty, independent:hashes.independentLiberty})) {
        const view = finalViews[side];
        check(updated ? updated[side]===digest : object(view) && object(view.liberty) && view.liberty.sha256 === digest, 'DFF state-data Liberty differs from measured view');
      }
    }
    if(measurement.selectedEventPower!==undefined){
      const [selected,direct]=await Promise.all([
        candidateLibertyProjection({path:path.join(root,'candidate.lib'),sha256:sha(libertyBytes)}),
        candidateLibertyProjection({path:path.join(root,'paired','direct.lib'),sha256:hashes.directLiberty!}),
      ]);
      check(Object.hasOwn(selected.cells,expected.master) && selected.cells[expected.master]===direct.cells[expected.master],
        'Selected DFF Liberty cell differs from its full event-power view');
    }
    verifyDffQuietComparison(manifest,comparison,measurement,expected.selectedQuietEvidence,expected.function);
    verifyDffPowerComparison(manifest,comparison,hashes,expected.requestSha256,expected.master,expected.function,
      expected.fullEventLoadEvidence,sha(libertyBytes));
  }
  const declared: DffDeclaredResult = {
    schemaVersion: 'acg.dff-char-result.v1',
    declared: true,
    ...(paired ? {pairedViews:true as const} : {}),
    accepted: true,
    code: 'PASS',
    kind: 'declared-sequential-characterization',
    cellName: expected.master,
    master: expected.master,
    function: expected.function,
    charCategory: 'sequential',
    producer: { path: producer.path, sha256: expected.producerSha256 },
    request: { path: path.join(workspace, 'input/dff-request.json'), sha256: expected.requestSha256 },
    records: result.records as number,
    liberty: { path: path.join(root, 'candidate.lib'), sha256: sha(libertyBytes) },
    manifest: { path: manifestPath, sha256: sha(manifestBytes) },
    measurement: measurement as Record<string, unknown>,
    asyncControl: result.asyncControl as unknown,
    conditions: result.conditions as unknown,
    limitations,
  };
  await fs.writeFile(path.join(root, 'declared-result.json'), JSON.stringify(declared, null, 2) + '\n',
    { flag: 'wx', mode: 0o600 });
  return declared;
}
