import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {DatabaseSync} from 'node:sqlite';
import {loadStartupProfile,startupEnvironment,startupPhase,validateStartupEnvironment} from '../worker/startupProfile.ts';
import {scheduledStartupWork} from '../worker/startupGuard.ts';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../..');process.chdir(root);
const [mode,profilePath,sha256,...extra]=process.argv.slice(2);
if(!['check','api','worker','web'].includes(mode)||!profilePath||!sha256||extra.length)throw Error('Usage: node --import tsx server/cli/acg-stack.ts check|api|worker|web ABSOLUTE_PROFILE SHA256');
const profile=await loadStartupProfile({path:profilePath,sha256});validateStartupEnvironment(profile);
const env=startupEnvironment(profile);
if(mode==='check'){
 const db=new DatabaseSync(profile.databasePath,{readOnly:true});
 try{process.stdout.write(JSON.stringify({schemaVersion:'acg.stack-startup-check.v1',profileSha256:sha256,startupPhase:startupPhase(profile),configSchemasChecked:true,deepRuntimeAdmission:'not-executed',scheduledWork:scheduledStartupWork(db),embeddedWorker:false,activation:false})+'\n');}finally{db.close();}
}else{
 if(!process.execve)throw Error('This startup entry requires Node 24 on a Unix host with execve');
 const target=mode==='api'?['--import','tsx',path.join(root,'server/index.ts')]:mode==='worker'?['--import','tsx',path.join(root,'server/worker/main.ts')]:[path.join(root,'node_modules/vite/bin/vite.js'),'--host','::','--port','3000','--strictPort'];
 // Replace this process: no extra worker, shell, daemon, restart loop or lost child signal boundary.
 process.execve(process.execPath,[process.execPath,...target],Object.fromEntries(Object.entries(env).filter((r):r is [string,string]=>typeof r[1]==='string')));
}
