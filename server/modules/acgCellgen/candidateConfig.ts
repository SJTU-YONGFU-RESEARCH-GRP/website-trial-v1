import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import type {AcgCandidateOptions} from '../../../shared/contracts/acgCandidates.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {canonical} from './pairedReports.ts';
import {candidateBaselineMasters} from './candidateAssembly.ts';
import {loadStagedSubmissionPlan} from './stagedSubmissionPlan.ts';
import {verifyWorkflowCharacterizationAuthority,type WorkflowCharacterizationAuthority} from './candidateCharacterizationRegistry.ts';
import {verifyWorkflowGeometryAuthority,type WorkflowGeometryAuthority} from './candidateGeometryRegistry.ts';
export interface CandidateQualificationConfiguration {
 python:AcgPairFile;sources:AcgPairFile[];
 policies:{technologyLef:AcgPairFile;rolePolicy:AcgPairFile;flowPolicy:AcgPairFile};
 scope:AcgPairFile;evidence:AcgPairFile|null;physicalRegistry:AcgPairFile|null;characterizationRegistry?:AcgPairFile|null;workflowCharacterization?:WorkflowCharacterizationAuthority;geometryRegistry?:AcgPairFile|null;workflowGeometry?:WorkflowGeometryAuthority;sitePdnRuntime?:AcgPairFile;referenceSiteUsePolicy?:AcgPairFile;sitePdnSources?:{scoped:AcgPairFile;geometry:AcgPairFile;common:AcgPairFile};
}
export interface CandidateTemplate {
 id:string;label:string;profile:'sky130-legacy'|'gf180-strict';template:AcgPairFile;
 baseline:{liberty:AcgPairFile;lef:AcgPairFile};requiredMasters:string[];expectedSite:string;
 nativeProfiles:Record<string,AcgPairFile>;
 qualification?:CandidateQualificationConfiguration;
 supportPackage?:{assembly:AcgPairFile;plan:AcgPairFile};

