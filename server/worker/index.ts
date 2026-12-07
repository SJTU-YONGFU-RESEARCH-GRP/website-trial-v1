import type {MissingScientificInputs} from '../../shared/contracts/acgPairedIbex.ts';
import path from "node:path";
import { randomUUID } from "node:crypto";
import { MODULE_IDS } from "../../shared/contracts/v1.ts";
import type { ModuleId } from "../../shared/contracts/v1.ts";
import type { Repositories } from "../app/db/repositories.ts";
import { ModuleRegistry } from "../app/modules/registry.ts";
import { StorageService } from "../app/storage/storage.ts";
import { JobRunner, ModuleQueueWorker } from "./runner.ts";
import { SafeProcessRunner } from "../app/process/safeProcess.ts";
import { DtcoOptimizationCoordinator, DtcoOptimizationService } from "../modules/dtco/optimizationService.ts";
import { AcgWorkflowCoordinator, type AcgCoordinatorRuntime } from "../modules/acgCellgen/coordinator.ts";
import { PairedIbexCoordinator, type PairedIbexRuntime } from "../modules/acgCellgen/pairedCoordinator.ts";
import { StagedCoordinator, type StagedRuntime } from "../modules/acgCellgen/stagedCoordinator.ts";
import { StagedJournal } from "../modules/acgCellgen/stagedJournal.ts";
import { AcgPairedIbexRepository } from "../modules/acgCellgen/pairedRepository.ts";
import { AcgWorkflowRepository } from "../modules/acgCellgen/workflowRepository.ts";
import { CandidateCoordinator } from "../modules/acgCellgen/candidateCoordinator.ts";
import { CandidateRepository } from "../modules/acgCellgen/candidateRepository.ts";
import { WorkerFence } from "./fence.ts";
import { ScanCoordinator, type ScanRuntime } from "../modules/dtco/scanCoordinator.ts";
import { configureDtcoPipeline, DtcoPipelineCoordinator, DtcoPipelineService } from "../modules/dtco/pipeline.ts";

/** Optional server-owned staged dependencies; never derived from an HTTP request. */
export type StagedWorkerDependencies = {runtime:(journal:StagedJournal)=>StagedRuntime; finalizer?:(journal:StagedJournal)=>{finalize(owner:string,id:string):Promise<'published'|'unavailable'|'registry-unavailable'|MissingScientificInputs>}};

