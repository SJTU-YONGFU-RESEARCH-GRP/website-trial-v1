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

const hash=(bytes:Buffer)=>createHash('sha256').update(bytes).digest('hex');
/** Diagnostic model transformations are evidence, not proof of technology compatibility. */
export function createAcgModelVariantRuntime(bindings:AcgNativeBindings,repos:Repositories,storage:StorageService,outcomes:AcgBridgeOutcomeService, authorize:(ownerId:string,jobId:string)=>boolean=(ownerId)=>repos.users.get(ownerId)?.role==='admin'):ModuleAdapterV1 {
 const validate:ModuleAdapterV1['validateDraft']=async context=>{
  try {validateIdentity(context.job.parameters.acgCellgenIdentity);const id=context.job.parameters.acgCellgenIdentity;
   if(context.job.parameters.acgDiagnostic!==true || !authorize(context.job.ownerId,context.job.id))throw new Error('Authorized research diagnostic required');
   for(const [name,key] of [['model-inventory.json','modelSourceInventory'],['model-variant.py','modelVariantWriter']] as const)if(context.files.find(f=>f.relativePath===name)?.sha256!==id.sourceHashes[key])throw new Error(`Unbound ${name}`);
   return {valid:true,errors:[],warnings:['Model transformation alone does not prove device compatibility.']};
  }catch(error){return {valid:false,warnings:[],errors:[{type:'validation',code:'ACG_MODEL_INVALID',message:error instanceof Error?error.message:'Invalid model inputs',stepId:null,retryable:false,details:null}]};}
 };
 return {moduleId:'acg-model-variant',async capabilities(){return [];},validate,validateDraft:validate,
  async buildPlan(context){const check=await validate(context);if(!check.valid)throw new Error(check.errors[0].message);return buildAcgNativePlan('model-variant',context.job.parameters.acgCellgenIdentity as unknown as AcgCellgenIdentity,path.join(context.storageRoot,context.job.workspaceRelativePath),context.job.toolConfigurations,bindings);},
  async executeStep(context){return executeAcgNativeStep(context as CoreStepExecutionContextV1,repos,storage,outcomes);},
  async parseResult(context){const identity=context.job.parameters.acgCellgenIdentity;validateIdentity(identity);
   const source=await fs.readFile(path.join(context.workspacePath,'input/model-inventory.json'));const script=await fs.readFile(path.join(context.workspacePath,'input/model-variant.py'));
   if(hash(source)!==identity.sourceHashes.modelSourceInventory || hash(script)!==identity.sourceHashes.modelVariantWriter)throw new Error('Frozen model inputs changed');
   const bytes=await fs.readFile(path.join(context.workspacePath,'output/model-variant/variant-manifest.json'));const manifest=JSON.parse(bytes.toString('utf8'));
   if(manifest.schemaVersion!=='acg.sky130.nfet-vth0-variant.v1' || manifest.sourceInventorySha256!==hash(source) || manifest.writerSha256!==hash(script) || Number(manifest.scale)!==identity.variables.vth0Scale || !Array.isArray(manifest.files) || !manifest.files.length)throw new Error('Model variant provenance differs');
   const original=JSON.parse(source.toString('utf8'));if(!Array.isArray(original.files) || original.files.length!==manifest.files.length)throw new Error('Model inventory differs');const expected=new Map<string,string>(original.files.map((f:{path:string;sha256:string})=>[f.path,f.sha256]));if(expected.size!==original.files.length)throw new Error('Duplicate model source');
   const records=[];for(const item of manifest.files){if(typeof item.path!=='string' || item.path.startsWith('/') || item.path.split('/').some((x:string)=>!x || x==='.' || x==='..') || !/^[a-f0-9]{64}$/.test(item.sha256) || !/^[a-f0-9]{64}$/.test(item.sourceSha256))throw new Error('Invalid model closure');if(expected.get(item.path)!==item.sourceSha256)throw new Error('Model source provenance differs');expected.delete(item.path);const input=path.join(context.workspacePath,'input/model-source',item.path);if(await fs.realpath(input)!==input || hash(await fs.readFile(input))!==item.sourceSha256)throw new Error('Model source changed');const f=path.join(context.workspacePath,'output/model-variant',item.path);if(await fs.realpath(f)!==f || hash(await fs.readFile(f))!==item.sha256)throw new Error('Model closure changed');records.push({path:item.path,sha256:item.sha256,sourceSha256:item.sourceSha256});}
   if(expected.size || hash(Buffer.from(JSON.stringify(records)))!==manifest.closureSha256)throw new Error('Model closure digest differs');
   return {title:'Research model variant diagnostic',summary:{diagnostic:true},data:{diagnostic:true,eligible:false},artifactRoles:['modelVariant'],parserId:'acg-model-variant',parserVersion:'1'};},
  async publishResult(){},async collectArtifacts(context){const manifest=JSON.parse(await fs.readFile(path.join(context.workspacePath,'output/model-variant/variant-manifest.json'),'utf8'));if(!Array.isArray(manifest.files) || !manifest.files.length || manifest.files.length>100)throw new Error('Invalid model artifact inventory');return [{role:'modelVariant',relativePath:'output/model-variant/variant-manifest.json',mediaType:'application/json',required:true,publish:false},...manifest.files.map((f:{path:string})=>{if(typeof f.path!=='string' || f.path.startsWith('/') || f.path.split('/').some(x=>!x || x==='.' || x==='..'))throw new Error('Invalid model artifact path');return {role:'modelFile',relativePath:`output/model-variant/${f.path}`,mediaType:'text/plain',required:true,publish:false};})];}
 };
}