 gds:null|{python:AcgPairFile;sources:AcgPairFile[];baselineGds:AcgPairFile[];timeoutMs:number};
}
class CandidateBaselineConfigurationError extends Error {}
const interactionCoordinates=['h7-v095','h7-v105','h9-v095','h9-v105'] as const;
export interface CandidateInteractionGroup {
 id:string;label:string;templates:Record<(typeof interactionCoordinates)[number],string>;
}
export interface CandidateConfiguration {schemaVersion:'acg.candidate-config.v1';templates:CandidateTemplate[];interactionGroups?:CandidateInteractionGroup[];}
const object=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
const exact=(v:unknown,keys:readonly string[])=>object(v)&&Object.keys(v).length===keys.length&&keys.every(key=>Object.hasOwn(v,key));
export function candidateConfigurationRef():AcgPairFile|null {
 const p=process.env.EDA_ACG_CANDIDATE_CONFIG_PATH,h=process.env.EDA_ACG_CANDIDATE_CONFIG_SHA256;
 return p&&h?{path:p,sha256:h}:null;
}
export async function loadCandidateConfiguration(ref:AcgPairFile):Promise<CandidateConfiguration>{
 const value:unknown=JSON.parse((await verifiedFile(ref)).toString('utf8'));
 if(!object(value)||!exact(value,['schemaVersion','templates',...('interactionGroups' in value?['interactionGroups']:[])])||value.schemaVersion!=='acg.candidate-config.v1'||!Array.isArray(value.templates)||!value.templates.length||value.templates.length>32)throw Error('Invalid candidate configuration');
 const ids=new Set<string>();
 for(const raw of value.templates){
  if(!exact(raw,['id','label','profile','template','baseline','requiredMasters','expectedSite','nativeProfiles','gds',...(object(raw)&&'supportPackage' in raw?['supportPackage']:[]),...(object(raw)&&'qualification' in raw?['qualification']:[])])||!object(raw)||typeof raw.id!=='string'||!/^[A-Za-z0-9_-]{1,64}$/.test(raw.id)||ids.has(raw.id)||typeof raw.label!=='string'||raw.label.length>120||!['sky130-legacy','gf180-strict'].includes(String(raw.profile))||!exact(raw.baseline,['liberty','lef'])||!object(raw.baseline)||!object(raw.nativeProfiles)||typeof raw.expectedSite!=='string'||!raw.expectedSite||!Array.isArray(raw.requiredMasters)||!raw.requiredMasters.length||raw.requiredMasters.some(x=>typeof x!=='string'||!x)||new Set(raw.requiredMasters).size!==raw.requiredMasters.length)throw Error('Invalid candidate template');
  if(raw.supportPackage!==undefined){
   if(!object(raw.supportPackage)||!exact(raw.supportPackage,['assembly','plan']))throw Error('Invalid candidate support package');
   for(const asset of Object.values(raw.supportPackage))await verifiedFile(asset as AcgPairFile);
  }
  ids.add(raw.id);
  const staged=await loadStagedSubmissionPlan(raw.template as AcgPairFile);
  if(canonical(staged.inputs.branches.treatment)!==canonical(raw.baseline))throw Error('Candidate baseline must match template treatment');
  for(const asset of [raw.baseline.liberty,raw.baseline.lef,...Object.values(raw.nativeProfiles)])await verifiedFile(asset as AcgPairFile);
  // Fail before generation is queued when a baseline cannot use the configured research site.
  try { await candidateBaselineMasters(raw.baseline as {liberty:AcgPairFile;lef:AcgPairFile},raw.expectedSite); }
  catch(cause) { throw new CandidateBaselineConfigurationError('Baseline library structure or placement site does not match the template.',{cause}); }
  for(const [hash,asset] of Object.entries(raw.nativeProfiles))if(!/^[a-f0-9]{64}$/.test(hash)||hash!==(asset as AcgPairFile).sha256)throw Error('Invalid native profile binding');
  if(raw.qualification!==undefined){
   const q=raw.qualification;
   if(!exact(q,['python','sources','policies','scope','evidence','physicalRegistry',...(object(q)&&'characterizationRegistry' in q?['characterizationRegistry']:[]),...(object(q)&&'workflowCharacterization' in q?['workflowCharacterization']:[]),...(object(q)&&'geometryRegistry' in q?['geometryRegistry']:[]),...(object(q)&&'workflowGeometry' in q?['workflowGeometry']:[]),...(object(q)&&'sitePdnRuntime' in q?['sitePdnRuntime']:[]),...(object(q)&&'referenceSiteUsePolicy' in q?['referenceSiteUsePolicy']:[]),...(object(q)&&'sitePdnSources' in q?['sitePdnSources']:[])])||!object(q)||!Array.isArray(q.sources)||q.sources.length!==5||!exact(q.policies,['technologyLef','rolePolicy','flowPolicy'])||!object(q.policies))throw Error('Invalid candidate qualification configuration');
   if(q.referenceSiteUsePolicy!==undefined){
    if(!q.sitePdnRuntime)throw Error('Official use policy requires SITE/PG runtime');
    await verifiedFile(q.referenceSiteUsePolicy as AcgPairFile);
   }
   if(q.sitePdnRuntime&&!exact(q.sitePdnSources,['scoped','geometry','common']))throw Error('SITE/PG fixed parser sources required');
   if(q.sitePdnSources!==undefined){if(!exact(q.sitePdnSources,['scoped','geometry','common']))throw Error('Invalid SITE/PG parser authority');for(const [key,name] of [['scoped','research_site_pdn_scoped_v1.py'],['geometry','research_site_pdn_geometry_v1.py'],['common','common_site_pdn.py']] as const){const source=(q.sitePdnSources as Record<string,AcgPairFile>)[key]!;if(source.path!=='/home/duhaochen/website-trial-v1/scripts/acg_cellgen/'+name)throw Error('SITE/PG parser source is not installed');await verifiedFile(source);}}
   for(const asset of [q.python,...q.sources,...Object.values(q.policies),q.scope,...(q.evidence?[q.evidence]:[]),...(q.physicalRegistry?[q.physicalRegistry]:[]),...(q.characterizationRegistry?[q.characterizationRegistry]:[]),...(q.geometryRegistry?[q.geometryRegistry]:[]),...(q.sitePdnRuntime?[q.sitePdnRuntime]:[])])await verifiedFile(asset as AcgPairFile,64*1024*1024);
  }
  if(object(raw.qualification)&&raw.qualification.workflowCharacterization!==undefined)await verifyWorkflowCharacterizationAuthority(raw.qualification.workflowCharacterization as WorkflowCharacterizationAuthority);
  if(object(raw.qualification)&&raw.qualification.workflowGeometry!==undefined)await verifyWorkflowGeometryAuthority(raw.qualification.workflowGeometry as WorkflowGeometryAuthority);
  if(raw.gds!==null){
   if(!exact(raw.gds,['python','sources','baselineGds','timeoutMs'])||!object(raw.gds)||!Array.isArray(raw.gds.sources)||!raw.gds.sources.length||!Array.isArray(raw.gds.baselineGds)||!Number.isSafeInteger(raw.gds.timeoutMs)||Number(raw.gds.timeoutMs)<1000||Number(raw.gds.timeoutMs)>120000)throw Error('Invalid candidate GDS configuration');
   for(const asset of [raw.gds.python,...raw.gds.sources,...raw.gds.baselineGds])await verifiedFile(asset as AcgPairFile);
  }
 }
 if(value.interactionGroups!==undefined){
  if(!Array.isArray(value.interactionGroups))throw Error('Invalid candidate interaction groups');
  const groupIds=new Set<string>();
  for(const group of value.interactionGroups){
   if(!object(group)||!exact(group,['id','label','templates'])||typeof group.id!=='string'||!/^[A-Za-z0-9_-]{1,64}$/.test(group.id)||groupIds.has(group.id)||typeof group.label!=='string'||!group.label.trim()||group.label.length>120||!object(group.templates)||!exact(group.templates,interactionCoordinates)||Object.values(group.templates).some(id=>typeof id!=='string'||!ids.has(id)))throw Error('Invalid candidate interaction group or template mapping');
   groupIds.add(group.id);
  }
 }
 await verifiedFile(ref);return value as unknown as CandidateConfiguration;
}
async function baselineCandidateOptions(ref:AcgPairFile|null):Promise<AcgCandidateOptions>{
 if(!ref)return {available:false,reason:'An administrator must configure a hash-bound candidate template.',templates:[]};
 try {
  const c=await loadCandidateConfiguration(ref);
  return {available:true,reason:null,templates:c.templates.map(t=>({id:t.id,label:t.label,profile:t.profile,gdsAssemblyConfigured:t.gds!==null})),...(c.interactionGroups?{interactionGroups:c.interactionGroups.map(({id,label})=>({id,label}))}:{})};
 }
 catch(error){return {available:false,reason:error instanceof CandidateBaselineConfigurationError?'The baseline library cannot use this template’s placement site or library structure. Configure compatible Liberty and LEF files before submitting generation.':'Administrator candidate configuration is invalid or changed; ask an administrator to refresh its verified references.',templates:[]};}
}

