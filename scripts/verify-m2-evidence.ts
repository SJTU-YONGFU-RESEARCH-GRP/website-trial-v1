#!/usr/bin/env node
/** Read-only retained-evidence summary. Never dispatches jobs or native checkers. */
import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
import {DatabaseSync} from 'node:sqlite';
import type {EdaDatabase} from '../server/app/db/database.ts';
import {makeRepositories,type Repositories} from '../server/app/db/repositories.ts';
import {StorageService} from '../server/app/storage/storage.ts';
import {CandidateRepeatService} from '../server/modules/acgCellgen/candidateRepeat.ts';
import {InteractionSubmissionRepository,canonical} from '../server/modules/acgCellgen/interactionSubmissionRepository.ts';
import {readInteractionSummary} from '../server/modules/acgCellgen/interactionSummary.ts';
import {verifyGoldenPvReceipt,type GoldenPvConfiguration} from '../server/modules/acgCellgen/goldenPvEvidence.ts';
import type {AcgCandidateRepeatView} from '../shared/contracts/acgCandidateRepeat.ts';

type Status='PASS'|'FAIL'|'NOT_EVALUATED';
type Check={status:Status;reason:string;evidence:unknown[]};
export interface EvidenceInput {
 database?:string; storageRoot?:string; ownerId?:string;
 repeat?:{candidateId:string;firstRunId:string}; interactionId?:string;
 golden?:GoldenPvConfiguration;
}
const check=(status:Status,reason:string,evidence:unknown[]=[]):Check=>({status,reason,evidence});
export function validateInput(value:unknown):asserts value is EvidenceInput {
 if(!value||typeof value!=='object'||Array.isArray(value))throw Error('Input must be an object');
 const v=value as Record<string,unknown>,allowed=['database','storageRoot','ownerId','repeat','interactionId','golden'];
 if(Object.keys(v).some(k=>!allowed.includes(k)))throw Error('Unknown input key');
 for(const k of ['database','storageRoot','ownerId','interactionId'])if(k in v&&(typeof v[k]!=='string'||!v[k]))throw Error('Invalid selector');
 if('repeat' in v){const r=v.repeat as Record<string,unknown>;if(!r||typeof r!=='object'||Array.isArray(r)||Object.keys(r).sort().join(',')!=='candidateId,firstRunId'||typeof r.candidateId!=='string'||!r.candidateId||typeof r.firstRunId!=='string'||!r.firstRunId)throw Error('Invalid repeat selector');}
 if('golden' in v){const g=v.golden as Record<string,unknown>;if(!g||typeof g!=='object'||Array.isArray(g)||Object.keys(g).some(k=>!['receipt','trust','execution'].includes(k))||!g.receipt||!g.trust)throw Error('Invalid golden configuration');}
}
export function repeatChecks(v:AcgCandidateRepeatView|null):Record<string,Check> {
 const status:Status=!v?'FAIL':v.status==='failed'||v.status==='cancelled'?'FAIL':v.status==='completed'&&v.reproducibility==='verified'&&v.comparison?.exact?'PASS':'NOT_EVALUATED';
 const evidence=v?[{candidateId:v.candidateId,runIds:v.runIds,comparison:v.comparison,code:v.code}]:[];
 const row=check(status,status==='PASS'?'Production repeat reader authenticated both publications and exact seven KPIs.':!v?'Repeat identity not found.':'Both authenticated exact final publications are required.',evidence);
 return {pairedPublications:row,sharedSdcAndNonLibraryLock:row,sevenKpiRepeat:row,
  gdsIntegrity:check(status,status==='PASS'?'Both final readers authenticated required GDS artifact bytes, sizes and hashes.':'GDS integrity requires successful actual final publication verification.',evidence)};
}
export async function summarizeEvidence(input:EvidenceInput,repos?:Repositories,storage?:StorageService) {
 validateInput(input);
 const checks:Record<string,Check>={
  pairedPublications:check('NOT_EVALUATED','Supply database, storageRoot, ownerId and repeat candidateId/firstRunId.'),
  sharedSdcAndNonLibraryLock:check('NOT_EVALUATED','Supply an actual repeat identity.'),
  sevenKpiRepeat:check('NOT_EVALUATED','Supply an actual repeat identity.'),
  gdsIntegrity:check('NOT_EVALUATED','Supply an actual repeat identity.'),
  interactionSourceBinding:check('NOT_EVALUATED','Supply interactionId for the four-coordinate parent.'),
  goldenRetainedBindings:check('NOT_EVALUATED','Supply hash-bound golden receipt and trust refs.'),
  goldenNative:check('NOT_EVALUATED','The production golden verifier requires native execution; this read-only command never invokes it.'),
 };
 if((input.repeat||input.interactionId)&&(!repos||!storage||!input.ownerId))throw Error('Database, storageRoot and ownerId are required for run evidence');
 if(repos&&storage&&input.ownerId){
  const service=new CandidateRepeatService(repos,storage),owner=input.ownerId;
  const cache=new Map<string,Promise<AcgCandidateRepeatView|null>>();
  const read=(candidate:string,first:string)=>{const key=JSON.stringify([candidate,first]);if(!cache.has(key))cache.set(key,service.read(owner,candidate,first));return cache.get(key)!;};
  if(input.repeat){try{Object.assign(checks,repeatChecks(await read(input.repeat.candidateId,input.repeat.firstRunId)));}catch{for(const name of ['pairedPublications','sharedSdcAndNonLibraryLock','sevenKpiRepeat','gdsIntegrity'])checks[name]=check('FAIL','Production repeat reader rejected the retained identity, authorization or evidence.');}}
  if(input.interactionId){try{
   const repository=new InteractionSubmissionRepository(repos),parent=repository.get(owner,input.interactionId);
   if(!parent||parent.cancel_requested)throw Error('Unavailable interaction');
   repository.snapshot(parent);
   const slots=repository.slots(owner,parent.id);
   const summary=readInteractionSummary(parent.summary_json??null,parent.snapshot_sha256,slots);
   if(!summary)checks.interactionSourceBinding=check(parent.summary_json?'FAIL':'NOT_EVALUATED',parent.summary_json?'Saved interaction summary did not authenticate.':'Four completed exact repeats and an authenticated saved interaction summary are required.',[{parentId:parent.id,snapshotSha256:parent.snapshot_sha256}]);
   else {
    for(const slot of slots){const actual=await read(slot.candidate_id!,slot.repeat_first_run_id!);if(!actual||canonical(actual)!==canonical(JSON.parse(slot.result_json!)))throw Error('Interaction source changed');}
    checks.interactionSourceBinding=check('PASS','Saved four-coordinate summary matches current production repeat readers; descriptive interaction only.',[summary]);
   }
  }catch{checks.interactionSourceBinding=check('FAIL','Interaction snapshot, saved summary or current repeat sources were rejected.');}}
 }
 if(input.golden){try{
  let reached=false;let refs:unknown[]=[];
  await verifyGoldenPvReceipt(input.golden,async(trust,cases)=>{reached=true;refs=[input.golden!,{imageDigest:trust.imageDigest,cells:cases.map(c=>c.cell),sources:cases.flatMap(c=>c.sources)}];return false;});
  checks.goldenRetainedBindings=check(reached?'NOT_EVALUATED':'FAIL',reached?'Initial pre-native source/report checks reached; final production rehash, Podman binding and native checker were not evaluated.': 'Golden receipt/trust/source/report bindings were rejected.',[{preNativeReached:reached},...refs]);
 }catch{checks.goldenRetainedBindings=check('FAIL','Golden retained source validation failed.');}}
 const values=Object.values(checks);
 return {schemaVersion:'acg.m2-readonly-evidence.v1',scope:'retained-production-evidence',status:values.some(c=>c.status==='FAIL')?'FAIL' as const:values.every(c=>c.status==='PASS')?'PASS' as const:'NOT_EVALUATED' as const,
  nativeExecuted:false,wholeChipQualified:false,checks};
}
/** Reuse production storage containment methods without initialize() or directory creation. */
export async function openReadOnly(input:EvidenceInput) {
 if(!input.database||!input.storageRoot)throw Error('database and storageRoot are required');
 for(const value of [input.database,input.storageRoot])if(!path.isAbsolute(value)||await fs.realpath(value)!==value)throw Error('Use canonical absolute paths');
 const sqlite=new DatabaseSync(input.database,{readOnly:true});
 try {
  sqlite.exec('PRAGMA query_only=ON; BEGIN');
  const database={sqlite,transaction:()=>{throw Error('Read-only verifier cannot write');}} as unknown as EdaDatabase;
  const storage=new StorageService(input.storageRoot);
  Object.defineProperty(storage,'realRoot',{value:input.storageRoot,writable:false});
  return {repos:makeRepositories(database),storage,close:()=>{sqlite.exec('ROLLBACK');sqlite.close();}};
 }catch(error){sqlite.close();throw error;}
}
export async function main(argv:string[]) {
 if(argv.length!==1||argv[0]==='--help'){console.log('Usage: node --import tsx scripts/verify-m2-evidence.ts INPUT.json\nInput: {database,storageRoot,ownerId,repeat:{candidateId,firstRunId},interactionId,golden:{receipt:{path,sha256},trust:{path,sha256}}}. All evidence selectors optional. No migrations, queue recovery, scheduling or native execution.');return argv[0]==='--help'?0:2;}
 const bytes=await fs.readFile(argv[0]);if(bytes.length>1024*1024)throw Error('Input JSON exceeds 1 MiB');
 const input:unknown=JSON.parse(bytes.toString('utf8'));validateInput(input);
 const context=input.repeat||input.interactionId?await openReadOnly(input):null;
 try {
  const result=await summarizeEvidence(input,context?.repos,context?.storage);
  console.log(JSON.stringify({...result,input:{path:path.resolve(argv[0]),sha256:createHash('sha256').update(bytes).digest('hex')}},null,2));
  return result.status==='FAIL'?1:result.status==='PASS'?0:2;
 }finally{context?.close();}
}
if(process.argv[1]&&path.resolve(process.argv[1])===fileURLToPath(import.meta.url))main(process.argv.slice(2)).then(code=>{process.exitCode=code;}).catch(()=>{console.log(JSON.stringify({schemaVersion:'acg.m2-readonly-evidence.v1',status:'FAIL',reason:'Input or read-only evidence context could not be opened; check canonical paths, schema, permissions and selectors.',nativeExecuted:false}));process.exitCode=1;});
