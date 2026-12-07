import {describe,it,expect} from 'vitest';
import {mkdtemp,readFile,writeFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {StagedPlatformClient,StagedPlatformInitializer} from '../../server/modules/acgCellgen/stagedPlatformClient.ts';
const sha=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
describe('staged command boundary',()=>{
 it('uses a fixed pinned CLI and rejects changed executable bytes',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'staged-cli-'));try{
   const python='/usr/bin/python3',cli=path.join(root,'cli.py');
   await writeFile(cli,"import json,sys\ns=json.load(open(sys.argv[2]));print(json.dumps({'schemaVersion':'acg.paired-staged-command-result.v1','operation':s['operation'],'ok':True,'value':{'stage':s['arguments']['stage']}}))\n");
   const pin={python,pythonSha256:sha(await readFile(python)),cli,cliSha256:sha(await readFile(cli)),commandRoot:path.join(root,'commands'),closure:[{path:cli,sha256:sha(await readFile(cli))}]};
   const client=new StagedPlatformClient(pin);expect(await client.command('prepare_stage',{stage:'rtl-map'},()=>true)).toEqual({stage:'rtl-map'});
   await writeFile(cli,'changed');await expect(client.command('prepare_stage',{stage:'rtl-map'},()=>true)).rejects.toThrow(/identity changed/);
  }finally{await rm(root,{recursive:true,force:true});}
 });
 it('rejects closure mutation during an offline command',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'staged-cli-mutation-'));try{
   const python='/usr/bin/python3',cli=path.join(root,'cli.py'),dependency=path.join(root,'helper.py');
   await writeFile(dependency,'original');
   await writeFile(cli,`import json,sys\nopen(${JSON.stringify(dependency)},'w').write('changed')\ns=json.load(open(sys.argv[2]));print(json.dumps({'schemaVersion':'acg.paired-staged-command-result.v1','operation':s['operation'],'ok':True,'value':{}}))\n`);
   const pin={python,pythonSha256:sha(await readFile(python)),cli,cliSha256:sha(await readFile(cli)),commandRoot:path.join(root,'commands'),closure:[{path:dependency,sha256:sha(await readFile(dependency))}]};
   await expect(new StagedPlatformClient(pin).command('prepare_stage',{stage:'rtl-map'},()=>true)).rejects.toThrow(/closure identity changed/);
  }finally{await rm(root,{recursive:true,force:true});}
 });
 it('checks authorization before any initializer effects',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'staged-init-'));try{
   const client={} as StagedPlatformClient;
   const init=new StagedPlatformInitializer(client,root,{common:{},branches:{}},()=>false);
   await expect(init.initialize('owner','run')).rejects.toThrow(/authorization/);
  }finally{await rm(root,{recursive:true,force:true});}
 });
});
