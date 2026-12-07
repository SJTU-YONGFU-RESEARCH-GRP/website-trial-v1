import { describe, expect, it } from "vitest";
import { LEGACY_MODULE_IDS, SCAN_MODULE_IDS, type ModuleAdapterV1 } from "../../shared/contracts/v1.ts";
import { ModuleRegistry } from "../../server/app/modules/registry.ts";
import { EdaDatabase } from "../../server/app/db/database.ts";
import { makeRepositories, RESULT_TABLES } from "../../server/app/db/repositories.ts";
import { loadConfig } from "../../server/app/config.ts";

describe("scan module platform boundaries", () => {
  it("requires validate on scan adapters while preserving legacy registration", () => {
    const registry = new ModuleRegistry();
    registry.register({ moduleId: "dtco" } as ModuleAdapterV1);
    for (const moduleId of SCAN_MODULE_IDS) {
      expect(() => registry.register({ moduleId } as ModuleAdapterV1)).toThrow(/requires validate/);
      const adapter = { moduleId, validate: async () => ({ valid: true, errors: [], warnings: [] }) } as ModuleAdapterV1;
      registry.register(adapter);
      expect(registry.require(moduleId)).toBe(adapter);
      expect(() => registry.register(adapter)).toThrow(/already registered/);
    }
  });
  it("migrates isolated result tables without expanding existing or default permissions", () => {
    const db = new EdaDatabase(":memory:"); db.migrate();
    const repos = makeRepositories(db);
    const user = repos.users.create({ username: "scan-boundary", password: "a strong test password" });
    db.migrate();
    expect(repos.users.get(user.id)?.allowedModules).toEqual(LEGACY_MODULE_IDS);
    for (const moduleId of SCAN_MODULE_IDS) {
      expect(repos.results.allIds(moduleId)).toEqual([]);
      expect(db.sqlite.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name=?").get(RESULT_TABLES[moduleId])).toBeTruthy();
      expect(loadConfig({}).queueConcurrency[moduleId]).toBe(1);
    }
    db.close();
  });
});
