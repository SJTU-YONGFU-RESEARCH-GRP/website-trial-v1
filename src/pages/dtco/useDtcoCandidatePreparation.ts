import type {AcgCandidateRepeatView} from '../../../shared/contracts/acgCandidateRepeat';
import {CandidateRepeatSubmission,activeCandidateRepeat} from './candidateRepeat';
import {submitCandidateRepeat,readCandidateRepeat,readLatestCandidateRepeat} from '../../api/cellArchitecture';
import {useEffect,useMemo,useRef,useState} from 'react';
import type {AcgCandidateOptions,AcgCandidatePreparation,AcgCandidateQualification} from '../../../shared/contracts/acgCandidates';
import {readCandidateOptions,readCandidatePreparations,prepareCandidateLibrary,cancelCandidatePreparation,retryCandidatePreparation,readCandidateQualifications,checkCandidateQualification,cancelCandidateQualification,readCandidatePairedOptions,submitCandidatePairedRun} from '../../api/cellArchitecture';
import {CellArchitectureOwnerFence,pollCellWorkflows} from './cellArchitectureRequests';
import {latestCandidateQualification} from './candidateQualification';
import {CandidateSubmission,candidateMutation} from './candidatePreparation';
export function useDtcoCandidatePreparation(ownerId?:string, revision=0) {
  const fence=useRef(new CellArchitectureOwnerFence(ownerId)); const generation=fence.current.select(ownerId);
  const current=()=>fence.current.current(generation);
  const [owner,setOwner]=useState(ownerId),[options,setOptions]=useState<AcgCandidateOptions|null>(null),[rows,setRows]=useState<AcgCandidatePreparation[]>([]);
  const [error,setError]=useState<string|null>(null),[busy,setBusy]=useState<string|null>(null),[loading,setLoading]=useState(true);
  const [qualifications,setQualifications]=useState<Record<string,AcgCandidateQualification|undefined>>({}),[qualificationErrors,setQualificationErrors]=useState<Record<string,string>>({});
  const qualificationEpoch=useRef<Record<string,number>>({});
  const active=useRef<number|null>(null); const submission=useMemo(()=>new CandidateSubmission(),[ownerId]);
  useEffect(()=>{
    const controller=new AbortController(); setOwner(ownerId);setQualifications({});setQualificationErrors({});setOptions(null);setRows([]);setError(null);setBusy(null);setLoading(true);
    if (!ownerId) {setLoading(false);return;}
    const live=()=>!controller.signal.aborted&&current();
    void Promise.allSettled([
      readCandidateOptions(controller.signal).then(x=>{if(live())setOptions(x.data);}).catch(()=>{if(live())setError('Candidate templates are unavailable. Refresh Results to retry.');}),
      readCandidatePreparations(controller.signal).then(x=>{if(live())setRows(x.data);}).catch(()=>{if(live())setError('Candidate history is unavailable. Refresh Results to retry.');}),
    ]).then(()=>{if(live())setLoading(false);});
    return ()=>controller.abort();
  },[ownerId,revision]);
  const running=owner===ownerId&&rows.some(row=>['queued','preparing'].includes(row.status));
  useEffect(()=>{if(!running)return;return pollCellWorkflows({read:async signal=>(await readCandidatePreparations(signal)).data,accept:value=>{setRows(value);setError(null);},reject:()=>setError('Candidate status could not be refreshed. Last loaded status is retained.'),active:value=>value.some(row=>['queued','preparing'].includes(row.status)),current});},[running,ownerId]);
  const constructedIds=owner===ownerId?rows.filter(row=>row.status==='constructed').map(row=>row.id).sort().join('|'):'';
  useEffect(()=>{
    if(!ownerId||!constructedIds)return;
    const controller=new AbortController(); const live=()=>!controller.signal.aborted&&current();
    for(const id of constructedIds.split('|')){const epoch=qualificationEpoch.current[id]??0;void readCandidateQualifications(id,controller.signal).then(result=>{
      const latest=latestCandidateQualification(result.data,id);
      if(live()&&(qualificationEpoch.current[id]??0)===epoch){setQualifications(value=>({...value,[id]:latest}));setQualificationErrors(value=>{const next={...value};delete next[id];return next;});}
    }).catch(()=>{if(live()&&(qualificationEpoch.current[id]??0)===epoch)setQualificationErrors(value=>({...value,[id]:'Qualification history is unavailable. Refresh Results to retry.'}));});}
    return ()=>controller.abort();
  },[constructedIds,ownerId,revision]);
  const activeChecks=Object.values(owner===ownerId?qualifications:{}).filter((row):row is AcgCandidateQualification=>!!row&&['queued','checking'].includes(row.status)).map(row=>row.candidateId).sort().join('|');
  useEffect(()=>{
    if(!activeChecks)return;
    return pollCellWorkflows({read:async signal=>Promise.all(activeChecks.split('|').map(async id=>{const epoch=qualificationEpoch.current[id]??0;return {id,epoch,row:latestCandidateQualification((await readCandidateQualifications(id,signal)).data,id)};})),
      accept:values=>{const live=values.filter(value=>(qualificationEpoch.current[value.id]??0)===value.epoch);setQualifications(prior=>({...prior,...Object.fromEntries(live.map(value=>[value.id,value.row]))}));setQualificationErrors(prior=>{const next={...prior};for(const value of live)delete next[value.id];return next;});},
      reject:()=>{setQualificationErrors(prior=>({...prior,...Object.fromEntries(activeChecks.split('|').map(id=>[id,'Qualification status could not be refreshed. Last loaded status is retained.']))}));},
      active:values=>values.some(value=>(qualificationEpoch.current[value.id]??0)!==value.epoch||value.row&&['queued','checking'].includes(value.row.status)),current});
  },[activeChecks,ownerId]);
  const qualify=async(id:string,checkId?:string)=>{
    if(!ownerId||owner!==ownerId||!current()||active.current===generation||!rows.some(row=>row.id===id&&row.status==='constructed'))return;
    qualificationEpoch.current[id]=(qualificationEpoch.current[id]??0)+1;active.current=generation;setBusy(`qualification:${id}`);setQualificationErrors(value=>{const next={...value};delete next[id];return next;});
    try{
      const response=checkId?await cancelCandidateQualification(id,checkId):await submission.send(`qualification:${id}`,key=>checkCandidateQualification(id,key));
      const row=latestCandidateQualification([response.data],id);
      if(current())setQualifications(value=>({...value,[id]:row}));
    }catch(reason){if(current())setQualificationErrors(value=>({...value,[id]:reason instanceof Error?reason.message:String(reason)}));}
    finally{if(active.current===generation)active.current=null;if(current())setBusy(null);}
  };
  const act=async (label:string, mutate:()=>Promise<unknown>)=>{
    if(!ownerId||owner!==ownerId||!current()||active.current===generation)return;
    active.current=generation;setBusy(label);setError(null);
    try{await candidateMutation(current,mutate,async()=>(await readCandidatePreparations()).data,setRows,setError);}
    finally{if(active.current===generation)active.current=null;if(current())setBusy(null);}
  };
  const [pairedOptions,setPairedOptions]=useState<Record<string,import('../../../shared/contracts/acgPairedIbex').AcgCandidatePairedOptions>>({});
  const [pairedErrors,setPairedErrors]=useState<Record<string,string>>({});
  const qualifiedSignature=Object.values(owner===ownerId?qualifications:{}).map(row=>row?.id+':'+row?.status+':'+row?.available).sort().join('|');
  useEffect(()=>{
    setPairedOptions({});setPairedErrors({});if(!ownerId||!constructedIds)return;
    const controller=new AbortController();
    for(const id of constructedIds.split('|'))void readCandidatePairedOptions(id,controller.signal).then(response=>{if(!controller.signal.aborted&&current()&&response.data.candidateId===id)setPairedOptions(value=>({...value,[id]:response.data}));}).catch(()=>{if(!controller.signal.aborted&&current())setPairedErrors(value=>({...value,[id]:'Paired workflow availability could not be loaded. Refresh Results to retry.'}));});
    return ()=>controller.abort();
  },[ownerId,constructedIds,qualifiedSignature,revision]);
  const runPair=async(id:string):Promise<string|null>=>{
    if(!ownerId||owner!==ownerId||!current()||active.current===generation||!pairedOptions[id]?.available)return null;
    active.current=generation;setBusy(`paired:${id}`);setPairedErrors(value=>({...value,[id]:''}));
    try{const result=await submission.send(`paired:${id}`,key=>submitCandidatePairedRun(id,key));if(!current())return null;if(!result.data.id)throw Error('Paired workflow response is unavailable');return result.data.id;}
    catch(error){if(current())setPairedErrors(value=>({...value,[id]:error instanceof Error?error.message:String(error)}));return null;}
    finally{if(active.current===generation)active.current=null;if(current())setBusy(null);}
  };
  const [repeatHistoryReady,setRepeatHistoryReady]=useState<Record<string,boolean>>({});
  const repeatEpoch=useRef<Record<string,number>>({});
  const repeatSubmission=useMemo(()=>new CandidateRepeatSubmission(ownerId??'',typeof sessionStorage==='undefined'?undefined:sessionStorage),[ownerId]);
  const [repeats,setRepeats]=useState<Record<string,AcgCandidateRepeatView>>({}),[repeatErrors,setRepeatErrors]=useState<Record<string,string>>({});
  useEffect(()=>{
    setRepeatHistoryReady({});setRepeats({});setRepeatErrors({});if(!ownerId||!constructedIds)return;
    const controller=new AbortController();
    for(const id of constructedIds.split('|')){
      const epoch=repeatEpoch.current[id]??0;
      const live=()=>!controller.signal.aborted&&current()&&(repeatEpoch.current[id]??0)===epoch;
      void readLatestCandidateRepeat(id,controller.signal).then(({data})=>{
        if(!live())return;
        if(data && (data.candidateId!==id || data.runIds?.[0]!==data.id))throw Error('Repeat response identity differs');
        if(data)setRepeats(value=>({...value,[id]:data}));
        setRepeatHistoryReady(value=>({...value,[id]:true}));
      }).catch(()=>{if(live())setRepeatErrors(value=>({...value,[id]:'Repeat status is unavailable. Refresh Results to retry.'}));});
    }
    return ()=>controller.abort();
  },[ownerId,constructedIds,revision,repeatSubmission]);
  const activeRepeats=Object.values(owner===ownerId?repeats:{}).filter(activeCandidateRepeat).map(row=>[row.candidateId,row.id].join(':')).sort().join('|');
  useEffect(()=>{
    if(!activeRepeats)return;
    const entries=Object.values(repeats).filter(activeCandidateRepeat).map(row=>({candidateId:row.candidateId,id:row.id}));
    return pollCellWorkflows({delayMs:15000,read:signal=>Promise.all(entries.map(async row=>{const value=(await readCandidateRepeat(row.candidateId,row.id,signal)).data;if(value.candidateId!==row.candidateId||value.id!==row.id)throw Error('Repeat response identity differs');return value;})),accept:values=>{setRepeats(prior=>({...prior,...Object.fromEntries(values.map(row=>[row.candidateId,row]))}));setRepeatErrors(prior=>{const next={...prior};for(const row of values)delete next[row.candidateId];return next;});},reject:()=>setRepeatErrors(prior=>({...prior,...Object.fromEntries(entries.map(row=>[row.candidateId,'Repeat status could not be refreshed. Last loaded status is retained.']))})),active:values=>values.some(activeCandidateRepeat),current});
  },[activeRepeats,ownerId]);
  const runRepeat=async(id:string):Promise<string|null>=>{
    if(!ownerId||owner!==ownerId||!current()||active.current===generation||!pairedOptions[id]?.available||!repeatHistoryReady[id]||repeats[id]&&activeCandidateRepeat(repeats[id]))return null;
    repeatEpoch.current[id]=(repeatEpoch.current[id]??0)+1;active.current=generation;setBusy(`repeat:${id}`);setRepeatErrors(value=>({...value,[id]:''}));
    try{const row=await repeatSubmission.send(id,key=>submitCandidateRepeat(id,key));if(!current())return null;setRepeats(value=>({...value,[id]:row}));return row.id;}
    catch(error){if(current())setRepeatErrors(value=>({...value,[id]:error instanceof Error?error.message:String(error)}));return null;}
    finally{if(active.current===generation)active.current=null;if(current())setBusy(null);}
  };
  return {repeatHistoryReady:owner===ownerId?repeatHistoryReady:{},repeats:owner===ownerId?repeats:{},repeatErrors:owner===ownerId?repeatErrors:{},runRepeat,pairedOptions:owner===ownerId?pairedOptions:{},pairedErrors:owner===ownerId?pairedErrors:{},runPair,qualifications:owner===ownerId?qualifications:{},qualificationErrors:owner===ownerId?qualificationErrors:{},qualify:(id:string)=>qualify(id),cancelQualification:(id:string,checkId:string)=>qualify(id,checkId),options:owner===ownerId?options:null,rows:owner===ownerId?rows:[],error:owner===ownerId?error:null,busy:owner===ownerId?busy:null,loading:owner!==ownerId||loading,
    prepare:(templateId:string,ids:string[])=>act('prepare',()=>submission.prepare(templateId,ids,async request=>(await prepareCandidateLibrary(request)).data)),
    cancel:(id:string)=>act(id,()=>cancelCandidatePreparation(id)),
    retry:(id:string)=>act(id,()=>submission.send(`retry:${id}`,key=>retryCandidatePreparation(id,key))),
  };
}
export type CandidatePreparationState=Omit<ReturnType<typeof useDtcoCandidatePreparation>,'pairedOptions'|'pairedErrors'|'runPair'|'repeatHistoryReady'|'repeats'|'repeatErrors'|'runRepeat'> & Partial<Pick<ReturnType<typeof useDtcoCandidatePreparation>,'pairedOptions'|'pairedErrors'|'runPair'|'repeatHistoryReady'|'repeats'|'repeatErrors'|'runRepeat'>>;
