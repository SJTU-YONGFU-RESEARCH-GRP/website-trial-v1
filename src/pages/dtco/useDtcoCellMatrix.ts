import {useEffect,useMemo,useRef,useState} from 'react';
import type {AcgInteractionSubmissionRequest,AcgInteractionSubmissionView} from '../../../shared/contracts/acgInteractionSubmission';
import {readCellInteractionSubmission,submitCellInteractionSubmission,cancelCellInteractionSubmission} from '../../api/cellArchitecture';
import {CellMatrixSubmission,activeCellMatrix} from './cellMatrixSubmission';
import {cellMatrixResultIds} from './cellMatrixResultIds';
import {CellArchitectureOwnerFence,pollCellWorkflows} from './cellArchitectureRequests';
export function useDtcoCellMatrix(ownerId?:string,revision=0,onMutation?:()=>void){
 const fence=useRef(new CellArchitectureOwnerFence(ownerId)),generation=fence.current.select(ownerId),current=()=>fence.current.current(generation);
 const [dataOwner,setDataOwner]=useState(ownerId),[rows,setRows]=useState<AcgInteractionSubmissionView[]>([]),[error,setError]=useState<string|null>(null),[busy,setBusy]=useState(false);const active=useRef<number|null>(null);
 const client=useMemo(()=>{let storage:Storage|undefined;try{storage=typeof sessionStorage==='undefined'?undefined:sessionStorage;}catch{/* Memory fallback. */}return new CellMatrixSubmission(ownerId??'unauthenticated',storage);},[ownerId]);
 const accept=(row:AcgInteractionSubmissionView)=>setRows(old=>[row,...old.filter(r=>r.id!==row.id)]);
 useEffect(()=>{setDataOwner(ownerId);setRows([]);setError(null);setBusy(false);},[ownerId]);
 useEffect(()=>{const controller=new AbortController();void Promise.all(client.remembered().map(id=>readCellInteractionSubmission(id,controller.signal).then(r=>r.data))).then(values=>{if(!controller.signal.aborted&&current()){setRows(values);setError(null);}}).catch(reason=>{if(!controller.signal.aborted&&current())setError(reason instanceof Error?reason.message:String(reason));});return()=>controller.abort();},[ownerId,revision,client]);
 const resultIds=dataOwner===ownerId?cellMatrixResultIds(rows):'';
 useEffect(()=>{if(resultIds&&current())onMutation?.();},[resultIds,ownerId]);
 const hasActive=dataOwner===ownerId&&rows.some(activeCellMatrix);
 useEffect(()=>{if(!hasActive)return;return pollCellWorkflows({read:signal=>Promise.all(client.remembered().map(id=>readCellInteractionSubmission(id,signal).then(r=>r.data))),accept:values=>{setRows(values);setError(null);},reject:reason=>setError(reason instanceof Error?reason.message:String(reason)),active:values=>values.some(activeCellMatrix),current});},[hasActive,ownerId,client]);
 async function mutate(action:()=>Promise<AcgInteractionSubmissionView>){if(!ownerId||!current()||active.current===generation)return null;active.current=generation;setBusy(true);setError(null);try{const row=await action();if(!current())return null;accept(row);onMutation?.();return row;}catch(reason){if(current())setError(reason instanceof Error?reason.message:String(reason));return null;}finally{if(active.current===generation)active.current=null;if(current())setBusy(false);}}
 const send=async(request:AcgInteractionSubmissionRequest)=>(await submitCellInteractionSubmission(request)).data;
 return {rows:dataOwner===ownerId?rows:[],error:dataOwner===ownerId?error:null,busy:dataOwner===ownerId&&busy,
  submit:(fixed:Omit<AcgInteractionSubmissionRequest,'idempotencyKey'>)=>mutate(()=>client.submit(fixed,send)),resume:(row:AcgInteractionSubmissionView)=>mutate(()=>client.resume(row,send)),canResume:(row:AcgInteractionSubmissionView)=>client.canResume(row),cancel:(row:AcgInteractionSubmissionView)=>mutate(async()=>(await cancelCellInteractionSubmission(row.id)).data)};
}
export type CellMatrixState=ReturnType<typeof useDtcoCellMatrix>;
