import {createHash,randomUUID} from 'node:crypto';
import * as fs from 'node:fs/promises';
import path from 'node:path';
import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import type {AcgCellgenVariables} from '../../../shared/contracts/acgCellgen.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {canonical} from './pairedReports.ts';
import {validateIdentity} from './contracts.ts';
import {candidateBaselineMasters} from './candidateAssembly.ts';
import {assembleCandidateGds} from './candidateGdsAssembly.ts';
import {buildCandidatePlan,loadCandidatePlan} from './candidatePlanBuilder.ts';
import {loadCandidateConfiguration,type CandidateQualificationConfiguration} from './candidateConfig.ts';
import {loadPairedIbexPlan,verifyPairedAsset} from './pairedPlan.ts';
import {loadStagedSubmissionPlan} from './stagedSubmissionPlan.ts';
import type {assembleResearchLibrary} from './researchLibraryAssembly.ts';
import type {CandidateWorkflowInputs} from './candidateWorkflowInputs.ts';
export interface ResearchLibraryBootstrapInput {
 prototype:AcgPairFile;qualification:AcgPairFile;referenceGds:AcgPairFile[];
 assembly:Awaited<ReturnType<typeof assembleResearchLibrary>>;
 expectedVariables:AcgCellgenVariables;expectedSite:string;nativeProfiles:Record<string,AcgPairFile>;
 templateId:string;label:string;gds:{python:AcgPairFile;sources:AcgPairFile[];timeoutMs:number};
 outputParent:string;outputName:string;ownsFence?:()=>boolean;
}
const sha=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
const check=(v:unknown,m:string)=>{if(!v)throw Error(m);};
/** Server-only assembly handoff. No qualification, admission, dispatch, or HTTP paths. */
export async function buildResearchLibraryBootstrap(input:ResearchLibraryBootstrapInput,signal?:AbortSignal){
 const active=()=>{check(!signal?.aborted,'bootstrap cancelled');check(!input.ownsFence||input.ownsFence(),'bootstrap fence lost');};
 active();check(/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(input.outputName),'invalid bootstrap output name');
 const parent=await fs.realpath(input.outputParent),st=await fs.stat(parent);
 check(parent===path.resolve(input.outputParent)&&st.isDirectory()&&(st.mode&0o077)===0,'bootstrap output must be canonical and private');
 const root=path.join(parent,input.outputName);await fs.mkdir(root,{mode:0o700}).catch((e:any)=>{if(e.code!=='EEXIST')throw e;});
 check(await fs.realpath(root)===root&&((await fs.stat(root)).mode&0o077)===0,'invalid bootstrap directory');
 const closure:AcgPairFile[]=[];
 const read=async(r:AcgPairFile)=>{const b=await verifiedFile(r);closure.push(r);return b;};
 const parse=async(r:AcgPairFile)=>JSON.parse((await read(r)).toString('utf8'));
 const assembly=await parse(input.assembly.manifest);
 check(assembly.schemaVersion==='acg.research-library-assembly.v1'&&assembly.status==='constructed'&&assembly.eligible===false,'constructed research assembly required');
 for(const k of ['liberty','lef','masterList','commonGds'] as const)check(canonical(assembly.outputs[k])===canonical(input.assembly[k]),'assembly output binding differs');
 const selection=assembly.selection as CandidateWorkflowInputs;
 check(selection?.schemaVersion==='acg.candidate-workflow-inputs.v1'&&selection.cells?.length>0,'assembly selection required');
 check(canonical(selection.variables)===canonical(input.expectedVariables),'assembly frozen vector mismatch');
 for(const cell of selection.cells){validateIdentity(cell.identity);check(cell.identity.profile===selection.profile&&canonical(cell.identity.variables)===canonical(input.expectedVariables),'cell frozen vector mismatch');}
 check(assembly.expectedSite===input.expectedSite,'assembly SITE mismatch');
 const required=[...assembly.requiredMasters].sort();
 check(canonical([...selection.cells.map(c=>c.masterName)].sort())===canonical(required)&&new Set(required).size===required.length,'assembly master coverage differs');
 const visit=async(v:unknown):Promise<void>=>{if(!v||typeof v!=='object')return;if('path' in v&&'sha256' in v){await verifyPairedAsset(v as AcgPairFile);closure.push(v as AcgPairFile);return;}for(const x of Object.values(v))await visit(x);};
 await visit(assembly);await visit(input.nativeProfiles);
 const prototype=await parse(input.prototype),qualification=await parse(input.qualification) as CandidateQualificationConfiguration;
 check(prototype.schemaVersion==='acg.research-library-prototype.v1'&&prototype.qualification&&prototype.execution,'invalid research prototype');
 check(canonical(prototype.qualification.reference)===canonical(prototype.execution.reference),'prototype reference differs');
 for(const k of ['sdc','toolchain','activity'])check(canonical(prototype.qualification.common[k])===canonical(prototype.execution.common[k]),'prototype common differs');
 await visit(prototype);await visit(qualification);
 check(input.referenceGds.length>0,'official reference GDS required');
 const officialMasters=await candidateBaselineMasters(prototype.qualification.reference);
 check(!required.some(n=>officialMasters.includes(n)),'research master conflicts with official reference master');
 // Reference coverage comes from the official Liberty/LEF. Extra GDS structures are never substituted for generated candidates.
 const union=await assembleCandidateGds({...input.gds,baselineGds:input.referenceGds,
  candidates:selection.cells.map(c=>({master:c.masterName,gds:c.gds})),requiredMasters:[...new Set([...officialMasters,...required])].sort(),
  outputParent:root,outputName:'common-gds',ownsFence:()=>!signal?.aborted&&(!input.ownsFence||input.ownsFence())},signal);
 active();await visit(input.referenceGds);await visit(input.gds);await visit(union);
 const put=async(name:string,value:unknown)=>{
  const b=Buffer.from(canonical(value)+'\n'),r={path:path.join(root,name),sha256:sha(b)},temp=path.join(root,'.'+randomUUID()+'.json');
  try{const f=await fs.open(temp,'wx',0o600);try{await f.writeFile(b);await f.sync();}finally{await f.close();}
   active();try{await fs.link(temp,r.path);}catch(e:any){if(e.code!=='EEXIST')throw e;}
   check((await verifiedFile(r)).equals(b),'bootstrap publication conflict');return r;
  }finally{await fs.unlink(temp).catch(()=>{});}
 };
 const treatment={liberty:input.assembly.liberty,lef:input.assembly.lef};
 const baseQ=await put('template-qualification.json',{schemaVersion:'acg.paired-ibex-plan.v1',
  common:{...prototype.qualification.common,gds:union.commonGds,masterList:input.assembly.masterList},branches:{reference:prototype.qualification.reference,treatment}});
 await loadPairedIbexPlan(baseQ);
 const template=await put('template-staged.json',{schemaVersion:'acg.staged-submission-plan.v1',qualificationPlan:baseQ,
  inputs:{common:{...prototype.execution.common,commonGds:union.commonGds},branches:{reference:prototype.execution.reference,treatment}}});
 await loadStagedSubmissionPlan(template);
 const nativeAccessPolicies=Object.fromEntries(selection.cells.filter(c=>c.nativeAccess).map(c=>[c.masterName,{...c.nativeAccess!,gds:c.gds,lef:c.lef}]));
 const plans=await buildCandidatePlan({template,treatment,commonGds:union.commonGds,masterList:input.assembly.masterList,
  ...(Object.keys(nativeAccessPolicies).length?{nativeAccessPolicies}:{})},root,()=>!signal?.aborted&&(!input.ownsFence||input.ownsFence()));
 const candidateConfig=await put('candidate-config.json',{schemaVersion:'acg.candidate-config.v1',templates:[{
  id:input.templateId,label:input.label,profile:selection.profile,template,baseline:treatment,requiredMasters:required,expectedSite:input.expectedSite,
  nativeProfiles:input.nativeProfiles,qualification,gds:{...input.gds,baselineGds:[input.assembly.commonGds]}}]});
 await loadCandidateConfiguration(candidateConfig);await loadCandidatePlan(plans.manifest);
 for(const r of closure)await verifyPairedAsset(r);active();
 const manifest=await put('bootstrap-manifest.json',{schemaVersion:'acg.research-library-bootstrap.v1',status:'constructed',eligible:false,
  sources:{prototype:input.prototype,qualification:input.qualification,assembly:input.assembly.manifest,referenceGds:input.referenceGds,expectedVariables:input.expectedVariables,expectedSite:input.expectedSite,nativeProfiles:input.nativeProfiles},
  selection,commonGds:union.commonGds,gdsManifest:union.manifest,candidateManifest:plans.manifest,candidateConfig,
  qualificationPlan:plans.qualificationPlan,stagedPlan:plans.stagedPlan});
 await loadCandidateConfiguration(candidateConfig);await loadCandidatePlan(plans.manifest);for(const r of closure)await verifyPairedAsset(r);active();
 const d=await fs.open(root,'r');try{await d.sync();}finally{await d.close();}
 return {status:'constructed' as const,eligible:false as const,manifest,candidateConfig,qualificationPlan:plans.qualificationPlan,stagedPlan:plans.stagedPlan};
}
