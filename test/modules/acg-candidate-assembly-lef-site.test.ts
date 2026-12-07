import { chmod, lstat, mkdtemp, mkdir, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, test } from 'vitest';
import { assembleCandidate, candidateBaselineMasters, candidateLibertyProjection } from '../../server/modules/acgCellgen/candidateAssembly.ts';

const sha = (bytes: Buffer | string) => createHash('sha256').update(bytes).digest('hex');
const tempDirs: string[] = [];
async function makeWritable(dir: string): Promise<void> {
  const stat = await lstat(dir).catch(() => null);
  if (!stat) return;
  if (stat.isDirectory()) {
    await chmod(dir, 0o700).catch(() => {});
    for (const entry of await readdir(dir).catch(() => [])) await makeWritable(path.join(dir, entry));
  }
}
afterEach(async () => { for (const dir of tempDirs.splice(0)) { await makeWritable(dir); await rm(dir, { recursive: true, force: true }).catch(() => {}); } });
async function temp(): Promise<string> { const dir = await mkdtemp(path.join(os.tmpdir(), 'acg-lef-site-')); tempDirs.push(dir); return dir; }
async function file(dir: string, name: string, content: string) {
  const target = path.join(dir, name);
  await mkdir(path.dirname(target), { recursive: true });
  await writeFile(target, content);
  return { path: target, sha256: sha(content) };
}

const LIBERTY = `library (research_constant_tt) {
 time_unit : "1ns";
 voltage_unit : "1V";
 current_unit : "1mA";
 capacitive_load_unit (1,pf);
 leakage_power_unit : "1nW";
 nom_voltage : 1.8;
 cell (research_tiehi_inv_v1) {
  area : 25.353;
  cell_leakage_power : 0.0034178066;
  pg_pin (VDD) { pg_type : primary_power; voltage_name : "VDD"; }
  pg_pin (VSS) { pg_type : primary_ground; voltage_name : "VSS"; }
  pin (HI) { direction : output; function : "1"; related_power_pin : "VDD"; related_ground_pin : "VSS"; }
 }
}
`;

const LEF = `VERSION 5.8 ;
BUSBITCHARS "[]" ;
DIVIDERCHAR "/" ;
# AutoCellGen research site; not official SKY130 HD
SITE acg_sky130_research_w30_h2700
  CLASS CORE ;
  SIZE 0.03 BY 2.7 ;
  SYMMETRY Y ;
END acg_sky130_research_w30_h2700
MACRO research_tiehi_inv_v1
  CLASS CORE ;
  ORIGIN 0 0 ;
  SIZE 9.39 BY 2.7 ;
  SITE acg_sky130_research_w30_h2700 ;
  PIN HI
    DIRECTION OUTPUT ;
    USE SIGNAL ;
    PORT
      LAYER met1 ;
      RECT 1.37 1.29 3.105 1.93 ;
    END
  END HI
  PIN VDD
    DIRECTION INOUT ;
    USE POWER ;
    PORT
      LAYER met1 ;
      RECT 0.0 2.2 9.39 2.7 ;
    END
  END VDD
  PIN VSS
    DIRECTION INOUT ;
    USE GROUND ;
    PORT
      LAYER met1 ;
      RECT 0.0 0.0 9.39 0.5 ;
    END
  END VSS
END research_tiehi_inv_v1
END LIBRARY
`;

