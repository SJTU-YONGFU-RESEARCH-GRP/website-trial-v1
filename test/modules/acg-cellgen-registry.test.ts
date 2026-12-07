import { createHash } from "node:crypto";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { EdaDatabase } from "../../server/app/db/database.ts";
import { makeRepositories } from "../../server/app/db/repositories.ts";
import { AcgCellRegistry } from "../../server/modules/acgCellgen/registry.ts";
import type { AcgCellgenEvidence, AcgCellgenIdentity, AcgCharBridgeResult } from "../../shared/contracts/acgCellgen.ts";
let diagnosticProducer: string | null = null;
const contents=vi.hoisted(()=>new Map<string,Buffer>());
vi.mock("../../server/modules/dtco/preparedModuleJob.ts",()=>({verifiedPipelineArtifact:vi.fn(async (_r,_s,_o,ref)=>{const value=contents.get(ref.artifactId); if(!value) throw new Error("unverified artifact"); return value;})}));
const h=(c:string)=>c.repeat(64);
const identity=(profile:"gf180-strict"|"sky130-legacy"="gf180-strict"):AcgCellgenIdentity=>({profile,cellName:"inv",variables:{cell_height_tracks:7,pin_access_count:1,pin_offset_phase:0,tx_arrangement:"fold",vth0Scale:1},controls:{cell_height_tracks:"supported",pin_access_count:"supported",pin_offset_phase:"supported",tx_arrangement:"supported",vth0Scale:"supported"},imageDigest:h("a"),nativeProfileSha256:h("b"),sourceHashes:{netlist:h("c")}});
const bridge=(ok:boolean):AcgCharBridgeResult=>({schemaVersion:"acg.char-bridge-result.v1",accepted:ok,code:ok?"PASS":"TOOL_CRASH",kpi_snapshot:{diagnosis:{issues:[],metricCount:1,comparedMetrics:["delay"],mismatches:ok?[]:[{metric:"delay",direct:1,libcharx:2,relativeDifference:.5}]},directMetrics:{delay:1},libcharxMetrics:{delay:ok?1:2}},artifacts:{extractionScope:"parasitic-rc",parasiticsIncluded:true,gds:{sha256:h("d")},scanLibcharLiberty:{sha256:h("f")}}});
const ref=(id:string,hash:string)=>({artifactId:id,sourceJobId:id,resultId:id,relativePath:id,sha256:h(hash),sizeBytes:1});
const evidence:AcgCellgenEvidence={generation:ref("generation","3"),lefEvidence:ref("lefEvidence","4"),gds:ref("gds","d"),lef:ref("lef","e"),liberty:ref("liberty","f"),pv:ref("pv","1"),characterization:ref("char","2"),modelVariant:ref("modelVariant","8"),drcReports:[{...ref("report-mr","1"),sourceJobId:"pv",resultId:"pv"},{...ref("report-feol","2"),sourceJobId:"pv",resultId:"pv"}]};
function setup(){const db=new EdaDatabase(":memory:");db.migrate();const repositories=makeRepositories(db);const owner=repositories.users.create({username:"cell-owner",password:"valid test password"}).id; const other=repositories.users.create({username:"other-owner",password:"valid test password"}).id;
 // Stub only the artifact verifier boundary; DB durability and owner isolation remain real.
 const facade={jobs:{get:(id:string)=>({moduleId:"acg",id})},results:{get:(_m:unknown,id:string)=>({data: id===diagnosticProducer ? {diagnostic:true,eligible:false} : {},provenance:{parserId:id==="char"?"acg-char-bridge":id==="generation"?"acg-cellgen":id==="modelVariant"?"acg-model-variant":id==="lefEvidence"?"acg-lef-writer":contents.get("pv")?.toString().includes("sky130")?"acg-pv-sky130":"acg-pv"}})}};
 return {db,owner,other,repo:new AcgCellRegistry(db,facade as never,{} as never)};}
