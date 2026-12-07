import {createHash,randomUUID} from 'node:crypto';
import type {Repositories} from '../../app/db/repositories.ts';
import type {AcgCellgenIdentity} from '../../../shared/contracts/acgCellgen.ts';
import type {AcgInteractionSubmissionRequest,AcgInteractionSubmissionView} from '../../../shared/contracts/acgInteractionSubmission.ts';
import {AcgWorkflowRepository} from './workflowRepository.ts';
import {CandidateQualificationRepository} from './candidateQualificationRepository.ts';
import {validateIdentity} from './contracts.ts';
import {readInteractionSummary} from './interactionSummary.ts';
export const canonical=(v:unknown):string=>Array.isArray(v)?`[${v.map(canonical).join(',')}]`:v&&typeof v==='object'?`{${Object.keys(v).sort().map(k=>`${JSON.stringify(k)}:${canonical((v as Record<string,unknown>)[k])}`).join(',')}}`:JSON.stringify(v);
export const digest=(v:string)=>createHash('sha256').update(v).digest('hex');
export interface InteractionSnapshot {
 fixed:Omit<AcgInteractionSubmissionRequest,'idempotencyKey'|'groupId'>;
 automation?:{groupId:string;templates:Record<AcgInteractionSubmissionView['children'][number]['coordinate'],string>;candidateConfigRef:{path:string;sha256:string};stagedConfigRef:{path:string;sha256:string}} | {kind:'research-library-v1';groupId:string;recipeRef:{path:string;sha256:string};stagedConfigRef:{path:string;sha256:string}};
 catalogSha256:string;
 points:Array<{coordinate:AcgInteractionSubmissionView['children'][number]['coordinate'];height:7|9;scale:.95|1.05;identity:AcgCellgenIdentity;configSha256:string}>;
}
export interface InteractionSlot {ordinal:number;request_key:string;workflow_id:string|null;candidate_id:string|null;qualification_id:string|null;repeat_first_run_id:string|null;repeat_second_run_id:string|null;phase:string;issues_json:string;result_json:string|null}
export interface Parent {id:string;owner_id:string;request_key:string;snapshot_json:string;snapshot_sha256:string;cancel_requested:number;summary_json?:string|null}
export class InteractionSubmissionRepository {
 constructor(readonly repos:Repositories){}
 get(owner:string,id:string):Parent|null{return this.repos.database.sqlite.prepare('SELECT * FROM acg_interaction_submissions WHERE id=? AND owner_id=?').get(id,owner) as unknown as Parent??null;}
 byKey(owner:string,key:string):Parent|null{return this.repos.database.sqlite.prepare('SELECT * FROM acg_interaction_submissions WHERE owner_id=? AND request_key=?').get(owner,key) as unknown as Parent??null;}
 snapshot(p:Parent):InteractionSnapshot {
  if(digest(p.snapshot_json)!==p.snapshot_sha256)throw new Error('Interaction snapshot changed');
  const s=JSON.parse(p.snapshot_json) as InteractionSnapshot;
  const expected=[['h7-v095',7,.95],['h7-v105',7,1.05],['h9-v095',9,.95],['h9-v105',9,1.05]];
  if(!s||!s.fixed||!Array.isArray(s.points)||s.points.length!==4||!/^[a-f0-9]{64}$/.test(s.catalogSha256))throw new Error('Invalid interaction inventory');
  if(s.automation){
   const a=s.automation,ref=(r:{path:string;sha256:string})=>!!r&&typeof r.path==='string'&&r.path.startsWith('/')&&/^[a-f0-9]{64}$/.test(r.sha256);
   if(typeof a.groupId!=='string'||!/^[A-Za-z0-9_-]{1,64}$/.test(a.groupId)||!ref(a.stagedConfigRef))throw new Error('Invalid interaction automation');
   if('kind' in a){if(a.kind!=='research-library-v1'||!ref(a.recipeRef))throw new Error('Invalid research library automation');}
   else if(!a.templates||Object.keys(a.templates).sort().join(',')!==expected.map(p=>p[0]).sort().join(',')||Object.values(a.templates).some(v=>typeof v!=='string'||!v.length)||!ref(a.candidateConfigRef))throw new Error('Invalid interaction automation');
  }
  s.points.forEach((point,i)=>{validateIdentity(point.identity);const [coordinate,height,scale]=expected[i];
   if(point.coordinate!==coordinate||point.height!==height||point.scale!==scale||!/^[a-f0-9]{64}$/.test(point.configSha256)||point.identity.cellName!==s.fixed.cellName||point.identity.variables.cell_height_tracks!==height||point.identity.variables.vth0Scale!==scale||point.identity.variables.tx_arrangement!==s.fixed.txArrangement||point.identity.variables.pin_access_count!==s.fixed.pinAccessCount||point.identity.variables.pin_offset_phase!==s.fixed.pinOffsetPhase)throw new Error('Interaction coordinate mismatch');
  });return s;
 }
 reserve(owner:string,key:string,snapshot:InteractionSnapshot):Parent {
  const bytes=canonical(snapshot),sha=digest(bytes);
  return this.repos.database.transaction(()=>{
   const old=this.byKey(owner,key);if(old){if(old.snapshot_sha256!==sha)throw new Error('Interaction idempotency conflict');this.snapshot(old);return old;}
   const id=randomUUID();
   this.snapshot({id,owner_id:owner,request_key:key,snapshot_json:bytes,snapshot_sha256:sha,cancel_requested:0});
   this.repos.database.sqlite.prepare('INSERT INTO acg_interaction_submissions(id,owner_id,request_key,snapshot_json,snapshot_sha256,created_at) VALUES(?,?,?,?,?,?)').run(id,owner,key,bytes,sha,new Date().toISOString());
   const add=this.repos.database.sqlite.prepare('INSERT INTO acg_interaction_workflows(submission_id,ordinal,request_key) VALUES(?,?,?)');
   snapshot.points.forEach((_,i)=>add.run(id,i,'matrix_'+digest(canonical({owner,key,ordinal:i}))));
   return this.get(owner,id)!;
  });
 }
 slots(owner:string,id:string):InteractionSlot[] {
  if(!this.get(owner,id))return [];
  return this.repos.database.sqlite.prepare('SELECT * FROM acg_interaction_workflows WHERE submission_id=? ORDER BY ordinal').all(id) as unknown as InteractionSlot[];
 }
 /** Recover a reserve→bind crash from the fixed child key, never from a new attempt key. */
 recover(owner:string,id:string):void {
  const p=this.get(owner,id);if(!p)throw new Error('Interaction unavailable');
  const snapshot=this.snapshot(p);
  this.repos.database.transaction(()=>{
   for(const slot of this.slots(owner,id)){
    const row=this.repos.database.sqlite.prepare('SELECT id,identity_json,snapshot_sha256 FROM acg_cellgen_workflows WHERE owner_id=? AND request_key=?').get(owner,slot.request_key) as {id:string;identity_json:string;snapshot_sha256:string}|undefined;
    if(slot.workflow_id && (!row||row.id!==slot.workflow_id))throw new Error('Interaction child binding changed');
    if(!row)continue;
    const point=snapshot.points[slot.ordinal],expected=canonical({identity:point.identity,configSha256:point.configSha256,catalogSha256:snapshot.catalogSha256});
    if(row.identity_json!==expected||row.snapshot_sha256!==digest(expected))throw new Error('Interaction child snapshot changed');
    this.repos.database.sqlite.prepare('UPDATE acg_interaction_workflows SET workflow_id=? WHERE submission_id=? AND ordinal=? AND workflow_id IS NULL').run(row.id,id,slot.ordinal);
   }
  });
 }
 view(owner:string,id:string):AcgInteractionSubmissionView|null {
  const p=this.get(owner,id);if(!p)return null;
  const s=this.snapshot(p),workflows=new AcgWorkflowRepository(this.repos),slots=this.slots(owner,id);
  if(slots.length!==4||s.points.length!==4)throw new Error('Incomplete interaction inventory');
  const children=slots.map(slot=>{
   const point=s.points[slot.ordinal],w=slot.workflow_id?workflows.get(owner,slot.workflow_id):null;
   if(slot.workflow_id&&!w)throw new Error('Interaction workflow unavailable');
   const expected=canonical({identity:point.identity,configSha256:point.configSha256,catalogSha256:s.catalogSha256});
   if(w&&(w.request_key!==slot.request_key||w.identity_json!==expected||w.snapshot_sha256!==digest(expected)))throw new Error('Interaction workflow identity changed');
   if(!['cell-workflows','library-preparation','candidate','qualification','repeat','complete','blocked','failed','cancelled'].includes(slot.phase))throw new Error('Invalid interaction phase');
   const storedIssues:unknown=JSON.parse(slot.issues_json);if(!Array.isArray(storedIssues))throw new Error('Invalid interaction issues');
   const automation:AcgInteractionSubmissionView['children'][number]['automation']={phase:slot.phase as AcgInteractionSubmissionView['children'][number]['automation']['phase'],candidateId:slot.candidate_id,qualificationId:slot.qualification_id,repeatFirstRunId:slot.repeat_first_run_id,repeatSecondRunId:slot.repeat_second_run_id,issues:storedIssues.length?[{code:'AUTOMATIC_HANDOFF_BLOCKED',message:'Automatic advancement requires review of the saved candidate or qualification checks.'}]:[]};
   if(slot.phase==='blocked' && slot.candidate_id && slot.qualification_id){
    const qualifications=new CandidateQualificationRepository(this.repos);
    const row=qualifications.get(owner,slot.qualification_id);
    if(row?.candidate_id===slot.candidate_id && row.status==='checked'){
     const checks=qualifications.view(row).checks;
     const missing=checks.filter(check=>check.status!=='pass');
     if(missing.length){
      const detail=missing.map(check=>`${check.branch==='reference'?'Reference':'Research'} library: ${check.action}`).join(' ');
      automation.issues=[{code:'AUTOMATIC_HANDOFF_BLOCKED',message:detail}];
     }
    }
   }
   if(s.automation && 'kind' in s.automation){
    const key='il_'+digest(canonical({id,ordinal:slot.ordinal}));
    const row=this.repos.database.sqlite.prepare('SELECT id,status,assembly_json FROM acg_library_preparations WHERE owner_id=? AND request_key=?').get(owner,key) as {id:string;status:string;assembly_json:string|null}|undefined;
    if(row){if(!['queued','running','blocked','ready-for-assembly','constructed','failed','cancelling','cancelled'].includes(row.status))throw Error('Invalid library preparation status');const items=this.repos.database.sqlite.prepare('SELECT master,function_name,status,issue,workflow_id FROM acg_library_preparation_items WHERE preparation_id=? ORDER BY master').all(row.id) as Array<{master:string;function_name:string;status:string;issue:string|null;workflow_id:string|null}>;
     if(items.some(i=>!['pending','running','complete','unsupported','failed','cancelled'].includes(i.status)))throw Error('Invalid library item status');
     automation.libraryPreparation={schemaVersion:'acg.library-preparation-view.v1',id:row.id,status:row.status as NonNullable<typeof automation.libraryPreparation>['status'],assembly:row.status==='constructed'?'constructed':row.status==='ready-for-assembly'?'ready':'pending',issue:row.assembly_json&&row.status==='blocked'?'Library preparation could not verify its configured inputs or artifacts.':null,items:items.map(i=>({master:i.master,function:i.function_name,status:i.status as NonNullable<typeof automation.libraryPreparation>['items'][number]['status'],issue:i.issue,childWorkflowId:i.workflow_id}))};
    }
   }
   return {coordinate:point.coordinate,cellHeightTracks:point.height,nfetVth0Scale:point.scale,workflowId:slot.workflow_id,status:(w?.status??(s.automation && 'kind' in s.automation ? (automation.libraryPreparation?.status==='running'?'running':'queued') : 'not-submitted')) as AcgInteractionSubmissionView['children'][number]['status'],automation};
  });
  const summary=p.cancel_requested?null:readInteractionSummary(p.summary_json??null,p.snapshot_sha256,slots);
  const status=p.cancel_requested||children.some(c=>c.status==='cancelled'||c.automation.phase==='cancelled')?'cancelled':children.some(c=>['failed','interrupted'].includes(c.status)||c.automation.phase==='failed')?'failed':summary?'completed':children.every(c=>['complete','blocked','failed','cancelled'].includes(c.automation.phase))&&children.some(c=>c.automation.phase==='blocked')?'blocked':children.some(c=>!c.workflowId)&&!(s.automation && 'kind' in s.automation)?'partial':children.every(c=>c.status==='awaiting-qualification')?'awaiting-candidate-qualification':children.some(c=>c.status==='running')?'running':'queued';
  return {schemaVersion:'acg.interaction-submission.v1',id,scope:'cell-workflow-2x2',stage:summary?'whole-ibex-summary':children.some(c=>c.automation.phase!=='cell-workflows')?'candidate-chain':'cell-workflows',status,fixed:s.fixed,automation:{configured:!!s.automation,groupId:s.automation?.groupId??null},children,wholeIbex:summary?{status:'completed',interaction:'descriptive-available',reproducibility:'verified'}:{status:'pending',interaction:'pending',reproducibility:'pending'},...(summary?{summary}:{}),issues:status==='partial'?[{code:'CHILD_RESERVATION_INCOMPLETE',message:'Some workflows were not reserved. Resume using the same request after configuration is available.',retrySameRequest:true}]:[],qualified:false};
 }
 cancel(owner:string,id:string):AcgInteractionSubmissionView|null {
  if(!this.get(owner,id))return null;
  this.repos.database.sqlite.prepare('UPDATE acg_interaction_submissions SET cancel_requested=1 WHERE id=? AND owner_id=?').run(id,owner);
  this.recover(owner,id);
  const workflows=new AcgWorkflowRepository(this.repos);
  for(const slot of this.slots(owner,id))if(slot.workflow_id)workflows.cancel(owner,slot.workflow_id);
  return this.view(owner,id);
 }
}
