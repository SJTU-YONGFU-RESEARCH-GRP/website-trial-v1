import { createHash, randomUUID } from "node:crypto";
import { constants } from "node:fs";
import * as fs from "node:fs/promises";
import * as path from "node:path";
import { acquireAssemblyLock } from "./candidateAssemblyLock";

/** Server-owned, digest-pinned assets only. Do not construct these from HTTP paths. */
export type AssemblyRef = { path: string; sha256: string };
export type AssemblyLibrary = { liberty: AssemblyRef; lef: AssemblyRef; profile: string };
export type CandidateAssemblyInput = {
  baseline: AssemblyLibrary;
  candidates: Array<AssemblyLibrary & { master: string; operation: "add" | "replace" }>;
  requiredMasters: string[];
  expectedSite: string;
  commonGds: AssemblyRef;
  /** A private, server-owned directory, not an HTTP-supplied path. */
  outputParent: string;
  outputName: string;
  /** Server-side claim check; never supplied by a client. */
  ownsFence?: () => boolean;
};
type Token = { value: string; start: number; end: number };
type Block = { name: string; start: number; end: number };
type Parsed = { context: string; blocks: Map<string, Block> };
const digest = (b: Uint8Array | string) => createHash("sha256").update(b).digest("hex");
const check: (condition: unknown, message: string) => asserts condition = (condition, message) => {
  if (!condition) throw new Error(message);
};
function lex(s: string, liberty: boolean): Token[] {
  const out: Token[] = [];
  let i = 0;
  while (i < s.length) {
    if (/\s/.test(s[i])) { i++; continue; }
    if (s[i] === "#" && !liberty) { while (i < s.length && s[i] !== "\n") i++; continue; }
    if (liberty && s.slice(i, i + 2) === "//") { while (i < s.length && s[i] !== "\n") i++; continue; }
    if (liberty && s.slice(i, i + 2) === "/*") {
      const end = s.indexOf("*/", i + 2); check(end >= 0, "unterminated comment"); i = end + 2; continue;
    }
    const start = i;
    if (s[i] === '"') {
      i++; let closed = false;
      while (i < s.length) {
        if (s[i] === "\\") { check(i + 1 < s.length, "bad escape"); i += 2; continue; }
        if (s[i++] === '"') { closed = true; break; }
      }
      check(closed, "unterminated string");
    } else if ("{}():;,".includes(s[i])) i++;
    else {
      while (i < s.length && !/\s/.test(s[i]) && !'{}():;,"'.includes(s[i]) &&
             !(liberty && (s.slice(i, i + 2) === "//" || s.slice(i, i + 2) === "/*")) &&
             !(!liberty && s[i] === "#")) i++;
      check(i > start, "unsupported character");
    }
    out.push({ value: s.slice(start, i), start, end: i });
  }
  return out;
}
function name(t: Token | undefined): string {
  check(t, "missing name");
  let value = t.value;
  if (value.startsWith('"')) {
    try { value = JSON.parse(value); } catch { throw new Error("unsupported quoted name"); }
  }
  check(typeof value === "string" && /^[A-Za-z_][A-Za-z0-9_.$\[\]-]*$/.test(value), "unsupported name");
  return value;
}
function unique(map: Map<string, Block>, b: Block) {
  check(!map.has(b.name), "duplicate master: " + b.name); map.set(b.name, b);
}
function parseLiberty(s: string): Parsed {
  const t = lex(s, true); let i = 0;
  const take = (v: string) => { check(t[i]?.value === v, "invalid Liberty: expected " + v); i++; };
  take("library"); take("("); name(t[i++]); take(")"); take("{");
  const blocks = new Map<string, Block>(); const context: string[][] = [];
  const units = new Set<string>();
  function declaration(): { start: number; end: number; key: string; args: string[]; group: boolean } {
    const start = i; const key = name(t[i++]); let args: string[] = [];
    if (t[i]?.value === ":") {
      i++; const begin = i;
      while (i < t.length && t[i].value !== ";") {
        check(!["{", "}", ":"].includes(t[i].value), "unsupported Liberty attribute"); i++;
      }
      check(i > begin, "empty Liberty attribute"); take(";");
      return { start, end: i, key, args, group: false };
    }
    take("(");
    while (t[i]?.value !== ")") {
      check(i < t.length && !["(", "{", "}", ";"].includes(t[i].value), "unsupported Liberty arguments");
      args.push(t[i++].value);
    }
    take(")");
    if (t[i]?.value === ";") { i++; return { start, end: i, key, args, group: false }; }
    take("{");
    while (t[i]?.value !== "}") { check(i < t.length, "unterminated Liberty group"); declaration(); }
    take("}"); return { start, end: i, key, args, group: true };
  }
  while (t[i]?.value !== "}") {
    check(i < t.length, "unterminated Liberty library");
    const d = declaration();
    if (d.key === "cell") {
      check(d.group && d.args.length === 1, "unsupported cell declaration");
      const master = name({ value: d.args[0], start: 0, end: 0 });
      unique(blocks, { name: master, start: t[d.start].start, end: t[d.end - 1].end });
    } else {
      check(!units.has(d.key) || !["time_unit", "capacitive_load_unit", "voltage_unit", "current_unit"].includes(d.key), "duplicate unit");
      units.add(d.key); context.push(t.slice(d.start, d.end).map(x => x.value));
    }
  }
  take("}"); check(i === t.length, "trailing Liberty content");
  for (const u of ["time_unit", "capacitive_load_unit", "voltage_unit", "current_unit"]) check(units.has(u), "missing Liberty unit: " + u);
  check(blocks.size > 0, "no Liberty cells");
  return { context: JSON.stringify(context), blocks };
}
function parseLef(s: string, site?: string, logicalMasters?: ReadonlySet<string>): Parsed {
  const t = lex(s, false); let i = 0; const blocks = new Map<string, Block>();
  const ctx: string[][] = []; let units = false; let ended = false;
  function statement() {
    const begin = i; while (i < t.length && t[i].value !== ";") {
      check(!["END", "MACRO", "PIN", "PORT", "OBS"].includes(t[i].value.toUpperCase()), "unsupported LEF statement");
      i++;
    }
    check(i > begin && i < t.length, "unterminated LEF statement"); i++;
  }
  function nested(kind: string, id?: string): void {
    while (i < t.length) {
      const k = t[i].value.toUpperCase();
      if (k === "END") {
        i++;
        if (id) { check(name(t[i]) === id, "LEF END name mismatch"); i++; }
        return;
      }
      if ((kind === "MACRO" && k === "PIN") || (kind === "PIN" && k === "PORT") ||
          (kind === "MACRO" && k === "OBS")) {
        i++; const child = k === "PIN" ? name(t[i++]) : undefined; nested(k, child); continue;
      }
      const start = i; statement();
      if (kind === "MACRO" && k === "SITE") {
        check(i - start === 3 && (!checkSite || site === undefined || t[start + 1].value === site), "LEF site mismatch"); sites++;
      }
    }
    throw new Error("unterminated LEF " + kind);
  }
  let sites = 0; let checkSite = true;
  while (i < t.length) {
    const start = i; const k = t[i].value.toUpperCase();
    if (k === "END") { i++; check(t[i++]?.value.toUpperCase() === "LIBRARY" && i === t.length, "invalid LEF ending"); ended = true; break; }
    if (k === "MACRO") {
      i++; const n = name(t[i++]); sites = 0; checkSite = !logicalMasters || logicalMasters.has(n); nested("MACRO", n);
      if (checkSite) check(sites === 1, "macro must declare exactly one site");
      unique(blocks, { name: n, start: t[start].start, end: t[i - 1].end }); continue;
    }
    if (k === "SITE") {
      // Research LEF writers declare the site inline; keep it as library context (not a macro).
      i++; const n = name(t[i++]); nested("SITE", n);
      ctx.push(t.slice(start, i).map(x => x.value)); continue;
    }
    if (k === "UNITS") {
      check(!units, "duplicate LEF units"); units = true; i++;
      check(t[i++]?.value.toUpperCase() === "DATABASE" && t[i++]?.value.toUpperCase() === "MICRONS", "unsupported LEF units");
      check(/^\d+$/.test(t[i++]?.value ?? ""), "invalid LEF database units");
      check(t[i++]?.value === ";" && t[i++]?.value.toUpperCase() === "END" && t[i++]?.value.toUpperCase() === "UNITS", "invalid LEF units end");
    } else {
      check(["VERSION", "BUSBITCHARS", "DIVIDERCHAR", "MANUFACTURINGGRID", "CLEARANCEMEASURE", "USEMINSPACING"].includes(k), "unsupported LEF top-level declaration");
      statement();
    }
    ctx.push(t.slice(start, i).map(x => x.value));
  }
  // Standard LEF defaults the database unit to 1000 per micron. Research writers may omit the
  // UNITS block; record the implicit default as context so an explicit-vs-implicit pair still differs.
  if (!units) ctx.push(["UNITS", "DATABASE", "MICRONS", "1000"]);
  check(ended && blocks.size > 0, "incomplete LEF");
  return { context: JSON.stringify(ctx), blocks };
}
async function load(ref: AssemblyRef): Promise<Buffer> {
  check(path.isAbsolute(ref.path) && /^[a-f0-9]{64}$/.test(ref.sha256), "invalid server asset reference");
  check(await fs.realpath(ref.path) === path.resolve(ref.path), "asset path must be canonical");
  const file = await fs.open(ref.path, constants.O_RDONLY | constants.O_NOFOLLOW);
  try {
    const st = await file.stat(); check(st.isFile() && st.size <= 256 * 1024 * 1024, "invalid asset");
    const bytes = await file.readFile();
    check(digest(bytes) === ref.sha256, "asset hash mismatch: " + ref.path);
    return bytes;
  } finally { await file.close(); }
}
/** Authenticated structural projection reused by registry inheritance; no measurement authority. */
export async function candidateLibertyProjection(ref: AssemblyRef): Promise<{context:string;cells:Record<string,string>}> {
  const bytes=await load(ref),text=bytes.toString('utf8'),parsed=parseLiberty(text);
  const cells=Object.fromEntries([...parsed.blocks].map(([key,b])=>[key,text.slice(b.start,b.end)]));
  check((await load(ref)).equals(bytes),'Liberty changed during projection');
  return {context:parsed.context,cells};
}
/** Inventory parsed from authenticated baseline bytes; optional site matching is not physical qualification. */
export async function candidateBaselineMasters(input: { liberty: AssemblyRef; lef: AssemblyRef }, expectedSite?: string): Promise<string[]> {
  const [l, f] = await Promise.all([load(input.liberty), load(input.lef)]);
  const liberty = parseLiberty(l.toString("utf8")), lef = parseLef(f.toString("utf8"), expectedSite, new Set(liberty.blocks.keys()));
  check([...liberty.blocks.keys()].every(n => lef.blocks.has(n)), "baseline master mismatch");
  return [...liberty.blocks.keys()].sort();
}
function sameSet(a: Iterable<string>, b: Iterable<string>) {
  return JSON.stringify([...a].sort()) === JSON.stringify([...b].sort());
}
/**
 * A candidate Liberty may declare a subset of the baseline's non-cell declarations (for example a static
 * tie library with only units next to a LibCharX library with threshold and LUT-template declarations).
 * Every candidate declaration must already exist identically in the baseline; the baseline may carry extra
 * declarations the candidate never references. Anything else is still rejected as an exact mismatch.
 */
