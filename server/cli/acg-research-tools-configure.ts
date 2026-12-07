import fs from "node:fs/promises";
import path from "node:path";
import {isDeepStrictEqual} from "node:util";
import {loadConfig} from "../app/config.ts";
import {EdaDatabase} from "../app/db/database.ts";
import {makeRepositories} from "../app/db/repositories.ts";
import {SafeProcessRunner} from "../app/process/safeProcess.ts";
import {ToolHealthService} from "../app/tools/health.ts";
import {researchToolChecks, researchRoles} from "../modules/acgCellgen/researchToolChecks.ts";
import {experimentalCatalogRef} from "../modules/acgCellgen/experimentalBootstrap.ts";

const [output,...extra] = process.argv.slice(2);
if (!output || !path.isAbsolute(output) || extra.length || !process.env.EDA_DATABASE_PATH || !process.env.EDA_STORAGE_ROOT)
  throw Error("Supply an absolute receipt path and explicit EDA_DATABASE_PATH and EDA_STORAGE_ROOT");
const config = loadConfig(), checks = await researchToolChecks();
await fs.access(config.databasePath);
await fs.access(path.dirname(output),2);
const db = new EdaDatabase(config.databasePath);
try {
  const busy = db.sqlite.prepare("SELECT count(*) AS n FROM jobs WHERE status IN ('running','queued','validating')").get();
  if (Number(busy?.n)) throw Error("Site has active jobs");
  const repos = makeRepositories(db), probeRoot = path.join(config.storageRoot,".tool-probes");
  await fs.mkdir(probeRoot,{recursive:true,mode:0o700});
  const service = new ToolHealthService(repos.tools,new SafeProcessRunner(),probeRoot);
  const bindings = Object.entries(researchRoles).map(([key,moduleId]) => {
    const toolId = key as keyof typeof researchRoles;
    const {executablePath,environment} = checks[toolId];
    const definition = {toolId,moduleId,adapterId:"native",adapterVersion:"1",enabled:true,executablePath,environment,
      environmentNames:Object.keys(environment),versionProbeArgv:["--version"],entryPoint:null,interpreterPath:null,
      rootPath:null,workingDirectory:null,timeoutSeconds:moduleId==="acg-char-bridge"?1800:900,maxConcurrency:1};
    const existing = repos.tools.active(moduleId).find(t=>t.toolId===toolId);
    if (existing && !Object.entries(definition).every(([k,v])=>isDeepStrictEqual(existing[k as keyof typeof existing],v)))
      throw Error("Conflicting active tool configuration: "+toolId);
    return {definition,existing};
  });
  const tools = [];
  for (const {definition,existing} of bindings) {
    const tool = existing ?? repos.tools.save(definition);
    const probe = await service.probe(tool), selfTest = await service.selfTest(tool);
    repos.audit.write(null,"tool.acg_research_configure","tool_configuration",tool.id,{toolId:tool.toolId,revision:tool.revision,created:!existing});
    tools.push({toolId:tool.toolId,configurationId:tool.id,revision:tool.revision,probe,selfTest});
    console.log(tool.toolId,probe.status,selfTest.status,selfTest.message);
    if (probe.status!=="healthy" || selfTest.selfTestPassed!==true) process.exitCode=1;
  }
  const temporary = output+".tmp-"+process.pid;
  await fs.writeFile(temporary,JSON.stringify({scope:"Native command startup and expected CLI in configured runtime",databasePath:config.databasePath,catalog:experimentalCatalogRef(),tools},null,2)+"\n",{flag:"wx",mode:0o600});
  await fs.rename(temporary,output);
} finally {db.close();}
