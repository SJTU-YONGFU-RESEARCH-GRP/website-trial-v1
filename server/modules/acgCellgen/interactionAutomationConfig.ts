import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import {loadCandidateConfiguration} from './candidateConfig.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import type {InteractionSnapshot} from './interactionSubmissionRepository.ts';
import {canonical} from './pairedReports.ts';
import {loadStagedSubmissionPlan} from './stagedSubmissionPlan.ts';

const object=(value:unknown):value is Record<string,unknown>=>!!value&&typeof value==='object'&&!Array.isArray(value);
const exact=(value:unknown,keys:readonly string[]):value is Record<string,unknown>=>
 object(value)&&Object.keys(value).length===keys.length&&keys.every(key=>Object.hasOwn(value,key));
const maxStagedConfigurationBytes=1024*1024;
const stagedKeys=['schemaVersion','metadata','dispatch','runRoot','resourcePool'];

/** Read and compare only administrator-pinned configuration. Workers still verify each execution handoff. */
export async function loadInteractionAutomation(
 groupId:string,
 candidateConfigRef:AcgPairFile|null,
 stagedConfigRef:AcgPairFile|null,
 points?:InteractionSnapshot['points'],
):Promise<NonNullable<InteractionSnapshot['automation']>> {
 if(!candidateConfigRef||!stagedConfigRef)throw Error('Ask an administrator to configure candidate templates and the v3 staged worker for automatic interaction.');
 const configuration=await loadCandidateConfiguration(candidateConfigRef).catch(cause=>{
  throw new Error('Ask an administrator to refresh the verified candidate interaction configuration.',{cause});
 });
 const group=configuration.interactionGroups?.find(entry=>entry.id===groupId);
 if(!group)throw Error('Ask an administrator to configure the selected interaction group.');
 const staged:unknown=await verifiedFile(stagedConfigRef,maxStagedConfigurationBytes)
  .then(bytes=>JSON.parse(bytes.toString('utf8')))
  .catch(cause=>{throw new Error('Ask an administrator to refresh the verified v3 staged worker configuration.',{cause});});
 if(!exact(staged,stagedKeys)||staged.schemaVersion!=='acg.staged-worker-config.v3')
  throw Error('Ask an administrator to configure the v3 staged worker for automatic interaction.');

 if(points&&(points.length!==4||new Set(points.map(point=>point.coordinate)).size!==4||
   points.some(point=>!Object.hasOwn(group.templates,point.coordinate))))
  throw Error('The interaction requires all four preflight coordinates.');

 let sharedInputs:string|undefined;
 for(const coordinate of Object.keys(group.templates) as Array<keyof typeof group.templates>){
  const template=configuration.templates.find(entry=>entry.id===group.templates[coordinate]);
  if(!template?.gds||!template.qualification)
   throw Error('Ask an administrator to configure GDS assembly and qualification for every interaction template.');
  const point=points?.find(entry=>entry.coordinate===coordinate);
  if(point&&(template.profile!==point.identity.profile||!Object.hasOwn(template.nativeProfiles,point.identity.nativeProfileSha256)))
   throw Error('Ask an administrator to bind each interaction template to its coordinate’s frozen native profile.');
  const plan=await loadStagedSubmissionPlan(template.template);
  const scope:unknown=JSON.parse((await verifiedFile(template.qualification.scope)).toString('utf8'));
  if(!exact(scope,['condition','placement'])||!object(scope.condition)||!object(scope.placement))
   throw Error('Ask an administrator to configure the interaction qualification condition and placement.');
  const signature=canonical({
   common:plan.inputs.common,reference:plan.inputs.branches.reference,condition:scope.condition,placement:scope.placement,
  });
  if(sharedInputs!==undefined&&signature!==sharedInputs)
   throw Error('Ask an administrator to align common staged inputs, reference libraries, condition and placement across the interaction templates.');
  sharedInputs=signature;
 }
 return {groupId,templates:group.templates,candidateConfigRef,stagedConfigRef};
}
