import {canonical} from './pairedReports.ts';
import { createHash, randomUUID } from 'node:crypto';
import { execFile } from 'node:child_process';
import { mkdir, readFile, writeFile, realpath } from 'node:fs/promises';
import path from 'node:path';
import { promisify } from 'node:util';

const execute = promisify(execFile);
const COMMANDS = ['create_recipe','create_run','prepare_stage','check_stage','cleanup','no_inner_attempt_receipt','cancel','cancellation_status','materialize_scientific','verify_final','scientific_availability'] as const;
export type StagedCommand = typeof COMMANDS[number];
/** Server-owned configuration only; never populated from an HTTP request. */
export type StagedPlatformPin = Readonly<{python:string;pythonSha256:string;cli:string;cliSha256:string;commandRoot:string;closure:ReadonlyArray<{path:string;sha256:string}>}>;
const sha = (data:Buffer|string) => createHash('sha256').update(data).digest('hex');
const digest = (s:string) => /^[a-f0-9]{64}$/.test(s);

/** Offline command client. Deliberately provides no native dispatch or activation API. */
export class StagedPlatformClient {
 constructor(private readonly pin:StagedPlatformPin) {
  if (![pin.python,pin.cli,pin.commandRoot].every(p=>path.isAbsolute(p)&&path.normalize(p)===p) || !digest(pin.pythonSha256) || !digest(pin.cliSha256) || !pin.closure.length || pin.closure.some(r=>!path.isAbsolute(r.path)||path.normalize(r.path)!==r.path||!digest(r.sha256))) throw new Error('Invalid server-owned staged platform pin');
 }
 async command(operation:StagedCommand, args:Record<string,unknown>, live:()=>boolean):Promise<unknown> {
  const requireLive=()=>{if(!live())throw new Error('Staged authorization or worker fence lost');};
  requireLive();
  if (!COMMANDS.includes(operation)) throw new Error('Staged command unavailable');
  const [python,cli]=await Promise.all([readFile(this.pin.python),readFile(this.pin.cli)]);
  if(sha(python)!==this.pin.pythonSha256 || sha(cli)!==this.pin.cliSha256) throw new Error('Staged executable identity changed');
  for(const ref of this.pin.closure)if(sha(await readFile(ref.path))!==ref.sha256)throw new Error('Staged closure identity changed');
  requireLive();
  await mkdir(this.pin.commandRoot,{recursive:true,mode:0o700});
  if(await realpath(this.pin.commandRoot)!==this.pin.commandRoot)throw new Error('Staged command root changed');
  requireLive();
  const command=Buffer.from(JSON.stringify({schemaVersion:'acg.paired-staged-command.v1',operation,arguments:args}));
  if(command.length>1048576)throw new Error('Staged command too large');
  const filename=path.join(this.pin.commandRoot,`${randomUUID()}.json`);
  requireLive();
  await writeFile(filename,command,{flag:'wx',mode:0o600});
  requireLive();
  if(sha(await readFile(this.pin.python))!==this.pin.pythonSha256 || sha(await readFile(this.pin.cli))!==this.pin.cliSha256)throw new Error('Staged executable identity changed');
  for(const ref of this.pin.closure)if(sha(await readFile(ref.path))!==ref.sha256)throw new Error('Staged closure identity changed');
  requireLive();
  const {stdout}=await execute(this.pin.python,[this.pin.cli,'_command',filename,sha(command)],{
   env:{PATH:'/usr/bin:/bin',LANG:'C.UTF-8',PYTHONDONTWRITEBYTECODE:'1'},timeout:300000,maxBuffer:1048576,encoding:'utf8',
  });
  requireLive();
  if(sha(await readFile(this.pin.python))!==this.pin.pythonSha256 || sha(await readFile(this.pin.cli))!==this.pin.cliSha256)throw new Error('Staged executable identity changed');
  for(const ref of this.pin.closure)if(sha(await readFile(ref.path))!==ref.sha256)throw new Error('Staged closure identity changed');
  requireLive();
  const result=JSON.parse(stdout) as Record<string,unknown>;
  if(!result || result.schemaVersion!=='acg.paired-staged-command-result.v1' || result.operation!==operation || result.ok!==true || !Object.hasOwn(result,'value')) throw new Error('Invalid staged command result');
  return result.value;
 }
}

/** Server-supplied immutable recipe inputs, never request-body values. */
export type StagedRecipeInputs = Readonly<{common:Record<string,unknown>;branches:Record<string,unknown>}>;
type Ref = {path:string;sha256:string};
async function checkedRef(value:unknown, expectedPath:string):Promise<Ref> {
 if(!value || typeof value!=='object' || Array.isArray(value))throw new Error('Invalid staged reference');
 const item=value as Record<string,unknown>;
 if(Object.keys(item).sort().join(',')!=='path,sha256' || item.path!==expectedPath || typeof item.sha256!=='string' || !digest(item.sha256) || sha(await readFile(expectedPath))!==item.sha256)throw new Error('Changed staged reference');
 return {path:expectedPath,sha256:item.sha256};
}
/** Fresh, deterministic owner/run namespace; a partially initialized namespace fails closed. */
export class StagedPlatformInitializer {
 constructor(private readonly client:StagedPlatformClient,private readonly trustedRoot:string,private readonly inputs:StagedRecipeInputs,private readonly live:(owner:string,run:string)=>boolean,private readonly resourcePool?:Ref,private readonly strictRecipe=false) {
  if(!path.isAbsolute(trustedRoot)||path.normalize(trustedRoot)!==trustedRoot)throw new Error('Invalid trusted root');
 }
 async initialize(owner:string,run:string):Promise<{recipe:Ref;commonLockSha256:string;run:Ref}> {
  if(!owner || !run)throw new Error('Missing owner/run identity');
  const requireLive=()=>{if(!this.live(owner,run))throw new Error('Staged authorization or worker fence lost');};
  requireLive();
  if(await realpath(this.trustedRoot)!==this.trustedRoot)throw new Error('Staged trusted root changed');
  requireLive();
  const root=path.join(this.trustedRoot,sha(JSON.stringify([owner,run])));
  await mkdir(root,{recursive:false,mode:0o700});
  requireLive();
  const recipePath=path.join(root,'recipe.json');
  const recipe=await checkedRef(await this.client.command('create_recipe',{common:this.inputs.common,branches:this.inputs.branches,output:recipePath},()=>this.live(owner,run)),recipePath);
  requireLive();
  const value=JSON.parse((await readFile(recipe.path)).toString('utf8')) as Record<string,unknown>;
  if(typeof value.commonLockSha256!=='string'||!digest(value.commonLockSha256))throw new Error('Invalid common lock');
  if(this.strictRecipe&&(canonical(value.common)!==canonical(this.inputs.common)||canonical(value.branches)!==canonical(this.inputs.branches)))throw new Error('Created recipe differs from staged submission');
  requireLive();
  const runPath=path.join(root,'run','run.json');
  const pool=this.resourcePool?await checkedRef(this.resourcePool,this.resourcePool.path):undefined;
  requireLive();
  const runArgs:Record<string,unknown>={recipe_ref:recipe,output_root:path.dirname(runPath)};
  if(pool)runArgs.resource_pool_ref=pool;
  const runRef=await checkedRef(await this.client.command('create_run',runArgs,()=>this.live(owner,run)),runPath);
  requireLive();
  return {recipe,commonLockSha256:value.commonLockSha256,run:runRef};
 }
}
