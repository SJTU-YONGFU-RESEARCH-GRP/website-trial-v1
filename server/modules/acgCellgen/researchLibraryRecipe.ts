import path from 'node:path';
import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {parseLibraryManifest,type LibraryPreparationSettings} from './libraryPreparation.ts';

const coordinates=['h7-v095','h7-v105','h9-v095','h9-v105'] as const;
type Coordinate=typeof coordinates[number];
type RecipePoint={manifest:AcgPairFile;qualification:AcgPairFile;settings:Omit<LibraryPreparationSettings,'scale'|'pinAccessCount'|'pinOffsetPhase'|'arrangement'>};
export type ResearchLibraryRecipe={schemaVersion:'acg.research-library-recipe.v1';groups:Array<{id:string;label:string;points:Record<Coordinate,RecipePoint>}>;prototype:AcgPairFile;referenceGds:AcgPairFile[];stagedConfig:AcgPairFile};
const object=(x:unknown):x is Record<string,unknown>=>!!x&&typeof x==='object'&&!Array.isArray(x);
const exact=(x:unknown,keys:readonly string[]):x is Record<string,unknown>=>object(x)&&Object.keys(x).sort().join(',')===[...keys].sort().join(',');
const ref=(x:unknown):x is AcgPairFile=>exact(x,['path','sha256'])&&typeof x.path==='string'&&path.isAbsolute(x.path)&&path.normalize(x.path)===x.path&&typeof x.sha256==='string'&&/^[a-f0-9]{64}$/.test(x.sha256);
const eq=(a:AcgPairFile,b:AcgPairFile)=>a.path===b.path&&a.sha256===b.sha256;
export function researchLibraryRecipeRef():AcgPairFile|null {
 const p=process.env.EDA_ACG_RESEARCH_LIBRARY_RECIPE_PATH,h=process.env.EDA_ACG_RESEARCH_LIBRARY_RECIPE_SHA256;
 return p&&h?{path:p,sha256:h}:null;
}
/** The prototype has common/reference inputs only. It cannot act as an executable plan. */
export async function loadResearchLibraryRecipe(recipeRef:AcgPairFile):Promise<ResearchLibraryRecipe>{
 const value:unknown=JSON.parse((await verifiedFile(recipeRef)).toString('utf8'));
 if(!exact(value,['schemaVersion','groups','prototype','referenceGds','stagedConfig'])||value.schemaVersion!=='acg.research-library-recipe.v1'||!Array.isArray(value.groups)||!value.groups.length||value.groups.length>32||![value.prototype,value.stagedConfig].every(ref)||!Array.isArray(value.referenceGds)||!value.referenceGds.length||!value.referenceGds.every(ref))throw Error('Invalid research library recipe');
 const prototype:unknown=JSON.parse((await verifiedFile(value.prototype as AcgPairFile)).toString('utf8'));
 if(!exact(prototype,['schemaVersion','qualification','execution'])||prototype.schemaVersion!=='acg.research-library-prototype.v1'||!exact(prototype.qualification,['common','reference'])||!exact(prototype.execution,['common','reference']))throw Error('Invalid research library prototype');
 const q=prototype.qualification,e=prototype.execution;
 if(!object(q.common)||!object(e.common))throw Error('Invalid research library prototype inputs');
 const qc=q.common,ec=e.common;
 const qKeys=['rtl','sdc','toolchain','flow','technology','activity'];
 const eKeys=['rtl','top','sdc','rc','activity','case','technologyLef','toolchain','tracks','floorplanFixture','physicalSupport'];
 if(!exact(q.common,qKeys)||!qKeys.every(k=>ref(qc[k]))||!exact(e.common,eKeys)||!Array.isArray(e.common.rtl)||!e.common.rtl.length||!e.common.rtl.every(ref)||typeof e.common.top!=='string'||!e.common.top.trim()||!eKeys.filter(k=>!['rtl','top'].includes(k)).every(k=>ref(ec[k]))||!exact(q.reference,['liberty','lef'])||!exact(e.reference,['liberty','lef'])||![q.reference.liberty,q.reference.lef,e.reference.liberty,e.reference.lef].every(ref))throw Error('Invalid research library prototype inputs');
 for(const k of ['sdc','toolchain','activity'])if(!eq(qc[k] as AcgPairFile,ec[k] as AcgPairFile))throw Error('Prototype common input mismatch');
 for(const k of ['liberty','lef'])if(!eq(q.reference[k] as AcgPairFile,e.reference[k] as AcgPairFile))throw Error('Prototype reference mismatch');
 const inputs=[...Object.values(q.common),...e.common.rtl,...Object.entries(e.common).filter(([k])=>!['rtl','top'].includes(k)).map(([,v])=>v),...Object.values(q.reference)] as AcgPairFile[];
 const ids=new Set<string>();
 for(const group of value.groups){
  if(!exact(group,['id','label','points'])||typeof group.id!=='string'||!/^[A-Za-z0-9_-]{1,64}$/.test(group.id)||ids.has(group.id)||typeof group.label!=='string'||!group.label.trim()||group.label.length>120||!exact(group.points,coordinates))throw Error('Invalid research library group');ids.add(group.id);
  for(const coordinate of coordinates){const point=group.points[coordinate];
   if(!exact(point,['manifest','qualification','settings'])||!ref(point.manifest)||!ref(point.qualification)||!exact(point.settings,['assembly','nativeProfiles'])||!exact(point.settings.assembly,['expectedSite','outputParent','gds'])||typeof point.settings.assembly.expectedSite!=='string'||!point.settings.assembly.expectedSite||typeof point.settings.assembly.outputParent!=='string'||!path.isAbsolute(point.settings.assembly.outputParent)||!object(point.settings.nativeProfiles)||!exact(point.settings.assembly.gds,['python','sources','timeoutMs'])||!ref(point.settings.assembly.gds.python)||!Array.isArray(point.settings.assembly.gds.sources)||!point.settings.assembly.gds.sources.every(ref)||!Number.isSafeInteger(point.settings.assembly.gds.timeoutMs)||Number(point.settings.assembly.gds.timeoutMs)<1000||Number(point.settings.assembly.gds.timeoutMs)>120000)throw Error('Invalid research library point');
   const profiles=point.settings.nativeProfiles;for(const [hash,asset] of Object.entries(profiles))if(!ref(asset)||hash!==asset.sha256)throw Error('Invalid recipe native profile');
   const manifest=parseLibraryManifest(await verifiedFile(point.manifest));if(manifest.height!==Number(coordinate[1]))throw Error('Recipe manifest height mismatch');
   inputs.push(point.manifest,point.qualification,point.settings.assembly.gds.python,...point.settings.assembly.gds.sources,...Object.values(profiles) as AcgPairFile[]);
  }
 }
 await Promise.all([...inputs,...value.referenceGds as AcgPairFile[],value.stagedConfig as AcgPairFile].map(r=>verifiedFile(r,64*1024*1024)));
 await verifiedFile(value.prototype as AcgPairFile);await verifiedFile(recipeRef);
 return value as ResearchLibraryRecipe;
}
