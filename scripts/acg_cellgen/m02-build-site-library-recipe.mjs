// node --import tsx scripts/acg_cellgen/m02-build-site-library-recipe.mjs OUTPUT_DIR [--staged-config PATH SHA256] WEB_RELEASE...
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync, mkdirSync, linkSync, mkdtempSync, rmSync, writeFileSync} from 'node:fs';
import {dirname, join, resolve} from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import {loadAcgExperimentalCatalog, catalogCellIdentity} from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import {experimentalSnapshotMatches} from '../../server/modules/acgCellgen/experimentalBootstrap.ts';
import {loadResearchLibraryRecipe} from '../../server/modules/acgCellgen/researchLibraryRecipe.ts';
import {researchLibraryPreflight} from '../../server/modules/acgCellgen/researchLibraryPreflight.ts';

const [out,...files]=process.argv.slice(2);
const points=['h7-v095','h7-v105','h9-v095','h9-v105'];
const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
function read(ref){
  const bytes=readFileSync(ref.path);
  assert.equal(hash(bytes),ref.sha256,ref.path);
  return JSON.parse(bytes);
}
let stagedConfig;
if(files[0]==='--staged-config'){
  const [,file,sha256]=files.splice(0,3);
  assert.ok(file && /^[0-9a-f]{64}$/.test(sha256),'Supply staged configuration path and SHA-256');
  stagedConfig={path:resolve(file),sha256};
  const config=read(stagedConfig);
  assert.equal(config.schemaVersion,'acg.staged-worker-config.v3');
}
assert.ok(out && files.length===4,'Supply output directory and four web releases');
const dir=resolve(out);
mkdirSync(dir,{recursive:true});
const staging=mkdtempSync(join(dir,'.building-'));
function publish(name,data){
  const bytes=JSON.stringify(data,null,2)+'\n';
  const sha256=hash(bytes),path=join(dir,name+'-'+sha256+'.json');
  const temp=join(staging,name+'.json');
  writeFileSync(temp,bytes,{flag:'wx'});
  try{linkSync(temp,path);}catch(error){if(error.code!=='EEXIST')throw error;}
  assert.equal(hash(readFileSync(path)),sha256);
  return {path,sha256};
}

try {
  const releases=new Map(files.map(file=>{
    const release=JSON.parse(readFileSync(file));
    return [release.coordinate,release];
  }));
  assert.deepEqual([...releases.keys()].sort(),points);
  const cells=[],sources=[],definitions={};
  let catalogBase,recipeBase,groupBase;
  for(const coordinate of points){
    const release=releases.get(coordinate),receipt=read(release.library),chain=read(release.chain);
    assert.equal(receipt.coordinate,coordinate);
    assert.equal(chain.view.data.id,release.candidate);
    const {cells:rawCells,...base}=read(receipt.catalog);
    if(catalogBase) assert.deepEqual(base,catalogBase);
    catalogBase=base;
    const {groups,...recipe}=read(receipt.recipe);
    if(recipeBase) assert.deepEqual(recipe,recipeBase);
    recipeBase=recipe;
    const {points:archivedPoints,...group}=groups.find(g=>g.id==='ibex-core-required');
    if(groupBase) assert.deepEqual(group,groupBase);
    groupBase=group;
    const point=archivedPoints[coordinate];
    assert.deepEqual(point.manifest,receipt.preparationManifest);
    const manifest=read(point.manifest);
    assert.equal(manifest.items.length,8);
    const archive=new DatabaseSync(join(dirname(release.chain.path),'isolated.sqlite'),{readOnly:true});
    try{
      const get=archive.prepare('SELECT identity_json FROM acg_cellgen_workflows WHERE id=?');
      for(const item of manifest.items){
        const cell=rawCells.find(c=>c.id===item.catalogEntry);
        assert.equal(cell?.height,manifest.height);
        assert.equal(cell.function,item.function);
        const recorded=receipt.preparation.items.find(row=>row.master===item.id);
        assert.ok(chain.view.data.workflowIds.includes(recorded.childWorkflowId));
        const snapshot=JSON.parse(get.get(recorded.childWorkflowId).identity_json);
        assert.equal(snapshot.catalogSha256,receipt.catalog.sha256);
        assert.equal(snapshot.configSha256,cell.config.sha256);
        item.catalogEntry=cell.id+'_'+coordinate;
        cells.push({...cell,id:item.catalogEntry});
        sources.push({coordinate,selector:item.catalogEntry,snapshot});
      }
    }finally{archive.close();}
    definitions[coordinate]={...point,manifest:publish(coordinate+'-manifest',manifest)};
  }
  const catalogRef=publish('catalog',{...catalogBase,cells});
  const recipeRef=publish('recipe',{...recipeBase,...(stagedConfig?{stagedConfig}:{}),groups:[{...groupBase,points:definitions}]});
  const catalog=await loadAcgExperimentalCatalog(catalogRef,'/usr/bin/podman');
  const recipe=await loadResearchLibraryRecipe(recipeRef);
  for(const coordinate of points){
    const scale=Number(coordinate.slice(4))/100,height=Number(coordinate[1]);
    const readiness=await researchLibraryPreflight(recipe.groups[0],catalog,{arrangement:'fold',count:1,phase:0},{coordinate,scale});
    assert.equal(readiness.ready,true,JSON.stringify(readiness.issues));
    for(const {selector,snapshot} of sources.filter(s=>s.coordinate===coordinate)){
      const {entry,identity}=catalogCellIdentity(catalog,selector,height,scale,'fold',1,0);
      assert.equal(entry.ref.sha256,snapshot.configSha256);
      assert.deepEqual(identity,snapshot.identity);
      assert.ok(experimentalSnapshotMatches(catalog,{...snapshot,catalogSha256:catalogRef.sha256}));
    }
  }
  console.log(JSON.stringify({catalog:catalogRef,recipe:recipeRef,verifiedWorkflows:sources.length}));
} finally {rmSync(staging,{recursive:true,force:true});}
