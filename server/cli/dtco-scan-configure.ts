import fs from "node:fs/promises";
import path from "node:path";
import { createHash } from "node:crypto";
import { loadConfig } from "../app/config.ts";
import { EdaDatabase } from "../app/db/database.ts";
import { makeRepositories } from "../app/db/repositories.ts";
import { SafeProcessRunner } from "../app/process/safeProcess.ts";
import { ToolHealthService } from "../app/tools/health.ts";
import { TOOL_CATALOG_BY_ID } from "../../shared/toolCatalog.ts";
import type { ToolConfigurationV1 } from "../../shared/contracts/v1.ts";

const usage = "dtco-scan-configure --output ABSOLUTE_FILE\nSet EDA_DATABASE_PATH and EDA_STORAGE_ROOT explicitly to the verified live database and storage. Configures scan tools, runs real probes and self-tests, and writes tool-binding evidence.\n";
const args = process.argv.slice(2);
if (args.includes("--help")) { process.stdout.write(usage); process.exit(0); }
if (args.length !== 2 || args[0] !== "--output" || !path.isAbsolute(args[1]!)) throw new Error(usage);
if (!process.env.EDA_DATABASE_PATH || !process.env.EDA_STORAGE_ROOT) throw new Error("Explicit EDA_DATABASE_PATH and EDA_STORAGE_ROOT are required");
const config = loadConfig(), output = path.resolve(args[1]!);
const root = path.resolve(import.meta.dirname, "../..");
const ivPython = "/home/duhaochen/OpenROAD-flow-scripts/.venv/bin/python";
const charPython = "/home/duhaochen/LibCharX/.venv/bin/python";
const ngspice = "/usr/local/bin/ngspice";
const definitions = [
  ["scan-iv-ngspice", ngspice, null, null],
  ["scan-iv-helper", ivPython, path.join(root, "scripts/dtco/scan_iv.py"), root],
  ["scan-substitute-helper", charPython, path.join(root, "scripts/dtco/scan_substitute.py"), "/home/duhaochen/SPICE-Model-AST"],
  ["scan-libchar-ngspice", ngspice, null, null],
  ["scan-libchar-python", charPython, null, null],
  ["scan-ibex-python", "/usr/bin/python3.12", null, null],
  ["scan-make", "/usr/bin/make", null, null],
  ["scan-klayout", "/usr/bin/klayout", null, null],
  ["scan-yosys", "/home/duhaochen/OpenROAD-flow-scripts/tools/install/yosys/bin/yosys", null, null],
  ["scan-openroad", "/home/duhaochen/OpenROAD-flow-scripts/tools/install/OpenROAD/bin/openroad", null, null],
  ["scan-opensta", "/usr/local/bin/sta", null, null],
] as const;
await fs.access(config.databasePath);
for (const [, executable, entry, rootPath] of definitions) {
  await fs.access(executable, 1);
  if (entry) await fs.access(entry, 4);
  if (rootPath && !(await fs.stat(rootPath)).isDirectory()) throw new Error("Missing tool root: " + rootPath);
}
await fs.access(path.dirname(output), 2);
const database = new EdaDatabase(config.databasePath);
try {
  const table = database.sqlite.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").get();
  if (!table) throw new Error("Database is not an initialized platform database");
  if (Number(database.sqlite.prepare("SELECT COUNT(*) count FROM jobs WHERE status IN ('running','queued','validating')").get()?.count)) throw new Error("Wait for active jobs before changing tool configuration");
  const repositories = makeRepositories(database);
  const probeRoot = path.join(config.storageRoot, ".tool-probes");
  await fs.mkdir(probeRoot, { recursive: true, mode: 0o700 });
  const health = new ToolHealthService(repositories.tools, new SafeProcessRunner(), probeRoot);
  const evidence = [];
  for (const [id, executable, entry, rootPath] of definitions) {
    const catalog = TOOL_CATALOG_BY_ID[id];
    if (!catalog) throw new Error("Scan tool missing from catalog: " + id);
    const definition: Omit<ToolConfigurationV1,"id"|"revision"|"createdAt"|"updatedAt"|"capturedAt"> = {
      toolId:id,moduleId:catalog.moduleId,adapterId:catalog.adapterId,adapterVersion:catalog.adapterVersion,enabled:true,
      executablePath:executable,interpreterPath:entry ? executable : null,entryPoint:entry,rootPath,workingDirectory:null,
      timeoutSeconds:900,maxConcurrency:1,environment:{},environmentNames:[],versionProbeArgv:[...catalog.versionProbeArgv],
    };
    const existing=repositories.tools.active(catalog.moduleId).find(t=>t.toolId===id);
    const identical=existing && Object.entries(definition).every(([key,value])=>JSON.stringify(existing[key as keyof ToolConfigurationV1])===JSON.stringify(value));
    const tool=identical ? existing : repositories.tools.save(definition);
    repositories.audit.write(null,"tool.scan_configure","tool_configuration",tool.id,{toolId:id,revision:tool.revision,changed:!identical});
    const probe=await health.probe(tool);
    const selfTest=await health.selfTest(tool);
    const sha256=createHash("sha256").update(await fs.readFile(executable)).digest("hex");
    const record={name:id,path:executable,version:probe.version,sha256,configurationId:tool.id,revision:tool.revision,
      probe:{status:probe.status,message:probe.message},selfTest:{status:selfTest.status,passed:selfTest.selfTestPassed,message:selfTest.message}};
    evidence.push(record);
    process.stdout.write(JSON.stringify(record)+"\n");
    if (probe.status!=="healthy" || !probe.version || selfTest.status!=="healthy" || selfTest.selfTestPassed!==true) process.exitCode=1;
  }
  const result={schemaVersion:"dtco.scan.tool-bindings.v1",databasePath:config.databasePath,storageRoot:config.storageRoot,tools:evidence};
  const temporary=output+".tmp-"+process.pid;
  await fs.writeFile(temporary,JSON.stringify(result,null,2)+"\n",{mode:0o600,flag:"wx"});
  await fs.rename(temporary,output);
} finally { database.close(); }
