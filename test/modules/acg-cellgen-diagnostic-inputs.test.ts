import {describe,it,expect} from 'vitest';
import {mkdtemp,writeFile,rm,mkdir} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {buildGenerationInputs} from '../../server/modules/acgCellgen/generationInputs.ts';
import {buildModelVariantInputs} from '../../server/modules/acgCellgen/modelVariantInputs.ts';
import {buildPvInputs,parallelLvsDeckSha256,renamePvTop} from '../../server/modules/acgCellgen/pvInputs.ts';
import {verifyPdkInventory} from '../../server/modules/acgCellgen/pdkInventory.ts';
import {buildLefInputs} from '../../server/modules/acgCellgen/lefInputs.ts';
import type {AcgCellgenIdentity} from '../../shared/contracts/acgCellgen.ts';
const hash=(s:string)=>createHash('sha256').update(s).digest('hex');
const h='a'.repeat(64);
const identity:AcgCellgenIdentity={profile:'sky130-legacy',cellName:'inv',variables:{cell_height_tracks:9,pin_access_count:1,pin_offset_phase:0,tx_arrangement:'fold',vth0Scale:1},controls:{cell_height_tracks:'unavailable',pin_access_count:'unavailable',pin_offset_phase:'unavailable',tx_arrangement:'unavailable',vth0Scale:'unavailable'},imageDigest:h,nativeProfileSha256:h,sourceHashes:{}};
async function prepareGeneration(profile:AcgCellgenIdentity['profile'],config:unknown,rules:unknown={}){
 const root=await mkdtemp(path.join(tmpdir(),'acg-tech-'));try{
  const texts={generationConfig:JSON.stringify(config),generationRules:JSON.stringify(rules),netlist:'.subckt inv A X\n.ends\n'};
  const refs=Object.fromEntries(await Promise.all(Object.entries(texts).map(async([key,text])=>{const ref={path:path.join(root,key),sha256:hash(text)};await writeFile(ref.path,text);return [key,ref];}))) as Record<keyof typeof texts,{path:string;sha256:string}>;
  const candidate={...identity,profile,sourceHashes:Object.fromEntries(Object.entries(refs).map(([key,ref])=>[key,ref.sha256]))};
  return await buildGenerationInputs(candidate,{config:refs.generationConfig,rules:refs.generationRules,netlist:refs.netlist});
 }finally{await rm(root,{recursive:true,force:true});}
}
describe('immutable diagnostic inputs',()=>{
 it.each([['sky130-legacy','sky130'],['gf180-strict','gf180']] as const)('prepares matching %s inputs without requiring a technology declaration in legacy rules',async(profile,tech)=>{
  for(const rules of [{},{tech},{technology:tech},{tech,technology:tech}]){
   const inputs=await prepareGeneration(profile,{tech,track_num:9},rules);
   expect(inputs.map(input=>input.relativePath)).toEqual(['generation-config.json','rules.json','cell.sp']);
   expect(JSON.parse(inputs[0].content.toString()).tech).toBe(tech);
  }
 });
 it.each([['sky130-legacy','gf180'],['gf180-strict','sky130']] as const)('rejects hash-valid cross-profile configuration for %s',async(profile,tech)=>{
  await expect(prepareGeneration(profile,{tech,track_num:9})).rejects.toThrow(/technology differs from profile/);
 });
 it.each([undefined,null,7,true,[],{},'unknown','SKY130'])('rejects missing or invalid config.tech %j even with matching content hashes',async(tech)=>{
  await expect(prepareGeneration('sky130-legacy',{tech,track_num:9})).rejects.toThrow(/technology/);
 });
 it.each(['tech','technology'])('validates every optional rules.%s declaration',async(key)=>{
  for(const value of [null,7,true,[],{},'unknown','gf180']){
   await expect(prepareGeneration('sky130-legacy',{tech:'sky130',track_num:9},{[key]:value})).rejects.toThrow(/technology differs from profile/);
  }
  await expect(prepareGeneration('gf180-strict',{tech:'gf180',track_num:9},{[key]:'sky130'})).rejects.toThrow(/technology differs from profile/);
 });
 it('rejects conflicting technology aliases and non-object generation JSON',async()=>{
  await expect(prepareGeneration('sky130-legacy',{tech:'sky130',technology:'gf180',track_num:9})).rejects.toThrow(/technology differs from profile/);
  await expect(prepareGeneration('sky130-legacy',{tech:'sky130',track_num:9},{tech:'sky130',technology:'gf180'})).rejects.toThrow(/technology differs from profile/);
  for(const value of [null,[],false]){
   await expect(prepareGeneration('sky130-legacy',value)).rejects.toThrow(/generation object/);
   await expect(prepareGeneration('sky130-legacy',{tech:'sky130',track_num:9},value)).rejects.toThrow(/generation object/);
  }
 });
 it('requires the requested height to equal the actual frozen configuration and detects changed bytes',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'acg-input-'));try{
   const config='{"tech":"sky130","track_num":9}',rules='{}',netlist='.subckt inv A X\n.ends\n';
   const sources={config:{path:path.join(root,'config'),sha256:hash(config)},rules:{path:path.join(root,'rules'),sha256:hash(rules)},netlist:{path:path.join(root,'netlist'),sha256:hash(netlist)}};
   await Promise.all([writeFile(sources.config.path,config),writeFile(sources.rules.path,rules),writeFile(sources.netlist.path,netlist)]);
   const candidate={...identity,sourceHashes:{generationConfig:hash(config),generationRules:hash(rules),netlist:hash(netlist)}};
   expect(await buildGenerationInputs(candidate,sources)).toHaveLength(3);
   await expect(buildGenerationInputs({...candidate,variables:{...candidate.variables,cell_height_tracks:7}},sources)).rejects.toThrow(/height/);
   await writeFile(sources.rules.path,'changed');await expect(buildGenerationInputs(candidate,sources)).rejects.toThrow(/hash changed/);
  }finally{await rm(root,{recursive:true,force:true});}
 });
 it('rejects an unsupported diagnostic model selection and mismatched writer hash',async()=>{
  const dummy={path:'/unused',sha256:h};
  await expect(buildModelVariantInputs({...identity,variables:{...identity.variables,vth0Scale:1.051}},dummy,dummy,dummy)).rejects.toThrow(/unsupported/);
  await expect(buildModelVariantInputs(identity,dummy,dummy,dummy)).rejects.toThrow(/Unbound/);
 });
 it('materializes only the inventoried model bytes and rejects tampering',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'acg-model-'));try{
   const model='model source',writer='writer',entry={path:path.join(root,'entry.sp'),sha256:hash(model)};
   const contents=JSON.stringify({schemaVersion:'dtco.model-closure.inventory.v1',files:[{path:'entry.sp',sha256:entry.sha256}]});
   const inventory={path:path.join(root,'inventory.json'),sha256:hash(contents)},script={path:path.join(root,'writer.py'),sha256:hash(writer)};
   await Promise.all([writeFile(entry.path,model),writeFile(inventory.path,contents),writeFile(script.path,writer)]);
   const candidate={...identity,sourceHashes:{modelSourceInventory:inventory.sha256,modelVariantWriter:script.sha256}};
   expect(await buildModelVariantInputs(candidate,inventory,entry,script)).toHaveLength(3);
   for(const scale of [0.95,0.99101,0.99102,1.05]) expect(await buildModelVariantInputs({...candidate,variables:{...candidate.variables,vth0Scale:scale}},inventory,entry,script)).toHaveLength(3);
   await writeFile(entry.path,'modified');await expect(buildModelVariantInputs(candidate,inventory,entry,script)).rejects.toThrow(/changed/);
  }finally{await rm(root,{recursive:true,force:true});}
 });

 it('requires an explicit hash-bound provisional SITE profile',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'acg-lef-'));try{
   const texts={lefWriter:'writer',lefLayerMap:'map',lefProfile:JSON.stringify({schemaVersion:'acg.lef.diagnostic-profile.v1',subckt:'inv',pins:{A:'INPUT',X:'OUTPUT'},siteWidthNm:30,siteHeightNm:2700,rowCount:1,scope:'provisional research SITE'}),netlist:'netlist'};
   const refs=Object.fromEntries(await Promise.all(Object.entries(texts).map(async([k,v])=>{const ref={path:path.join(root,k),sha256:hash(v)};await writeFile(ref.path,v);return [k,ref];}))) as Record<keyof typeof texts,{path:string;sha256:string}>;
   const candidate={...identity,sourceHashes:Object.fromEntries(Object.entries(refs).map(([k,v])=>[k,v.sha256]))};
   const artifact={sourceJobId:'job',resultId:'result',artifactId:'artifact',relativePath:'gds',sha256:h,sizeBytes:1};
   expect(await buildLefInputs(candidate,refs,refs.netlist,artifact,artifact)).toHaveLength(7);
   await expect(buildLefInputs({...candidate,sourceHashes:{...candidate.sourceHashes,lefProfile:h}},refs,refs.netlist,artifact,artifact)).rejects.toThrow(/unbound/);
   const windows={schemaVersion:'acg.lef.pin-windows.v1',gdsSha256:h,manifestSha256:hash('manifest'),topcell:'inv',dbuUm:'0.00025',signals:{A:[[1,2,3,4]],X:[[5,6,7,8]]}};
   const prof=JSON.stringify({...JSON.parse(texts.lefProfile),pinWindows:windows});
   await writeFile(refs.lefProfile.path,prof);
   refs.lefProfile.sha256=hash(prof);
   candidate.sourceHashes.lefProfile=hash(prof);
   const manifest={...artifact,sha256:windows.manifestSha256};
   const prepared=await buildLefInputs(candidate,refs,refs.netlist,artifact,manifest);
   expect(prepared.find(x=>x.relativePath==='pin-windows.json')?.content).toBe(JSON.stringify(windows));
   expect(JSON.parse(String(prepared.find(x=>x.relativePath==='lef-request.json')?.content)).pinWindows).toBe('/work/input/pin-windows.json');
   await expect(buildLefInputs(candidate,refs,refs.netlist,artifact,artifact)).rejects.toThrow(/differ from generated/);
   await expect(buildLefInputs(candidate,refs,refs.netlist,manifest,manifest)).rejects.toThrow(/differ from generated/);
  }finally{await rm(root,{recursive:true,force:true});}
 });

 it('verifies the complete PDK inventory and rejects modified or added files',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'acg-pdk-'));try{
   const tree=path.join(root,'libs.tech/klayout');await mkdir(tree,{recursive:true});
   const file=path.join(tree,'deck');await writeFile(file,'deck bytes');
   const json=JSON.stringify({schemaVersion:'acg.pdk.inventory.v1',files:{deck:hash('deck bytes')}});
   const inventory={path:path.join(root,'inventory.json'),sha256:hash(json)};await writeFile(inventory.path,json);
   await expect(verifyPdkInventory(root,inventory)).resolves.toBeUndefined();
   await writeFile(file,'tampered');await expect(verifyPdkInventory(root,inventory)).rejects.toThrow(/differs/);
   await writeFile(file,'deck bytes');await writeFile(path.join(tree,'extra'),'extra');await expect(verifyPdkInventory(root,inventory)).rejects.toThrow(/set differs/);
  }finally{await rm(root,{recursive:true,force:true});}
 });

 it('allows only the explicitly bound PV model alias substitution',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'acg-pv-'));try{
   const tree=path.join(root,'libs.tech/klayout');await mkdir(tree,{recursive:true});await writeFile(path.join(tree,'deck'),'deck');
   const make=async(name:string,contents:string)=>{const ref={path:path.join(root,name),sha256:hash(contents)};await writeFile(ref.path,contents);return ref;};
   const inventory=await make('inventory',JSON.stringify({schemaVersion:'acg.pdk.inventory.v1',files:{deck:hash('deck')}}));
   const source=await make('original','.subckt inv A B C D\nX1 A B C D nmos w=1u l=1u\n.ends inv\n');
   const target=await make('target','.subckt inv A B C D\nX1 A B C D sky130_fd_pr__nfet_01v8 w=1u l=1u\n.ends inv\n');
   const conversion=await make('conversion','conversion'), equivalence=await make('equivalence','equivalence');
   const proof=await make('proof',JSON.stringify({schemaVersion:'acg.pv-reference.alias-normalization.v1',generatorInputSha256:source.sha256,pvReferenceSha256:target.sha256,conversionManifestSha256:conversion.sha256,sourceEquivalenceEvidenceSha256:equivalence.sha256,mapping:{nmos:'sky130_fd_pr__nfet_01v8',pmos:'sky130_fd_pr__pfet_01v8_hvt'}}));
   const driver=await make('driver','driver'),top=await make('top','top'),feol=await make('feol','feol');
   const refs={pvReference:target,pvMappingEvidence:proof,pvDriver:driver,pvTopCheck:top,pvFeolDeck:feol,officialDerivedConversion:conversion,officialDerivedEquivalence:equivalence};
   const candidate={...identity,sourceHashes:{netlist:source.sha256,pdkInventory:inventory.sha256,...Object.fromEntries(Object.entries(refs).map(([k,v])=>[k,v.sha256]))}};
   const artifact={sourceJobId:'job',resultId:'result',artifactId:'artifact',relativePath:'gds',sha256:h,sizeBytes:1};
   expect(await buildPvInputs(candidate,refs,source,root,inventory,artifact)).toHaveLength(8);
   const parallelCandidate={...candidate,sourceHashes:{...candidate.sourceHashes,pvParallelLvsDeck:parallelLvsDeckSha256}};
   const alteredDeck=await make('modified.lvs','schematic.simplify');
   await expect(buildPvInputs(parallelCandidate,refs,source,root,inventory,artifact)).rejects.toThrow(/Unbound parallel-device/);
   await expect(buildPvInputs(candidate,{...refs,pvParallelLvsDeck:alteredDeck},source,root,inventory,artifact)).rejects.toThrow(/Unbound parallel-device/);
   const forgedRefs={...refs,pvParallelLvsDeck:{...alteredDeck,sha256:parallelLvsDeckSha256},
    pdkLvsDeck:{...alteredDeck,sha256:'447865a68283a0b21ed3ed48162a273f60703bb11851cc9f59e393bf0120bfa2'}};
   await expect(buildPvInputs(parallelCandidate,forgedRefs,source,root,inventory,artifact)).rejects.toThrow();

   const renamed=renamePvTop(await (await import('node:fs/promises')).readFile(target.path,'utf8'),'inv','inv_w1_0');expect(renamed).toContain('.subckt inv_w1_0 A B C D');expect(renamed).toContain('.ends inv_w1_0');expect(()=>renamePvTop(renamed+renamed,'inv_w1_0','bad')).toThrow(/exactly one/);
   const bad=await make('bad','.subckt inv A B C D\nX1 A B C D sky130_fd_pr__nfet_01v8 w=2u l=1u\n.ends inv\n');
   const altered=await make('bad-proof',JSON.stringify({schemaVersion:'acg.pv-reference.alias-normalization.v1',generatorInputSha256:source.sha256,pvReferenceSha256:bad.sha256,conversionManifestSha256:conversion.sha256,sourceEquivalenceEvidenceSha256:equivalence.sha256,mapping:{nmos:'sky130_fd_pr__nfet_01v8',pmos:'sky130_fd_pr__pfet_01v8_hvt'}}));
   await expect(buildPvInputs({...candidate,sourceHashes:{...candidate.sourceHashes,pvReference:bad.sha256,pvMappingEvidence:altered.sha256}},{...refs,pvReference:bad,pvMappingEvidence:altered},source,root,inventory,artifact)).rejects.toThrow(/more than declared/);
  }finally{await rm(root,{recursive:true,force:true});}
 });

});
