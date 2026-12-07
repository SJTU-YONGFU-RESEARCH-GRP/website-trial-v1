import { MODULE_IDS, SCAN_MODULE_IDS, isModuleId } from "../../../shared/contracts/v1.ts";
import type { ModuleAdapterV1, ModuleId } from "../../../shared/contracts/v1.ts";

export class ModuleRegistry {
  private readonly adapters = new Map<ModuleId, ModuleAdapterV1>();
  register(adapter: ModuleAdapterV1): void {
    if ((SCAN_MODULE_IDS as readonly string[]).includes(adapter.moduleId) && typeof adapter.validate !== "function") throw new Error(`module adapter requires validate: ${adapter.moduleId}`);
    if (this.adapters.has(adapter.moduleId)) throw new Error(`module adapter already registered: ${adapter.moduleId}`);
    this.adapters.set(adapter.moduleId, adapter);
  }
  get(moduleId: ModuleId): ModuleAdapterV1 | null { return this.adapters.get(moduleId) || null; }
  require(moduleId: ModuleId): ModuleAdapterV1 {
    const adapter = this.get(moduleId);
    if (!adapter) throw new Error(`${moduleId} backend module is not configured`);
    return adapter;
  }
}

export function parseModuleId(value: unknown): ModuleId {
  if (isModuleId(value)) return value;
  throw new Error(`module must be one of: ${MODULE_IDS.join(", ")}`);
}