/** Research groups are administrator-pinned and appear in the existing matrix selector. */
export async function candidateOptions(ref:AcgPairFile|null):Promise<AcgCandidateOptions>{
 const result=await baselineCandidateOptions(ref);
 const {researchLibraryRecipeRef,loadResearchLibraryRecipe}=await import('./researchLibraryRecipe.ts');
 const recipeRef=researchLibraryRecipeRef();if(!recipeRef)return result;
 try {
  const recipe=await loadResearchLibraryRecipe(recipeRef);
  const {candidateStagedConfigurationRef}=await import('./candidatePairedRoutes.ts');
  const staged=candidateStagedConfigurationRef();
  if(!staged||staged.path!==recipe.stagedConfig.path||staged.sha256!==recipe.stagedConfig.sha256)return result;
  const old=result.interactionGroups??[],ids=new Set(old.map(g=>g.id));
  if(recipe.groups.some(g=>ids.has(g.id)))return result;
  const {experimentalCatalogRef}=await import('./experimentalBootstrap.ts');
  const {loadAcgExperimentalCatalog}=await import('./experimentalCatalog.ts');
  const {researchLibraryPreflight}=await import('./researchLibraryPreflight.ts');
  const catalogRef=experimentalCatalogRef();
  let catalog:Awaited<ReturnType<typeof loadAcgExperimentalCatalog>>|null=null;
  try {if(catalogRef)catalog=await loadAcgExperimentalCatalog(catalogRef,'/usr/bin/podman');}catch{/* No configured catalog: readiness is unknown. */}
  const groups=await Promise.all(recipe.groups.map(async group=>({id:group.id,label:group.label,...(catalog?{readiness:await researchLibraryPreflight(group,catalog,{arrangement:'fold',count:1,phase:0})}:{})})));
  return {...result,interactionGroups:[...old,...groups]};
 }catch{return result;}
}
