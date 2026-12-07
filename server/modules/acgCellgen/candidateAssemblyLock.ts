import { constants } from "node:fs";
import * as fs from "node:fs/promises";
import * as path from "node:path";

/* Internal worker-only API. A caller invoking recovery must already hold the
 * WorkerFence. Old GDS children write only their original unique staging path. */
function lockPath(parent: string, name: string) {
  if (!path.isAbsolute(parent) || !/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(name) || name === "." || name === "..")
    throw new Error("invalid assembly lock");
  return path.join(parent, "." + name + ".lock");
}
async function identity(pid: number) {
  const [boot, stat] = await Promise.all([fs.readFile("/proc/sys/kernel/random/boot_id", "utf8"), fs.readFile("/proc/" + pid + "/stat", "utf8")]);
  const tail = stat.slice(stat.lastIndexOf(")") + 2).trim().split(/\s+/);
  if (tail.length < 20 || !/^\d+$/.test(tail[19])) throw new Error("invalid process identity");
  return { pid, boot: boot.trim(), startTicks: tail[19] };
}
export async function acquireAssemblyLock(parent: string, name: string) {
  const lock = lockPath(parent, name), who = await identity(process.pid);
  const fd = await fs.open(lock, "wx", 0o600);
  try { await fd.writeFile(JSON.stringify(who) + "\n"); await fd.sync(); }
  catch (e) { await fd.close(); throw e; }
  const owned = await fd.stat();
  return async () => {
    try {
      const current = await fs.lstat(lock);
      if (current.dev !== owned.dev || current.ino !== owned.ino) throw new Error("assembly lock ownership changed");
      await fs.unlink(lock);
    } finally { await fd.close(); }
  };
}
/** Call only under the coordinator's verified exclusive WorkerFence.
 * No recursive cleanup or child termination is performed here; an orphaned GDS
 * child may remain and is not evidence of cleanup.
 * After a reboot a boot-id mismatch proves the old PID identity cannot survive.
 */
export async function recoverAssemblyLock(parent: string, name: string, options: {
  exclusiveWorkerFence: true;
  ownsFence?: () => boolean;
}) {
  if (options.exclusiveWorkerFence !== true) throw new Error("exclusive recovery evidence required");
  const lock = lockPath(parent, name);
  if (await fs.realpath(parent) !== path.resolve(parent)) throw new Error("recovery parent must be canonical");
  const parentStat = await fs.stat(parent);
  if (!parentStat.isDirectory() || (parentStat.mode & 0o077) !== 0) throw new Error("recovery parent must be private");
  let fd;
  try { fd = await fs.open(lock, constants.O_RDONLY | constants.O_NOFOLLOW); }
  catch (e: any) { if (e.code === "ENOENT") return false; throw e; }
  try {
    const initial = await fd.stat();
    if (!initial.isFile()) throw new Error("invalid lock file");
    const data = await fd.readFile("utf8");
    if (data.trim()) {
      let old: { pid: number; boot: string; startTicks: string };
      try { old = JSON.parse(data); } catch { throw new Error("invalid lock identity"); }
      if (!Number.isSafeInteger(old.pid) || old.pid <= 0 || typeof old.boot !== "string" || !/^\d+$/.test(old.startTicks))
        throw new Error("invalid lock identity");
      try {
        const now = await identity(old.pid);
        if (now.boot === old.boot && now.startTicks === old.startTicks) throw new Error("assembly lock owner is live");
      } catch (e: any) { if (e.code !== "ENOENT" && e.code !== "ESRCH") throw e; }
    }
    const current = await fs.lstat(lock);
    if (current.dev !== initial.dev || current.ino !== initial.ino) throw new Error("assembly lock changed during recovery");
    if (options.ownsFence && !options.ownsFence()) throw new Error("assembly worker fence lost");
    await fs.unlink(lock); return true;
  } finally { await fd.close(); }
}
