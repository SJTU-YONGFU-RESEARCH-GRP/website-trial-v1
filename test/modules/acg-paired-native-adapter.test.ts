import {createHash} from 'node:crypto';
import {describe,it,expect,vi} from 'vitest';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {AcgPairedIbexRepository} from '../../server/modules/acgCellgen/pairedRepository.ts';
import {createPairedNativeAdapter} from '../../server/modules/acgCellgen/pairedNativeRuntime.ts';
const mocks=vi.hoisted(()=>({load:vi.fn()}));
vi.mock('../../server/modules/acgCellgen/pairedRuntimeConfig.ts',()=>({loadPairedRuntimeConfig:mocks.load}));
describe('paired native adapter',()=>{
 it('accepts only the server-derived request and rejects injected process environments',async()=>{
  const db=new EdaDatabase(':memory:');db.migrate();const repos=makeRepositories(db),owner=repos.users.create({username:'pair-native-owner',password:'valid test password'}).id;
  const now=new Date().toISOString(),plan={schemaVersion:'fixture'},request={timeoutSeconds:7100,branch:'reference'};
  db.sqlite.prepare("INSERT INTO acg_paired_ibex_runs(id,owner_id,request_key,plan_sha256,plan_json,status,created_at) VALUES(?,?,?,?,?,'queued',?)").run('run',owner,'request-key-123456','a'.repeat(64),JSON.stringify(plan),now);
  db.sqlite.prepare("INSERT INTO acg_paired_ibex_branches(id,run_id,kind,status,created_at) VALUES(?,?,'reference','pending',?)").run('branch','run',now);
  const journal=new AcgPairedIbexRepository(repos,{} as never),branch=journal.claim(owner,'run','reference')!;
  mocks.load.mockResolvedValue({plan,planSha256:'a'.repeat(64),requests:{reference:request},python:{path:'/usr/bin/python3.12'},driver:{path:'/locked/paired_ibex.py'}});
  const adapter=createPairedNativeAdapter({path:'/locked/config',sha256:'b'.repeat(64)},repos);
  const tool={id:'python',toolId:'acg-paired-python',enabled:true,executablePath:'/usr/bin/python3.12',interpreterPath:null,entryPoint:null,environmentNames:[],timeoutSeconds:7200};
  const file={relativePath:'paired-request.json',sha256:createHash('sha256').update(JSON.stringify(request)).digest('hex')};
  const context={job:{id:branch.jobId,ownerId:owner,toolConfigurations:[tool]},files:[file]} as never;
  try {
   expect((await adapter.validateDraft(context)).valid).toBe(true);
   expect((await adapter.buildPlan(context)).steps[0].process?.argv).toEqual(['/locked/paired_ibex.py','--input','input/paired-request.json','--output','output/paired']);
   tool.environmentNames.push('PYTHONPATH');await expect(adapter.buildPlan(context)).rejects.toThrow(/environment/);
   tool.environmentNames.length=0;file.sha256='0'.repeat(64);expect((await adapter.validateDraft(context)).valid).toBe(false);
   file.sha256=createHash('sha256').update(JSON.stringify(request)).digest('hex');
   let release!:()=>void,started!:()=>void;const entered=new Promise<void>(resolve=>{started=resolve;}),gate=new Promise<void>(resolve=>{release=resolve;});
   mocks.load.mockImplementationOnce(async()=>{started();await gate;return {plan,planSha256:'a'.repeat(64),requests:{reference:request},python:{path:'/usr/bin/python3.12'},driver:{path:'/locked/paired_ibex.py'}};});
   const validating=adapter.validateDraft(context);await entered;repos.users.patch(owner,{allowedModules:['acg']});release();expect((await validating).valid).toBe(false);
  }finally{db.close();vi.clearAllMocks();}
 });
});
