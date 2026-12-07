import {describe,expect,it} from 'vitest';
import {mkdtempSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {LibraryPreparation,RETAINED_SOURCE_ISSUE} from '../../server/modules/acgCellgen/libraryPreparation.ts';
import type {AcgExperimentalCatalog} from '../../server/modules/acgCellgen/experimentalCatalog.ts';

const ref={path:'/private/config',sha256:'a'.repeat(64)};
const cfg={imageDigest:'b'.repeat(64),nativeProfile:ref,pdkInventory:ref,generation:{config:ref,rules:ref,netlist:ref},assets:Object.fromEntries(['pvDriver','pvTopCheck','pvFeolDeck','lefWriter','lefLayerMap','lefProfile','modelInventory','modelVariant'].map(k=>[k,ref]))};

/** Catalog v3-shaped fixture: one native combinational cell, one retained-derivative tie, one retained-input tie. */
const catalog={
  catalogSha256:'c'.repeat(64),
  entries:new Map([[7,{ref,config:cfg}],[9,{ref,config:cfg}]]),
  cells:new Map([
    ['inv7',{id:'inv7',master:'template_master',function:'INV',subckt:'subckt',height:7,ref,config:cfg,charCategory:'combinational'}],
    ['tie7',{id:'tie7',master:'tie_master',function:'TIEHI',subckt:'subckt_tie',height:7,ref,config:cfg,charCategory:'static-tie',generationSource:'retained-derivative'}],
    ['tielo7',{id:'tielo7',master:'tielo_master',function:'TIELO',subckt:'subckt_tielo',height:7,ref,config:null,charCategory:'static-tie',generationSource:'retained-input',sourceAbsenceReason:'No real retained input bound for this position'}],
  ]),
} as unknown as AcgExperimentalCatalog;

const manifestV3=(referenceLiberty:{path:string;sha256:string})=>({
  schemaVersion:'acg.research-library-requirements.v3',
  height:7,
  items:[
    {id:'logical_inv',function:'INV',sourceOfficialMaster:'sky130_fd_sc_hd__inv_1',catalogEntry:'inv7'},
    {id:'logical_tiehi',function:'TIEHI',sourceOfficialMaster:'sky130_fd_sc_hd__conb_1',catalogEntry:'tie7'},
    {id:'logical_tielo',function:'TIELO',sourceOfficialMaster:'sky130_fd_sc_hd__conb_1',catalogEntry:'tielo7'},
  ],
  unsupported:[],
});

describe('library preparation accepts v3 requirements and blocks retained-generation items',()=>{
  it('dispatches native-mr items, terminal-blocks retained items with the specific issue, and refuses assembly',async()=>{
    const dir=mkdtempSync(join(tmpdir(),'prep-v3-')),db=new EdaDatabase(':memory:');db.migrate();
    const repos=makeRepositories(db),owner=repos.users.create({username:'prep-v3-owner',password:'valid password',allowedModules:['acg','dtco']}).id;
    const file=(name:string,x:string)=>{const path=join(dir,name);writeFileSync(path,x);return {path,sha256:createHash('sha256').update(x).digest('hex')};};
    const referenceLiberty=file('official.lib','library(test) { time_unit : "1ns"; }');
    const manifest=file('requirements-v3.json',JSON.stringify(manifestV3(referenceLiberty)));
    const settings={scale:1 as const,pinAccessCount:1 as const,pinOffsetPhase:0 as const,arrangement:'fold' as const,nativeProfiles:{},referenceLiberty};
    try{
      const api=new LibraryPreparation(repos,{} as never,()=>true);
      const id=await api.create(owner,'requirements-v3-request-001',manifest,catalog,settings);
      await api.tick(owner,id,catalog,()=>true);
      const state=api.get(owner,id)!;
      const item=(master:string)=>state.items.find(row=>row.master===master)!;
      // native-mr requirement dispatches through the existing workflow reservation path
      expect(item('logical_inv')).toMatchObject({master:'logical_inv',status:'running'});
      expect(typeof item('logical_inv').workflow_id).toBe('string');
      // retained-derivative and retained-input entries are terminal-blocked, never dispatched
      expect(item('logical_tiehi')).toMatchObject({master:'logical_tiehi',status:'unsupported',issue:RETAINED_SOURCE_ISSUE});
      expect(item('logical_tielo')).toMatchObject({master:'logical_tielo',status:'unsupported',issue:RETAINED_SOURCE_ISSUE});
      expect(item('logical_tiehi').workflow_id).toBeNull();
      expect(item('logical_tielo').workflow_id).toBeNull();
      expect(RETAINED_SOURCE_ISSUE).toBe('No platform generation producer for retained source (generation-source-missing)');
      expect(state.preparation.status).toBe('blocked');
      // exactly one workflow (the native item) was reserved; retained entries never reached catalogCellIdentity
      const count=db.sqlite.prepare('SELECT COUNT(*) AS c FROM acg_cellgen_workflows').get() as {c:number};
      expect(count.c).toBe(1);
      // assembly refuses to run on a blocked preparation
      await expect(api.assemble(owner,id,()=>true)).rejects.toThrow('Library assembly unavailable');
      // idempotent replay keeps the same state
      await api.tick(owner,id,catalog,()=>true);
      expect(api.get(owner,id)!.preparation.status).toBe('blocked');
      expect(api.get(owner,id)!.items.find(row=>row.master==='logical_tiehi')!.issue).toBe(RETAINED_SOURCE_ISSUE);
    }finally{db.close();rmSync(dir,{recursive:true,force:true});}
  });
});
