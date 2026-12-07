import {it,expect} from 'vitest';
import {buildAcgNativePlan} from '../../server/modules/acgCellgen/nativePlan.ts';
const h=(s:string)=>s.repeat(64);
const identity={profile:'sky130-legacy',cellName:'inv',variables:{cell_height_tracks:9,pin_access_count:1,pin_offset_phase:0,tx_arrangement:'fold',vth0Scale:1},controls:{cell_height_tracks:'unavailable',pin_access_count:'unavailable',pin_offset_phase:'unavailable',tx_arrangement:'unavailable',vth0Scale:'unavailable'},imageDigest:h('a'),nativeProfileSha256:h('b'),sourceHashes:{netlist:h('c')}} as const;
const bindings={imageId:h('d'),imageDigest:h('a'),containerStorage:{graphRoot:'/graph',runRoot:'/run',xdgRuntimeDir:'/xdg'},nativeProfileSha256:h('b'),referenceScale:1,substrate:'VSS',lefWriterPath:'/lef',modelVariantScriptPath:'/model',pvScriptPath:'/pv',pexScriptPath:'/pex',charBridgeScriptPath:'/bridge',drcDeckPath:'/drc',feolDeckPath:'/feol',lvsDeckPath:'/lvs',klayoutPath:'/klayout'};
const tool=(id:string,timeoutSeconds:number)=>({id,toolId:id,enabled:true,executablePath:'/usr/bin/python3',timeoutSeconds}) as any;
it('uses bounded administrator process deadlines and a separate per-trial deadline',()=>{
 const plan=buildAcgNativePlan('char-bridge',identity,'/tmp/work',[tool('acg-pex-python',300),tool('acg-char-python',2400)],bindings);
 expect(plan.steps.map(s=>s.process!.timeoutSeconds)).toEqual([300,2400]);
 expect(plan.steps[1].process!.argv.slice(-2)).toEqual(['--timeout','600']);
 expect(()=>buildAcgNativePlan('char-bridge',identity,'/tmp/work',[tool('acg-pex-python',300),tool('acg-char-python',1799)],bindings)).toThrow(/bounded native timeout/);
 expect(()=>buildAcgNativePlan('char-bridge',identity,'/tmp/work',[tool('acg-pex-python',300),tool('acg-char-python',3601)],bindings)).toThrow(/bounded native timeout/);
});

it('scales combinational trial deadlines within the configured job limit',()=>{
 for(const [job,trial] of [[1800,600],[3600,1200]]){
  const plan=buildAcgNativePlan('char-bridge',identity,'/tmp/work',[tool('acg-pex-python',300),tool('acg-char-python',job)],bindings,undefined,'combinational');
  expect(plan.steps[1].process!.timeoutSeconds).toBe(job);
  expect(plan.steps[1].process!.argv.slice(-2)).toEqual(['--timeout',String(trial)]);
 }
});
