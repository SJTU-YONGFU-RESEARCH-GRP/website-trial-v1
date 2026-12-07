import {afterEach,expect,it} from 'vitest';
import {createHash} from 'node:crypto';
import * as fs from 'node:fs/promises';
import path from 'node:path';
import {tmpdir} from 'node:os';
import {assembleResearchLibrary} from '../../server/modules/acgCellgen/researchLibraryAssembly.ts';
import type {CandidateWorkflowInputs} from '../../server/modules/acgCellgen/candidateWorkflowInputs.ts';
const roots:string[]=[];
afterEach(async()=>{for(const p of roots.splice(0)){for(const d of await fs.readdir(p))await fs.chmod(path.join(p,d),0o700).catch(()=>{});await fs.rm(p,{recursive:true,force:true});}});
const sha=(b:Buffer|string)=>createHash('sha256').update(b).digest('hex');
function rec(k:number,t:number,b=Buffer.alloc(0)){const r=Buffer.alloc(4+b.length);r.writeUInt16BE(r.length);r[2]=k;r[3]=t;b.copy(r,4);return r;}
function real(n:number){let e=64;while(n<1/16){n*=16;e--;}while(n>=1){n/=16;e++;}const b=Buffer.alloc(8);b[0]=e;const m=BigInt(Math.round(n*2**56));for(let i=0;i<7;i++)b[7-i]=Number((m>>BigInt(i*8))&255n);return b;}
function gds(n:string){let b=Buffer.from(n);if(b.length%2)b=Buffer.concat([b,Buffer.from([0])]);return Buffer.concat([rec(0,2,Buffer.from([0,3])),rec(1,2,Buffer.alloc(24)),rec(2,6,Buffer.from('LB')),rec(3,5,Buffer.concat([real(.00025),real(.00025e-6)])),rec(5,2,Buffer.alloc(24)),rec(6,6,b),rec(7,0),rec(4,0)]);}
const lib=(n:string,unit='1ns')=>`library(research) {time_unit : "${unit}"; voltage_unit : "1V"; current_unit : "1mA"; capacitive_load_unit(1,pf); cell(${n}) {pin(A) {direction : input;} pin(Y) {direction : output; function : "A";}}}`;
const lef=(n:string,site='research')=>`VERSION 5.8 ; UNITS DATABASE MICRONS 1000 ; END UNITS MACRO ${n} CLASS CORE ; SITE ${site} ; SIZE 1 BY 2 ; END ${n} END LIBRARY`;
async function fixture(names=['cellA','cellB']){
 const root=await fs.mkdtemp(path.join(tmpdir(),'research-library-'));roots.push(root);await fs.chmod(root,0o700);
 const ref=async(p:string)=>({path:await fs.realpath(p),sha256:sha(await fs.readFile(p))});
 const put=async(n:string,b:Buffer|string)=>{const p=path.join(root,n);await fs.writeFile(p,b);return ref(p);};
 const cells=[];for(const n of names)cells.push({workflowId:'workflow-'+n,masterName:n,identity:{profile:'sky130-legacy'},liberty:await put(n+'.lib',lib(n)),lef:await put(n+'.lef',lef(n)),gds:await put(n+'.gds',gds(n))});
 // Synthetic snapshots exercise assembly only; owned production calls use the real resolver wrapper.
 const selection={schemaVersion:'acg.candidate-workflow-inputs.v1',ownerId:'owner',profile:'sky130-legacy',cells,diagnostic:true,qualified:false} as unknown as CandidateWorkflowInputs;
 const sources=await Promise.all(['common_gds_assembly.py','common_gds_audit.py','physical_bringup_prepare.py','support_role_resolver.py','latch_row_pair.py'].map(n=>ref(path.resolve('scripts/acg_cellgen',n))));
 const input={selection,requiredMasters:names,expectedSite:'research',outputParent:root,outputName:'bundle',gds:{python:await ref('/usr/bin/python3'),sources,timeoutMs:10000}};
 return {input,put,root};
}
it('bootstraps a generated-only library via the actual Python GDS merger and reopens idempotently',async()=>{
 const {input}=await fixture();const result=await assembleResearchLibrary(input);
 expect(result.status).toBe('constructed');expect(result.eligible).toBe(false);
 expect(JSON.parse(await fs.readFile(result.masterList.path,'utf8'))).toEqual(['cellA','cellB']);
 const text=await fs.readFile(result.liberty.path,'utf8');expect(text).toContain('cell(cellA)');expect(text).toContain('cell(cellB)');
 expect(sha(await fs.readFile(result.commonGds.path))).toBe(result.commonGds.sha256);
 const manifest=JSON.parse(await fs.readFile(result.manifest.path,'utf8'));expect(manifest.bootstrapWorkflowId).toBe('workflow-cellA');
 expect(manifest.selection.cells.map((c:any)=>c.workflowId)).toEqual(['workflow-cellA','workflow-cellB']);
 expect(await assembleResearchLibrary(input)).toEqual(result);
});
it('supports one generated bootstrap cell without requiring an official baseline',async()=>{
 const {input}=await fixture(['only']);const out=await assembleResearchLibrary(input);
 expect(JSON.parse(await fs.readFile(out.masterList.path,'utf8'))).toEqual(['only']);expect(out.eligible).toBe(false);
});
it('rejects missing coverage, duplicates, profile drift and a foreign SITE',async()=>{
 const {input,put}=await fixture();await expect(assembleResearchLibrary({...input,requiredMasters:['cellA']})).rejects.toThrow('coverage');
 await expect(assembleResearchLibrary({...input,selection:{...input.selection,cells:[input.selection.cells[0],input.selection.cells[0]]}})).rejects.toThrow('duplicate');
 input.selection.cells[1].identity.profile='gf180-strict';await expect(assembleResearchLibrary(input)).rejects.toThrow('profiles');
 input.selection.cells[1].identity.profile='sky130-legacy';input.selection.cells[1].lef=await put('foreign.lef',lef('cellB','official'));
 await expect(assembleResearchLibrary(input)).rejects.toThrow('site mismatch');
});
it('rejects global Liberty drift, tampering and cancellation without publishing a research manifest',async()=>{
 const {input,put,root}=await fixture();input.selection.cells[1].liberty=await put('foreign.lib',lib('cellB','1ps'));
 await expect(assembleResearchLibrary(input)).rejects.toThrow('context');
 expect(await fs.readdir(root)).not.toContain('bundle.research-library.json');
 input.selection.cells[1].liberty=await put('cellB.lib',lib('cellB'));await fs.writeFile(input.selection.cells[0].liberty.path,'tampered');
 await expect(assembleResearchLibrary(input)).rejects.toThrow('hash mismatch');
 const abort=new AbortController();abort.abort();await expect(assembleResearchLibrary(input,abort.signal)).rejects.toThrow('cancelled');
 await expect(assembleResearchLibrary({...input,ownsFence:()=>false})).rejects.toThrow('fence lost');
});

