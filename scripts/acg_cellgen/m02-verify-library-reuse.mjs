// Replay library preparation against a copy of a published workflow's DB and original result files.
import fs from 'node:fs/promises';
import path from 'node:path';
import { createHash, randomUUID } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import { EdaDatabase } from '../../server/app/db/database.ts';
import { makeRepositories } from '../../server/app/db/repositories.ts';
import { StorageService } from '../../server/app/storage/storage.ts';
import { verifiedFile } from '../../server/modules/acgCellgen/diagnosticConfig.ts';
import { loadAcgExperimentalCatalog } from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import { LibraryPreparation } from '../../server/modules/acgCellgen/libraryPreparation.ts';

const [file,outArg] = process.argv.slice(2);
const out=path.resolve(outArg);
await fs.mkdir(out,{mode:0o700});
const receipt=JSON.parse(await fs.readFile(file));
const recipe=JSON.parse(await verifiedFile(receipt.recipe));
const {cell_height_tracks:height,vth0Scale:scale}=receipt.identity.variables;
const point=recipe.groups[0].points['h'+height+'-v'+(scale===0.95?'095':'105')];
const manifest=JSON.parse(await verifiedFile(point.manifest));
const requirement=manifest.items.find(i=>i.catalogEntry===receipt.cell);
const bytes=Buffer.from(JSON.stringify({...manifest,items:[requirement],unsupported:[]}));
const ref={path:path.join(out,'requirement.json'),sha256:createHash('sha256').update(bytes).digest('hex')};
await fs.writeFile(ref.path,bytes);
const target=path.join(out,'db.sqlite');
const source=new DatabaseSync(receipt.databasePath);
try { source.prepare('VACUUM INTO ?').run(target); } finally { source.close(); }
const db=new EdaDatabase(target);
try {
 const repos=makeRepositories(db);
 const storage=new StorageService(receipt.storageRoot);
 await storage.initialize();
 process.env.EDA_ACG_EXPERIMENTAL_OWNER_IDS=receipt.ownerId;
 const service=new LibraryPreparation(repos,storage);
 const catalog=await loadAcgExperimentalCatalog(receipt.catalog,'/usr/bin/podman');
 const proto=JSON.parse(await verifiedFile(recipe.prototype));
 const settings={...point.settings,scale,pinAccessCount:1,pinOffsetPhase:0,arrangement:'fold',
    referenceLiberty:proto.qualification.reference.liberty};
 const count=()=>db.sqlite.prepare('select count(*) n from acg_cellgen_workflows').get().n;
 const jobs=()=>db.sqlite.prepare('select count(*) n from jobs').get().n;
 const before=count(), originalJobs=jobs();
 const submit=async s=>{
   const id=await service.create(receipt.ownerId,randomUUID(),ref,catalog,s);
   await service.tick(receipt.ownerId,id,catalog,()=>true);
   return service.get(receipt.ownerId,id).items[0];
 };
 const same=await submit(settings);
 if(same.status!=='complete'||same.workflow_id!==receipt.workflow.id||before!==count()||jobs()!==originalJobs)
   throw Error('Matching publication not reused');
 const jobsAfterMatch=jobs();
 const changed=await submit({...settings,scale:scale===0.95?1.05:0.95});
 if(changed.status!=='running'||changed.workflow_id===same.workflow_id||count()!==before+1)
   throw Error('Different threshold must reserve a new workflow');
 db.sqlite.prepare("update acg_cellgen_stages set artifacts_json='[]' where workflow_id=? and ordinal=0").run(receipt.workflow.id);
 const missing=await submit(settings);
 if(missing.status!=='running'||missing.workflow_id===same.workflow_id||count()!==before+2)
   throw Error('Missing publication evidence must reserve a new workflow');
 await fs.writeFile(path.join(out,'reuse.json'),JSON.stringify({cell:receipt.cell,scale,
   sourceWorkflow:receipt.workflow.id,matched:same.workflow_id,matchedStatus:same.status,
   jobsBefore:originalJobs,jobsAfterMatch,missingEvidenceWorkflow:missing.workflow_id,otherThresholdWorkflow:changed.workflow_id,
   otherThresholdStatus:changed.status},null,2)+'\n');
} finally { db.close(); }
