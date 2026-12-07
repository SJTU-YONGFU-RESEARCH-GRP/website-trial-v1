import type { ToolConfigurationV1 } from "../../../shared/contracts/v1.ts";
import { isDeepStrictEqual } from "node:util";
import { experimentalCatalogRef } from "./experimentalBootstrap.ts";
import { verifiedFile } from "./diagnosticConfig.ts";

type Ref = Parameters<typeof verifiedFile>[0];
type Runtime = {
  imageId: string;
  containerStorage: { graphRoot: string; runRoot: string; xdgRuntimeDir: string };
  charRuntime: { pexInterpreter: string; charInterpreter: string; pexDriver: Ref; charBridge: Ref };
  layoutGeneration?: {producer: Ref};
  assets: {modelVariant: Ref; pvDriver: Ref};
};
export const researchRoles = {
  "acg-cellgen-host": "acg-cellgen", "acg-cellgen-podman": "acg-cellgen",
  "acg-model-python": "acg-model-variant", "acg-lef-podman": "acg-lef-writer",
  "acg-pv-podman": "acg-pv", "acg-pex-python": "acg-char-bridge", "acg-char-python": "acg-char-bridge",
} as const;
type Role = keyof typeof researchRoles;
export async function researchToolChecks() {
  const ref = experimentalCatalogRef();
  if (!ref) throw Error("ACG experimental catalog is required");
  const catalog: {entries: {config:Ref}[]; cells: {config:Ref}[]} = JSON.parse((await verifiedFile(ref)).toString());
  const configs: Runtime[] = await Promise.all([...catalog.entries,...catalog.cells].map(async row => JSON.parse((await verifiedFile(row.config)).toString())));
  const base = configs[0];
  const host = configs.find(c => c.layoutGeneration?.producer)?.layoutGeneration?.producer;
  if (!base || !host || !/^[a-f0-9]{64}$/.test(base.imageId)) throw Error("ACG site catalog lacks shared runtime or host layout producer");
  const rt = base.charRuntime, storage = base.containerStorage;
  for (const c of configs) {
    if (c.imageId !== base.imageId || !isDeepStrictEqual(c.containerStorage,storage) ||
        c.charRuntime.pexInterpreter !== rt.pexInterpreter || c.charRuntime.charInterpreter !== rt.charInterpreter)
      throw Error("Selected ACG configurations require different native runtimes");
  }
  const py = "/usr/bin/python3", pod = "/usr/bin/podman", container = ["--root",storage.graphRoot,"--runroot",storage.runRoot,"run","--rm","--pull=never","--network=none","--userns=keep-id"];
  function check(executablePath:string, argv:string[], markers:string[]) {
    const environment:Record<string,string> = executablePath===pod ? {XDG_RUNTIME_DIR:storage.xdgRuntimeDir} : {};
    return {executablePath, environment, argv, markers};
  }
  async function script(interpreter:string, source:Ref, markers:string[]) {
    await verifiedFile(source);
    return check(interpreter,[source.path,"--help"],markers);
  }
  const image = "sha256:"+base.imageId;
  const pv = base.assets.pvDriver;
  await verifiedFile(pv);
  return {
    "acg-cellgen-host": await script(py,host,["--input","--output"]),
    "acg-model-python": await script(py,base.assets.modelVariant,["--inventory-sha256","--scale"]),
    "acg-pex-python": await script(rt.pexInterpreter,rt.pexDriver,["--input","--timeout"]),
    "acg-char-python": await script(rt.charInterpreter,rt.charBridge,["--input","--output"]),
    "acg-cellgen-podman": check(pod,[...container,image,"/opt/acg/bin/autocell","--help"],["--config","--netlist"]),
    "acg-lef-podman": check(pod,[...container,image,"/usr/bin/klayout","-b","-v"],["KLayout"]),
    "acg-pv-podman": check(pod,[...container,"--volume",pv.path+":/tmp/check-pv.py:ro",image,py,"/tmp/check-pv.py","--help"],["--drc-deck","--lvs-deck"]),
  };
}
export async function researchToolSelfTest(tool:ToolConfigurationV1) {
  const role = tool.toolId as Role;
  const spec = (await researchToolChecks())[role];
  if (tool.moduleId !== researchRoles[role] || tool.executablePath !== spec.executablePath || tool.entryPoint || tool.interpreterPath ||
      !isDeepStrictEqual(tool.environment,spec.environment) || !isDeepStrictEqual(tool.environmentNames,Object.keys(spec.environment)))
    throw Error("Tool configuration differs from the pinned ACG runtime");
  return {argv:spec.argv,requiredFiles:[],verifyOutput(stdout:string,stderr:string) {
    if (!spec.markers.every(m=>(stdout+stderr).includes(m))) throw Error("ACG runtime did not report its expected interface");
  }};
}