export class WorkerSupervisor {
  readonly runner: JobRunner;
  readonly scan: ScanCoordinator;
  readonly acgCellgen: AcgWorkflowCoordinator;
  readonly pairedIbex: PairedIbexCoordinator;
  readonly stagedPaired: StagedCoordinator;
  readonly candidates: CandidateCoordinator;
  private readonly queues: ModuleQueueWorker[];
  private readonly dtcoOptimization: DtcoOptimizationCoordinator;
  private readonly dtcoPipeline: DtcoPipelineCoordinator;
  private readonly fence: WorkerFence;
  private started = false;
  private token: string | null = null;
  private libraryPreparation: {tickAll():Promise<void>} | null = null;
  constructor(private readonly repositories: Repositories, registry: ModuleRegistry, private readonly storage: StorageService, concurrency: Record<ModuleId, number>, cancelGraceMs = 10_000, maxLogBytes = 256 * 1024 * 1024, scanRuntime: ScanRuntime | null = null, acgRuntime: AcgCoordinatorRuntime | null = null, pairedRuntime: PairedIbexRuntime | null = null, stagedDependencies: StagedWorkerDependencies | null = null) {
    this.runner = new JobRunner(repositories, registry, storage, new SafeProcessRunner(cancelGraceMs, maxLogBytes));
    const databaseFile=String((repositories.database.sqlite.prepare("PRAGMA database_list").all() as Array<{name:string;file:string}>).find(row=>row.name==="main")?.file || "");
    const lockDirectory=databaseFile ? path.dirname(databaseFile) : storage.root;
    const lockName=databaseFile ? path.basename(databaseFile)+".worker.lock" : ".eda-worker.lock";
    this.fence = new WorkerFence(lockDirectory, () => { this.started=false; this.candidates?.requestStop(); for(const queue of this.queues) queue.requestStop(); this.runner.cancelAll(); },lockName);
    configureDtcoPipeline(repositories, registry);
    this.dtcoPipeline = new DtcoPipelineCoordinator(new DtcoPipelineService(repositories, storage, registry), id => { this.runner.cancel(id); });
    this.dtcoOptimization = new DtcoOptimizationCoordinator(new DtcoOptimizationService(repositories,storage));
    this.scan = new ScanCoordinator(repositories,storage,registry,scanRuntime,4,id=>{this.runner.cancel(id);},()=>this.currentFence());
    this.acgCellgen = new AcgWorkflowCoordinator(new AcgWorkflowRepository(repositories),storage,registry,acgRuntime,()=>this.currentFence());
    this.pairedIbex = new PairedIbexCoordinator(new AcgPairedIbexRepository(repositories,storage),storage,registry,pairedRuntime,()=>this.currentFence());
    // Admission stays disabled unless trusted server wiring supplies reviewed dependencies.
    const stagedJournal = new StagedJournal(new AcgPairedIbexRepository(repositories,storage),()=>this.currentFence());
    this.stagedPaired = new StagedCoordinator(stagedJournal,stagedDependencies?.runtime(stagedJournal) ?? null,stagedDependencies?.finalizer?.(stagedJournal));
    this.candidates = new CandidateCoordinator(new CandidateRepository(repositories),storage,()=>this.currentFence()?this.token:null,undefined,registry,id=>{this.runner.cancel(id);});
    this.queues = MODULE_IDS.map((moduleId) => new ModuleQueueWorker(moduleId, concurrency[moduleId], repositories.jobs, this.runner, moduleId === "dtco" ? async () => { await this.dtcoPipeline.tick(); await this.dtcoOptimization.tick(); await this.scan.tick(); await this.libraryPreparation?.tickAll(); await this.acgCellgen.tickAll(); await this.pairedIbex.tickAll(); await this.stagedPaired.tickAll(); } : undefined));
  }
  async configureLibraryPreparation(factory:(ownsFence:()=>boolean)=>Promise<{tickAll():Promise<void>}|null>):Promise<void> {
    if(this.started)throw Error("Library preparation must be configured before worker startup");
    this.libraryPreparation=await factory(()=>this.currentFence());
  }
  private currentFence(): boolean {
    return this.fence.isHeld() && !!this.token && this.repositories.database.sqlite.prepare("SELECT token FROM worker_fence_generation WHERE id=1").get()?.token===this.token;
  }
  ready(lockDigest?: string): boolean { return this.started && this.currentFence() && this.scan.ready(lockDigest); }
  coversGeometry(widthsUm: number[], lengthsUm: number[]): boolean { return this.scan.coversGeometry(widthsUm,lengthsUm); }
  async start(beforeRecovery?: () => void | Promise<void>): Promise<void> {
    if(this.started)return;
    await this.fence.acquire();
    try {
      await beforeRecovery?.();
      this.token=randomUUID();
      this.repositories.database.sqlite.prepare("UPDATE worker_fence_generation SET token=? WHERE id=1").run(this.token);
      await this.storage.reconcilePublications(Object.fromEntries(MODULE_IDS.map(moduleId=>[moduleId,new Set(this.repositories.results.allIds(moduleId))])) as Record<ModuleId,Set<string>>);
      this.repositories.jobs.recoverRunning();
      this.dtcoPipeline.service.repository.recover();
      this.repositories.dtco.recoverPreparations();
      this.scan.recoverExclusive();
      await this.candidates.recoverExclusive();
      if(!this.currentFence())throw new Error("worker fence lost during recovery");
      this.started=true; this.candidates.start(); for (const queue of this.queues) queue.start();
    } catch(error) { await this.fence.release(); throw error; }
  }
  async stop(): Promise<void> { this.started=false; this.candidates.requestStop(); this.dtcoPipeline.requestStop(); this.dtcoOptimization.requestStop(); for (const queue of this.queues) queue.requestStop(); this.runner.cancelAll(); await Promise.all([...this.queues.map((queue) => queue.stop()),this.candidates.stop()]); await this.fence.release(); this.token=null; }
  cancel(jobId: string): boolean { const graph = this.dtcoPipeline.service.cancel(jobId); return this.runner.cancel(jobId) || graph; }
}
