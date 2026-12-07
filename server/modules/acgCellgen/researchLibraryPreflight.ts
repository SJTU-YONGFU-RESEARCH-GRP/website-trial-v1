import type {AcgRecipeReadiness,AcgRecipeReadinessIssue} from '../../../shared/contracts/acgCandidates.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {parseLibraryManifest} from './libraryPreparation.ts';
import {supportsCatalogGeometry,catalogCellIdentity,experimentalIdentity,type AcgExperimentalCatalog,type CatalogCell} from './experimentalCatalog.ts';
import type {ResearchLibraryRecipe} from './researchLibraryRecipe.ts';

type Controls={arrangement:'fold'|'interdigit';count:1|2;phase:0|1};
/**
 * Configuration dispatchability only; no claim of successful generation or qualification.
 * Combinational (legacy / native-MR) items keep their historical codes. Retained catalog sources
 * (`generationSource` other than `native-mr`) report `generation-source-missing`, add
 * `producer-not-integrated` when the class characterization producer is absent or not bound, and never claim a
 * native-profile binding because no native MR profile exists for them. A declared retained-layout entry with both
 * a class producer binding and its loaded runtime configuration is dispatchable (no issue).
 */
export async function researchLibraryPreflight(group:ResearchLibraryRecipe['groups'][number],catalog:AcgExperimentalCatalog,controls:Controls, sample?:{coordinate:keyof typeof group.points;scale:number}):Promise<AcgRecipeReadiness>{
 const issues:AcgRecipeReadinessIssue[]=[];
 for(const coordinate of ['h7-v095','h7-v105','h9-v095','h9-v105'] as const){
  if(sample && sample.coordinate!==coordinate)continue;
  const point=group.points[coordinate], manifest=parseLibraryManifest(await verifiedFile(point.manifest));
  const height=coordinate.startsWith('h7')?7:9,scale=sample?.scale ?? (coordinate.endsWith('095')?.95:1.05);
  const requirementsV3=String((manifest.requirements as {schemaVersion?:unknown}|undefined)?.schemaVersion)==='acg.research-library-requirements.v3';
  for(const item of manifest.items){
   const issue=(code:string,message:string)=>issues.push({coordinate,master:item.master,code,message});
   if(manifest.height!==height){issue('height-mismatch','Manifest height does not match the coordinate.');continue;}
   if(item.selector==='unsupported'){issue('unsupported','No supported generation source is configured for this master.');continue;}
   if(item.selector==='inverter'||item.selector==='nand2'){
    let identity;
    try{
     if(item.selector==='nand2' && height!==9)throw Error('unsupported');
     const entry=item.selector==='inverter'?catalog.entries.get(height):catalog.arrangementEntry;
     if(!entry)throw Error('unsupported');
     identity=experimentalIdentity(catalog,height,scale,item.selector==='inverter'?'sky130_inverter':'sky130_fd_sc_hd__nand2_2',controls.arrangement,controls.count,controls.phase);
    }catch{issue('catalog-entry-unavailable','No catalog entry supports this coordinate and selected controls.');continue;}
    if(!Object.hasOwn(point.settings.nativeProfiles,identity.nativeProfileSha256))issue('native-profile-missing','The selected generation identity has no configured native profile.');
    continue;
   }
   const entry=catalog.cells?.get(item.selector);
   if(!entry){issue('catalog-entry-unavailable','No catalog entry supports this coordinate and selected controls.');continue;}
   const generationSource=entry.generationSource??'native-mr';
   const runtimeLayout=(entry as CatalogCell).retainedLayout;
   const producerKey=entry.charCategory==='transparent-latch'?'latchProducer':entry.charCategory==='sequential'?'sequentialProducer':'staticChar';
   if(generationSource==='retained-layout' && runtimeLayout){
    if (!supportsCatalogGeometry(entry,height,controls.arrangement,controls.count,controls.phase)) {
      issue('catalog-entry-unavailable','The retained layout does not support the selected height, transistor arrangement, and pin access settings.');
      continue;
    }
    // A declared retained-layout runtime cell is dispatchable once its class producer is actually bound to the
    // loaded runtime configuration; a missing/differing binding is a precise dispatch gap, not a load failure here.
    const runtimeProducer=(runtimeLayout.charRuntime as unknown as Record<string,{sha256:string}|undefined>)[producerKey];
    const declared=entry.charSemantics?.producer;
    if(entry.charCategory !== 'combinational' && (!declared || !runtimeProducer || declared.sha256!==runtimeProducer.sha256)){issue('producer-not-integrated',`The declared '${producerKey}' characterization producer binding is missing or differs for this retained-layout cell.`);continue;}
    if ((entry.charCategory === 'sequential' || entry.charCategory === 'transparent-latch')
        && scale!==1 && !runtimeLayout.charRuntime.coordinateTemplates?.[String(scale)]) {
      issue('coordinate-measurement-missing', 'No measured characterization request is bound to threshold scale ' + scale + '.');
      continue;
    }
   }else if(generationSource==='retained-derivative' || generationSource==='retained-input' || generationSource==='retained-layout'){
    const retained=(entry as CatalogCell).retained;
    const detail=entry.sourceAbsenceReason?` Source absence: ${entry.sourceAbsenceReason.replace(/\.$/,'')}.`:retained?` Retained provenance: ${retained.provenancePath}.`:'';
    const derivative=(entry as CatalogCell).derivative;
    const layout=(entry as CatalogCell).retained?.config?.layoutGeneration;
    const bound=derivative?` Source-bound derivative producer and request are bound (request ${derivative.request.sha256}); platform generation stage integration is pending.`:layout?` Declared retained-layout producer and request are bound (request ${layout.request.sha256}); platform library dispatch is pending.`:'';
    issue('generation-source-missing',`No platform generation producer exists for generationSource '${generationSource}'.${detail}${bound}`);
    // A declared producer bound in charSemantics is integrated; only an absent producer binding is a dispatch gap.
    if(entry.charSemantics?.producer===undefined)issue('producer-not-integrated',`The required characterization producer '${producerKey}' is not integrated for this catalog entry.`);
    if(requirementsV3 && item.function!==entry.function)issue('semantics-mismatch','Catalog function or cell-class semantics do not match the required function.');
    continue;
   }
   if(requirementsV3 && entry.function!==item.function){issue('semantics-mismatch','Catalog function or cell-class semantics do not match the required function.');continue;}
   let identity;
   try{
    const selected=catalogCellIdentity(catalog,item.selector,height,scale,controls.arrangement,controls.count,controls.phase);
    if((!manifest.requirements && selected.entry.master!==item.master) || selected.entry.function!==item.function){issue('requirement-mismatch','Catalog entry does not match the required master and function.');continue;}
    identity=selected.identity;
   }catch{issue('catalog-entry-unavailable','No catalog entry supports this coordinate and selected controls.');continue;}
   if(generationSource!=='retained-layout' && !Object.hasOwn(point.settings.nativeProfiles,identity.nativeProfileSha256))issue('native-profile-missing','The selected generation identity has no configured native profile.');
  }
 }
 return {ready:issues.length===0,issues};
}
