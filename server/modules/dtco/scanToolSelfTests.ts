import fsp from "node:fs/promises";
import path from "node:path";
import type { ToolConfigurationV1 } from "../../../shared/contracts/v1.ts";
import type { ToolRepository } from "../../app/db/repositories.ts";

export interface ScanToolSelfTestSpec {
  argv: string[];
  requiredFiles: string[];
  verifyOutput?: (stdout: string, stderr: string) => void | Promise<void>;
}

// These IDs are scan-only. Helper probes should use versionProbeArgv ["--help"];
// SafeProcessRunner already prepends the configured Python entry point.
export async function buildScanToolSelfTest(tool: ToolConfigurationV1, directory: string, tools: ToolRepository): Promise<ScanToolSelfTestSpec | null> {
  const marker = (name: string) => (stdout: string) => {
    if (!stdout.includes(name)) throw new Error(`scan self-test missing ${name}`);
  };
  if (tool.toolId === "scan-iv-helper") {
    if (tool.moduleId !== "spice-iv-scan" || !tool.interpreterPath || !tool.entryPoint) throw new Error("IV helper requires a configured interpreter and entry point");
    const ng = tools.active("spice-iv-scan").find(t => t.toolId === "scan-iv-ngspice" && t.enabled && t.executablePath && tools.latestHealth(t.id)?.selfTestPassed === true);
    if (!ng?.executablePath) throw new Error("IV helper requires a scan ngspice that passed self-test");
    const model = path.join(directory, "model.sp");
    await fsp.writeFile(model, ".model probe_n nmos level=1 vto=0.4 kp=100u cgso=1n cgdo=1n\n");
    const input = path.join(directory, "input.json");
    await fsp.writeFile(input, JSON.stringify({modelFiles:[model],entry:model,section:null,modelName:"probe_n",modelKind:"primitive",polarity:"n",wUm:1,lUm:1,vddV:1,vssV:0,temperatureC:25,frequencyHz:1000000}));
    return {argv:["--input",input,"--output",path.join(directory,"out"),"--ngspice",ng.executablePath,"--timeout","60"], requiredFiles:["out/metrics.json","out/iv.png","out/iv_0.dat","out/ac.dat"], async verifyOutput() {
      const data = JSON.parse(await fsp.readFile(path.join(directory,"out/metrics.json"),"utf8"));
      if (data.schemaVersion !== "dtco.native-iv.v1" || !Number.isFinite(data.metrics?.IdriveA) || data.metrics.IdriveA <= 0 || !Number.isFinite(data.metrics?.CggF)) throw new Error("IV helper returned invalid measurements");
    }};
  }
  if (tool.toolId === "scan-substitute-helper") {
    if (tool.moduleId !== "cell-substitute" || !tool.interpreterPath || !tool.entryPoint || !tool.rootPath) throw new Error("substitution helper requires interpreter, entry point and AST root");
    const source = path.join(directory,"cells.sp");
    await fsp.writeFile(source, ["INV","NAND2","XOR3"].map(c => `.subckt ${c} a y vdd vss\nM1 y a vss vss nmod w=1u l=1u\nM2 y a vdd vdd pmod w=2u l=1u\n.ends ${c}\n`).join(""));
    const input = path.join(directory,"input.json");
    await fsp.writeFile(input, JSON.stringify({sourceNetlists:[source],entry:source,cells:{INV:"INV",NAND2:"NAND2",XOR3:"XOR3"},nmos:[{name:"nmod",kind:"primitive"}],pmos:[{name:"pmod",kind:"primitive"}],wUm:0.42,lUm:0.84}));
    return {argv:["--input",input,"--output",path.join(directory,"out"),"--ast-root",tool.rootPath], requiredFiles:["out/audit.json","out/cells.sp"], async verifyOutput() {
      const audit = JSON.parse(await fsp.readFile(path.join(directory,"out/audit.json"),"utf8"));
      if (audit.schemaVersion !== "dtco.cell-substitution.v1" || audit.changes?.length !== 3 || !audit.changes.every((c: {after?: {wMetres?: number;lMetres?: number}}) => Math.abs((c.after?.wMetres ?? 0)-0.42e-6)<1e-18 && Math.abs((c.after?.lMetres ?? 0)-0.84e-6)<1e-18)) throw new Error("substitution helper did not rewrite all fixture cells");
    }};
  }
  if (tool.toolId === "scan-libchar-python" || tool.toolId === "scan-ibex-python") {
    if ((tool.toolId === "scan-libchar-python" ? tool.moduleId !== "libcharx-lite" : tool.moduleId !== "ibex-flow") || tool.entryPoint) throw new Error("scan Python must be a raw interpreter without an entry point");
    const imports = tool.toolId === "scan-libchar-python" ? "import json, math, numpy" : "import json, pathlib, subprocess";
    return {argv:["-c",`${imports}; print('SCAN_PYTHON_OK')`],requiredFiles:[],verifyOutput:marker("SCAN_PYTHON_OK")};
  }
  if (tool.toolId === "scan-make") {
    if (tool.moduleId !== "ibex-flow" || tool.interpreterPath || tool.entryPoint) throw new Error("scan make must be a native executable");
    const file = path.join(directory,"Makefile");
    await fsp.writeFile(file,"all:\n\t@printf 'SCAN_MAKE_OK\\n'\n");
    return {argv:["-f",file,"all"],requiredFiles:[],verifyOutput:marker("SCAN_MAKE_OK")};
  }
  if (tool.toolId === "scan-klayout") {
    if (tool.moduleId !== "ibex-flow" || tool.interpreterPath || tool.entryPoint) throw new Error("scan KLayout must be a native executable");
    const script = path.join(directory,"probe.rb");
    const output = path.join(directory,"tiny.gds");
    await fsp.writeFile(script, `include RBA\nl=Layout.new\nl.dbu=0.001\nc=l.create_cell("TOP")\nc.shapes(l.layer(1,0)).insert(Box.new(0,0,1000,1000))\nl.write(${JSON.stringify(output)})\nr=Layout.new\nr.read(${JSON.stringify(output)})\nraise "bad GDS" unless r.top_cell && r.top_cell.name == "TOP" && !r.top_cell.shapes(r.layer(1,0)).is_empty?\nputs "SCAN_KLAYOUT_OK"\n`);
    return {argv:["-b","-r",script],requiredFiles:["tiny.gds"],verifyOutput:marker("SCAN_KLAYOUT_OK")};
  }
  return null;
}
