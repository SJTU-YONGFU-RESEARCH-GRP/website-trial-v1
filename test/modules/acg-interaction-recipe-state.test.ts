import {afterEach,beforeEach,describe,expect,it} from 'vitest';
import {randomUUID} from 'node:crypto';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {InteractionSubmissionRepository,type InteractionSnapshot} from '../../server/modules/acgCellgen/interactionSubmissionRepository.ts';
import {cancelInteractionChildren,interactionLibraryKey} from '../../server/modules/acgCellgen/interactionAdvancement.ts';
import {experimentalIdentity,type AcgExperimentalCatalog} from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import type {StorageService} from '../../server/app/storage/storage.ts';

const ref={path:'/private/recipe-test',sha256:'a'.repeat(64)};
const cfg={imageDigest:'b'.repeat(64),nativeProfile:ref,pdkInventory:ref,generation:{config:ref,rules:ref,netlist:ref},assets:Object.fromEntries(['pvDriver','pvTopCheck','pvFeolDeck','lefWriter','lefLayerMap','lefProfile','modelInventory','modelVariant'].map(k=>[k,ref]))};
const catalog={catalogSha256:'c'.repeat(64),entries:new Map([[7,{ref,config:cfg}],[9,{ref,config:cfg}]])} as unknown as AcgExperimentalCatalog;
describe('initial research library interaction state',()=>{
 let db:EdaDatabase,repos:ReturnType<typeof makeRepositories>,parents:InteractionSubmissionRepository,owner:string,parentId:string;
 beforeEach(()=>{
  db=new EdaDatabase(':memory:');db.migrate();repos=makeRepositories(db);parents=new InteractionSubmissionRepository(repos);
  owner=repos.users.create({username:'recipe-owner',password:'test password',allowedModules:['acg','dtco']}).id;
  const points:InteractionSnapshot['points']=[];
  for(const height of [7,9] as const)for(const scale of [.95,1.05] as const)points.push({coordinate:`h${height}-v${scale===.95?'095':'105'}`,height,scale,identity:experimentalIdentity(catalog,height,scale),configSha256:ref.sha256});
  parentId=parents.reserve(owner,'recipe-state-request-001',{fixed:{cellName:'sky130_inverter',txArrangement:'fold',pinAccessCount:1,pinOffsetPhase:0},points,catalogSha256:catalog.catalogSha256,automation:{kind:'research-library-v1',groupId:'research',recipeRef:ref,stagedConfigRef:ref}}).id;
 });
 afterEach(()=>db.close());
 function preparation(status:string,ordinal=0,preparationOwner=owner){
  const id=randomUUID();
  db.sqlite.prepare('INSERT INTO acg_library_preparations(id,owner_id,request_key,manifest_json,manifest_sha256,catalog_sha256,settings_json,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)').run(id,preparationOwner,interactionLibraryKey(parentId,ordinal),'{}',ref.sha256,catalog.catalogSha256,'{}',status,new Date().toISOString());
  db.sqlite.prepare("UPDATE acg_interaction_workflows SET phase='library-preparation' WHERE submission_id=? AND ordinal=?").run(parentId,ordinal);
  return id;
 }
 it('does not ask for partial-submission recovery before library preparation starts',()=>{
  const view=parents.view(owner,parentId)!;
  expect(view.status).toBe('queued');expect(view.issues).toEqual([]);
  expect(view.children.every(child=>child.workflowId===null)).toBe(true);
 });
 it.each(['queued','running','blocked'] as const)('projects durable %s preparation without creating a redundant cell workflow',status=>{
  const id=preparation(status),view=parents.view(owner,parentId)!;
  expect(view.status).not.toBe('partial');expect(view.issues).toEqual([]);
  expect(view.children[0].automation.libraryPreparation).toMatchObject({id,status});
  if(status==='running')expect(view.status).toBe('running');
  expect((db.sqlite.prepare('SELECT count(*) n FROM acg_cellgen_workflows').get() as {n:number}).n).toBe(0);
  expect(new InteractionSubmissionRepository(repos).view(owner,parentId)).toEqual(view);
 });
 it('reports a blocked parent after all library coordinates stop instead of remaining queued',()=>{
  for(let ordinal=0;ordinal<4;ordinal++)preparation('blocked',ordinal);
  db.sqlite.prepare("UPDATE acg_interaction_workflows SET phase='blocked' WHERE submission_id=?").run(parentId);
  expect(parents.view(owner,parentId)?.status).toBe('blocked');
 });
 it('cancels the preparation found by stable key after a restart without a workflow binding',()=>{
  const id=preparation('queued');
  parents.cancel(owner,parentId);
  cancelInteractionChildren(repos,{} as StorageService,owner,parentId);
  expect((db.sqlite.prepare('SELECT status FROM acg_library_preparations WHERE id=?').get(id) as {status:string}).status).toBe('cancelled');
  expect(new InteractionSubmissionRepository(repos).view(owner,parentId)?.status).toBe('cancelled');
 });
 it('never reads or cancels another owner preparation with the same child key',()=>{
  const foreign=repos.users.create({username:'recipe-other',password:'test password',allowedModules:['acg','dtco']}).id;
  const id=preparation('queued',0,foreign);
  expect(parents.view(owner,parentId)?.children[0].automation.libraryPreparation).toBeUndefined();
  parents.cancel(owner,parentId);cancelInteractionChildren(repos,{} as StorageService,owner,parentId);
  expect((db.sqlite.prepare('SELECT status FROM acg_library_preparations WHERE id=?').get(id) as {status:string}).status).toBe('queued');
 });
});
