import {it,expect} from 'vitest';
import {mkdtemp,writeFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {buildBridgeRequest} from '../../server/modules/acgCellgen/charInputs.ts';
it('binds the bridge to real RC extraction and the explicit frozen cell/model profile',async()=>{
 const root=await mkdtemp(path.join(tmpdir(),'acg-bridge-input-'));try{
  const h=(s:string)=>createHash('sha256').update(s).digest('hex');const put=async(name:string,s:string)=>{const ref={path:path.join(root,name),sha256:h(s)};await writeFile(ref.path,s);return ref;};
  const gds=await put('gds','actual gds'),lef=await put('lef','actual lef'),model=await put('model','actual model'),extracted=await put('extracted','actual rc');
  const evidence=await put('evidence',JSON.stringify({schemaVersion:'acg.extracted-spice.v1',status:'PASS',extractionScope:'parasitic-rc',parasiticsIncluded:true,ports:['A','Y','VDD','VSS'],substrateParameter:{lvs_sub:'VSS'},gdsSha256:gds.sha256,extractedNetlistSha256:extracted.sha256}));
  const template=await put('template',JSON.stringify({requiredExtractionScope:'parasitic-rc',scanLibcharConfig:{supplyVolts:1.8,cells:[{name:'inv',inputs:['A'],output:'Y',power:'VDD',ground:'VSS',function:'!A',truthTable:{'0':1,'1':0}}]}}));
  const r=await buildBridgeRequest(template,gds,lef,extracted.path,evidence.path,'inv_w1','VSS',[model],model) as any;expect(r.scanLibcharConfig.cells[0].name).toBe('inv_w1');expect(r.scanLibcharConfig.supplyVolts).toBe(1.8);expect(r.extractedNetlist.sha256).toBe(extracted.sha256);
  await expect(buildBridgeRequest(template,gds,lef,extracted.path,evidence.path,'inv_w1','VNB',[model],model)).rejects.toThrow(/PEX evidence/);
  const bad=await put('bad-evidence',JSON.stringify({schemaVersion:'acg.extracted-spice.v1',status:'PASS',extractionScope:'parasitic-rc',parasiticsIncluded:true,ports:['A','Y','VPWR','VGND','VPB','VNB'],substrateParameter:{lvs_sub:'VSS'},gdsSha256:gds.sha256,extractedNetlistSha256:extracted.sha256}));
  await expect(buildBridgeRequest(template,gds,lef,extracted.path,bad.path,'inv_w1','VSS',[model],model)).rejects.toThrow(/ports/);
  await writeFile(extracted.path,'changed');await expect(buildBridgeRequest(template,gds,lef,extracted.path,evidence.path,'inv_w1','VSS',[model],model)).rejects.toThrow(/PEX evidence/);
 }finally{await rm(root,{recursive:true,force:true});}
});

it('requires actual bound strict PV and the declared port set before extraction',async()=>{
 const {verifyCharPvSummary}=await import('../../server/modules/acgCellgen/charInputs.ts');const h='a'.repeat(64), ports=['A','Y','VDD','VSS'];
 const deck=(id:string)=>({id,status:'PASS',marker_count:0,groups:['FEOL','BEOL','OFFGRID'],deck_sha256:h,report_sha256:h});
 const pv={schema_version:2,pass:true,overall_status:'PASS',drc:{pass:true,gds_sha256:h,coverage_schema:'sky130.open-pdk-drc.v2',decks:[deck('sky130A_mr'),deck('sky130A_feol')]},lvs:{pass:true,status:'PASS',named_ports:{pass:true,expected:ports,missing:[],extra:[],disconnected:[]},pin_bindings:{pass:true,policy:'exact top port correspondence; symmetric alternate mappings fail closed',mismatches:[],pairs:ports.map(p=>[p,p,'Match'])}}};
 const bytes=()=>Buffer.from(JSON.stringify(pv));expect(()=>verifyCharPvSummary(bytes(),h,ports)).not.toThrow();
 expect(()=>verifyCharPvSummary(bytes(),'b'.repeat(64),ports)).toThrow(/candidate-bound/);
 expect(()=>verifyCharPvSummary(bytes(),h,['A','Y','VPWR','VGND'])).toThrow(/named ports/);
 pv.lvs.pin_bindings.pairs[0][1]='Y';expect(()=>verifyCharPvSummary(bytes(),h,ports)).toThrow(/correspondence/);pv.lvs.pin_bindings.pairs[0][1]='A';
 pv.drc.decks[0].marker_count=1;expect(()=>verifyCharPvSummary(bytes(),h,ports)).toThrow(/DRC evidence/);
});

it('requires a source-bound real PEX cancellation and hard-kill fence receipt',async()=>{
 const {verifyPexFence}=await import('../../server/modules/acgCellgen/diagnosticConfig.ts');
 const root=await mkdtemp(path.join(tmpdir(),'pex-fence-'));try{
  const hash=(s:string)=>createHash('sha256').update(s).digest('hex'),driver={path:path.join(root,'pex.py'),sha256:hash('driver')};await writeFile(driver.path,'driver');
  const receipt={schemaVersion:'acg.pex-process-fence.v1',pexDriverSha256:driver.sha256,sameProcessGroup:true,cancelTest:'PASS',hardKillTest:'PASS'};
  const save=async()=>{const content=JSON.stringify(receipt),ref={path:path.join(root,'receipt.json'),sha256:hash(content)};await writeFile(ref.path,content);return ref;};
  await expect(verifyPexFence(await save(),driver)).resolves.toBeUndefined();
  receipt.hardKillTest='FAIL';await expect(verifyPexFence(await save(),driver)).rejects.toThrow(/fencing/);
  receipt.hardKillTest='PASS';receipt.pexDriverSha256=hash('other');await expect(verifyPexFence(await save(),driver)).rejects.toThrow(/fencing/);
 }finally{await rm(root,{recursive:true,force:true});}
});

it('selects an exact published model result and rejects cross-result or wrong-hash substitutions',async()=>{
 const {selectPublishedModelFile}=await import('../../server/modules/acgCellgen/diagnosticBootstrap.ts');
 const ref={sourceJobId:'job',resultId:'result',artifactId:'artifact',relativePath:'results/acg-model-variant/result/output/model-variant/models/nfet.spice',sha256:'a'.repeat(64),sizeBytes:100};
 const role=(id:string)=>id==='artifact'?'modelFile':undefined, file={path:'models/nfet.spice',sha256:'a'.repeat(64)};
 expect(selectPublishedModelFile([ref],file,role)).toEqual(ref);
 expect(()=>selectPublishedModelFile([{...ref,resultId:'other'}],file,role)).toThrow(/Missing model output/);
 expect(()=>selectPublishedModelFile([ref],{...file,sha256:'b'.repeat(64)},role)).toThrow(/Missing model output/);
 expect(()=>selectPublishedModelFile([ref],{...file,path:'../nfet.spice'},role)).toThrow(/Invalid model path/);
});

it('allows the explicitly bounded PEX runtime archive while retaining the default asset limit',async()=>{
 const {verifiedFile}=await import('../../server/modules/acgCellgen/diagnosticConfig.ts');
 const root=await mkdtemp(path.join(tmpdir(),'pex-archive-'));try{
  const bytes=Buffer.alloc(17*1024*1024,7),file=path.join(root,'runtime.rpm');await writeFile(file,bytes);
  const ref={path:file,sha256:createHash('sha256').update(bytes).digest('hex')};
  await expect(verifiedFile(ref)).rejects.toThrow(/asset size/);
  expect((await verifiedFile(ref,64*1024*1024)).length).toBe(bytes.length);
  await expect(verifiedFile(ref,65*1024*1024)).rejects.toThrow(/size limit/);
 }finally{await rm(root,{recursive:true,force:true});}
});
