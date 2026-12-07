import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import path from "node:path";

/** OS advisory lock held by a child whose stdin closes automatically if its parent dies. */
export class WorkerFence {
 private child: ChildProcessWithoutNullStreams | null = null;
 private healthy = false;
 constructor(private readonly storageRoot: string, private readonly onLost: () => void, private readonly lockName = ".eda-worker.lock") {}
 isHeld(): boolean { return this.healthy; }
 async acquire(): Promise<void> {
  if(this.child)throw new Error("worker fence already acquired");
  const child=spawn("flock",["-n",path.join(this.storageRoot,this.lockName),"sh","-c","printf 'locked\\n'; exec cat >/dev/null"],{stdio:["pipe","pipe","pipe"]});
  this.child=child;
  child.stdin.on("error",()=>{});
  await new Promise<void>((resolve,reject)=>{
   let settled=false, output="";
   const fail=(error:Error)=>{ if(!settled){settled=true;reject(error);} };
   child.on("error",error=>fail(error));
   child.on("exit",()=>{ const wasHeld=this.healthy; this.healthy=false; if(wasHeld)this.onLost(); fail(new Error("Another worker holds the workspace fence, or flock is unavailable")); });
   child.stdout.on("data",(chunk:Buffer)=>{ output+=chunk.toString(); if(!settled && output.includes("locked\n")){settled=true;this.healthy=true;resolve();} });
  }).catch(error=>{child.stdin.destroy();this.child=null;throw error;});
 }
 async release(): Promise<void> {
  const child=this.child;if(!child)return;this.child=null;this.healthy=false;
  if(child.exitCode!==null || child.signalCode!==null)return;
  const ended=new Promise<void>(resolve=>child.once("exit",()=>resolve()));child.stdin.end();await ended;
 }
}