/** Canonical token for Liberty context comparison: quoted strings unquoted, numeric literals normalized. */
function canonicalLibertyToken(token: string): string {
  const trimmed = token.startsWith('"') && token.endsWith('"') ? token.slice(1, -1) : token;
  return /^-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$/.test(trimmed) ? String(Number(trimmed)) : trimmed;
}
/** Unit declarations that give sequential timing, energy, leakage and pin loads their scale. */
export function sameCharacterizationUnits(left: string, right: string): boolean {
  const names = ['time_unit', 'current_unit', 'voltage_unit', 'capacitive_load_unit', 'leakage_power_unit'];
  const units = (context: string) => {
    const declarations: string[][] = JSON.parse(context);
    return names.map(name => declarations.filter(tokens => tokens[0] === name)
      .map(tokens => tokens.map(canonicalLibertyToken)));
  };
  const a = units(left), b = units(right);
  return a.every((entries, i) => entries.length <= 1 && JSON.stringify(entries) === JSON.stringify(b[i]));
}

/** Preserve the measurement conditions and every table definition supplied by the cell producer. */
export function sameSequentialConditions(selected: string, measured: string): boolean {
  const attributes = new Set(['delay_model', 'nom_voltage', 'nom_temperature',
    'input_threshold_pct_rise', 'input_threshold_pct_fall', 'output_threshold_pct_rise', 'output_threshold_pct_fall',
    'slew_lower_threshold_pct_rise', 'slew_lower_threshold_pct_fall', 'slew_upper_threshold_pct_rise', 'slew_upper_threshold_pct_fall']);
  const declarations = (context: string) => {
    const result = new Map<string, string>();
    const entries: string[][] = JSON.parse(context);
    for (const tokens of entries) {
      const [kind] = tokens;
      const template = kind === 'lu_table_template' || kind === 'power_lut_template';
      if (!template && !attributes.has(kind)) continue;
      const key = template ? JSON.stringify([kind, canonicalLibertyToken(tokens[2])]) : kind;
      if (result.has(key)) throw Error('Duplicate sequential measurement declaration');
      result.set(key, JSON.stringify(tokens.map(canonicalLibertyToken)));
    }
    return result;
  };
  const actual = declarations(selected), expected = declarations(measured);
  for (const key of attributes) if (actual.get(key) !== expected.get(key)) return false;
  for (const [key, value] of expected) if (actual.get(key) !== value) return false;
  return true;
}

