import dtcoModuleAdapter from "../../modules/dtco/index.ts";
import acgModuleAdapter from "../../modules/acg/index.ts";
import { createBenchmarkModule } from "../../modules/benchmark/index.ts";
import digitalModuleAdapter from "../../modules/digital/index.ts";
import ppaModuleAdapter from "../../modules/ppa/index.ts";
import type { ModuleAdapterV1 } from "../../../shared/contracts/v1.ts";
import { ModuleRegistry } from "./registry.ts";

/**
 * Build the production module registry in one place so the API process and the
 * standalone worker always expose exactly the same adapters.
 */
export function createDefaultModuleRegistry(scanAdapters: ModuleAdapterV1[] = []): ModuleRegistry {
  const registry = new ModuleRegistry();
  registry.register(createBenchmarkModule());
  registry.register(digitalModuleAdapter);
  registry.register(ppaModuleAdapter);
  registry.register(acgModuleAdapter);
  registry.register(dtcoModuleAdapter);
  for (const adapter of scanAdapters) registry.register(adapter);
  return registry;
}
