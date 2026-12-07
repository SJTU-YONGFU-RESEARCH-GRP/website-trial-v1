import {useEffect,useMemo,useRef,useState} from 'react';
import type {AcgPairedIbexOptions} from '../../../shared/contracts/acgPairedIbex';
import {readPairedIbexOptions,submitPairedIbexRun,cancelPairedIbexRun} from '../../api/cellArchitecture';
import {CellArchitectureOwnerFence} from './cellArchitectureRequests';
import {PairedSubmission} from './pairedSubmission';
export function useDtcoPairedIbex(ownerId:string|undefined,onChanged:()=>void){
 const fence=useRef(new CellArchitectureOwnerFence(ownerId)),generation=fence.current.select(ownerId),changed=useRef(onChanged);changed.current=onChanged;
 const [dataOwner,setDataOwner]=useState(ownerId),[options,setOptions]=useState<AcgPairedIbexOptions|null>(null),[error,setError]=useState<string|null>(null),[loading,setLoading]=useState(false),[busy,setBusy]=useState(false),[revision,setRevision]=useState(0);
 const active=useRef<number|null>(null),current=()=>fence.current.current(generation);
 const submission=useMemo(()=>{let storage:Storage|undefined;try{storage=globalThis.sessionStorage;}catch{/* Memory only. */}return new PairedSubmission(ownerId??'unauthenticated',async request=>(await submitPairedIbexRun(request)).data,storage);},[ownerId]);
 useEffect(()=>{setDataOwner(ownerId);setOptions(null);setError(null);setBusy(false);setLoading(!!ownerId);},[ownerId]);
 useEffect(()=>{
  if(!ownerId)return;const controller=new AbortController();setLoading(true);
  void readPairedIbexOptions(controller.signal).then(({data})=>{
   if(typeof data?.available!=='boolean'||!Array.isArray(data.reasons)||data.reasons.some(x=>typeof x!=='string')||typeof data.scopeNotice!=='string'||data.planSha256!==null&&!/^[a-f0-9]{64}$/.test(data.planSha256)||data.available&&!data.planSha256)throw new Error('Paired availability response is invalid.');
   if(!controller.signal.aborted&&current()){setOptions(data);setError(null);}
  }).catch(reason=>{if(!controller.signal.aborted&&current()){setOptions(null);setError(reason instanceof Error?reason.message:String(reason));}}).finally(()=>{if(!controller.signal.aborted&&current())setLoading(false);});
  return()=>controller.abort();
 },[ownerId,revision]);
 const submit=async():Promise<string|null>=>{
  if(!current()||dataOwner!==ownerId||loading||!ownerId||!options?.available||!options.planSha256||active.current===generation)return null;
  active.current=generation;setBusy(true);setError(null);
  try{const result=await submission.submit(options.planSha256);if(!current())return null;changed.current();return result.id;}
  catch(reason){if(current())setError(reason instanceof Error?reason.message:String(reason));return null;}
  finally{if(active.current===generation)active.current=null;if(current())setBusy(false);}
 };
 const cancel=async(id:string)=>{
  if(!current()||dataOwner!==ownerId||!ownerId||active.current===generation)return;active.current=generation;setBusy(true);setError(null);
  try{await cancelPairedIbexRun(id);if(current())changed.current();}
  catch(reason){if(current())setError(reason instanceof Error?reason.message:String(reason));}
  finally{if(active.current===generation)active.current=null;if(current())setBusy(false);}
 };
 const visible=dataOwner===ownerId;
 return {options:visible?options:null,error:visible?error:null,loading:visible?loading:!!ownerId,busy:visible&&busy,submit,cancel,refresh:()=>setRevision(x=>x+1)};
}
