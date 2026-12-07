import { describe,it,expect } from 'vitest';
import fs from 'node:fs/promises';
import { deriveArrangementReplay,verifyArrangementReplay } from '../../server/modules/acgCellgen/arrangementReplay.ts';
import type { AcgCellgenIdentity } from '../../shared/contracts/acgCellgen.ts';
const h='a'.repeat(64);
const identity:AcgCellgenIdentity={profile:'sky130-legacy',cellName:'sky130_fd_sc_hd__nand2_2',variables:{cell_height_tracks:9,pin_access_count:1,pin_offset_phase:0,tx_arrangement:'fold',vth0Scale:1},controls:{cell_height_tracks:'unavailable',pin_access_count:'unavailable',pin_offset_phase:'unavailable',tx_arrangement:'supported',vth0Scale:'unavailable'},imageDigest:h,nativeProfileSha256:h,sourceHashes:{}};
const base=()=>fs.readFile(new URL('../fixtures/acg-arrangement/nand2-base.json',import.meta.url));
describe('NAND2 arrangement replay',()=>{
 it('derives AABB/ABAB from the actual v2 placement and validates native output',async()=>{
  const b=await base();const a=await deriveArrangementReplay(identity,b),i=await deriveArrangementReplay({...identity,variables:{...identity.variables,tx_arrangement:'interdigit'}},b);
  expect(JSON.parse(a.toString()).grid.rows[0].pmos.map((x:{gate:string})=>x.gate).join('')).toBe('AAAABBBB');
  expect(JSON.parse(i.toString()).grid.rows[0].pmos.map((x:{gate:string})=>x.gate).join('')).toBe('AABBAABB');
  verifyArrangementReplay(a,a);expect(()=>verifyArrangementReplay(a,i)).toThrow(/differs/);
 });
 it('rejects unsupported profile, height, cell and changed source grid',async()=>{
  const b=await base();for(const patch of [{profile:'gf180-strict'},{cellName:'inv'},{variables:{...identity.variables,cell_height_tracks:7}}])await expect(deriveArrangementReplay({...identity,...patch} as AcgCellgenIdentity,b)).rejects.toThrow(/Unsupported/);
  const x=JSON.parse(b.toString());x.grid.rows[0].pmos[0].width+=1;await expect(deriveArrangementReplay(identity,Buffer.from(JSON.stringify(x)))).rejects.toThrow();
 });
 it('rejects native output mutation even when its metadata is unchanged',async()=>{
  const a=await deriveArrangementReplay(identity,await base());const x=JSON.parse(a.toString());x.grid.rows[0].pmos[0].gate='B';expect(()=>verifyArrangementReplay(a,Buffer.from(JSON.stringify(x)))).toThrow(/grid/);
 });
});

it('prepares bound inputs and emits native replay arguments only for the supported profile',async()=>{
 const {mkdtemp,writeFile,rm}=await import('node:fs/promises');const {tmpdir}=await import('node:os');const {default:path}=await import('node:path');const {createHash}=await import('node:crypto');
 const {buildGenerationInputs}=await import('../../server/modules/acgCellgen/generationInputs.ts');const {buildAcgNativePlan}=await import('../../server/modules/acgCellgen/nativePlan.ts');
 const root=await mkdtemp(path.join(tmpdir(),'arrange-'));try{
  const make=async(name:string,bytes:Buffer)=>{const p=path.join(root,name);await writeFile(p,bytes);return {path:p,sha256:createHash('sha256').update(bytes).digest('hex')};};
  const config=await make('config',Buffer.from('{"tech":"sky130","track_num":9}')),rules=await make('rules',Buffer.from('{}')),netlist=await make('netlist',Buffer.from('.subckt nand A B Y\n.ends\n')),arrangementBase=await make('base',await base());
  const id={...identity,sourceHashes:{generationConfig:config.sha256,generationRules:rules.sha256,netlist:netlist.sha256,arrangementBase:arrangementBase.sha256}};
  const inputs=await buildGenerationInputs(id,{config,rules,netlist,arrangementBase});expect(inputs.map(x=>x.relativePath)).toContain('arrangement-replay.json');
  const bindings={imageId:h,imageDigest:h,containerStorage:{graphRoot:'/graph',runRoot:'/run',xdgRuntimeDir:'/xdg'},nativeProfileSha256:h,referenceScale:1,substrate:'VSS',lefWriterPath:'/lef',modelVariantScriptPath:'/model',pvScriptPath:'/pv',pexScriptPath:'/pex',charBridgeScriptPath:'/bridge',drcDeckPath:'/drc',feolDeckPath:'/feol',lvsDeckPath:'/lvs',klayoutPath:'/klayout'};
  const tool={id:'one',toolId:'acg-cellgen-podman',enabled:true,executablePath:'/usr/bin/podman',timeoutSeconds:300} as any;
  const argv=buildAcgNativePlan('generate',id,'/tmp/work',[tool],bindings).steps[0].process!.argv;expect(argv.slice(-4)).toEqual(['--placement-input','/work/input/arrangement-replay.json','--placement-output','/work/output/arrangement-placement.json']);
  await writeFile(arrangementBase.path,'tampered');await expect(buildGenerationInputs(id,{config,rules,netlist,arrangementBase})).rejects.toThrow(/hash differs/);
  const old={...id,controls:{...id.controls,tx_arrangement:'unavailable' as const}};expect(buildAcgNativePlan('generate',old,'/tmp/work',[tool],bindings).steps[0].process!.argv).not.toContain('--placement-input');
 }finally{await rm(root,{recursive:true,force:true});}
});
