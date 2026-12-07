import type {AcgExperimentalCatalog} from './experimentalCatalog.ts';
import {LibraryPreparation,type LibraryPreparationSettings} from './libraryPreparation.ts';

type PreparationFailure = {preparationId:string;stage:'catalog'|'preparation'|'assembly';message:string};
type ReportFailure = (failure:PreparationFailure)=>void;

/** Server runtime owns catalog resolution and the worker fence; no HTTP input is used here. */
export class LibraryPreparationCoordinator {
 private busy=false;
 constructor(private readonly preparation:LibraryPreparation,private readonly loadCatalog:()=>Promise<AcgExperimentalCatalog>,private readonly ownsFence:()=>boolean,private readonly reportFailure:ReportFailure=failure=>console.error('Library preparation failed',failure)){}
 async tickAll():Promise<void>{
  if(this.busy || !this.ownsFence())return;this.busy=true;
  try {
   const rows=this.preparation.repos.database.sqlite.prepare("SELECT id,owner_id,status,settings_json FROM acg_library_preparations WHERE status IN ('queued','running','cancelling') OR (status='blocked' AND assembly_json IS NULL AND EXISTS (SELECT 1 FROM acg_library_preparation_items i WHERE i.preparation_id=acg_library_preparations.id AND i.status IN ('pending','running'))) OR (status='ready-for-assembly' AND json_type(settings_json,'$.assembly')='object') ORDER BY created_at LIMIT 8").all() as Array<{id:string;owner_id:string;status:string;settings_json:string}>;
   let catalog: AcgExperimentalCatalog | undefined;
   for(const row of rows){
    if(!this.ownsFence())return;
    let stage:PreparationFailure['stage']='catalog';
    try {
     if(row.status==='cancelling'){this.preparation.cancel(row.owner_id,row.id);continue;}
     catalog ??= await this.loadCatalog();
     if(!this.ownsFence())return;
     stage='preparation';
     await this.preparation.tick(row.owner_id,row.id,catalog,this.ownsFence);
     if(!this.ownsFence())return;
     const current=this.preparation.get(row.owner_id,row.id);
     if(current?.preparation.status==='ready-for-assembly'){
      const settings=JSON.parse(row.settings_json) as LibraryPreparationSettings;
      if(settings.assembly){stage='assembly';await this.preparation.assemble(row.owner_id,row.id,this.ownsFence);}
     }
    } catch(error) {
     if(!this.ownsFence())continue;
     if(stage==='assembly')this.preparation.failAssembly(row.owner_id,row.id);
     else this.preparation.fail(row.owner_id,row.id);
     this.reportFailure({preparationId:row.id,stage,message:error instanceof Error?error.message:String(error)});
    }
   }
  }finally{this.busy=false;}
 }
}

/** Optional production factory: absence of an administrator catalog keeps preparation disabled. */
export async function createLibraryPreparationCoordinator(repos:import('../../app/db/repositories.ts').Repositories,storage:import('../../app/storage/storage.ts').StorageService,ownsFence:()=>boolean,reportFailure?:ReportFailure):Promise<LibraryPreparationCoordinator|null>{
 const {experimentalCatalogRef}=await import('./experimentalBootstrap.ts');
 const ref=experimentalCatalogRef();if(!ref)return null;
 const {loadAcgExperimentalCatalog}=await import('./experimentalCatalog.ts');
 return new LibraryPreparationCoordinator(new LibraryPreparation(repos,storage),()=>loadAcgExperimentalCatalog(ref,'/usr/bin/podman'),ownsFence,reportFailure);
}
