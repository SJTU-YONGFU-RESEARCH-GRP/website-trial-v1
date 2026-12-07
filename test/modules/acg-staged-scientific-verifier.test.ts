import {describe,it,expect} from 'vitest';
import {mkdir,mkdtemp,writeFile,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {StagedScientificVerifier} from '../../server/modules/acgCellgen/stagedScientificVerifier.ts';
const sha=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
describe('private staged scientific verifier',()=>{
 it('assembles the per-run qualification request once all four replay inputs exist',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'staged-qualification-'));
  try{
   async function store(file:string,value:unknown){
    const bytes=Buffer.from(JSON.stringify(value));await writeFile(file,bytes);return {path:file,sha256:sha(bytes)};
   }
   const models={reference:await store(path.join(root,'official.lib'),'official'),treatment:await store(path.join(root,'research.lib'),'research')};
   const recipeFile=path.join(root,'recipe.json'),recipe=await store(recipeFile,{branches:{reference:{liberty:models.reference},treatment:{liberty:models.treatment}}});
   const run=await store(path.join(root,'run.json'),{root,recipe});
   const inputs=path.join(root,'scientific-inputs'),output=path.join(root,'sequential-qualification-request.json');
   await mkdir(inputs);
   const roles:Record<string,{path:string;sha256:string}>={};
   const calls:string[]=[];
   const verifier=new StagedScientificVerifier({command:async(op:string)=>{
    calls.push(op);
    if(op==='scientific_availability')return {available:true,status:'REGISTRY_AVAILABLE',run};
    if(op==='materialize_scientific')return {};
    return {schemaVersion:'acg.fresh-paired-final.v1',status:'SCIENTIFIC_ACCEPTANCE_PENDING',result:null};
   }} as never);
   expect(await verifier.verify('o','id',run,()=>true)).toEqual({missingInputs:['domain','constraints','power','latch']});
   for(const role of ['domain','constraints','power'])roles[role]=await store(path.join(inputs,role+'.json'),{role});
   expect(await verifier.verify('o','id',run,()=>true)).toEqual({missingInputs:['latch']});
   await expect(readFile(output)).rejects.toMatchObject({code:'ENOENT'});
   expect(calls).toEqual(['scientific_availability','scientific_availability']);
   roles.latch=await store(path.join(inputs,'latch.json'),{role:'latch'});
   const original=await readFile(recipeFile);
   await writeFile(recipeFile,'{}');
   await expect(verifier.verify('o','id',run,()=>true)).rejects.toThrow('Scientific recipe changed');
   await expect(readFile(output)).rejects.toMatchObject({code:'ENOENT'});
   await writeFile(recipeFile,original);
   await Promise.all([verifier.verify('o','id',run,()=>true),verifier.verify('o','id',run,()=>true)]);
   expect(JSON.parse(await readFile(output,'utf8'))).toEqual({schemaVersion:'acg.sequential.actual-qualification-request.v1',...roles,serializedModels:models});
   expect(calls.filter(op=>op==='verify_final')).toHaveLength(2);
  }finally{await rm(root,{recursive:true,force:true});}
 });
 it('keeps an unavailable registry read-only',async()=>{const root=await mkdtemp(path.join(tmpdir(),'staged-scientific-'));try{const file=path.join(root,'run.json'),bytes=Buffer.from('{}');await writeFile(file,bytes);const calls:string[]=[];const v=new StagedScientificVerifier({command:async(op)=>{calls.push(op);return {status:'SCIENTIFIC_REGISTRY_UNAVAILABLE',available:false,run:{path:file,sha256:sha(bytes)}};}} as never);expect(await v.verify('o','i',{path:file,sha256:sha(bytes)},()=>true)).toBe('registry-unavailable');expect(calls).toEqual(['scientific_availability']);}finally{await rm(root,{recursive:true,force:true});}});
 it('retains a verified candidate without overwriting conflicting evidence',async()=>{const root=await mkdtemp(path.join(tmpdir(),'staged-scientific-'));try{const file=path.join(root,'run.json'),bytes=Buffer.from('{}');await writeFile(file,bytes);await writeFile(path.join(root,'sequential-qualification-request.json'),'{}');const artifact={path:path.join(root,'a'),sha256:'a'.repeat(64)};let calls:string[]=[];const client={command:async(op:string)=>{calls.push(op);if(op==='scientific_availability')return {status:'REGISTRY_AVAILABLE',available:true,run:{path:file,sha256:sha(bytes)}};if(op==='materialize_scientific')return {};return {schemaVersion:'acg.fresh-paired-final.v1',scientificStatus:'SCIENTIFIC_PAIR_COMPLETE',result:{x:1},branches:{reference:{artifacts:{sta:artifact}},treatment:{artifacts:{sta:artifact}}}};}};const v=new StagedScientificVerifier(client as never),ref={path:file,sha256:sha(bytes)};const value=await v.verify('o','i',ref,()=>true);if(!value||typeof value==='string')throw Error('Expected verified candidate');expect(value.seal.sha256).toBe(sha(await readFile(value.seal.path)));expect(calls).toEqual(['scientific_availability','materialize_scientific','verify_final']);await writeFile(value.seal.path,'conflict');calls=[];await expect(v.verify('o','i',ref,()=>true)).rejects.toThrow('Conflicting scientific candidate');}finally{await rm(root,{recursive:true,force:true});}});
 it('reconciles an existing materialization before final verification',async()=>{const root=await mkdtemp(path.join(tmpdir(),'staged-scientific-'));try{const file=path.join(root,'run.json'),bytes=Buffer.from('{}'),ref={path:file,sha256:sha(bytes)};await writeFile(file,bytes);await writeFile(path.join(root,'sequential-qualification-request.json'),'{}');await mkdir(path.join(root,'scientific-materialized'));const calls:string[]=[];let rejectMaterialization=false;const v=new StagedScientificVerifier({command:async(op:string)=>{calls.push(op);if(op==='scientific_availability')return {status:'REGISTRY_AVAILABLE',available:true,run:ref};if(op==='materialize_scientific'){if(rejectMaterialization)throw Error('incomplete materialization');return {};}return {schemaVersion:'acg.fresh-paired-final.v1',status:'SCIENTIFIC_ACCEPTANCE_PENDING',result:null};}} as never);expect(await v.verify('o','i',ref,()=>true)).toBeNull();expect(calls).toEqual(['scientific_availability','materialize_scientific','verify_final']);calls.length=0;rejectMaterialization=true;await expect(v.verify('o','i',ref,()=>true)).rejects.toThrow('incomplete materialization');expect(calls).toEqual(['scientific_availability','materialize_scientific']);}finally{await rm(root,{recursive:true,force:true});}});
 it('rejects lost authority before touching scientific outputs',async()=>{const root=await mkdtemp(path.join(tmpdir(),'staged-scientific-'));try{const file=path.join(root,'run.json'),bytes=Buffer.from('{}');await writeFile(file,bytes);let live=true;const v=new StagedScientificVerifier({command:async()=>{live=false;return {status:'REGISTRY_AVAILABLE',available:true,run:{path:file,sha256:sha(bytes)}};}} as never);await expect(v.verify('o','i',{path:file,sha256:sha(bytes)},()=>live)).rejects.toThrow('authorization lost');}finally{await rm(root,{recursive:true,force:true});}});
});
