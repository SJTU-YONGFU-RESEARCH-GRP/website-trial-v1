import {afterEach,describe,expect,it} from 'vitest';
import {mkdtempSync,writeFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {loadResearchLibraryRecipe} from '../../server/modules/acgCellgen/researchLibraryRecipe.ts';

const roots:string[]=[];
afterEach(()=>{for(const root of roots.splice(0))rmSync(root,{recursive:true,force:true});});
function fixture(){
 const root=mkdtempSync(join(tmpdir(),'acg-recipe-negative-'));roots.push(root);let ordinal=0;
 const file=(content:string)=>{const path=join(root,`asset-${ordinal++}`);writeFileSync(path,content);return {path,sha256:createHash('sha256').update(content).digest('hex')};};
 const json=(value:unknown)=>file(JSON.stringify(value));
 const data=file('common fixture'),gds=file('official reference fixture');
 const reference={liberty:data,lef:data};
 const prototype=json({schemaVersion:'acg.research-library-prototype.v1',qualification:{common:{rtl:data,sdc:data,toolchain:data,flow:data,technology:data,activity:data},reference},execution:{common:{rtl:[data],top:'fixture',sdc:data,rc:data,activity:data,case:data,technologyLef:data,toolchain:data,tracks:data,floorplanFixture:data,physicalSupport:data},reference}});
 const point=(height:7|9)=>({manifest:json({schemaVersion:'acg.research-library-manifest.v1',height,items:[{master:'inv',function:'INV',selector:'inverter'}]}),qualification:data,settings:{assembly:{expectedSite:`research${height}`,outputParent:root,gds:{python:data,sources:[data],timeoutMs:1000}},nativeProfiles:{}}});
 const recipe={schemaVersion:'acg.research-library-recipe.v1',groups:[{id:'research',label:'Research',points:{'h7-v095':point(7),'h7-v105':point(7),'h9-v095':point(9),'h9-v105':point(9)}}],prototype,referenceGds:[gds],stagedConfig:data};
 return {recipe,json,prototype,gds};
}

describe('research recipe frozen reference sources',()=>{
 it.each(['missing','empty'] as const)('rejects %s official GDS before preparing a library',async mode=>{
  const f=fixture();const recipe:Record<string,unknown>={...f.recipe};
  if(mode==='missing')delete recipe.referenceGds;else recipe.referenceGds=[];
  await expect(loadResearchLibraryRecipe(f.json(recipe))).rejects.toThrow(/Invalid research library recipe/);
 });
 it('rejects the wrong official GDS digest even with a valid recipe digest',async()=>{
  const f=fixture();f.recipe.referenceGds[0]={...f.gds,sha256:'0'.repeat(64)};
  await expect(loadResearchLibraryRecipe(f.json(f.recipe))).rejects.toThrow();
 });
 it('rejects a recipe replaced after its reference was frozen',async()=>{
  const f=fixture(),ref=f.json(f.recipe);
  await expect(loadResearchLibraryRecipe(ref)).resolves.toMatchObject({schemaVersion:'acg.research-library-recipe.v1'});
  writeFileSync(ref.path,JSON.stringify({...f.recipe,groups:[]}));
  await expect(loadResearchLibraryRecipe(ref)).rejects.toThrow();
 });
 it('rejects prototype replacement while the outer recipe stays intact',async()=>{
  const f=fixture(),ref=f.json(f.recipe);
  await expect(loadResearchLibraryRecipe(ref)).resolves.toMatchObject({prototype:f.prototype});
  writeFileSync(f.prototype.path,'{}');
  await expect(loadResearchLibraryRecipe(ref)).rejects.toThrow();
 });
 it('rejects changed official GDS after successful configuration loading',async()=>{
  const f=fixture(),ref=f.json(f.recipe);
  await expect(loadResearchLibraryRecipe(ref)).resolves.toMatchObject({referenceGds:[f.gds]});
  writeFileSync(f.gds.path,'different reference geometry');
  await expect(loadResearchLibraryRecipe(ref)).rejects.toThrow();
 });
});