/**
 * Liberty non-cell context compatibility.
 *
 * The assembled library keeps the baseline's non-cell declarations and only inserts candidate cell blocks, so candidate
 * declarations that the baseline does not define are discarded and cannot affect the result. A candidate declaration that
 * collides with a baseline declaration (same declaration key, e.g. `time_unit` or `lu_table_template(timing_grid)`) must
 * be canonically identical, and the library-level `default_operating_conditions` pointer is set by the assembly.
 */
function libertyContextCompatible(base: string, candidate: string): boolean {
  if (base === candidate) return true;
  const parse = (value: string): string[][] => {
    try {
      const parsed = JSON.parse(value);
      return Array.isArray(parsed) && parsed.every((entry) => Array.isArray(entry) && entry.every((token) => typeof token === "string"))
        ? (parsed as string[][])
        : [];
    } catch { return []; }
  };
  const declarationName = (entry: string[]) => entry[0] === "lu_table_template" || entry[0] === "power_lut_template"
    ? entry[0] + "\u0000" + (entry[2] ?? "")
    : entry[0];
  const canonical = (entry: string[]) => entry.map(canonicalLibertyToken).join("\u0000");
  const baseline = new Map<string, Set<string>>();
  for (const entry of parse(base)) {
    const name = declarationName(entry);
    if (!baseline.has(name)) baseline.set(name, new Set());
    baseline.get(name)!.add(canonical(entry));
  }
  const entries = parse(candidate).filter((entry) => entry[0] !== "default_operating_conditions");
  return entries.length > 0 && entries.every((entry) => {
    const values = baseline.get(declarationName(entry));
    return values === undefined || values.has(canonical(entry));
  });
}function replace(s: string, b: Block, replacement: string) {
  return s.slice(0, b.start) + replacement + s.slice(b.end);
}
/**
 * This safe subset adds or explicitly replaces declared masters. Liberty non-cell declarations
 * and LEF technology declarations must match, so foreign templates/units are rejected.
 * It does not perform physical checks, build GDS, or grant qualification.
 */
