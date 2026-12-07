import type {AcgCandidateRepeatView} from '../../../shared/contracts/acgCandidateRepeat';
/** Browser-local request recovery is owner scoped; it never provides result authority. */
export class CandidateRepeatSubmission {
 private pending:Record<string,string>={}; private ids:Record<string,string>={};
 constructor(private owner:string,private storage?:Pick<Storage,'getItem'|'setItem'>,private key=()=>crypto.randomUUID()) {
  try {const saved=JSON.parse(storage?.getItem(this.slot())??'{}');for(const [id,value] of Object.entries(saved.pending??{}))if(typeof value==='string')this.pending[id]=value;for(const [id,value] of Object.entries(saved.ids??{}))if(typeof value==='string')this.ids[id]=value;}catch {/* Storage is optional. */}
 }
 private slot(){return `dtco:candidate-repeats:${this.owner}`;}
 private save(){try{this.storage?.setItem(this.slot(),JSON.stringify({pending:this.pending,ids:this.ids}));}catch {/* Memory still retains ambiguous keys. */}}
 remembered(){return {...this.ids};}
 async send(candidateId:string,send:(key:string)=>Promise<{data:AcgCandidateRepeatView}>){
  const key=this.pending[candidateId]??this.key();this.pending[candidateId]=key;this.save();
  const result=await send(key);
  if(result.data.candidateId!==candidateId||result.data.id!==result.data.runIds[0])throw Error('Repeat response identity differs');
  this.ids[candidateId]=result.data.id;delete this.pending[candidateId];this.save();return result.data;
 }
}
export const activeCandidateRepeat=(row:AcgCandidateRepeatView)=>row.status==='queued'||row.status==='running';
