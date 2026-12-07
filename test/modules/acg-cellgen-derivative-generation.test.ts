import {describe,it,expect,afterEach} from 'vitest';
import {mkdtemp,mkdir,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {buildAcgNativePlan} from '../../server/modules/acgCellgen/nativePlan.ts';
import {parseDerivativeGenerationOutput,derivativeGenerationArtifacts} from '../../server/modules/acgCellgen/sourceDerivativeGeneration.ts';
const repoRoot=fileURLToPath(new URL('../../',import.meta.url));
const sha=(value:Buffer|string)=>createHash('sha256').update(value).digest('hex');
const hash=(value:string)=>value.repeat(64);
const dirs:string[]=[];
afterEach(async()=>{for(const dir of dirs.splice(0))await rm(dir,{recursive:true,force:true});});
async function tempWorkspace(){const dir=await mkdtemp(path.join(tmpdir(),'acg-derivative-adapter-'));dirs.push(dir);return dir;}
async function write(workspace:string,relativePath:string,content:Buffer|string){const file=path.join(workspace,relativePath);await mkdir(path.dirname(file),{recursive:true});await writeFile(file,content);return file;}
const producerSha=sha('derivative-producer-bytes'),requestSha=sha('derivative-request-bytes'),parentGdsSha=sha('parent-gds-bytes'),parentNetlistSha=sha('parent-netlist-bytes'),parentLefSha=sha('parent-lef-bytes'),layerMapSha=sha('layer-map-bytes'),gdsRecordSha=sha('gds-record-bytes');
const identity={
 profile:'sky130-legacy' as const,cellName:'research_tiehi_inv_v1',
 variables:{cell_height_tracks:9 as const,pin_access_count:1 as const,pin_offset_phase:0 as const,tx_arrangement:'fold' as const,vth0Scale:1},
 controls:{cell_height_tracks:'unavailable' as const,pin_access_count:'unavailable' as const,pin_offset_phase:'unavailable' as const,tx_arrangement:'unavailable' as const,vth0Scale:'unavailable' as const},
 imageDigest:'e'.repeat(64),nativeProfileSha256:'f'.repeat(64),
 sourceHashes:{netlist:parentNetlistSha,derivativeProducer:producerSha,derivativeRequest:requestSha,parentGds:parentGdsSha},
};
const parsed={
 requestSha256:requestSha,requestedMaster:'research_tiehi_inv_v1',
 cells:[{name:'research_tiehi_inv_v1',output:'HI' as const,function:'1' as const,gateSupply:'VSS' as const,netlist:{path:'/work/input/cell.sp',sha256:parentNetlistSha},bridgeBoxNm:[425,660,605,810]},
  {name:'research_tielo_inv_v1',output:'LO' as const,function:'0' as const,gateSupply:'VDD' as const,netlist:{path:'/work/input/derivative/tielo.sp',sha256:sha('tielo-netlist')},bridgeBoxNm:[425,1590,605,2040]}],
 parent:{gds:{path:'/work/input/parent/candidate.gds',sha256:parentGdsSha},source:{path:'/work/input/parent/cell.sp',sha256:parentNetlistSha},lef:{path:'/work/input/parent/cell.lef',sha256:parentLefSha}},
 layerMapSource:{path:'/work/input/derivative/layer-map.json',sha256:layerMapSha},lefWriter:{path:'/work/input/derivative/lef_writer.py',sha256:hash('2')},
 inputs:[],
};
const binding={producer:{path:path.join(repoRoot,'scripts/acg_cellgen/source_derivative.py'),sha256:producerSha},request:{path:'/request.json',sha256:requestSha},files:{'parent/candidate.gds':{path:'/gds',sha256:parentGdsSha}}};
const tools=[{id:'tool-acg-cellgen',toolId:'acg-cellgen-podman',enabled:true,executablePath:'/usr/bin/podman',timeoutSeconds:600,environmentNames:[]}] as never;
const bindings={
 imageId:'1'.repeat(64),imageDigest:identity.imageDigest,nativeProfileSha256:identity.nativeProfileSha256,referenceScale:1,substrate:'VSS',
 containerStorage:{graphRoot:'/graph',runRoot:'/run',xdgRuntimeDir:'/xdg'},
 lefWriterPath:'/tools/lef_writer.py',modelVariantScriptPath:'/tools/model_variant.py',pvScriptPath:'/tools/pv.py',pexScriptPath:'/tools/pex.py',charBridgeScriptPath:'/tools/char_bridge.py',drcDeckPath:'/decks/drc',feolDeckPath:'/decks/feol',lvsDeckPath:'/decks/lvs',klayoutPath:'/usr/bin/klayout',
 derivative:{binding,parsed},
};
const gdsBytes=Buffer.alloc(128);gdsBytes.writeUInt32BE(0x00060002,0);
const gdsSha=sha(gdsBytes);
const audits={exactParentPlusBridge:true,intendedAAndSupplyM1Joined:true,outputAndOppositeSupplyDisjoint:true,serializedRecordParity:true};
const evidence={schemaVersion:'acg.source-derivative-generation.v1',master:'research_tiehi_inv_v1',nativeGeneration:false,nativePvRun:false,nativeSimulationRun:false,gds:{sha256:gdsSha},producer:{sha256:producerSha},request:{sha256:requestSha},audits};
const manifest={schema_version:1,mode:'routed',technology:'sky130',topcell:'research_tiehi_inv_v1',terminals:[{expected_net:'HI'},{expected_net:'VDD'},{expected_net:'VSS'}],provenance:{producer:'explicit source-bound physical derivative',producerSchema:'acg.source-derivative.v1',nativeGeneration:false,parentGdsSha256:parentGdsSha,bridgeNm:[425,660,605,810]}};
const verification={schemaVersion:'acg.source-derivative-verification.v1',hard_gate_pass:true,mode:'source-derivative',master:'research_tiehi_inv_v1',gdsRecordSha256:gdsRecordSha,producer:{sha256:producerSha},request:{sha256:requestSha},audits,nativeGeneration:false,nativePvRun:false,nativeSimulationRun:false,scope:'derivative only'};
async function writeDerivativeWorkspace(workspace:string,overrides:{evidence?:Record<string,unknown>;manifest?:Record<string,unknown>;verification?:Record<string,unknown>}={}){
 await write(workspace,'output/derived/geometry-result.json',JSON.stringify({schemaVersion:'acg.source-derivative-result.v1',status:'GEOMETRY_PASS',nativeGeneration:false,nativePvRun:false,nativeSimulationRun:false,cells:[{name:'research_tiehi_inv_v1',output:'HI',function:'1',gdsRecordSha256:gdsRecordSha},{name:'research_tielo_inv_v1',output:'LO',function:'0',gdsRecordSha256:sha('tielo-record')}]}));
 await write(workspace,'output/derived/research_tiehi_inv_v1/candidate.gds',gdsBytes);
 await write(workspace,'output/derived/research_tiehi_inv_v1/candidate.lef','MACRO research_tiehi_inv_v1\n  PIN HI\n    DIRECTION OUTPUT ;\n  END HI\n  PIN VSS\n    DIRECTION INOUT ;\n  END VSS\nEND research_tiehi_inv_v1\n');
 await write(workspace,'output/derived/research_tiehi_inv_v1/generation-evidence.json',JSON.stringify(overrides.evidence??evidence));
 await write(workspace,'output/derived/research_tiehi_inv_v1/manifest.json',JSON.stringify(overrides.manifest??manifest));
 await write(workspace,'output/derived/research_tiehi_inv_v1/generation-verification.json',JSON.stringify(overrides.verification??verification));
}
describe('cellgen derivative generation adapter wiring',()=>{
 it('builds the single frozen source-derivative generation step without native MR argv',async()=>{
  const workspace=await tempWorkspace();
  const plan=buildAcgNativePlan('generate',identity,workspace,tools,bindings as never);
  expect(plan.steps).toHaveLength(1);
  const step=plan.steps[0]!;
  expect(step.id).toBe('generate');
  expect(step.description).toContain('nativeGeneration=false');
  const argv=step.process!.argv;
  expect(argv.join(' ')).toContain('/work/input/derivative/source_derivative.py');
  expect(argv.join(' ')).toContain('--env ACG_DERIVATIVE_INPUT=/work/input/derivative/request.json');
  expect(argv.join(' ')).toContain('--env ACG_DERIVATIVE_OUTPUT=/work/output/derived');
  expect(argv.join(' ')).not.toContain('/opt/acg/bin/autocell');
  expect(step.process!.expectedOutputs).toEqual([
   'output/derived/geometry-result.json',
   'output/derived/research_tiehi_inv_v1/candidate.gds',
   'output/derived/research_tiehi_inv_v1/candidate.lef',
   'output/derived/research_tiehi_inv_v1/generation-evidence.json',
  ]);
  expect(plan.warnings).toEqual(['Research results are not foundry signoff.']);
 });
 it('parses the real derivative workspace output with routed manifest and verification bound to the frozen identity',async()=>{
  const workspace=await tempWorkspace();
  await writeDerivativeWorkspace(workspace);
  const output=await parseDerivativeGenerationOutput(workspace,identity);
  expect(output.gdsSha256).toBe(gdsSha);
  expect(output.evidenceSha256).toBe(sha(JSON.stringify(evidence)));
  expect(output.manifestSha256).toBe(sha(JSON.stringify(manifest)));
  expect(output.verificationSha256).toBe(sha(JSON.stringify(verification)));
  expect(output.cell).toEqual({name:'research_tiehi_inv_v1',output:'HI',function:'1'});
  expect(output.geometryResult.status).toBe('GEOMETRY_PASS');
  await write(workspace,'output/derived/research_tiehi_inv_v1/generation-evidence.json',JSON.stringify({...evidence,gds:{sha256:hash('0')}}));
  await expect(parseDerivativeGenerationOutput(workspace,identity)).rejects.toThrow(/evidence is not bound to the frozen identity/);
  await write(workspace,'output/derived/research_tiehi_inv_v1/generation-evidence.json',JSON.stringify(evidence));
  await write(workspace,'output/derived/research_tiehi_inv_v1/manifest.json',JSON.stringify({...manifest,provenance:{...manifest.provenance,parentGdsSha256:hash('3')}}));
  await expect(parseDerivativeGenerationOutput(workspace,identity)).rejects.toThrow(/manifest provenance differs/);
  await write(workspace,'output/derived/research_tiehi_inv_v1/manifest.json',JSON.stringify(manifest));
  await write(workspace,'output/derived/research_tiehi_inv_v1/generation-verification.json',JSON.stringify({...verification,gdsRecordSha256:hash('4')}));
  await expect(parseDerivativeGenerationOutput(workspace,identity)).rejects.toThrow(/generation verification differs/);
 });
 it('collects exactly the generation, generation-verification and gds artifact roles for a derivative stage',()=>{
  const artifacts=derivativeGenerationArtifacts(identity);
  expect(artifacts.map(artifact=>artifact.role)).toEqual(['generation','generation-verification','gds']);
  expect(artifacts).toContainEqual(expect.objectContaining({role:'generation',relativePath:'output/derived/research_tiehi_inv_v1/manifest.json'}));
  expect(artifacts).toContainEqual(expect.objectContaining({role:'generation-verification',relativePath:'output/derived/research_tiehi_inv_v1/generation-verification.json'}));
  expect(artifacts).toContainEqual(expect.objectContaining({role:'gds',relativePath:'output/derived/research_tiehi_inv_v1/candidate.gds'}));
  expect(artifacts.every(artifact=>artifact.required&&!artifact.publish)).toBe(true);
 });
});
