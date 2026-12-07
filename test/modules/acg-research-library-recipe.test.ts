import {describe,it,expect} from 'vitest';
import {mkdtempSync,writeFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {loadResearchLibraryRecipe} from '../../server/modules/acgCellgen/researchLibraryRecipe.ts';

describe('pre-baseline research library recipe',()=>{
 it('loads fixed common/reference inputs before treatment exists and rejects changed or mismatched manifests',async()=>{
  const dir=mkdtempSync(join(tmpdir(),'research-recipe-'));
  try {
   let n=0;const file=(content:string)=>{const path=join(dir,`f${n++}`);writeFileSync(path,content);return {path,sha256:createHash('sha256').update(content).digest('hex')};};
   const data=file('fixture'),m7=file(JSON.stringify({schemaVersion:'acg.research-library-manifest.v1',height:7,items:[{master:'inv',function:'INV',selector:'inverter'}]})),m9=file(JSON.stringify({schemaVersion:'acg.research-library-manifest.v1',height:9,items:[{master:'inv',function:'INV',selector:'inverter'}]}));
   const q={rtl:data,sdc:data,toolchain:data,flow:data,technology:data,activity:data};
   const e={rtl:[data],top:'top',sdc:data,rc:data,activity:data,case:data,technologyLef:data,toolchain:data,tracks:data,floorplanFixture:data,physicalSupport:data};
   const reference={liberty:data,lef:data};const prototype=file(JSON.stringify({schemaVersion:'acg.research-library-prototype.v1',qualification:{common:q,reference},execution:{common:e,reference}}));
   const point=(manifest:typeof m7)=>({manifest,qualification:data,settings:{assembly:{expectedSite:'research',outputParent:dir,gds:{python:data,sources:[data],timeoutMs:1000}},nativeProfiles:{}}});
   const recipe={schemaVersion:'acg.research-library-recipe.v1',groups:[{id:'research',label:'Research',points:{'h7-v095':point(m7),'h7-v105':point(m7),'h9-v095':point(m9),'h9-v105':point(m9)}}],prototype,referenceGds:[data],stagedConfig:data};
   const valid=file(JSON.stringify(recipe));expect((await loadResearchLibraryRecipe(valid)).groups[0].id).toBe('research');
   const mismatch=structuredClone(recipe);mismatch.groups[0].points['h7-v095'].manifest=m9;await expect(loadResearchLibraryRecipe(file(JSON.stringify(mismatch)))).rejects.toThrow(/height mismatch/);
   writeFileSync(m7.path,'changed');await expect(loadResearchLibraryRecipe(valid)).rejects.toThrow();
  } finally {rmSync(dir,{recursive:true,force:true});}
 });
});
