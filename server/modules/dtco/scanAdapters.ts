import path from "node:path";
import { lstat, realpath } from "node:fs/promises";
import { validateDtcoScan, scanGridIndex, scanGridSteps, type DtcoScanLock } from "../../../shared/contracts/dtcoScan.ts";
import type { CollectedArtifactV1, DraftValidationContextV1, JobPlanV1, ModuleAdapterV1, ModuleContextV1, ParsedModuleResultV1, StepExecutionContextV1, ToolCapabilityV1 } from "../../../shared/contracts/v1.ts";

export type ScanModuleId = "spice-iv-scan" | "cell-substitute" | "libcharx-lite" | "ibex-flow";
export interface ScanEnvelope { lock: DtcoScanLock; lockDigest: string; widthUm: number; lengthUm: number; seed?: number }
type Validation = Awaited<ReturnType<ModuleAdapterV1["validateDraft"]>>;
/** Trusted server-owned implementations only. A missing stage is deliberately unavailable. */
export interface ScanNativeRuntime {
  capabilities(context: ModuleContextV1): Promise<ToolCapabilityV1[]>;
  validate(context: DraftValidationContextV1): Promise<Validation>;
  buildPlan(context: DraftValidationContextV1): Promise<JobPlanV1>;
  executeStep(context: StepExecutionContextV1): ReturnType<ModuleAdapterV1["executeStep"]>;
  parseResult(context: StepExecutionContextV1): Promise<ParsedModuleResultV1>;
  publishResult(context: StepExecutionContextV1, result: ParsedModuleResultV1): Promise<void>;
  collectArtifacts(context: StepExecutionContextV1): Promise<CollectedArtifactV1[]>;
}
export type ScanNativeRuntimes = Partial<Record<ScanModuleId, ScanNativeRuntime>>;
const ids: ScanModuleId[] = ["spice-iv-scan", "cell-substitute", "libcharx-lite", "ibex-flow"];
const requiredRoles: Record<ScanModuleId, string[]> = {
  "spice-iv-scan": [], "cell-substitute": ["netlist"], "libcharx-lite": ["liberty"],
  "ibex-flow": ["gds", "def", "spef", "sta", "ir"],
};
const requiredMetrics: Record<ScanModuleId, string[]> = {
  "spice-iv-scan": ["IdriveA", "IoffA", "CggF"], "cell-substitute": [], "libcharx-lite": [],
  "ibex-flow": ["wnsNs", "tnsNs", "powerW", "areaUm2", "irDropV"],
};
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const invalid = (message: string): Validation => ({ valid: false, warnings: [], errors: [{ type: "validation", code: "4001", message, stepId: null, retryable: false, details: null }] });
function preflight(id: ScanModuleId, context: DraftValidationContextV1): Validation {
  const parameters = context.job.parameters;
  const scan = parameters?.scan;
  if (!object(scan) || Object.keys(scan).some(key => !["lock", "lockDigest", "widthUm", "lengthUm", "seed"].includes(key))) return invalid("invalid scan envelope");
  if (Object.keys(parameters).some(key => /period/i.test(key))) return invalid("clock period is locked");
  const lock = scan.lock;
  const validation = validateDtcoScan(lock, { seeds: [0, 1, 2] });
  if (!validation.ok) return invalid("invalid scan lock: " + validation.error.issues.map(i => i.path + " " + i.message).join("; "));
  if (typeof scan.lockDigest !== "string" || !/^[a-f0-9]{64}$/.test(scan.lockDigest)) return invalid("invalid lock digest");
  const steps = scanGridSteps(validation.value.lock);
  for (const [value, bounds, step] of [[scan.widthUm, validation.value.lock.bounds.widthUm, steps.widthStepUm], [scan.lengthUm, validation.value.lock.bounds.lengthUm, steps.lengthStepUm]] as const) {
    try { if (typeof value !== "number") throw new Error(); scanGridIndex(value, step); } catch { return invalid("geometry must align to the locked grid"); }
    if ((value as number) < bounds.min - 1e-9 || (value as number) > bounds.max + 1e-9) return invalid("geometry must be within lock bounds");
  }
  if (id === "ibex-flow" && (!Number.isSafeInteger(scan.seed) || (scan.seed as number) < 0 || (scan.seed as number) > 2147483647)) return invalid("Ibex requires a valid seed");
  if (id !== "ibex-flow" && scan.seed !== undefined) return invalid("seed is only accepted by Ibex");
  return { valid: true, errors: [], warnings: [] };
}
function checkPlan(plan: JobPlanV1, context: DraftValidationContextV1): void {
  if (!plan || !Array.isArray(plan.steps) || !plan.steps.length || plan.sweep) throw new Error("Scan requires a bounded non-sweep plan");
  const ids = new Set<string>();
  for (const step of plan.steps) {
    if (!step.id || ids.has(step.id)) throw new Error("Invalid scan step");
    ids.add(step.id);
    const process = step.process;
    if (!process) continue;
    const tool = context.job.toolConfigurations.find(t => t.id === process.toolConfigurationId);
    if (!tool?.enabled || !tool.executablePath || process.executableDisplay !== tool.executablePath ||
        !path.isAbsolute(tool.executablePath) || !Number.isFinite(process.timeoutSeconds) || process.timeoutSeconds <= 0 || process.timeoutSeconds > 900 ||
        process.timeoutSeconds > tool.timeoutSeconds) throw new Error("Scan process must use a frozen configured executable and timeout at most 900 seconds");
    for (const extra of process.additionalToolConfigurationIds ?? []) {
      if (!context.job.toolConfigurations.some(t => t.id === extra && t.enabled && !!t.executablePath && path.isAbsolute(t.executablePath))) throw new Error("Unknown additional scan tool");
    }
  }
  if (!plan.steps.some(s => s.process)) throw new Error("Scan plan requires a native process");
}
function checkResult(id: ScanModuleId, result: ParsedModuleResultV1): void {
  if (!result || typeof result.title !== "string" || !result.title.trim() || !object(result.summary) || !object(result.data) || !result.parserId || !result.parserVersion || !Array.isArray(result.artifactRoles)) throw new Error("Invalid native scan result");
  const metrics = result.data.scanMetrics;
  if (requiredMetrics[id].length && (!object(metrics) || metrics.schemaVersion !== "dtco.scan.metrics.v1")) throw new Error("Missing native scan metrics");
  for (const metric of requiredMetrics[id]) if (!object(metrics) || typeof metrics[metric] !== "number" || !Number.isFinite(metrics[metric])) throw new Error("Missing finite scan metric: " + metric);
  for (const role of requiredRoles[id]) if (!result.artifactRoles.includes(role)) throw new Error("Missing native scan artifact role: " + role);
}
async function checkArtifacts(id: ScanModuleId, artifacts: CollectedArtifactV1[], workspace: string): Promise<void> {
  if (!Array.isArray(artifacts)) throw new Error("Invalid native scan artifacts");
  const extensions: Record<string, string[]> = { netlist: [".sp", ".spi", ".spice", ".cir", ".v"], liberty: [".lib"], gds: [".gds"], def: [".def"], spef: [".spef"], sta: [".rpt", ".txt"], ir: [".rpt", ".txt"] };
  const base = await realpath(workspace);
  for (const role of requiredRoles[id]) {
    const matches = artifacts.filter(a => a.role === role);
    if (matches.length !== 1) throw new Error("Missing or duplicate native scan artifact: " + role);
    const relative = matches[0].relativePath;
    if (typeof relative !== "string" || !relative || path.isAbsolute(relative) || relative.split(/[\\/]/).includes("..") || !extensions[role].includes(path.extname(relative).toLowerCase())) throw new Error("Invalid scan artifact path: " + role);
    const target = path.resolve(base, relative);
    if (!target.startsWith(base + path.sep) || (await realpath(target)) !== target || !(await lstat(target)).isFile()) throw new Error("Invalid scan artifact file: " + role);
  }
}
export function createScanAdapters(runtimes: ScanNativeRuntimes = {}): ModuleAdapterV1[] {
  return ids.map(moduleId => {
    const runtime = runtimes[moduleId];
    const validate = async (context: DraftValidationContextV1): Promise<Validation> => {
      const domain = preflight(moduleId, context);
      if (!domain.valid) return domain;
      if (!runtime) return { valid: false, errors: [{ type: "configuration", code: "SCAN_RUNTIME_UNAVAILABLE", message: "Native scan runtime is unavailable", stepId: null, retryable: false, details: null }], warnings: [] };
      return runtime.validate(context);
    };
    const requiredRuntime = () => { if (!runtime) throw new Error("Native scan runtime is unavailable"); return runtime; };
    return {
      moduleId,
      async capabilities(context) { return runtime ? runtime.capabilities(context) : []; },
      validate, validateDraft: validate,
      async buildPlan(context) {
        const result = await validate(context);
        if (!result.valid || result.errors.length) throw new Error(result.errors.map(e => e.code + ": " + e.message).join("; "));
        const plan = await requiredRuntime().buildPlan(context); checkPlan(plan, context); return plan;
      },
      async executeStep(context) { return requiredRuntime().executeStep(context); },
      async parseResult(context) { const result = await requiredRuntime().parseResult(context); checkResult(moduleId, result); return result; },
      async publishResult(context, result) { checkResult(moduleId, result); await requiredRuntime().publishResult(context, result); },
      async collectArtifacts(context) { const artifacts = await requiredRuntime().collectArtifacts(context); await checkArtifacts(moduleId, artifacts, context.workspacePath); return artifacts; },
    };
  });
}

