import type {AcgPairedIbexSubmission,AcgPairedIbexSubmissionResult} from '../../../shared/contracts/acgPairedIbex';
/** An unresolved send keeps its owner/plan-bound key through refresh and network errors. */
export class PairedSubmission {
 private pending:AcgPairedIbexSubmission|null=null;
 private inFlight:Promise<AcgPairedIbexSubmissionResult>|null=null;
 private readonly key:string;
 constructor(owner:string,private readonly send:(request:AcgPairedIbexSubmission)=>Promise<AcgPairedIbexSubmissionResult>,private readonly storage?:Pick<Storage,'getItem'|'setItem'|'removeItem'>){
  this.key=`dtco-paired-unresolved:${owner}`;
  try{const x=JSON.parse(storage?.getItem(this.key)??'null');if(x&&typeof x.planSha256==='string'&&/^[a-f0-9]{64}$/.test(x.planSha256)&&typeof x.idempotencyKey==='string'&&/^[A-Za-z0-9_-]{16,128}$/.test(x.idempotencyKey))this.pending={planSha256:x.planSha256,idempotencyKey:x.idempotencyKey};}catch{/* Memory remains available. */}
 }
 submit(planSha256:string):Promise<AcgPairedIbexSubmissionResult>{
  if(this.inFlight)return this.inFlight;
  if(!/^[a-f0-9]{64}$/.test(planSha256))return Promise.reject(new Error('A verified paired plan is required.'));
  if(this.pending?.planSha256!==planSha256)this.pending={planSha256,idempotencyKey:crypto.randomUUID()};
  try{this.storage?.setItem(this.key,JSON.stringify(this.pending));}catch{/* Memory retry remains available. */}
  const request=this.pending;
  this.inFlight=Promise.resolve().then(()=>this.send(request)).then(result=>{
   if(!result?.id||result.planSha256!==request.planSha256)throw new Error('Paired submission response does not match the requested plan.');
   this.pending=null;try{this.storage?.removeItem(this.key);}catch{/* Accepted on server. */}return result;
  }).finally(()=>{this.inFlight=null;});return this.inFlight;
 }
}