export async function assembleCandidate(input: CandidateAssemblyInput) {
  check(["gf180-strict", "sky130-legacy"].includes(input.baseline.profile) && input.candidates.length > 0, "unsupported profile or missing candidates");
  name({ value: input.expectedSite, start: 0, end: 0 });
  check(input.requiredMasters.length > 0 && new Set(input.requiredMasters).size === input.requiredMasters.length, "invalid required masters");
  for (const n of input.requiredMasters) name({ value: n, start: 0, end: 0 });
  check(/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(input.outputName) && input.outputName !== "." && input.outputName !== "..", "invalid output name");
  const [baseLib, baseLef] = await Promise.all([load(input.baseline.liberty), load(input.baseline.lef)]);
  await load(input.commonGds);
  let bl = baseLib.toString("utf8"), bf = baseLef.toString("utf8");
  const lib = parseLiberty(bl), lef = parseLef(bf, input.expectedSite, new Set(lib.blocks.keys()));
  check([...lib.blocks.keys()].every(n => lef.blocks.has(n)), "baseline master mismatch");
  const seen = new Set<string>();
  const ordered = [...input.candidates].sort((a, b) => a.master.localeCompare(b.master, "en"));
  for (const candidate of ordered) {
    check(candidate.profile === input.baseline.profile, "profile mismatch");
    const m = name({ value: candidate.master, start: 0, end: 0 });
    check(!seen.has(m), "duplicate candidate master"); seen.add(m);
    check(candidate.operation === "add" || candidate.operation === "replace", "invalid operation");
    const [cl, cf] = (await Promise.all([load(candidate.liberty), load(candidate.lef)])).map(x => x.toString("utf8"));
    const candLib = parseLiberty(cl), candLef = parseLef(cf, input.expectedSite);
    check(libertyContextCompatible(lib.context, candLib.context), "library context, units or technology mismatch (liberty)");
    check(lef.context === candLef.context, "library context, units or technology mismatch (lef)");
    check(candLib.blocks.size === 1 && candLef.blocks.size === 1 && candLib.blocks.has(m) && candLef.blocks.has(m), "candidate master mismatch");
    const currentLib = parseLiberty(bl), currentLef = parseLef(bf, input.expectedSite, new Set(currentLib.blocks.keys()));
    const oldL = currentLib.blocks.get(m), oldF = currentLef.blocks.get(m);
    check(candidate.operation === "replace" ? !!oldL && !!oldF : !oldL && !oldF, "candidate operation conflicts with baseline");
    const newL = candLib.blocks.get(m)!, newF = candLef.blocks.get(m)!;
    const l = cl.slice(newL.start, newL.end), f = cf.slice(newF.start, newF.end);
    if (oldL && oldF) {
      bl = replace(bl, oldL, l); bf = replace(bf, oldF, f);
    } else {
      const libEnd = lex(bl, true).at(-1)!;
      const lefTokens = lex(bf, false), lefEnd = lefTokens[lefTokens.length - 2];
      bl = bl.slice(0, libEnd.start) + "\n" + l + "\n" + bl.slice(libEnd.start);
      bf = bf.slice(0, lefEnd.start) + f + "\n" + bf.slice(lefEnd.start);
    }
  }
  const finalLib = parseLiberty(bl), finalLef = parseLef(bf, input.expectedSite, new Set(finalLib.blocks.keys()));
  check(sameSet(finalLib.blocks.keys(), input.requiredMasters) &&
        input.requiredMasters.every(n => finalLef.blocks.has(n)), "required master mismatch");
  const mergedLib = bl, mergedLef = bf;
  const masterList = JSON.stringify([...input.requiredMasters].sort(), null, 2) + "\n";
  const manifest = {
    schema: "acg-candidate-assembly-v1", eligible: false, qualification: "NOT_EVALUATED",
    profile: input.baseline.profile, site: input.expectedSite,
    masters: [...input.requiredMasters].sort(), baseline: input.baseline, candidates: ordered,
    commonGds: input.commonGds, commonGdsStatus: "BOUND_ONLY_NOT_ASSEMBLED",
    outputs: { liberty: { file: "merged.lib", sha256: digest(mergedLib) }, lef: { file: "merged.lef", sha256: digest(mergedLef) }, masterList: { file: "masters.json", sha256: digest(masterList) } },
  };
  const parent = await fs.realpath(input.outputParent);
  check(path.isAbsolute(input.outputParent) && parent === path.resolve(input.outputParent), "output parent must be canonical");
  const parentStat = await fs.stat(parent);
  check(parentStat.isDirectory() && (parentStat.mode & 0o077) === 0, "output parent must be private");
  const dest = path.join(parent, input.outputName);
  const releaseLock = await acquireAssemblyLock(parent, input.outputName);
  const output = { directory: dest, manifest,
    liberty: { path: path.join(dest, "merged.lib"), sha256: manifest.outputs.liberty.sha256 },
    lef: { path: path.join(dest, "merged.lef"), sha256: manifest.outputs.lef.sha256 },
    masterList: { path: path.join(dest, "masters.json"), sha256: manifest.outputs.masterList.sha256 },
    commonGds: input.commonGds };
  const tmp = path.join(parent, "." + input.outputName + "." + randomUUID());
  try {
    let exists = false;
    try {
      const existing = await fs.lstat(dest);
      check(existing.isDirectory() && !existing.isSymbolicLink(), "invalid existing assembly");
      exists = true;
    } catch (e: any) { if (e.code !== "ENOENT") throw e; }
    if (exists) {
      const expectedManifest = JSON.stringify(manifest, null, 2) + "\n";
      check((await load({ path: path.join(dest, "manifest.json"), sha256: digest(expectedManifest) })).toString("utf8") === expectedManifest, "existing assembly mismatch");
      await Promise.all([load(output.liberty), load(output.lef), load(output.masterList)]);
      check(!input.ownsFence || input.ownsFence(), "assembly worker fence lost");
      return output;
    }
    await fs.mkdir(tmp, { mode: 0o700 });
    for (const [file, content] of [["merged.lib", mergedLib], ["merged.lef", mergedLef], ["masters.json", masterList], ["manifest.json", JSON.stringify(manifest, null, 2) + "\n"]] as const) {
      const f = await fs.open(path.join(tmp, file), "wx", 0o400);
      try { await f.writeFile(content); await f.sync(); } finally { await f.close(); }
    }
    const d = await fs.open(tmp, "r"); try { await d.sync(); } finally { await d.close(); }
    await fs.chmod(tmp, 0o500);
    check(!input.ownsFence || input.ownsFence(), "assembly worker fence lost");
    await fs.rename(tmp, dest);
    const pd = await fs.open(parent, "r"); try { await pd.sync(); } finally { await pd.close(); }
    return output;
  } finally {
    await releaseLock();
    await fs.chmod(tmp, 0o700).catch(() => {});
    await fs.rm(tmp, { recursive: true, force: true });
  }
}
