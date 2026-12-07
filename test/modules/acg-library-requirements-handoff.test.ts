import {describe,it,expect,vi} from 'vitest';
import {mkdtempSync,writeFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {LibraryPreparation} from '../../server/modules/acgCellgen/libraryPreparation.ts';
import * as inputs from '../../server/modules/acgCellgen/candidateWorkflowInputs.ts';
import * as assembly from '../../server/modules/acgCellgen/researchLibraryAssembly.ts';
import type {AcgExperimentalCatalog} from '../../server/modules/acgCellgen/experimentalCatalog.ts';
const ref={path:'/private/config',sha256:'a'.repeat(64)};
const cfg={imageDigest:'b'.repeat(64),nativeProfile:ref,pdkInventory:ref,generation:{config:ref,rules:ref,netlist:ref},assets:Object.fromEntries(['pvDriver','pvTopCheck','pvFeolDeck','lefWriter','lefLayerMap','lefProfile','modelInventory','modelVariant'].map(k=>[k,ref]))};
const catalog={catalogSha256:'c'.repeat(64),entries:new Map([[7,{ref,config:cfg}],[9,{ref,config:cfg}]]),cells:new Map([['inv7',{id:'inv7',master:'template_master',function:'INV',subckt:'subckt',height:7,ref,config:cfg}]])} as unknown as AcgExperimentalCatalog;
describe('v2 requirement durable handoff',()=>{it('persists actual master, revalidates and assembles it after restart; changed proof fails closed',async()=>{
 const dir=mkdtempSync(join(tmpdir(),'requirement-handoff-')),db=new EdaDatabase(':memory:');db.migrate();const repos=makeRepositories(db),owner=repos.users.create({username:'req-owner',password:'valid password',allowedModules:['acg','dtco']}).id;
 const file=(name:string,x:string)=>{const path=join(dir,name);writeFileSync(path,x);return {path,sha256:createHash('sha256').update(x).digest('hex')};};
 const manifest=file('requirements.json',JSON.stringify({schemaVersion:'acg.research-library-requirements.v2',height:7,items:[{id:'logical_inv',function:'INV',sourceOfficialMaster:'official_inv',catalogEntry:'inv7'}],unsupported:[]}));const block=(name:string)=>`cell (${name}) { pin(A) { direction : input; } pin(Y) { direction : output; function : "!A"; } }`;const lib=(cell:string)=>`library(test) { time_unit : "1ns"; capacitive_load_unit(1,pf); voltage_unit : "1V"; current_unit : "1mA"; ${block(cell)} }`;const referenceLiberty=file('official.lib',lib('official_inv'));const actualLiberty=file('research.lib',lib('actual_research_master'));const characterization=file('char.json',JSON.stringify({schemaVersion:'acg.char-bridge-result.v1',accepted:true,code:'PASS',kpi_snapshot:{diagnosis:{issues:[],mismatches:[],metricCount:1,comparedMetrics:['delay']},directMetrics:{delay:1},libcharxMetrics:{delay:1}},artifacts:{scanLibcharLiberty:{sha256:actualLiberty.sha256}}}));
 try{const storage={} as any,settings={scale:1 as const,pinAccessCount:1 as const,pinOffsetPhase:0 as const,arrangement:'fold' as const,nativeProfiles:{},referenceLiberty,assembly:{expectedSite:'research',outputParent:dir,gds:{python:ref,sources:[],timeoutMs:1000}}};
  const api=new LibraryPreparation(repos,storage,()=>true),id=await api.create(owner,'requirements-request-001',manifest,catalog,settings);await api.tick(owner,id,catalog,()=>true);const row=api.get(owner,id)!.items[0];expect(row.master).toBe('logical_inv');expect(row.status).toBe('running');
  db.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='awaiting-qualification' WHERE id=?").run(String(row.workflow_id));
  vi.spyOn(inputs,'resolveCandidateWorkflowInputs').mockImplementation(async(_r,_s,_o,ids)=>({cells:ids.map(workflowId=>({workflowId,masterName:'actual_research_master',liberty:actualLiberty,evidence:{characterization}}))}) as any);
  const assemble=vi.spyOn(assembly,'assembleOwnedResearchLibrary').mockResolvedValue({status:'constructed',eligible:false,manifest:ref} as any);
  const resumed=new LibraryPreparation(repos,storage,()=>true);await resumed.tick(owner,id,catalog,()=>true);expect(resumed.get(owner,id)!.items[0]).toMatchObject({status:'complete',actual_master:'actual_research_master'});expect(resumed.get(owner,id)!.items[0].binding_json).toBeTruthy();
  const proof=String(resumed.get(owner,id)!.items[0].binding_json);db.sqlite.prepare('UPDATE acg_library_preparation_items SET binding_json=? WHERE preparation_id=?').run('{}',id);await expect(resumed.assemble(owner,id,()=>true)).rejects.toThrow('binding changed');expect(assemble).not.toHaveBeenCalled();
  db.sqlite.prepare('UPDATE acg_library_preparation_items SET binding_json=? WHERE preparation_id=?').run(proof,id);await resumed.assemble(owner,id,()=>true);expect(assemble.mock.calls[0][2].requiredMasters).toEqual(['actual_research_master']);expect(resumed.get(owner,id)!.preparation.status).toBe('constructed');
 }finally{vi.restoreAllMocks();db.close();rmSync(dir,{recursive:true,force:true});}
});});
