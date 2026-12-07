import { mkdtemp, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import os from 'node:os';
import path from 'node:path';
import { describe, expect, test } from 'vitest';
import { unionBaselineLiberty } from '../../server/modules/acgCellgen/researchLibraryAssembly.ts';

const header = `library (unit) {
  technology : cmos;
  delay_model : table_lookup;
  time_unit : "1ns";
  voltage_unit : "1V";
  current_unit : "1mA";
  capacitive_load_unit (1, pf);
  slew_lower_threshold_pct_rise : 20;
`;
const cell = (name: string, template: string) => `  cell (${name}) {
    area : 1;
    pin (A) {
      direction : input;
      timing () { timing_type : setup_rising; rise_constraint (${template}) { values ("0.1"); } }
    }
  }
}
`;

describe('research library union-context baseline', () => {
  test('defines every template referenced by appended cells and deduplicates units', async () => {
    const dir = await mkdtemp(path.join(os.tmpdir(), 'acg-union-'));
    const a = path.join(dir, 'a.lib'), b = path.join(dir, 'b.lib');
    const libA = `${header}  lu_table_template (scan_nldm) { variable_1 : input_net_transition; index_1 ("0.1"); }\n${cell('cell_a', 'scan_nldm')}`;
    const libB = `library (unit) {
  technology : cmos;
  delay_model : table_lookup;
  time_unit : "1ns";
  voltage_unit : "1V";
  current_unit : "1mA";
  capacitive_load_unit (1,pf);
  slew_lower_threshold_pct_rise : 20;
  lu_table_template (timing_grid) { variable_1 : input_net_transition; index_1 ("0.2"); }
${cell('cell_b', 'timing_grid')}`;
    await writeFile(a, libA); await writeFile(b, libB);
    const sha = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
    const ref = (file: string) => ({ path: file, sha256: sha(Buffer.from(require('node:fs').readFileSync(file))) });
    const cells = [
      { masterName: 'cell_a', liberty: ref(a) },
      { masterName: 'cell_b', liberty: ref(b) },
    ];
    const union = await unionBaselineLiberty(cells as never, { masterName: 'cell_a', liberty: ref(a) } as never);
    const text = Buffer.from(union.bytes).toString('utf8');
    expect(text).toContain('lu_table_template (scan_nldm)');
    expect(text).toContain('lu_table_template (timing_grid)');
    expect(text.match(/capacitive_load_unit/g)).toHaveLength(1);
    expect(text.match(/cell \(cell_a\)/g)).toHaveLength(1);
    expect(text).not.toContain('cell (cell_b)');
    expect(union.sha256).toBe(sha(union.bytes));
    expect(text.trimEnd().endsWith('}')).toBe(true);
  });
  test.each([[true,true],[true,false],[false,true],[false,false]])('different default axes, explicit slew %s and load %s', async (localSlew,localLoad) => {
    const dir = await mkdtemp(path.join(os.tmpdir(), 'acg-grid-'));
    const cells = [];
    for(const [master,load] of [['a','0.01'],['b','0.01, 0.02']]){
      const slew = master==='a' ? '0.012' : '0.012, 0.335';
      const slewIndex = 'index_1 ("'+slew+'"); ';
      const def = 'lu_table_template (grid) { variable_1 : input_net_transition; '+slewIndex+'variable_2 : total_output_net_capacitance; index_2 ("'+load+'"); }';
      const local = (localSlew ? slewIndex : '') + (localLoad ? 'index_2 ("'+load+'"); ' : '');
      const table = 'cell_rise (grid) { '+local+'values ("'+load+'"); }';
      const bytes = header+def+'\ncell ('+master+') { pin (Y) { timing () { '+table+' } } }\n}';
      const file = path.join(dir,master+'.lib');
      await writeFile(file,bytes);
      cells.push({masterName:master,liberty:{path:file,sha256:createHash('sha256').update(bytes).digest('hex')}});
    }
    const union = unionBaselineLiberty(cells,cells[0]!);
    if(!localLoad||!localSlew){await expect(union).rejects.toThrow('declaration conflict');return;}
    const {adjusted} = await union;
    expect([...adjusted.keys()]).toEqual(['b']);
    const text = adjusted.get('b')!.toString();
    expect(text).toContain('cell_rise (grid) { index_1 ("0.012, 0.335"); index_2 ("0.01, 0.02"); values ("0.01, 0.02"); }');
    expect(text).toContain('variable_2 : total_output_net_capacitance; index_2 ("0.01");');
  });
});
