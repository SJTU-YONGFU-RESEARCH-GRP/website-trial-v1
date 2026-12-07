import type { ModuleAdapterV1 } from "../../../shared/contracts/v1.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import type { LoadedScanLock } from "./scanLock.ts";
import { createScanAdapters, type ScanNativeRuntime } from "./scanAdapters.ts";
import { createScanEarlyRuntimes, createScanPreparationRuntime, type ScanEarlyConfig } from "./scanNativeRuntime.ts";
import type { ScanRuntime } from "./scanCoordinator.ts";

export interface ScanBootstrapOptions {
  loaded: LoadedScanLock;
  early: ScanEarlyConfig;
  repositories: Repositories;
  /** Trusted server-owned factories must validate and bind their own configuration to loaded. */
  createLibchar(loaded: LoadedScanLock): Promise<ScanNativeRuntime | null>;
  createIbex(loaded: LoadedScanLock): Promise<ScanNativeRuntime | null>;
}
export interface ScanBootstrap { adapters: ModuleAdapterV1[]; runtime: ScanRuntime }
/** Install all four stages together. Missing or invalid configuration leaves admission disabled. */
export async function createScanNativeBootstrap(options: ScanBootstrapOptions): Promise<ScanBootstrap | null> {
  try {
    const [early, libchar, ibex] = await Promise.all([
      createScanEarlyRuntimes(options.loaded,options.early),
      options.createLibchar(options.loaded),
      options.createIbex(options.loaded),
    ]);
    if (!early || !libchar || !ibex) return null;
    return {adapters:createScanAdapters({...early,"libcharx-lite":libchar,"ibex-flow":ibex}),runtime:createScanPreparationRuntime(options.loaded,options.repositories)};
  } catch { return null; }
}

