import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { EdaDatabase } from "../../server/app/db/database.ts";
import { makeRepositories } from "../../server/app/db/repositories.ts";
import { StorageService } from "../../server/app/storage/storage.ts";
import { ModuleRegistry } from "../../server/app/modules/registry.ts";
import { WorkerSupervisor } from "../../server/worker/index.ts";
import { WorkerFence } from "../../server/worker/fence.ts";
import { loadConfig } from "../../server/app/config.ts";
const roots:string[]=[];
afterEach(async()=>{await Promise.all(roots.splice(0).map(r=>fs.rm(r,{recursive:true,force:true})));});
describe("worker startup fencing",()=>{
 it("allows one live process lock and releases it on shutdown",async()=>{
  const root=await fs.mkdtemp(path.join(os.tmpdir(),"worker-lock-"));roots.push(root);
  const first=new WorkerFence(root,()=>{}),second=new WorkerFence(root,()=>{});
  try { await first.acquire(); expect(first.isHeld()).toBe(true);await expect(second.acquire()).rejects.toThrow(/fence/);await first.release();await second.acquire();expect(second.isHeld()).toBe(true); }
  finally {await first.release();await second.release();}
 });
 it("fences worker recovery before startup and leaves scan unavailable without native runtime",async()=>{
  const root=await fs.mkdtemp(path.join(os.tmpdir(),"worker-supervisor-"));roots.push(root);const db=new EdaDatabase(path.join(root,"db"));db.migrate();
  const repos=makeRepositories(db),storage=new StorageService(path.join(root,"storage"));await storage.initialize();const registry=new ModuleRegistry(),concurrency=loadConfig().queueConcurrency;
  const a=new WorkerSupervisor(repos,registry,storage,concurrency),b=new WorkerSupervisor(repos,registry,storage,concurrency);
  try {await a.start();expect(a.ready()).toBe(false);const token=db.sqlite.prepare("SELECT token FROM worker_fence_generation WHERE id=1").get()?.token;expect(token).toBeTruthy();
   await expect(b.start()).rejects.toThrow(/fence/);expect(db.sqlite.prepare("SELECT token FROM worker_fence_generation WHERE id=1").get()?.token).toBe(token);
   await a.stop();await b.start();expect(db.sqlite.prepare("SELECT token FROM worker_fence_generation WHERE id=1").get()?.token).not.toBe(token);
  } finally {await a.stop();await b.stop();db.close();}
 });
});
