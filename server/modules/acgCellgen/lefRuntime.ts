import {createHash} from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import type {ModuleAdapterV1} from '../../../shared/contracts/v1.ts';
import type {AcgCellgenIdentity} from '../../../shared/contracts/acgCellgen.ts';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import type {CoreStepExecutionContextV1} from '../../app/process/coreContext.ts';
import {AcgBridgeOutcomeService} from './bridgeOutcome.ts';
import {buildAcgNativePlan,type AcgNativeBindings} from './nativePlan.ts';
import {executeAcgNativeStep} from './nativeExecution.ts';
import {validateIdentity} from './contracts.ts';
const digest=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
/** The SITE is a research declaration; it does not establish abutment or routing compatibility. */
export function createAcgLefRuntime(bindings:AcgNativeBindings,repos:Repositories,storage:StorageService,outcomes:AcgBridgeOutcomeService, authorize:(ownerId:string,jobId:string)=>boolean=(ownerId)=>repos.users.get(ownerId)?.role==='admin'):ModuleAdapterV1{
 const validate:ModuleAdapterV1['validateDraft']=async context=>{try{
  validateIdentity(context.job.parameters.acgCellgenIdentity);const id=context.job.parameters.acgCellgenIdentity;
  if(context.job.parameters.acgDiagnostic!==true || !authorize(context.job.ownerId,context.job.id))throw new Error('Authorized research diagnostic required');
  for(const [name,key] of [['lef-writer.py','lefWriter'],['lef-layer-map.json','lefLayerMap'],['lef-profile.json','lefProfile'],['cell.sp','netlist']] as const)if(context.files.find(f=>f.relativePath===name)?.sha256!==id.sourceHashes[key])throw new Error(`Unbound ${name}`);
  if(!context.files.some(f=>f.relativePath==='cell.gds') || !context.files.some(f=>f.relativePath==='generation.json') || !context.files.some(f=>f.relativePath==='lef-request.json'))throw new Error('Verified generation inputs required');
  return {valid:true,errors:[],warnings:['Research SITE requires separate abutment and routing validation.']};
 }catch(error){return {valid:false,warnings:[],errors:[{type:'validation',code:'ACG_LEF_INVALID',message:error instanceof Error?error.message:'Invalid LEF inputs',stepId:null,retryable:false,details:null}]};}};
 return {moduleId:'acg-lef-writer',async capabilities(){return [];},validate,validateDraft:validate,
  async buildPlan(context){const result=await validate(context);if(!result.valid)throw new Error(result.errors[0].message);const conf=context.job.toolConfigurations.find(t=>t.toolId==='acg-lef-podman');const live=conf && repos.tools.get(conf.id);if(!live || live.executablePath!=='/usr/bin/podman' || live.environmentNames.length!==1 || live.environmentNames[0]!=='XDG_RUNTIME_DIR' || Object.keys(live.environment).length!==1 || live.environment.XDG_RUNTIME_DIR!==bindings.containerStorage.xdgRuntimeDir)throw new Error('LEF container environment differs');return buildAcgNativePlan('lef',context.job.parameters.acgCellgenIdentity as unknown as AcgCellgenIdentity,path.join(context.storageRoot,context.job.workspaceRelativePath),context.job.toolConfigurations,bindings);},
  async executeStep(context){await fs.mkdir(path.join(context.workspacePath,'output/lef'),{recursive:true});return executeAcgNativeStep(context as CoreStepExecutionContextV1,repos,storage,outcomes);},
  async parseResult(context){const identity=context.job.parameters.acgCellgenIdentity;validateIdentity(identity);const read=async(name:string)=>{const file=path.join(context.workspacePath,name);if(await fs.realpath(file)!==file)throw new Error('Unsafe LEF artifact');return await fs.readFile(file);};
   const evidence=JSON.parse((await read('output/lef/evidence.json')).toString('utf8'));const lef=await read('output/lef/cell.lef');
   const mapping:[string,string,string?][]=[['requestSha256','input/lef-request.json'],['gdsSha256','input/cell.gds'],['manifestSha256','input/generation.json'],['netlistSha256','input/cell.sp','netlist'],['layerMapSha256','input/lef-layer-map.json','lefLayerMap'],['writerSha256','input/lef-writer.py','lefWriter'],['lefSha256','output/lef/cell.lef']];
   for(const [key,file,identityKey] of mapping){const actual=digest(await read(file));if(file.startsWith('input/') && context.job.inputManifest.files.find(f=>f.relativePath===file.slice(6))?.sha256!==actual)throw new Error('LEF frozen input changed: '+file);if(evidence[key]!==actual || (identityKey && identity.sourceHashes[identityKey]!==actual))throw new Error('LEF evidence source differs: '+key);}
   if(digest(await read('input/lef-profile.json'))!==identity.sourceHashes.lefProfile)throw new Error('LEF profile changed');
   if(evidence.schemaVersion!=='acg.lef.evidence.v1' || !lef.length)throw new Error('Invalid LEF evidence');
   return {title:'Research LEF diagnostic',summary:{diagnostic:true},data:{diagnostic:true,eligible:false,siteCompatibility:'unverified'},artifactRoles:['lef','lefEvidence'],parserId:'acg-lef-writer',parserVersion:'1'};},
  async publishResult(){},async collectArtifacts(){return [{role:'lef',relativePath:'output/lef/cell.lef',mediaType:'text/plain',required:true,publish:false},{role:'lefEvidence',relativePath:'output/lef/evidence.json',mediaType:'application/json',required:true,publish:false}];}
 };
}
