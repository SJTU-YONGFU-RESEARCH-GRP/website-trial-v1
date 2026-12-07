import type {AcgInteractionSubmissionRequest,AcgInteractionSubmissionView} from '../../../shared/contracts/acgInteractionSubmission';
type Fixed=Omit<AcgInteractionSubmissionRequest,'idempotencyKey'>;
/** Owner-local retry recovery only; server GET and child workflows provide status authority. */
export class CellMatrixSubmission {
 private requests:Record<string,AcgInteractionSubmissionRequest>={};private ids:Record<string,{fingerprint:string;key:string}>={};private inFlight:Promise<AcgInteractionSubmissionView>|null=null;
 constructor(private owner:string,private storage?:Pick<Storage,'getItem'|'setItem'>,private key=()=>crypto.randomUUID()){
  try{const saved=JSON.parse(storage?.getItem(this.slot())??'{}');for(const [fingerprint,r] of Object.entries(saved.requests??{})){const q=r as AcgInteractionSubmissionRequest;if(q&&['sky130_inverter','sky130_fd_sc_hd__nand2_2'].includes(q.cellName)&&['fold','interdigit'].includes(q.txArrangement)&&[1,2].includes(q.pinAccessCount)&&[0,1].includes(q.pinOffsetPhase)&&typeof q.idempotencyKey==='string'&&/^[A-Za-z0-9_-]{16,128}$/.test(q.idempotencyKey)&&this.fingerprint(q)===fingerprint)this.requests[fingerprint]={...(typeof q.groupId==='string'?{groupId:q.groupId}:{}),cellName:q.cellName,txArrangement:q.txArrangement,pinAccessCount:q.pinAccessCount,pinOffsetPhase:q.pinOffsetPhase,idempotencyKey:q.idempotencyKey};}for(const [id,value] of Object.entries(saved.ids??{})){const f=value as {fingerprint:string;key:string};if(f&&typeof f.fingerprint==='string'&&typeof f.key==='string')this.ids[id]={fingerprint:f.fingerprint,key:f.key};}}catch{/* Optional storage; memory still recovers network retries. */}
 }
 private slot(){return `dtco:cell-matrices:${this.owner}`;}
 private fingerprint(q:Fixed){return JSON.stringify([q.cellName,q.txArrangement,q.pinAccessCount,q.pinOffsetPhase,q.groupId??null]);}
 private save(){try{this.storage?.setItem(this.slot(),JSON.stringify({requests:this.requests,ids:this.ids}));}catch{/* Optional storage. */}}
 remembered(){return Object.keys(this.ids);}
 canResume(row:AcgInteractionSubmissionView){const retained=this.ids[row.id];return row.status==='partial'&&!!retained&&retained.fingerprint===this.fingerprint({...row.fixed,...(row.automation.groupId?{groupId:row.automation.groupId}:{})})&&this.requests[retained.fingerprint]?.idempotencyKey===retained.key;}
 submit(fixed:Fixed,send:(request:AcgInteractionSubmissionRequest)=>Promise<AcgInteractionSubmissionView>){
  if(this.inFlight)return this.inFlight;
  const f=this.fingerprint(fixed),request=this.requests[f]??{...fixed,idempotencyKey:this.key()};this.requests[f]=request;this.save();
  this.inFlight=Promise.resolve().then(()=>send(request)).then(row=>{if(this.fingerprint({...row.fixed,...(row.automation.groupId?{groupId:row.automation.groupId}:{})})!==f)throw Error('The 2×2 response settings differ from the submitted settings.');this.ids[row.id]={fingerprint:f,key:request.idempotencyKey};if(row.status!=='partial')delete this.requests[f];this.save();return row;}).finally(()=>{this.inFlight=null;});return this.inFlight;
 }
 resume(row:AcgInteractionSubmissionView,send:(request:AcgInteractionSubmissionRequest)=>Promise<AcgInteractionSubmissionView>){if(!this.canResume(row))return Promise.reject(Error('The original request key is unavailable; refresh this owner’s retained submission.'));return this.submit({...row.fixed,...(row.automation.groupId?{groupId:row.automation.groupId}:{})},send);}
}
/** Shared polling/cancellation predicate: parent failure does not terminate sibling work. */
export function activeCellMatrix(row:AcgInteractionSubmissionView){
 if(['completed','cancelled'].includes(row.status))return false;
 // A queued recipe can precede materialization of any workflow or library view.
 if(['queued','running'].includes(row.status))return true;
 return row.children.some(child=>{
  if(child.workflowId&&['queued','running'].includes(child.status))return true;
  const library=child.automation.libraryPreparation;
  if(library?.items.some(item=>item.status==='running'))return true;
  if(library&&!library.issue&&!['failed','cancelled','constructed'].includes(library.status)&&
   (library.items.some(item=>item.status==='pending')||['queued','running','ready-for-assembly','cancelling'].includes(library.status)))return true;
  if(!row.automation.configured)return false;
  if(['candidate','qualification','repeat'].includes(child.automation.phase))return true;
  // Keep observing the actual completed workflow until its first automatic handoff.
  return !['failed','blocked'].includes(row.status)&&!!child.workflowId&&child.status==='awaiting-qualification'&&child.automation.phase==='cell-workflows';
 });
}
