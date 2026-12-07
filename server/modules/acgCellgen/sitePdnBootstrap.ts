import type {Repositories} from '../../app/db/repositories.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {createSitePdnAdapter,type SitePdnRuntimeConfig} from './sitePdnRuntime.ts';

/** Administrator config only: HTTP callers cannot choose executables or source. */
export async function loadSitePdnRuntimeConfig(env:NodeJS.ProcessEnv=process.env):Promise<SitePdnRuntimeConfig|null>{
 const p=env.EDA_ACG_SITE_PDN_CONFIG,h=env.EDA_ACG_SITE_PDN_CONFIG_SHA256;
 if(!p&&!h)return null;
 if(!p||!h)throw Error('Both SITE/PG config path and hash are required');
 const configRef={path:p,sha256:h};const raw=JSON.parse((await verifiedFile(configRef,1024*1024)).toString('utf8')) as unknown;
 if(!raw||typeof raw!=='object'||Array.isArray(raw)||Object.keys(raw).sort().join(',')!=='fixtureClosure,fixtureSource,klayout,measurementClosure,measurementSource,openroad,schemaVersion,timeoutSeconds,wrapper')throw Error('Invalid SITE/PG administrator configuration');
 const q=raw as Record<string,unknown>;
 const ref=(x:unknown)=>{if(!x||typeof x!=='object'||Array.isArray(x)||Object.keys(x).sort().join(',')!=='path,sha256'||typeof (x as {path?:unknown}).path!=='string'||typeof (x as {sha256?:unknown}).sha256!=='string')throw Error('Invalid SITE/PG configuration reference');return x as {path:string;sha256:string};};
 if(q.schemaVersion!=='acg.site-pdn-runtime.v1'||!Number.isSafeInteger(q.timeoutSeconds)||Number(q.timeoutSeconds)<1||Number(q.timeoutSeconds)>7200)throw Error('Invalid SITE/PG configuration');
 const closure=(x:unknown)=>{if(!Array.isArray(x)||!x.length)throw Error('Invalid SITE/PG source closure');const a=x.map(ref);if(new Set(a.map(v=>v.path)).size!==a.length)throw Error('Duplicate SITE/PG source');return a;};
 const fixtureSource=ref(q.fixtureSource),measurementSource=ref(q.measurementSource),fixtureClosure=closure(q.fixtureClosure),measurementClosure=closure(q.measurementClosure);if(!fixtureClosure.some(x=>x.path===fixtureSource.path&&x.sha256===fixtureSource.sha256)||!measurementClosure.some(x=>x.path===measurementSource.path&&x.sha256===measurementSource.sha256))throw Error('SITE/PG producer source not in closure');
 const config:SitePdnRuntimeConfig={wrapper:ref(q.wrapper),openroad:ref(q.openroad),klayout:ref(q.klayout),fixtureSource,measurementSource,fixtureClosure,measurementClosure,timeoutSeconds:Number(q.timeoutSeconds),configRef};
 return config;
}

/** Same immutable server configuration is used for job construction and execution. */
export async function configuredSitePdnAdapter(repos:Repositories,env:NodeJS.ProcessEnv=process.env){
 const config=await loadSitePdnRuntimeConfig(env);
 return config ? createSitePdnAdapter(repos,config) : null;
}
