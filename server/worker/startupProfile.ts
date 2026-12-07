import {createHash} from 'node:crypto';
import {createReadStream} from 'node:fs';
import {lstat,readFile,realpath} from 'node:fs/promises';
import path from 'node:path';
import {loadConfig} from '../app/config.ts';
type Ref={path:string;sha256:string};
const schemas={experimental:'acg.experimental-catalog.v1',candidate:'acg.candidate-config.v1',staged:'acg.staged-worker-config.v3',sitePdn:'acg.site-pdn-runtime.v1'} as const;
type StartupConfigs=Record<'experimental'|'staged'|'sitePdn',Ref>&({candidate:Ref;researchLibraryRecipe?:never}|{candidate?:never;researchLibraryRecipe:Ref});
export type StartupProfile={schemaVersion:'acg.stack-startup.v1';environment:'development'|'production';storageRoot:string;databasePath:string;publicOrigin:string;experimentalOwners:string[];configs:StartupConfigs};
export function startupPhase(profile:StartupProfile):'library-preparation'|'candidate-execution'{return profile.configs.researchLibraryRecipe?'library-preparation':'candidate-execution';}
const object=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
const exact=(v:Record<string,unknown>,keys:string[])=>Object.keys(v).sort().join(',')===keys.sort().join(',');
async function canonical(p:unknown,directory=false):Promise<string>{
 if(typeof p!=='string'||!path.isAbsolute(p)||path.normalize(p)!==p)throw Error('Startup path must be absolute and canonical');
 const s=await lstat(p);if(s.isSymbolicLink()||!(directory?s.isDirectory():s.isFile())||await realpath(p)!==p)throw Error('Startup path type or canonical identity differs');return p;
}
async function pinnedJson(ref:Ref):Promise<unknown>{
 if(!object(ref)||!exact(ref,['path','sha256'])||typeof ref.sha256!=='string'||!/^[a-f0-9]{64}$/.test(ref.sha256))throw Error('Invalid startup reference');
 const p=await canonical(ref.path),s=await lstat(p);if(s.size>1024*1024)throw Error('Startup JSON exceeds 1 MiB');
 const bytes=await readFile(p);if(bytes.length>1024*1024||createHash('sha256').update(bytes).digest('hex')!==ref.sha256)throw Error('Startup JSON hash differs');
 return JSON.parse(bytes.toString('utf8'));
}
/** No database writes, module construction, Podman inspection or native execution. */
export async function loadStartupProfile(ref:Ref):Promise<StartupProfile>{
 const v=await pinnedJson(ref);
 if(!object(v)||!exact(v,['schemaVersion','environment','storageRoot','databasePath','publicOrigin','experimentalOwners','configs'])||v.schemaVersion!=='acg.stack-startup.v1'||!['development','production'].includes(String(v.environment))||!object(v.configs)||!(exact(v.configs,Object.keys(schemas))||exact(v.configs,['experimental','researchLibraryRecipe','staged','sitePdn'])))throw Error('Invalid startup profile schema');
 await canonical(v.storageRoot,true);await canonical(v.databasePath);
 if(typeof v.publicOrigin!=='string'){throw Error('Invalid startup origin');}
 const u=new URL(v.publicOrigin);if(!['http:','https:'].includes(u.protocol)||u.origin!==v.publicOrigin||u.username||u.password)throw Error('Invalid startup origin');
 if(!Array.isArray(v.experimentalOwners)||!v.experimentalOwners.length||v.experimentalOwners.some(x=>typeof x!=='string'||!/^[A-Za-z0-9_-]{1,128}$/.test(x))||new Set(v.experimentalOwners).size!==v.experimentalOwners.length)throw Error('Invalid startup owners');
 for(const [name,schema] of Object.entries(schemas)){
  if(name==='candidate'&&!v.configs.candidate)continue;
  const ref=v.configs[name] as Ref,c=await pinnedJson(ref);
  const extendedCatalog = name==='experimental' && object(c) && ['acg.experimental-catalog.v2','acg.experimental-catalog.v3','acg.experimental-single-height.v1'].includes(String(c.schemaVersion));
  if(!object(c)||(c.schemaVersion!==schema&&!extendedCatalog))throw Error('Startup '+name+' schema differs');
  if(extendedCatalog){
   // V2 adds cell-specific assets: validate their actual semantics and transitive refs, not only the version string.
   const {loadAcgExperimentalCatalog}=await import('../modules/acgCellgen/experimentalCatalog.ts');
   await loadAcgExperimentalCatalog(ref,'/usr/bin/podman');
  }
 }
 if(v.configs.researchLibraryRecipe){
  const recipeRef=v.configs.researchLibraryRecipe as Ref;await pinnedJson(recipeRef);
  const {loadResearchLibraryRecipe}=await import('../modules/acgCellgen/researchLibraryRecipe.ts');
  const recipe=await loadResearchLibraryRecipe(recipeRef),staged=v.configs.staged as Ref;
  if(recipe.stagedConfig.path!==staged.path||recipe.stagedConfig.sha256!==staged.sha256)throw Error('Startup recipe staged configuration differs');
 }
 return v as unknown as StartupProfile;
}
export function startupEnvironment(profile:StartupProfile,inherited:NodeJS.ProcessEnv=process.env):NodeJS.ProcessEnv{
 const env={...inherited};
 // Preserve other site features. Only disable the legacy ACG fallbacks that conflict with this stack.
 for(const key of ['EDA_ACG_DIAGNOSTIC_CONFIG','EDA_ACG_DIAGNOSTIC_SHA256','EDA_ACG_PAIRED_CONFIG_PATH','EDA_ACG_PAIRED_CONFIG_SHA256'])delete env[key];
 const keys={experimental:['EDA_ACG_EXPERIMENTAL_CATALOG_PATH','EDA_ACG_EXPERIMENTAL_CATALOG_SHA256'],candidate:['EDA_ACG_CANDIDATE_CONFIG_PATH','EDA_ACG_CANDIDATE_CONFIG_SHA256'],staged:['EDA_ACG_STAGED_CONFIG_PATH','EDA_ACG_STAGED_CONFIG_SHA256'],sitePdn:['EDA_ACG_SITE_PDN_CONFIG','EDA_ACG_SITE_PDN_CONFIG_SHA256']};
 for(const name of Object.keys(keys) as (keyof typeof keys)[]){const [p,h]=keys[name],ref=profile.configs[name];if(ref){env[p]=ref.path;env[h]=ref.sha256;}else{delete env[p];delete env[h];}}
 const recipe=profile.configs.researchLibraryRecipe;
 for(const [key,value] of Object.entries({EDA_ACG_RESEARCH_LIBRARY_RECIPE_PATH:recipe?.path,EDA_ACG_RESEARCH_LIBRARY_RECIPE_SHA256:recipe?.sha256})){if(value)env[key]=value;else delete env[key];}
 return {...env,NODE_ENV:profile.environment,EDA_STORAGE_ROOT:profile.storageRoot,EDA_DATABASE_PATH:profile.databasePath,EDA_PUBLIC_ORIGIN:profile.publicOrigin,EDA_ACG_EXPERIMENTAL_OWNER_IDS:profile.experimentalOwners.join(','),EDA_EMBED_WORKER:'0',VITE_SUPERVISE_BACKEND:'0',EDA_WORKER_REQUIRE_IDLE:'1',EDA_HOST:'127.0.0.1',EDA_PORT:'3001'};
}
export async function hashStartupFile(p:string):Promise<Ref>{
 await canonical(p);const h=createHash('sha256');for await(const b of createReadStream(p))h.update(b);return {path:p,sha256:h.digest('hex')};
}
export function validateStartupEnvironment(profile:StartupProfile):void {loadConfig(startupEnvironment(profile,{}));}
