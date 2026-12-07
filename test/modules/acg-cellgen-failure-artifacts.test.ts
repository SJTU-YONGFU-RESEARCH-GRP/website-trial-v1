import {it,expect} from 'vitest';
import {mkdtemp,mkdir,writeFile,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {retainAcgFailureArtifact} from '../../server/modules/acgCellgen/failureArtifact.ts';
import {executeAcgNativeStep} from '../../server/modules/acgCellgen/nativeExecution.ts';
it('retains only allowlisted native PV failure and input evidence as private hashed artifacts',async()=>{
 const root=await mkdtemp(path.join(tmpdir(),'acg-evidence-'));try{
  const job={id:'job',ownerId:'owner',moduleId:'acg-pv',status:'running',workspaceRelativePath:'jobs/job',inputManifest:{files:[{relativePath:'pv-mapping-evidence.json',sha256:createHash('sha256').update('{"ok":true}').digest('hex')}]}};
  const folder=path.join(root,'jobs/job');await mkdir(path.join(folder,'output/pv'),{recursive:true});await mkdir(path.join(folder,'input'),{recursive:true});
  for(const [name,data] of [['output/pv/pv_summary.json','{}'],['output/pv/sky130A_mr.lyrdb','drc'],['input/pv-mapping-evidence.json','{"ok":true}'],['output/pv/not-allowed','secret']])await writeFile(path.join(folder,name),data);
  const rows:any[]=[];const step={id:'step',stepKey:'pv',status:'running',processId:10,processGroupId:10};
  const repos:any={jobs:{get:()=>job,steps:()=>[step],isCancelRequested:()=>false},artifacts:{insert:(row:any)=>rows.push(row)},database:{transaction:(fn:()=>unknown)=>fn(),sqlite:{prepare:()=>({get:()=>({owner_id:'owner',status:'running',cancel_requested:0})})}}};
  const storage:any={resolve:(p:string)=>path.join(root,p),resolveExisting:async(p:string)=>{await readFile(path.join(root,p));return path.join(root,p)},safeDestination:async(p:string)=>{const f=path.join(root,p);await mkdir(path.dirname(f),{recursive:true});return f}};
  const first=await retainAcgFailureArtifact({job,step,now:()=>new Date().toISOString()} as any,{processId:10,processGroupId:10} as any,repos,storage);
  expect(first).toBe(rows[0].id);expect(rows.map(x=>x.role)).toEqual(['pv.failure-report','pv.sky130A_mr.lyrdb','pv.input.pv-mapping-evidence.json']);
  for(const row of rows){const bytes=await readFile(path.join(root,row.relativePath));expect(row.sha256).toBe(createHash('sha256').update(bytes).digest('hex'));expect(row.visibility).toBe('private');}
  repos.jobs.isCancelRequested=()=>true;await expect(retainAcgFailureArtifact({job,step,now:()=>''} as any,{processId:10,processGroupId:10} as any,repos,storage)).rejects.toThrow(/fenced/);expect(rows).toHaveLength(3);
 }finally{await rm(root,{recursive:true,force:true});}
});
it('retains PEX evidence and extracted netlist before the characterization step',async()=>{
 const root=await mkdtemp(path.join(tmpdir(),'acg-pex-evidence-'));try{
  const job={id:'job',ownerId:'owner',moduleId:'acg-char-bridge',status:'running',workspaceRelativePath:'jobs/job',inputManifest:{files:[]}};
  const folder=path.join(root,'jobs/job/output/pex');await mkdir(folder,{recursive:true});
  await writeFile(path.join(folder,'extraction-evidence.json'),'{"status":"PASS"}');await writeFile(path.join(folder,'extracted.rc.spice'),'* real extraction\n');await writeFile(path.join(folder,'unapproved.txt'),'secret');
  const rows:any[]=[];const step={id:'step',stepKey:'pex',status:'running',processId:10,processGroupId:10};
  const repos:any={jobs:{get:()=>job,steps:()=>[step],isCancelRequested:()=>false},artifacts:{insert:(row:any)=>rows.push(row)},database:{transaction:(fn:()=>unknown)=>fn(),sqlite:{prepare:()=>({get:()=>({owner_id:'owner',status:'running',cancel_requested:0})})}}};
  const storage:any={resolve:(p:string)=>path.join(root,p),resolveExisting:async(p:string)=>{await readFile(path.join(root,p));return path.join(root,p)},safeDestination:async(p:string)=>{const f=path.join(root,p);await mkdir(path.dirname(f),{recursive:true});return f}};
  const result=await executeAcgNativeStep({job,step,now:()=>new Date().toISOString(),runPlannedProcess:async()=>({processId:10,processGroupId:10,exitCode:0})} as any,repos,storage,{} as any);
  expect(result.exitCode).toBe(0);expect(result.outputs.evidenceArtifactId).toBe(rows[0].id);
  expect(rows.map(x=>x.role)).toEqual(['pex.evidence','pex.extracted-netlist']);
  for(const row of rows){const bytes=await readFile(path.join(root,row.relativePath));expect(row.sha256).toBe(createHash('sha256').update(bytes).digest('hex'));expect(row.visibility).toBe('private');}
 }finally{await rm(root,{recursive:true,force:true});}
});
