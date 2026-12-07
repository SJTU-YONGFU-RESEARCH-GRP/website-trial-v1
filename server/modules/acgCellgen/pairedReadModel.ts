import {scientificInputs} from '../../../shared/contracts/acgPairedIbex.ts';
import {STAGED_STEPS} from './stagedJournal.ts';
import {readStagedFinal} from './stagedFinalReadModel.ts';
import fs from 'node:fs/promises';
import { constants } from 'node:fs';
import { PAIRED_ARTIFACT_MAX_BYTES } from './pairedArtifactLimits.ts';
import {validatePairedLock,pairedComparison,validatePairedComparison} from './pairedReports.ts';
import { createHash } from 'node:crypto';
import type { Repositories } from '../../app/db/repositories.ts';
import type { StorageService } from '../../app/storage/storage.ts';
import type { AcgPairedIbexPlan, AcgPairedReadBranch, AcgPairedReadRun, AcgPairedStageEvent } from '../../../shared/contracts/acgPairedIbex.ts';
import { boundedPairedOutput } from './pairedNativeRuntime.ts';
import { parsePairedTimingReport } from './pairedTiming.ts';
import { validatePairedNativeEvidence } from './pairedRepository.ts';
import { pairedOperatingMode } from './pairedOperatingMode.ts';
type Row = Record<string, unknown>;
const obj = (v: unknown): Record<string, unknown> => {
    if (!v || typeof v !== 'object' || Array.isArray(v)) throw Error('Invalid paired record');
    return v as Record<string, unknown>;
};
const parse = (v: unknown) => JSON.parse(String(v)) as unknown;
const sha = (v: Buffer) => createHash('sha256').update(v).digest('hex');
/** Stream physical evidence with a fixed buffer; recorded sizes never determine allocation. */
async function verifyPhysicalArtifact(file: string, size: number, expected: string): Promise<void> {
    if (!Number.isSafeInteger(size) || size < 1 || size > PAIRED_ARTIFACT_MAX_BYTES || await fs.realpath(file) !== file) throw Error('Invalid physical evidence');
    const handle = await fs.open(file, constants.O_RDONLY | constants.O_NOFOLLOW);
    try {
        const before = await handle.stat();
        if (!before.isFile() || before.size !== size) throw Error('Physical evidence size changed');
        const hash = createHash('sha256'), buffer = Buffer.alloc(65536);
        let offset = 0;
        while (offset < size) {
            const { bytesRead } = await handle.read(buffer, 0, Math.min(buffer.length, size - offset), offset);
            if (!bytesRead) throw Error('Physical evidence truncated');
            hash.update(buffer.subarray(0, bytesRead)); offset += bytesRead;
        }
        const overflow = await handle.read(buffer, 0, 1, offset), after = await handle.stat();
        if (overflow.bytesRead || after.size !== before.size || after.mtimeMs !== before.mtimeMs || after.ctimeMs !== before.ctimeMs || hash.digest('hex') !== expected) throw Error('Physical evidence changed');
    } finally { await handle.close(); }
}
function stagedEvents(repos:Repositories, owner:string, id:string):{events?:AcgPairedStageEvent[]} {
    const entry=repos.database.sqlite.prepare('SELECT controller_job_id FROM acg_paired_staged_enrollments WHERE run_id=?').get(id) as Row|undefined;
    const job=entry && repos.jobs.get(String(entry.controller_job_id));
    if(!job || job.ownerId!==owner || job.moduleId!=='acg-paired-ibex' || job.capabilityVersion!=='staged-controller.v1')return {};
    const events:AcgPairedStageEvent[]=[];
    for(const {at,payload} of repos.jobs.events(job.id)){
        if(payload?.runId!==id)continue;
        const {stage,outcome}=payload;
        if(!STAGED_STEPS.some(step=>step===stage)||typeof stage!=='string')continue;
        if(outcome==='final-registry-unavailable'||outcome==='final-evidence-unavailable'||outcome==='prepare-failed'||outcome==='started'||outcome==='verified'||outcome==='cancelled'||outcome==='dispatch-failed'||outcome==='verification-failed'){
            const raw=payload.missingInputs;
            const missingInputs=outcome==='final-evidence-unavailable'&&Array.isArray(raw)?scientificInputs.filter(role=>raw.includes(role)):[];
            events.push({stage,at,outcome,...(missingInputs.length?{missingInputs}:{})});
        }
    }
    return events.length?{events}:{};
}
/** No filesystem paths or raw failure diagnostics are returned. */
export async function readPairedRun(repos: Repositories, storage: StorageService | undefined, owner: string, id: string): Promise<AcgPairedReadRun | null> {
    const run = repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_runs WHERE id=? AND owner_id=?').get(id, owner) as Row | undefined;
    if (!run)
        return null;
    const stagedFinal = await readStagedFinal(repos,storage,owner,id);
    if(stagedFinal) {
        // The staged reader has completed every filesystem await and its synchronous owner/source fence.
        if(JSON.stringify(repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_runs WHERE id=? AND owner_id=?').get(id,owner))!==JSON.stringify(run))return null;
        return {id:String(run.id),planSha256:String(run.plan_sha256),status:String(run.status),createdAt:String(run.created_at),finishedAt:run.finished_at?String(run.finished_at):null,branches:stagedFinal,stagedProgress:{...stagedEvents(repos,owner,id),state:'completed',currentStage:'ppa',stages:STAGED_STEPS.map(stage=>({stage,status:'verified'}))}};
    }
    const rows = repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_branches WHERE run_id=? ORDER BY kind').all(id) as Row[];
    const branches: AcgPairedReadBranch[] = [];
    const verified: Array<{
        view: AcgPairedReadBranch;
        kind: string;
        row: string;
        jobId: string;
        job: string;
        resultId: string;
        result: string;
        artifacts: Array<{
            id: string;
            record: string;
        }>;
    }> = [];
    const runSnapshot = JSON.stringify(run);
    const comparisonReports: Array<{view:AcgPairedReadBranch;value:unknown}> = [];
    for (const row of rows) {
        const kind = row.kind as 'reference' | 'treatment';
        if (kind !== 'reference' && kind !== 'treatment')
            continue;
        let errorCode: string | null = null;
        try {
            const e = obj(parse(row.error_json));
            if (typeof e.code === 'string' && /^[A-Z0-9_]{1,80}$/.test(e.code))
                errorCode = e.code;
        }
        catch { }
        const view: AcgPairedReadBranch = { kind, status: String(row.status), errorCode, result: null };
        if (row.status === 'succeeded' && storage)
            try {
                const job = repos.jobs.get(String(row.job_id));
                if (!job || job.ownerId !== owner || job.moduleId !== 'acg-paired-ibex' || job.status !== 'succeeded' || !job.resultId)
                    throw Error('Invalid job');
                const result = repos.results.get(job.moduleId, job.resultId, owner, false);
                if (!result || result.provenance.origin !== 'computed' || result.provenance.jobId !== job.id || result.provenance.parserId !== 'acg-paired-ibex' || result.provenance.parserVersion !== '2')
                    throw Error('Invalid result');
                const refs = parse(row.artifacts_json);
                if (!Array.isArray(refs))
                    throw Error('Invalid artifacts');
                const artifacts: {
                    id: string;
                    role: string;
                    sha256: string;
                    sizeBytes: number;
                    downloadUrl: string;
                }[] = [];
                const hashes: Record<string, string> = {}, read: Record<string, Record<string, unknown> | Buffer> = {};
                const artifactSnapshots: Array<{
                    id: string;
                    record: string;
                }> = [];
                for (const r0 of refs) {
                    const r = obj(r0), a = repos.artifacts.get(String(r.artifactId));
                    if (!a || a.ownerId !== owner || a.jobId !== job.id || a.resultId !== job.resultId || a.id !== r.artifactId || a.relativePath !== r.relativePath || a.sha256 !== r.sha256 || a.sizeBytes !== r.sizeBytes || r.sourceJobId !== job.id || r.resultId !== job.resultId || !result.artifactIds.includes(a.id) || hashes[a.role])
                        throw Error('Invalid artifact binding');
                    artifactSnapshots.push({ id: a.id, record: JSON.stringify(a) });
                    hashes[a.role] = a.sha256;
                    artifacts.push({ id: a.id, role: a.role, sha256: a.sha256, sizeBytes: a.sizeBytes, downloadUrl: `/api/artifacts/${encodeURIComponent(a.id)}/download` });
                    if (['sta', 'provenance', 'route-drc-metrics','scoped-activity-readback','scoped-activity-policy','shared-lock','comparative-ppa'].includes(a.role)) {
                        const file = await storage.resolveExisting(a.relativePath), bytes = await boundedPairedOutput(file);
                        if (bytes.length !== a.sizeBytes || sha(bytes) !== a.sha256)
                            throw Error('Changed evidence');
                        read[a.role] = a.role === 'sta' ? bytes : obj(JSON.parse(bytes.toString('utf8')));
                    }
                }
                for (const role of ['gds', 'def', 'spef', 'sta', 'provenance', 'route-drc-metrics'])
                    if (!hashes[role])
                        throw Error('Missing evidence');
                const metrics = obj(result.data?.metrics), timing = parsePairedTimingReport((read.sta as Buffer).toString('utf8'));
                for (const key of ['wnsNs', 'tnsNs', 'powerW', 'areaUm2', 'irDropV', 'minimumClockPeriodNs', 'maxFrequencyMHz'])
                    if (typeof metrics[key] !== 'number' || !Number.isFinite(metrics[key]))
                        throw Error('Invalid metric');
                if (Number(metrics.areaUm2) <= 0 || Number(metrics.powerW) < 0 || Number(metrics.irDropV) < 0)
                    throw Error('Invalid physical metric');
                if (metrics.minimumClockPeriodNs !== timing.minimumClockPeriodNs || metrics.maxFrequencyMHz !== timing.maxFrequencyMHz)
                    throw Error('Timing mismatch');
                const plan = parse(run.plan_json) as AcgPairedIbexPlan;
                if(read['shared-lock'])validatePairedLock(read['shared-lock'],plan,String(run.plan_sha256));
                const scoped=read['scoped-activity-readback']&&read['scoped-activity-policy']?{readback:obj(read['scoped-activity-readback']),policy:obj(read['scoped-activity-policy'])}:undefined;
                validatePairedNativeEvidence(plan, String(run.plan_sha256), kind, metrics, read['route-drc-metrics'] as Record<string, unknown>, read.provenance as Record<string, unknown>, hashes,scoped);
                const operatingMode=pairedOperatingMode(plan,obj(read.provenance),hashes,scoped);
                const freshRun = repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_runs WHERE id=? AND owner_id=?').get(id, owner) as Row | undefined;
                const freshRow = (repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_branches WHERE run_id=? ORDER BY kind').all(id) as Row[]).find(x => x.kind === kind);
                const freshJob = repos.jobs.get(job.id), freshResult = repos.results.get(job.moduleId, job.resultId, owner, false);
                if (JSON.stringify(freshRun) !== JSON.stringify(run) || JSON.stringify(freshRow) !== JSON.stringify(row) || JSON.stringify(freshJob) !== JSON.stringify(job) || JSON.stringify(freshResult) !== JSON.stringify(result))
                    throw Error('Paired binding changed');
                for (const a of artifactSnapshots)
                    if (JSON.stringify(repos.artifacts.get(a.id)) !== a.record)
                        throw Error('Paired artifact changed');
                verified.push({ view, kind, row: JSON.stringify(row), jobId: job.id, job: JSON.stringify(job), resultId: job.resultId, result: JSON.stringify(result), artifacts: artifactSnapshots });
                if(read['comparative-ppa'])comparisonReports.push({view,value:read['comparative-ppa']});
                const locked = plan.branches[kind];
                view.result = { ...(read['shared-lock']?{sharedLock:{commonSha256:String((read['shared-lock'] as Record<string,unknown>).commonSha256)}}:{}), ...(operatingMode?{operatingMode}:{}), metrics: { wnsNs: Number(metrics.wnsNs), tnsNs: Number(metrics.tnsNs), powerW: Number(metrics.powerW), areaUm2: Number(metrics.areaUm2), irDropV: Number(metrics.irDropV), minimumClockPeriodNs: timing.minimumClockPeriodNs, fmaxMHz: timing.maxFrequencyMHz }, timing: { ...timing, artifactSha256: hashes.sta }, provenance: { planSha256: String(run.plan_sha256), libertySha256: locked.liberty.sha256, lefSha256: locked.lef.sha256, commonGdsSha256: plan.common.gds.sha256, sdcSha256: plan.common.sdc.sha256 }, artifacts };
            }
            catch {
                view.errorCode = 'PAIRED_EVIDENCE_UNAVAILABLE';
            }
        branches.push(view);
    }
    // Finish all filesystem awaits before the synchronous full authorization/binding fence.
    for (const snapshot of verified) {
        let physicalChanged = false;
        try {
            for (const snapshotArtifact of snapshot.artifacts) {
                const artifact = repos.artifacts.get(snapshotArtifact.id);
                if (!artifact || JSON.stringify(artifact) !== snapshotArtifact.record) throw Error('Physical binding changed');
                if (['gds', 'def', 'spef'].includes(artifact.role)) await verifyPhysicalArtifact(await storage!.resolveExisting(artifact.relativePath), artifact.sizeBytes, artifact.sha256);
            }
        } catch { physicalChanged = true; }
        if (physicalChanged) { snapshot.view.result = null; snapshot.view.errorCode = 'PAIRED_EVIDENCE_UNAVAILABLE'; }
    }
    const finalRun = repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_runs WHERE id=? AND owner_id=?').get(id, owner);
    if (JSON.stringify(finalRun) !== runSnapshot) return null;
    const finalRows = repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_branches WHERE run_id=? ORDER BY kind').all(id) as Row[];
    for (const snapshot of verified) {
        const changed = JSON.stringify(finalRows.find(x => x.kind === snapshot.kind)) !== snapshot.row || JSON.stringify(repos.jobs.get(snapshot.jobId)) !== snapshot.job || JSON.stringify(repos.results.get('acg-paired-ibex', snapshot.resultId, owner, false)) !== snapshot.result || snapshot.artifacts.some(a => JSON.stringify(repos.artifacts.get(a.id)) !== a.record);
        if (changed) {
            snapshot.view.result = null;
            snapshot.view.errorCode = 'PAIRED_EVIDENCE_UNAVAILABLE';
        }
    }
    for(const report of comparisonReports){try{if(run.status!=='succeeded'||verified.length!==2||verified.some(v=>!v.view.result))throw Error('Incomplete pair');validatePairedComparison(report.value,pairedComparison(String(run.id),parse(run.plan_json) as AcgPairedIbexPlan,String(run.plan_sha256),verified.map(v=>({kind:v.kind as 'reference'|'treatment',jobId:v.jobId,resultId:v.resultId,result:v.view.result!}))));}catch{if(report.view.result)report.view.result.artifacts=report.view.result.artifacts.filter(a=>a.role!=='comparative-ppa');}}
    const staged = repos.database.sqlite.prepare('SELECT state,current_stage FROM acg_paired_staged_runs WHERE run_id=?').get(id) as Row | undefined;
    const stages = staged ? (repos.database.sqlite.prepare('SELECT stage,state FROM acg_paired_staged_attempts WHERE run_id=? ORDER BY created_at,stage').all(id) as Row[]).map(item=>({stage:String(item.stage),status:String(item.state)})) : [];
    return { id: String(run.id), planSha256: String(run.plan_sha256), status: String(run.status), createdAt: String(run.created_at), finishedAt: run.finished_at ? String(run.finished_at) : null, branches, ...(staged ? {stagedProgress:{...stagedEvents(repos,owner,id),state:String(staged.state),currentStage:String(staged.current_stage),stages}} : {}) }; 
}