it('reports missing DFF pin timing while keeping a pre-audit manifest readable on replay',async()=>{
 const {input,put}=await fixture(['seq']);
 const block='ff(IQ,IQN){next_state:"D";clocked_on:"CLK";clear:"!RN";} pin(D){direction:input;} pin(CLK){direction:input;} pin(RN){direction:input;} pin(Q){direction:output;function:"IQ";} timing(){related_pin:"CLK";timing_type:rising_edge;}';
 input.selection.cells[0].liberty=await put('seq.lib',lib('seq').replace(/pin\(A\).*?(?=}}$)/,block).replace(block+'}}}',block+'}}'));
 const result=await assembleResearchLibrary(input);
 expect(result.dffTimingIssues.map(issue=>issue.message)).toHaveLength(4);
 const manifest=JSON.parse(await fs.readFile(result.manifest.path,'utf8'));
 expect(manifest.dffTimingIssues).toEqual(result.dffTimingIssues);
 delete manifest.dffTimingIssues;
 const legacy=JSON.stringify(manifest,null,2)+'\n';
 await fs.chmod(result.manifest.path,0o600);
 await fs.writeFile(result.manifest.path,legacy);
 const replay=await assembleResearchLibrary(input);
 expect(replay.manifest.sha256).toEqual(sha(legacy));
 expect(replay.dffTimingIssues).toEqual(result.dffTimingIssues);
});
