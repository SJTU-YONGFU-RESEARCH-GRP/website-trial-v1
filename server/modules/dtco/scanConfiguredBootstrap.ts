import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import type { Repositories } from "../../app/db/repositories.ts";
import type { ModuleId } from "../../../shared/contracts/v1.ts";
import { loadScanLock, type LoadedScanLock } from "./scanLock.ts";
import { createScanNativeBootstrap, type ScanBootstrap } from "./scanBootstrap.ts";
import type { ScanEarlyConfig } from "./scanNativeRuntime.ts";
import { createScanLibcharRuntime, probeScanLibcharConfig, scanPhysicalPointKey, type ScanLibcharConfig } from "./scanLibcharRuntime.ts";
import { createScanIbexRuntime, probeScanIbexConfig, type ScanIbexConfig } from "./scanIbexRuntime.ts";

async function lockedJson<T>(loaded: LoadedScanLock, name: string | undefined): Promise<T> {
  if (!name) throw new Error("scan configuration asset selector missing");
  const assets=loaded.assets.filter(a=>a.role==="other" && a.path===name);
  if (assets.length!==1) throw new Error("scan configuration must be a locked other asset");
  const bytes=await readFile(assets[0].absolutePath);
  if (createHash("sha256").update(bytes).digest("hex")!==assets[0].sha256) throw new Error("scan configuration asset changed");
  return JSON.parse(bytes.toString("utf8")) as T;
}
/** Explicit asset selectors only: absent or incomplete configuration remains unavailable. */
export async function createConfiguredScanBootstrap(repositories: Repositories, env: NodeJS.ProcessEnv = process.env): Promise<ScanBootstrap | null> {
  try {
    if (!env.EDA_DTCO_SCAN_LOCK || !env.EDA_DTCO_SCAN_EARLY_CONFIG || !env.EDA_DTCO_SCAN_LIBCHAR_CONFIG || !env.EDA_DTCO_SCAN_IBEX_CONFIG) return null;
    const result=await loadScanLock(env.EDA_DTCO_SCAN_LOCK);
    if (!result.available) return null;
    const loaded=result.value;
    const [early,libchar,ibex]=await Promise.all([
      lockedJson<ScanEarlyConfig>(loaded,env.EDA_DTCO_SCAN_EARLY_CONFIG),
      lockedJson<ScanLibcharConfig>(loaded,env.EDA_DTCO_SCAN_LIBCHAR_CONFIG),
      lockedJson<ScanIbexConfig>(loaded,env.EDA_DTCO_SCAN_IBEX_CONFIG),
    ]);
    const healthy=(): boolean => {
      try {
      const requirements: [ModuleId,string[]][] = [
        ["spice-iv-scan",[early.iv.pythonToolId,early.iv.ngspiceToolId]],
        ["cell-substitute",[early.substitute.pythonToolId]],
        ["libcharx-lite",[libchar.pythonToolId,libchar.ngspiceToolId]],
        ["ibex-flow",[ibex.pythonToolId,...ibex.nativeToolIds]],
      ];
      return requirements.every(([module,ids])=>ids.every(id=>{
        const config=repositories.tools.active(module).find(t=>t.toolId===id && t.enabled);
        const binding=loaded.tools.find(t=>t.name===id);
        const health=config ? repositories.tools.latestHealth(config.id) : null;
        const executable=config?.interpreterPath || config?.executablePath;
        if (!config || !binding || !(executable===binding.path || executable===binding.absolutePath) || health?.status!=="healthy" || health.selfTestPassed!==true || !Number.isFinite(config.timeoutSeconds) || config.timeoutSeconds<=0) return false;
        const earlyScript = module === "spice-iv-scan" && id === early.iv.pythonToolId ? early.iv.scriptPath : module === "cell-substitute" && id === early.substitute.pythonToolId ? early.substitute.scriptPath : null;
        return earlyScript ? config.entryPoint === earlyScript && !!config.interpreterPath : !config.entryPoint && !config.interpreterPath;
      }));
      } catch { return false; }
    };
    const coversGeometry = (widths: number[], lengths: number[]): boolean => {
      try { return widths.every(width => lengths.every(length => {
        const key=scanPhysicalPointKey(width,length,loaded.manifest.lock), a=libchar.pointPhysicalLayouts[key], b=ibex.pointPhysicalLayouts[key];
        return !!a && !!b && a.provenanceAsset===b.provenanceAsset;
      })); } catch { return false; }
    };
    if (!healthy() || !coversGeometry(loaded.manifest.lock.defaultAxes.widthsUm,loaded.manifest.lock.defaultAxes.lengthsUm)) return null;
    const bootstrap=await createScanNativeBootstrap({loaded,early,repositories,
      createLibchar:async current=>await probeScanLibcharConfig({loaded:current,config:libchar}) ? createScanLibcharRuntime({loaded:current,config:libchar}) : null,
      createIbex:async current=>await probeScanIbexConfig({loaded:current,config:ibex}) ? createScanIbexRuntime({loaded:current,config:ibex}) : null,
    });
    if (!bootstrap) return null;
    bootstrap.runtime.lockDigest=loaded.digest;
    bootstrap.runtime.ready=healthy;
    bootstrap.runtime.coversGeometry=coversGeometry;
    return bootstrap;
  } catch { return null; }
}

