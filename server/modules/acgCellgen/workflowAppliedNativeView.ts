import {isDeepStrictEqual} from 'node:util';
import type {AcgAppliedNativeParameters,AcgCellgenIdentity} from '../../../shared/contracts/acgCellgen.ts';
import type {DtcoPipelineArtifactRef} from '../../../shared/contracts/dtcoPipeline.ts';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import {sha256,verifiedPipelineArtifact} from '../dtco/preparedModuleJob.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {validateIdentity} from './contracts.ts';
import {AcgWorkflowRepository} from './workflowRepository.ts';
import {parseNativeAccessProfile,deriveNativeAccessConfig,validateNativeAccessSidecar} from './nativeAccess.ts';
import {verifyArrangementReplay} from './arrangementReplay.ts';

/** Inspection never promotes requested controls or a failed parser into observations. */
export async function readWorkflowAppliedNative(repos:Repositories,storage:StorageService,owner:string,id:string):Promise<AcgAppliedNativeParameters|undefined>{
 try {
  const workflows=new AcgWorkflowRepository(repos),workflow=workflows.get(owner,id),stage=workflows.stages(owner,id).find(s=>s.kind==='generate');
  if(!workflow || stage?.status!=='succeeded' || typeof stage.job_id!=='string')return;
  const snapshot=String(workflow.identity_json);if(sha256(snapshot)!==workflow.snapshot_sha256)return;
  const identity:AcgCellgenIdentity=JSON.parse(snapshot).identity;validateIdentity(identity);
  const job=repos.jobs.get(stage.job_id);if(!job || job.ownerId!==owner || job.moduleId!=='acg-cellgen' || job.status!=='succeeded' || !job.resultId || job.workspaceRelativePath!==`jobs/${job.id}`)return;
  const result=repos.results.get(job.moduleId,job.resultId,owner,false);
  if(!result || result.ownerId!==owner || result.lifecycle!=='private' || result.provenance.origin!=='computed' || result.provenance.ownerId!==owner || result.provenance.jobId!==job.id || result.provenance.parserId!=='acg-cellgen' || !isDeepStrictEqual(job.parameters.acgCellgenIdentity,identity))return;
  const initial=JSON.stringify({workflow,stage,job,result}),refs=JSON.parse(String(stage.artifacts_json)) as DtcoPipelineArtifactRef[];
  if(!Array.isArray(refs) || refs.length>32)return;
  const artifacts:Array<{ref:DtcoPipelineArtifactRef;metadata:unknown;bytes:Buffer}>=[];
  const one=async(role:string)=>{
   const found=refs.filter(r=>repos.artifacts.get(r.artifactId)?.role===role);if(found.length!==1)throw Error('Ambiguous generation evidence');
   const ref=found[0]!,a=repos.artifacts.get(ref.artifactId);
   if(!a || a.ownerId!==owner || a.moduleId!==job.moduleId || a.visibility!=='private' || ref.sourceJobId!==job.id || ref.resultId!==job.resultId)throw Error('Foreign generation evidence');
   const bytes=await verifiedPipelineArtifact(repos,storage,owner,ref);artifacts.push({ref,metadata:a,bytes});return {ref,bytes};
  };
  const inputs:Array<{path:string;sha256:string}>=[];
  const read=async(name:string,expected?:string)=>{
   const files=job.inputManifest.files.filter(f=>f.relativePath===name);if(files.length!==1 || (expected && files[0]!.sha256!==expected))throw Error('Unbound generation input');
   const ref={path:await storage.resolveExisting(`${job.workspaceRelativePath}/input/${name}`),sha256:files[0]!.sha256};
   const bytes=await verifiedFile(ref,16*1024*1024);inputs.push(ref);return bytes;
  };
  const manifest=JSON.parse((await one('generation')).bytes.toString('utf8'));
  if(manifest.mode!=='routed' || manifest.schema_version!==1 || typeof manifest.topcell!=='string')return;
  const generation:AcgAppliedNativeParameters['generation']={};
  const unapplied=(result.data as Record<string,unknown>).unappliedControls;
  if(!Array.isArray(unapplied) || unapplied.some(c=>typeof c!=='string' || !['cell_height_tracks','pin_access_count','pin_offset_phase','tx_arrangement','vth0Scale'].includes(c)))return;
  const source=(key:string)=>{const value=identity.sourceHashes[key];if(!/^[a-f0-9]{64}$/.test(value??''))throw Error('Missing generation source binding');return value;};
  if(identity.controls.pin_access_count==='supported' && identity.controls.pin_offset_phase==='supported' && !unapplied.includes('pin_access_count') && !unapplied.includes('pin_offset_phase')){
   const profile=parseNativeAccessProfile(await read('native-access-profile.json',source('nativeAccessProfile')),identity);
   await read('native-access-source',source('nativeAccessSource'));
   const base=await read('generation-config.json',source('generationConfig')),config=await read('generation-access-config.json');
   if(!config.equals(deriveNativeAccessConfig(base,profile)))throw Error('Native access config differs');
   const observed=await one('native-access');validateNativeAccessSidecar(observed.bytes,manifest.topcell,profile);
   const sidecar=JSON.parse(observed.bytes.toString('utf8'));
   generation.pinAccess={count:sidecar.count,phase:sidecar.phase,artifactId:observed.ref.artifactId,sha256:observed.ref.sha256};
  }
  if(identity.controls.tx_arrangement==='supported' && !unapplied.includes('tx_arrangement')){
   await read('arrangement-base.json',source('arrangementBase'));
   const replay=await read('arrangement-replay.json'),observed=await one('arrangement-placement');verifyArrangementReplay(replay,observed.bytes);
   const placement=JSON.parse(observed.bytes.toString('utf8'));
   const order=placement.grid?.rows?.[0]?.nmos?.filter((f:{name:string})=>f.name!=='dummy').map((f:{gate:string})=>f.gate).join('');
   if(placement.cell_name!==identity.cellName || placement.track_num!==9 || placement.tech!=='sky130' || !['AABB','ABAB'].includes(order))throw Error('Unsupported observed arrangement');
   const value=order==='AABB'?'fold':'interdigit';if(value!==identity.variables.tx_arrangement)throw Error('Arrangement control differs');
   generation.arrangement={value,order,artifactId:observed.ref.artifactId,sha256:observed.ref.sha256};
  }
  for(const input of inputs)await verifiedFile(input,16*1024*1024);
  for(const a of artifacts){if(!isDeepStrictEqual(repos.artifacts.get(a.ref.artifactId),a.metadata))return;await verifiedPipelineArtifact(repos,storage,owner,a.ref);}
  if(JSON.stringify({workflow:workflows.get(owner,id),stage:workflows.stages(owner,id).find(s=>s.kind==='generate'),job:repos.jobs.get(job.id),result:repos.results.get(job.moduleId,job.resultId,owner,false)})!==initial)return;
  return Object.keys(generation).length?{generation}:undefined;
 }catch{return undefined;}
}
