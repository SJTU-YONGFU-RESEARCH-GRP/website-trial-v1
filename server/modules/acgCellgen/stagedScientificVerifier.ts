import {scientificInputs,type ScientificInput} from '../../../shared/contracts/acgPairedIbex.ts';
import {createHash,randomUUID} from 'node:crypto';
import {open,readFile,realpath,link,unlink,lstat} from 'node:fs/promises';
import path from 'node:path';
import type {StagedFinalVerifier} from './stagedFinalizer.ts';
import type {HashedRef} from './stagedJournal.ts';
import type {StagedPlatformClient} from './stagedPlatformClient.ts';

const sha=(v:Buffer)=>createHash('sha256').update(v).digest('hex');
const object=(v:unknown):Record<string,unknown>=>{if(!v||typeof v!=='object'||Array.isArray(v))throw Error('Invalid scientific result');return v as Record<string,unknown>;};
const reference=(v:unknown):HashedRef=>{const r=object(v);if(Object.keys(r).sort().join(',')!=='path,sha256'||typeof r.path!=='string'||!path.isAbsolute(r.path)||path.normalize(r.path)!==r.path||typeof r.sha256!=='string'||!/^[a-f0-9]{64}$/.test(r.sha256))throw Error('Invalid scientific artifact');return r as HashedRef;};
async function retainScientificFile(destination:string,bytes:Buffer,guard:()=>void){
 const temporary=path.join(path.dirname(destination),'.scientific-'+randomUUID());
 guard();
 const handle=await open(temporary,'wx',0o600);
 try{
  try{await handle.writeFile(bytes);await handle.sync();}finally{await handle.close();}
  guard();
  try{await link(temporary,destination);}catch(error){if((error as NodeJS.ErrnoException).code!=='EEXIST')throw error;}
  if(await realpath(destination)!==destination||!(await readFile(destination)).equals(bytes))throw Error('Conflicting scientific candidate or request');
  guard();
 }finally{await unlink(temporary);}
}

async function prepareQualification(run:HashedRef,root:string,guard:()=>void):Promise<ScientificInput[]>{
 const destination=path.join(root,'sequential-qualification-request.json');
 try{
  const stat=await lstat(destination);
  if(!stat.isFile()||await realpath(destination)!==destination)throw Error('Invalid qualification request');
  return [];
 }catch(error){if((error as NodeJS.ErrnoException).code!=='ENOENT')throw error;}
 const roles:Record<string,HashedRef>={};
 const missingInputs:ScientificInput[]=[];
 for(const role of scientificInputs){
  const file=path.join(root,'scientific-inputs',role+'.json');
  try{
   if(await realpath(file)!==file||!(await lstat(file)).isFile())throw Error('Invalid scientific input');
   const bytes=await readFile(file);
   object(JSON.parse(bytes.toString('utf8')));
   roles[role]={path:file,sha256:sha(bytes)};
  }catch(error){if((error as NodeJS.ErrnoException).code!=='ENOENT')throw error;
   missingInputs.push(role);}
 }
 if(missingInputs.length)return missingInputs;
 const runBytes=await readFile(run.path);
 const identity=object(JSON.parse(runBytes.toString('utf8')));
 if(sha(runBytes)!==run.sha256||identity.root!==root)throw Error('Scientific run identity changed');
 const recipeRef=reference(identity.recipe);
 if(await realpath(recipeRef.path)!==recipeRef.path)throw Error('Invalid scientific recipe');
 const recipeBytes=await readFile(recipeRef.path);
 if(sha(recipeBytes)!==recipeRef.sha256)throw Error('Scientific recipe changed');
 const recipe=object(JSON.parse(recipeBytes.toString('utf8'))),branches=object(recipe.branches);
 const models:Record<string,HashedRef>={};
 for(const branch of ['reference','treatment'])models[branch]=reference(object(branches[branch]).liberty);
 const request={schemaVersion:'acg.sequential.actual-qualification-request.v1',...roles,serializedModels:models};
 await retainScientificFile(destination,Buffer.from(JSON.stringify(request)+'\n'),guard);
 return [];
}

/** Private source-pinned bridge. The finalizer remains the sole publication authority. */
export class StagedScientificVerifier implements StagedFinalVerifier {
 constructor(private readonly client:Pick<StagedPlatformClient,'command'>){}
 async verify(_owner:string,_id:string,run:HashedRef,live:()=>boolean){
  const guard=()=>{if(!live())throw Error('Scientific authorization lost');};guard();
  const runRef=reference(run),root=path.dirname(runRef.path);
  if(path.basename(runRef.path)!=='run.json'||await realpath(root)!==root||await realpath(runRef.path)!==runRef.path||sha(await readFile(runRef.path))!==runRef.sha256)throw Error('Scientific run identity changed');guard();
  const availability=object(await this.client.command('scientific_availability',{run_ref:runRef},live));guard();
  const availableRun=reference(availability.run);
  if(typeof availability.available!=='boolean'||availability.status!==(availability.available?'REGISTRY_AVAILABLE':'SCIENTIFIC_REGISTRY_UNAVAILABLE')||availableRun.path!==runRef.path||availableRun.sha256!==runRef.sha256)throw Error('Invalid scientific availability');
  if(!availability.available)return 'registry-unavailable' as const;
  const missingInputs=await prepareQualification(runRef,root,guard);guard();
  if(missingInputs.length)return {missingInputs};
  // The producer revalidates and reconciles an existing materialization atomically.
  guard();await this.client.command('materialize_scientific',{run_ref:runRef},live);
  guard();const result=object(await this.client.command('verify_final',{run_ref:runRef},live));guard();
  if(result.schemaVersion!=='acg.fresh-paired-final.v1')throw Error('Invalid scientific verifier schema');
  if(result.status==='SCIENTIFIC_ACCEPTANCE_PENDING'&&result.result===null)return null;
  if(result.scientificStatus!=='SCIENTIFIC_PAIR_COMPLETE'||!result.result)throw Error('Scientific verification did not complete');
  const source=object(result.branches),branches={} as Record<'reference'|'treatment',{artifacts:Record<string,HashedRef>}>;
  if(Object.keys(source).sort().join(',')!=='reference,treatment')throw Error('Two scientific branches required');
  for(const kind of ['reference','treatment'] as const){const values=object(object(source[kind]).artifacts),artifacts:Record<string,HashedRef>={};for(const [role,value] of Object.entries(values))artifacts[role]=reference(value);branches[kind]={artifacts};}
  const bytes=Buffer.from(JSON.stringify(result)+'\n');if(bytes.length>2*1024*1024)throw Error('Scientific result too large');
  const destination=path.join(root,'scientific-final-candidate.json');
  await retainScientificFile(destination,bytes,guard);
  return {seal:{path:destination,sha256:sha(bytes)},branches};
 }
}
