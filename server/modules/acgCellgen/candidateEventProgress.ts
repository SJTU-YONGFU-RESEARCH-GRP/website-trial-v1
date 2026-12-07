import {createHash} from 'node:crypto';
import {readFile} from 'node:fs/promises';
import type {StorageService} from '../../app/storage/storage.ts';
import type {AcgCandidateQualification, AcgLatchPulsePath, AcgLatchPulseWindow} from '../../../shared/contracts/acgCandidates.ts';

export async function withEventProgress(storage:StorageService, row:AcgCandidateQualification, planSha256:string) {
  if(row.status!=='checked') return row;
  const directory = `candidate-preparations/${row.candidateId}/qualification/${row.id}`;
  const allowed = row.checks.find(c=>c.branch==='treatment' && c.capability==='measuredCharacterization')?.cellActions;

  const read = async (name:string) => readFile(await storage.resolveExisting(directory+'/'+name));
  try {
    const manifest = JSON.parse((await read('selected-event-progress.json')).toString());
    if(!manifest || manifest.candidate!==row.candidateId || manifest.check!==row.id || manifest.planSha256!==planSha256 ||
       !Array.isArray(manifest.cells) || manifest.cells.length!==2) return row;
    const progress:NonNullable<AcgCandidateQualification['eventProgress']> = [];
    for(const cell of manifest.cells) {
      if(!cell || typeof cell.master!=='string' || !/^[a-zA-Z_][a-zA-Z0-9_]{0,127}$/.test(cell.master) ||
         (allowed?.length && !allowed.some(action=>action.master===cell.master)) || progress.some(item=>item.master===cell.master) ||
         typeof cell.sha256!=='string' || !/^[a-f0-9]{64}$/.test(cell.sha256)) return row;
      const bytes = await read('selected-event-snapshots/'+cell.sha256+'.json');
      if(createHash('sha256').update(bytes).digest('hex')!==cell.sha256) return row;
      const record = JSON.parse(bytes.toString());
      if(!record || record.master!==cell.master || record.candidate!==row.candidateId ||
         record.check!==row.id || record.planSha256!==planSha256) return row;
      const snapshot = record.measurement;
      if(!snapshot || snapshot.candidate!==row.candidateId) return row;
      const energy = snapshot.selectedEnergyComparison ?? snapshot.eventEnergyComparison ?? snapshot.partialEventEnergyComparison;
      const measured = energy?.withinFivePercent ?? 0;
      const expected = snapshot.checkedEvents ?? snapshot.expected;
      if(expected!==36 || !Number.isInteger(measured) || measured<0 || measured>expected) return row;
      const timing = snapshot.selectedReleaseTiming;
      const item:(typeof progress)[number]={master:cell.master,measured,expected};
      if(timing) {
        const values = timing.selectedSeconds;
        const paired = snapshot.selectedEventReadback;
        if(measured!==expected || paired?.passed!==true || !paired.liberty?.sha256 ||
           timing.liberty?.sha256!==paired.liberty.sha256 || timing.liberty?.path!==paired.liberty.path ||
           !snapshot.request?.sha256 || timing.template?.sha256!==snapshot.request.sha256 ||
           timing.template?.path!==snapshot.request.path || !Number.isFinite(values?.recovery) ||
           !Number.isFinite(values?.removal)) return row;
        item.releaseTimingPs={recovery:values.recovery*1e12,removal:values.removal*1e12};
      }
      const data=snapshot.selectedDataTiming;
      const dataTimingPs:NonNullable<(typeof progress)[number]['dataTimingPs']>={};
      if(data){
        const binding=snapshot.targetQualification;
        const library=energy?.liberty ?? timing?.liberty;
        if(!binding?.sha256 || !snapshot.request?.sha256 ||
           (data.qualification ? data.qualification.sha256!==binding.sha256 || data.qualification.path!==binding.path : !timing) ||
           !/^[a-f0-9]{64}$/.test(data.liberty?.sha256 ?? '') || typeof data.liberty?.path!=='string' ||
           (library && (data.liberty.sha256!==library.sha256 || data.liberty.path!==library.path)) ||
           data.template?.sha256!==snapshot.request.sha256 || data.template?.path!==snapshot.request.path ||
           !data.arcs || !Array.isArray(data.remaining)) return row;
        const names=['setup-rise','setup-fall','hold-rise','hold-fall'] as const;
        if(Object.keys(data.arcs).length+data.remaining.length!==names.length) return row;
        for(const name of names){
          const arc=data.arcs[name];
          if(!arc){if(!data.remaining.includes(name)) return row;continue;}
          if(data.remaining.includes(name) || arc.master!==cell.master || arc.accepted!==true ||
             arc.boundToCandidate!==true || arc.independentlyVerified!==true || !Number.isFinite(arc.publishedPs) ||
             !Array.isArray(arc.extractedFailPassPs) || arc.extractedFailPassPs.length!==2 ||
             !arc.extractedFailPassPs.every(Number.isFinite) ||
             Math.abs(arc.extractedFailPassPs[1]-arc.publishedPs)>=0.001) return row;
          dataTimingPs[name]=arc.publishedPs;
        }
        item.dataTimingPs=dataTimingPs;
      }
      progress.push(item);
    }
    return {...row,eventProgress:progress};
  } catch(error) {
    if(error instanceof SyntaxError || (error as NodeJS.ErrnoException).code==='ENOENT') return row;
    throw error;
  }
}