beforeEach(()=>{contents.clear();diagnosticProducer=null;});
describe("ACG cell registry",()=>{
 it("persists TOOL_CRASH diagnosis and never returns rejected cells as eligible",()=>{const {db,owner,other,repo}=setup();const record=repo.reject(owner,identity(),bridge(false));expect(repo.get(owner,record.id)?.kpi_snapshot.diagnosis.mismatches[0]).toMatchObject({metric:"delay",relativeDifference:.5});expect(repo.get(other,record.id)).toBeNull();expect(repo.eligible(owner,"gf180-strict")).toEqual([]);expect(()=>repo.reject(owner,identity(),bridge(true))).toThrow();db.close();});
 it("requires matched model variant, measured conditions and complete SKY130 DRC coverage",async()=>{
  const {db,owner,repo}=setup(), candidate=identity("sky130-legacy"), sha=(v:string)=>createHash("sha256").update(v).digest("hex");
  const files=[{path:"model.sp",sha256:h("7"),sourceSha256:h("9")}], closure=sha(JSON.stringify(files));
  const conditions=JSON.stringify({modelEntrySha256:h("7"),models:[h("7")],supplyVolts:1.8});
  Object.assign(candidate.sourceHashes,{modelVariantManifest:h("8"),modelSourceInventory:h("4"),modelVariantWriter:h("5"),modelClosure:closure,characterizationConditions:sha(conditions),drcMrDeck:h("a"),drcFeolDeck:h("b")});
  for(const role of ["gds","lef","liberty","report-mr","report-feol"])contents.set(role,Buffer.from(role));
  contents.set("generation",Buffer.from(JSON.stringify({schemaVersion:"acg.cellgen.evidence.v1",identity:candidate,gdsSha256:h("d")})));
  contents.set("modelVariant",Buffer.from(JSON.stringify({schemaVersion:"acg.sky130.nfet-vth0-variant.v1",sourceInventorySha256:h("4"),writerSha256:h("5"),scale:"1",files,closureSha256:closure})));
  contents.set("lefEvidence",Buffer.from(JSON.stringify({schemaVersion:"acg.lef.evidence.v1",topcell:"inv",gdsSha256:h("d"),lefSha256:h("e"),pinDirections:{A:"INPUT",Y:"OUTPUT",VDD:"POWER",VSS:"GROUND"}})));
  const measured=bridge(true);Object.assign(measured.artifacts,{characterizationConditionsCanonicalJson:conditions,conditionsSha256:sha(conditions)});contents.set("char",Buffer.from(JSON.stringify(measured)));
  const deck=(id:string,deck_sha256:string,report:string,report_sha256:string)=>({id,deck_sha256,report,report_sha256,marker_count:0,status:"PASS",groups:["FEOL","BEOL","OFFGRID"]});
  const pv={schema_version:2,pass:true,overall_status:"PASS",pdk:"sky130",topcell:"inv",checks:["drc","lvs"],drc:{status:"PASS",marker_count:0,coverage_schema:"sky130.open-pdk-drc.v2",gds_sha256:h("d"),decks:[deck("sky130A_mr",h("a"),"mr.rpt",h("1")),deck("sky130A_feol",h("b"),"feol.rpt",h("2"))]},lvs:{status:"PASS",named_ports:{pass:true,expected:["A","Y","VDD","VSS"],missing:[],extra:[],disconnected:[]},pin_bindings:{pass:true,policy:"exact top port correspondence; symmetric alternate mappings fail closed",mismatches:[],pairs:[["A","A","Match"],["Y","Y","Match"],["VDD","VDD","Match"],["VSS","VSS","Match"]]}},gds:"/gds",lvs_netlist:"/net",input_sha256:{"/gds":h("d"),"/net":h("c")},output_sha256:{"mr.rpt":h("1"),"feol.rpt":h("2")}};
  contents.set("pv",Buffer.from(JSON.stringify(pv)));expect((await repo.approve(owner,candidate,evidence)).status).toBe("eligible");
  for(const role of ["generation","lefEvidence","modelVariant","pv","char"]) { diagnosticProducer=role; await expect(repo.approve(owner,candidate,evidence)).rejects.toThrow(/Diagnostic evidence/); }
  diagnosticProducer=null;
  const pinProof=structuredClone(pv);
  pinProof.lvs.pin_bindings.pairs[0]=["A","Y","Match"];
  contents.set("pv",Buffer.from(JSON.stringify(pinProof)));await expect(repo.approve(owner,candidate,evidence)).rejects.toThrow(/pin binding/);
  pinProof.lvs.pin_bindings.pairs[0]=["A","A","Match"];
  pinProof.lvs.named_ports.expected.pop();
  contents.set("pv",Buffer.from(JSON.stringify(pinProof)));await expect(repo.approve(owner,candidate,evidence)).rejects.toThrow(/pin binding/);
  contents.set("pv",Buffer.from(JSON.stringify(pv)));
  const mrShape={...pv,gds_hash:"sha256:"+h("d"),source_netlist_hash:"sha256:"+h("c"),input_sha256:undefined,output_sha256:undefined,lvs:{...pv.lvs,gds_sha256:h("d")}};
  contents.set("pv",Buffer.from(JSON.stringify(mrShape)));expect((await repo.approve(owner,candidate,evidence)).status).toBe("eligible");
  pv.drc.decks[1].groups=["BEOL","OFFGRID"];contents.set("pv",Buffer.from(JSON.stringify(pv)));await expect(repo.approve(owner,candidate,evidence)).rejects.toThrow(/deck evidence/);
  (pv.drc.decks[1] as {groups:unknown}).groups=["FEOL","BEOL",false];contents.set("pv",Buffer.from(JSON.stringify(pv)));await expect(repo.approve(owner,candidate,evidence)).rejects.toThrow(/deck evidence/);
  pv.drc.decks[1].groups=["FEOL","BEOL","OFFGRID"];
  pv.drc.decks.pop();contents.set("pv",Buffer.from(JSON.stringify(pv)));await expect(repo.approve(owner,candidate,evidence)).rejects.toThrow(/coverage/);
  pv.drc.decks.push(deck("sky130A_feol",h("b"),"feol.rpt",h("2")));contents.set("pv",Buffer.from(JSON.stringify(pv)));
  const wrong=structuredClone(measured);wrong.artifacts.characterizationConditionsCanonicalJson=JSON.stringify({modelEntrySha256:h("6"),models:[h("6")],supplyVolts:1.8});contents.set("char",Buffer.from(JSON.stringify(wrong)));await expect(repo.approve(owner,candidate,evidence)).rejects.toThrow(/conditions/);
  const unsupported=structuredClone(candidate);unsupported.controls.pin_offset_phase="unavailable";await expect(repo.approve(owner,unsupported,evidence)).rejects.toThrow(/unavailable/);db.close();
 });
 it("rejects invalid variables and preserves native missing-metric failure evidence",()=>{const {db,owner,repo}=setup();const invalid=identity();invalid.variables.vth0Scale=1.051;expect(()=>repo.reject(owner,invalid,bridge(false))).toThrow(/vector/);const failed=bridge(false);failed.kpi_snapshot.diagnosis={issues:[{metric:"leakage",reason:"missing metric"}],metricCount:1,comparedMetrics:["leakage"],mismatches:[]};failed.kpi_snapshot.directMetrics={leakage:1};failed.kpi_snapshot.libcharxMetrics={};expect(repo.reject(owner,identity(),failed).kpi_snapshot.diagnosis.issues).toHaveLength(1);db.close();});
});
