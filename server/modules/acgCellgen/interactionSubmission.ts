import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import {ApiError} from '../../app/api/errors.ts';
import {candidateAuthorized} from './candidateRepository.ts';
import {candidateConfigurationRef} from './candidateConfig.ts';
import {candidateStagedConfigurationRef} from './candidatePairedRoutes.ts';
import {researchLibraryRecipeRef,loadResearchLibraryRecipe} from './researchLibraryRecipe.ts';
import {loadInteractionAutomation} from './interactionAutomationConfig.ts';
import {cancelInteractionChildren} from './interactionAdvancement.ts';
import type {AcgInteractionSubmissionRequest,AcgInteractionSubmissionView} from '../../../shared/contracts/acgInteractionSubmission.ts';
import {experimentalCatalogRef,experimentalOwnerAllowed} from './experimentalBootstrap.ts';
import {experimentalIdentity,loadAcgExperimentalCatalog} from './experimentalCatalog.ts';
import {researchLibraryPreflight} from './researchLibraryPreflight.ts';
import {AcgWorkflowRepository} from './workflowRepository.ts';
import {InteractionSubmissionRepository,type InteractionSnapshot} from './interactionSubmissionRepository.ts';

export function parseInteractionRequest(body:unknown):AcgInteractionSubmissionRequest {
 if(!body||typeof body!=='object'||Array.isArray(body))throw new Error('Invalid interaction request');
 const b=body as Record<string,unknown>;
 if(!['cellName,idempotencyKey,pinAccessCount,pinOffsetPhase,txArrangement','cellName,groupId,idempotencyKey,pinAccessCount,pinOffsetPhase,txArrangement'].includes(Object.keys(b).sort().join(','))||(b.groupId!==undefined&&(typeof b.groupId!=='string'||!/^[A-Za-z0-9_-]{1,64}$/.test(b.groupId)))||typeof b.idempotencyKey!=='string'||!/^[A-Za-z0-9_-]{16,128}$/.test(b.idempotencyKey)||!['sky130_inverter','sky130_fd_sc_hd__nand2_2'].includes(String(b.cellName))||!['fold','interdigit'].includes(String(b.txArrangement))||![1,2].includes(b.pinAccessCount as number)||![0,1].includes(b.pinOffsetPhase as number))throw new Error('Invalid interaction request');
 return b as unknown as AcgInteractionSubmissionRequest;
}
const required=[['acg-cellgen','acg-cellgen-podman'],['acg-model-variant','acg-model-python'],['acg-lef-writer','acg-lef-podman'],['acg-pv','acg-pv-podman'],['acg-char-bridge','acg-pex-python'],['acg-char-bridge','acg-char-python']] as const;
/** Queue four existing generation workflows. Existing workers own execution and cancellation. */
export class InteractionSubmissionService {
 readonly repository:InteractionSubmissionRepository;
 constructor(readonly repos:Repositories,readonly storage?:StorageService){this.repository=new InteractionSubmissionRepository(repos);}
 authorize(owner:string):void {if(!experimentalOwnerAllowed(this.repos,owner))throw new Error('Experimental authorization required');}
 async reserve(owner:string,input:AcgInteractionSubmissionRequest):Promise<AcgInteractionSubmissionView> {
  const request=parseInteractionRequest(input);this.authorize(owner);
  const check=()=>{this.authorize(owner);if(request.groupId&&!candidateAuthorized(this.repos,owner))throw new ApiError(403,'MODULE_FORBIDDEN','ACG and DTCO access are required');};check();
  if(required.some(([module,tool])=>{const t=this.repos.tools.active(module).find(t=>t.toolId===tool),h=t?this.repos.tools.latestHealth(t.id):null;return !t||h?.status!=='healthy'||h.selfTestPassed!==true;}))throw new Error('Experimental runtime unavailable');
  const ref=experimentalCatalogRef();if(!ref)throw new Error('Experimental catalog unavailable');
  const catalog=await loadAcgExperimentalCatalog(ref,'/usr/bin/podman');check();
  const {idempotencyKey,groupId,...fixed}=request;
  const points:InteractionSnapshot['points']=[];
  // Validate the COMPLETE Cartesian product before creating even the parent request.
  for(const height of [7,9] as const)for(const scale of [.95,1.05] as const){
   if(fixed.cellName!=='sky130_inverter'&&height!==9)throw new Error('Cell does not support both heights');
   const identity=experimentalIdentity(catalog,height,scale,fixed.cellName,fixed.txArrangement,fixed.pinAccessCount,fixed.pinOffsetPhase);
   const entry=fixed.cellName==='sky130_inverter'?catalog.entries.get(height):catalog.arrangementEntry;
   if(!entry)throw new Error('Missing coordinate profile');
   points.push({coordinate:`h${height}-v${scale===.95?'095':'105'}`,height,scale,identity,configSha256:entry.ref.sha256});
  }
  if(groupId&&!this.storage)throw new Error('Interaction storage unavailable');
  let automation:InteractionSnapshot['automation'];
  if(groupId){
   const recipeRef=researchLibraryRecipeRef(),stagedRef=candidateStagedConfigurationRef();
   if(recipeRef){const recipe=await loadResearchLibraryRecipe(recipeRef);check();const group=recipe.groups.find(g=>g.id===groupId);
    if(group){if(!stagedRef||stagedRef.path!==recipe.stagedConfig.path||stagedRef.sha256!==recipe.stagedConfig.sha256)throw new Error('Research staged configuration mismatch');
     const readiness=await researchLibraryPreflight(group,catalog,{arrangement:fixed.txArrangement,count:fixed.pinAccessCount,phase:fixed.pinOffsetPhase});check();
     if(!readiness.ready)throw new ApiError(400,'RESEARCH_RECIPE_UNAVAILABLE',readiness.issues.map(i=>`${i.coordinate} ${i.master}: ${i.message}`).join(' '));
     automation={kind:'research-library-v1',groupId,recipeRef,stagedConfigRef:stagedRef};
    }
   }
   if(!automation)automation=await loadInteractionAutomation(groupId,candidateConfigurationRef(),stagedRef,points);
  }check();
  const parent=this.repository.reserve(owner,idempotencyKey,{fixed,catalogSha256:catalog.catalogSha256,points,...(automation?{automation}:{})});
  this.repository.recover(owner,parent.id);
  const workflows=new AcgWorkflowRepository(this.repos);
  for(const slot of this.repository.slots(owner,parent.id)){
   check();
   if(automation && 'kind' in automation)break;
   const view=this.repository.view(owner,parent.id)!;
   if(['cancelled','failed'].includes(view.status))break;
   if(slot.workflow_id)continue;
   const point=points[slot.ordinal];
   try{workflows.reserve(owner,slot.request_key,point.identity,point.configSha256,catalog.catalogSha256);}
   catch{check();break;} // A later explicit SAME-key request resumes only missing slots.
   this.repository.recover(owner,parent.id);
   if(this.repository.get(owner,parent.id)?.cancel_requested)this.repository.cancel(owner,parent.id);
  }
  check();
  return this.repository.view(owner,parent.id)!;
 }
 read(owner:string,id:string):AcgInteractionSubmissionView|null {this.authorize(owner);return this.repository.view(owner,id);}
 cancel(owner:string,id:string):AcgInteractionSubmissionView|null {
  this.authorize(owner);const parent=this.repository.get(owner,id);if(!parent)return null;
  if(this.repository.snapshot(parent).automation&&!this.storage)throw new Error('Interaction cancellation storage unavailable');
  this.repository.cancel(owner,id);
  if(this.storage)cancelInteractionChildren(this.repos,this.storage,owner,id);
  return this.repository.view(owner,id);
 }
}