describe('candidate assembly accepts research LEF with an inline top-level SITE', () => {
  test('parses inline SITE declarations as library context and assembles a replace-self library', async () => {
    const dir = await temp();
    const liberty = await file(dir, 'cell.lib', LIBERTY);
    const lef = await file(dir, 'cell.lef', LEF);
    const masters = await candidateBaselineMasters({ liberty, lef }, 'acg_sky130_research_w30_h2700');
    expect(masters).toEqual(['research_tiehi_inv_v1']);
    const projection = await candidateLibertyProjection(liberty);
    expect(Object.keys(projection.cells)).toEqual(['research_tiehi_inv_v1']);

    const gdsBytes = Buffer.alloc(160); gdsBytes.writeUInt32BE(0x00060002, 0);
    const commonGds = await file(dir, 'common.gds', gdsBytes.toString('latin1'));
    const outputParent = path.join(dir, 'out');
    await mkdir(outputParent, { recursive: true, mode: 0o700 });
    const assembled = await assembleCandidate({
      baseline: { liberty, lef, profile: 'sky130-legacy' },
      candidates: [{ liberty, lef, profile: 'sky130-legacy', master: 'research_tiehi_inv_v1', operation: 'replace' }],
      requiredMasters: ['research_tiehi_inv_v1'],
      expectedSite: 'acg_sky130_research_w30_h2700',
      commonGds,
      outputParent,
      outputName: 'tie-library',
    });
    expect(assembled.directory.startsWith(outputParent)).toBe(true);
    const outLef = await readFile(assembled.lef.path, 'utf8');
    expect(outLef).toContain('MACRO research_tiehi_inv_v1');
    expect(outLef).toContain('SITE acg_sky130_research_w30_h2700');
    const outLib = await readFile(assembled.liberty.path, 'utf8');
    expect(outLib).toContain('cell (research_tiehi_inv_v1)');
    expect(outLib).toContain('cell_leakage_power');
  });

  test('still rejects a LEF with an unsupported top-level declaration', async () => {
    const dir = await temp();
    const liberty = await file(dir, 'cell.lib', LIBERTY);
    const bad = await file(dir, 'bad.lef', LEF.replace('VERSION 5.8 ;', 'PROPERTYDEFINITIONS\nEND PROPERTYDEFINITIONS\nVERSION 5.8 ;'));
    await expect(candidateBaselineMasters({ liberty, lef: bad })).rejects.toThrow(/unsupported LEF top-level declaration/);
  });
});

describe('candidate assembly tolerates a candidate Liberty that declares a subset of the baseline header', () => {
  test('merges a minimal constant-header cell into a baseline with threshold/template declarations', async () => {
    const dir = await temp();
    const rich = LIBERTY.replace('library (research_constant_tt) {', `library (research_constant_tt) {
 technology : cmos;
 delay_model : table_lookup;
 nom_temperature : 25;
 input_threshold_pct_rise : 50;
 input_threshold_pct_fall : 50;
 output_threshold_pct_rise : 50;
 output_threshold_pct_fall : 50;
 slew_lower_threshold_pct_rise : 20;
 slew_lower_threshold_pct_fall : 20;
 slew_upper_threshold_pct_rise : 80;
 slew_upper_threshold_pct_fall : 80;
 lu_table_template (scan_nldm) {
  variable_1 : input_net_transition;
  variable_2 : total_output_net_capacitance;
  index_1 ("0.012");
  index_2 ("0.00871664452079");
 }`).replace('cell (research_tiehi_inv_v1)', 'cell (sky130_inverter_w1_0)');
    const richFile = await file(dir, 'rich.lib', rich);
    const richLef = await file(dir, 'rich.lef', LEF.replaceAll('research_tiehi_inv_v1', 'sky130_inverter_w1_0'));
    const tieLef = await file(dir, 'tie.lef', LEF);
    const minimal = await file(dir, 'minimal.lib', LIBERTY);
    const richGds = await file(dir, 'rich.gds', Buffer.alloc(160).toString('latin1'));
    const outputParent = path.join(dir, 'out');
    await mkdir(outputParent, { recursive: true, mode: 0o700 });
    const assembled = await assembleCandidate({
      baseline: { liberty: richFile, lef: richLef, profile: 'sky130-legacy' },
      candidates: [
        { liberty: richFile, lef: richLef, profile: 'sky130-legacy', master: 'sky130_inverter_w1_0', operation: 'replace' },
        { liberty: minimal, lef: tieLef, profile: 'sky130-legacy', master: 'research_tiehi_inv_v1', operation: 'add' },
      ],
      requiredMasters: ['research_tiehi_inv_v1', 'sky130_inverter_w1_0'],
      expectedSite: 'acg_sky130_research_w30_h2700',
      commonGds: richGds,
      outputParent,
      outputName: 'mixed-library',
    });
    const outLib = await readFile(assembled.liberty.path, 'utf8');
    expect(outLib).toContain('cell (sky130_inverter_w1_0)');
    expect(outLib).toContain('cell (research_tiehi_inv_v1)');
    expect(outLib).toContain('lu_table_template (scan_nldm)');
  });
});