function pulsePath(value: unknown, requiredPs: number): AcgLatchPulsePath | undefined {
  if (!value || typeof value !== 'object' || !('endpoint' in value) || !('availablePs' in value)) return;
  const {endpoint, availablePs} = value;
  if (typeof availablePs !== 'number' || !Number.isFinite(availablePs) || availablePs < 0) return;
  if (endpoint !== 'held' && endpoint !== 'inconclusive' && endpoint !== 'failed to hold' && endpoint !== 'failed post-state') return;
  if (endpoint !== 'inconclusive' && availablePs < requiredPs) return;
  return {endpoint, availablePs};
}

export async function withLatchPulseProgress(storage:StorageService, row:AcgCandidateQualification, planSha256:string): Promise<AcgCandidateQualification> {
  const check = row.checks.find(item=>item.branch==='treatment' && item.capability==='measuredCharacterization');
  if (row.status !== 'checked' || !check?.cellActions?.length) return row;
  const directory = `candidate-preparations/${row.candidateId}/qualification/${row.id}`;
  const read = async (name:string) => readFile(await storage.resolveExisting(directory+'/'+name));
  try {
    const pointer = JSON.parse((await read('selected-latch-progress.json')).toString());
    if (typeof pointer?.sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(pointer.sha256)) return row;
    const bytes = await read('selected-latch-snapshots/'+pointer.sha256+'.json');
    if (createHash('sha256').update(bytes).digest('hex') !== pointer.sha256) return row;
    const data = JSON.parse(bytes.toString());
    if (data?.candidate !== row.candidateId || data.check !== row.id || data.planSha256 !== planSha256 ||
        !check.cellActions.some(action=>action.master===data.master) ||
        !Array.isArray(data.windows) || !data.windows.length || data.windows.length > 256) return row;
    const windows:AcgLatchPulseWindow[] = [];
    for (const sample of data.windows) {
      if (!sample || !Number.isSafeInteger(sample.widthPs) || sample.widthPs <= (windows.at(-1)?.widthPs ?? 0) ||
          !Number.isFinite(sample.requiredPs) || sample.requiredPs <= 0 ||
          typeof sample.phaseSha256 !== 'string' || !/^[a-f0-9]{64}$/.test(sample.phaseSha256)) return row;
      const direct = pulsePath(sample.direct,sample.requiredPs);
      const independent = pulsePath(sample.independent,sample.requiredPs);
      if (!direct || !independent) return row;
      const stimulus:Pick<AcgLatchPulseWindow,'challengeDelayPs'|'challengeSlewPs'> = {};
      for (const key of ['challengeDelayPs','challengeSlewPs'] as const) {
        if (!(key in sample)) continue;
        if (!Number.isFinite(sample[key]) || sample[key] <= 0) return row;
        stimulus[key] = sample[key];
      }
      windows.push({widthPs:sample.widthPs,requiredPs:sample.requiredPs,direct,independent,...stimulus});
    }
    return {...row,latchPulseProgress:{master:data.master,windows}};
  } catch (error) {
    if (error instanceof SyntaxError || (error as NodeJS.ErrnoException).code==='ENOENT') return row;
    throw error;
  }
}

export async function withClockObservationGaps(storage:StorageService, row:AcgCandidateQualification, resultJson:string|null):Promise<AcgCandidateQualification> {
  const cells=row.checks.find(c=>c.branch==='treatment' && c.capability==='measuredCharacterization')?.cellActions;
  if(row.status!=='checked' || !resultJson || !cells?.length) return row;
  try {
    const result=JSON.parse(resultJson);
    const binding=result?.verificationRef;
    const plan=result?.qualificationPlanRef?.sha256;
    if(typeof plan!=='string' || !/^[a-f0-9]{64}$/.test(plan) || typeof binding?.sha256!=='string' || !/^[a-f0-9]{64}$/.test(binding.sha256)) return row;
    const file=await storage.resolveExisting(`candidate-preparations/${row.candidateId}/qualification/${row.id}/verification-${binding.sha256}.json`);
    if(file!==binding.path) return row;
    const bytes=await readFile(file);
    if(createHash('sha256').update(bytes).digest('hex')!==binding.sha256) return row;
    const verification=JSON.parse(bytes.toString());
    if(verification?.schemaVersion!=='acg.paired-research-verification.v1' || verification.planSha256!==plan || !Array.isArray(verification.checks)) return row;
    const checks=verification.checks.filter((c:{branch:string;capability:string})=>c?.branch==='treatment' && c.capability==='measuredCharacterization');
    if(checks.length!==1 || !Array.isArray(checks[0].verifiedDffEventTables)) return row;
    const gaps:NonNullable<AcgCandidateQualification['dffClockObservationGaps']>=[];
    for(const cell of checks[0].verifiedDffEventTables){
      if(!cells.some(action=>action.master===cell?.master)) continue;
      for(const level of ['low','high'] as const){
        const width=cell.clockPulseWidths?.[level];
        const window=width?.observationWindow;
        if(!Array.isArray(window?.tooShort) || !window.tooShort.length) continue;
        if(!Array.isArray(width.failPassPs) || width.failPassPs.length!==2) return row;
        const [failedPs,passedPs]=width.failPassPs;
        if(![failedPs,passedPs,window.minimumWindowPs].every(n=>Number.isFinite(n)&&n>0) ||
           failedPs>=passedPs || window.metric!==`pulse_C_${level}` ||
           !window.tooShort.every((key:unknown)=>key==='failPs'||key==='passPs') ||
           gaps.some(item=>item.master===cell.master && item.level===level)) return row;
        gaps.push({master:cell.master,level,failedPs,passedPs,requiredPs:window.minimumWindowPs});
      }
    }
    return gaps.length?{...row,dffClockObservationGaps:gaps}:row;
  } catch(error) {
    if(error instanceof SyntaxError || (error as NodeJS.ErrnoException).code==='ENOENT') return row;
    throw error;
  }
}
