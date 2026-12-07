/**
 * Research cell-class semantics for ACG library requirements.
 *
 * Self-contained subset parser for the Liberty cell blocks of the four research
 * cell classes. This module deliberately does not share a Liberty parser with any
 * other module: the requirements matcher must be able to verify official and
 * generated cells from the raw Liberty text alone.
 *
 * Static-tie note (official sky130 HD anchor):
 * The official constant-cell anchor is a single master, `sky130_fd_sc_hd__conb_1`,
 * which has no input pins and TWO constant output pins (HI = constant 1,
 * LO = constant 0). There is no separate official tiehi/tielo cell, so the official
 * anchor is verified with `allowSiblingConstantOutputs`, which requires the expected
 * constant to appear on exactly one output pin while every sibling output pin must
 * itself be a valid constant (0 or 1). A research static-tie cell is stricter:
 * exactly one output pin whose function is the required constant.
 *
 * All rules fail closed: unknown groups, ambiguous declarations and class
 * mismatches throw `Error` with a specific message.
 */

export type ResearchFunction = 'INV' | 'NAND2' | 'BUF' | 'DFF_RESET' | 'DFF_SET' | 'LATCH_N' | 'TIEHI' | 'TIELO';
export type ResearchCellClass = 'combinational' | 'static-tie' | 'sequential' | 'transparent-latch';

export const RESEARCH_FUNCTIONS: readonly ResearchFunction[] = Object.freeze([
  'INV', 'NAND2', 'BUF', 'DFF_RESET', 'DFF_SET', 'LATCH_N', 'TIEHI', 'TIELO',
] as const);

const CLASS_BY_FUNCTION: Readonly<Record<ResearchFunction, ResearchCellClass>> = Object.freeze({
  INV: 'combinational',
  NAND2: 'combinational',
  BUF: 'combinational',
  TIEHI: 'static-tie',
  TIELO: 'static-tie',
  DFF_RESET: 'sequential',
  DFF_SET: 'sequential',
  LATCH_N: 'transparent-latch',
});

export function researchCellClass(fn: ResearchFunction): ResearchCellClass {
  const kind = CLASS_BY_FUNCTION[fn];
  if (!kind) throw Error('Unsupported research function: ' + String(fn));
  return kind;
}

export interface VerifiedResearchCell {
  function: ResearchFunction;
  kind: ResearchCellClass;
  master: string;
  pins: {
    inputs: string[];
    outputs: string[];
    clocks: string[];
    data: string[];
    enable: string[];
    asyncControl: { pin: string; kind: 'reset' | 'set'; activeLevel: 'low' | 'high' } | null;
  };
  constantLogic: 0 | 1 | null;
  details: Record<string, string>;
}

export interface VerifyResearchCellOptions {
  /**
   * Accept the official multi-output constant anchor (sky130_fd_sc_hd__conb_1).
   * Never set this for a research cell: research static-tie cells must expose
   * exactly one output pin.
   */
  allowSiblingConstantOutputs?: boolean;
}

type LibertyNode = { key: string; args: string[]; value?: string; children?: LibertyNode[] };

const SPECIAL_KEYS = ['is_isolation_cell', 'is_level_shifter', 'is_clock_gating_cell', 'is_retention_cell'];
// Top-level cell groups that the parser may see. Nested timing/power groups are not
// interpreted; only the direct cell children are checked so real Liberty timing
// tables survive intact.
const ALLOWED_GROUPS = new Set([
  'pin', 'pg_pin', 'timing', 'internal_power', 'leakage_power', 'ff', 'latch', 'statetable',
  'test_cell', 'ff_bank', 'latch_bank', 'bus', 'bundle', 'memory', 'mode_definition',
  'operating_conditions',
]);
const BOOLEAN_TOKEN = /[A-Za-z_][A-Za-z0-9_$]*|[!~&*|+^()']/g;

function parseLibertyCell(block: string): LibertyNode {
  const tokens: string[] = [];
  const re = /\s+|\/\*[\s\S]*?\*\/|\/\/[^\n]*|"(?:\\.|[^"\\])*"|[{}():;,]|[^\s{}():;,"/]+/gy;
  let pos = 0;
  while (pos < block.length) {
    re.lastIndex = pos;
    const m = re.exec(block);
    if (!m) throw Error('Unsupported Liberty syntax');
    pos = re.lastIndex;
    const text = m[0];
    if (/^\s/.test(text) || text.startsWith('//') || text.startsWith('/*')) continue;
    tokens.push(text);
  }
  if (!tokens.length) throw Error('Empty Liberty block');
  let i = 0;
  const decode = (v: string | undefined): string => {
    if (v === undefined) throw Error('Missing Liberty token');
    if (v.startsWith('"')) {
      try { return JSON.parse(v) as string; } catch { throw Error('Invalid Liberty string'); }
    }
    return v;
  };
  function decl(): LibertyNode {
    const key = tokens[i++];
    if (!key || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) throw Error('Invalid Liberty key');
    if (tokens[i] === ':') {
      i++;
      const vals: string[] = [];
      while (i < tokens.length && tokens[i] !== ';') {
        const tok = tokens[i]!;
        if (['{', '}', ':'].includes(tok)) throw Error('Invalid attribute');
        vals.push(tok);
        i++;
      }
      if (tokens[i] !== ';') throw Error('Invalid attribute');
      i++;
      if (vals.length !== 1) throw Error('Unsupported attribute');
      return { key, args: [], value: decode(vals[0]) };
    }
    if (tokens[i] !== '(') throw Error('Invalid Liberty declaration');
    i++;
    const args: string[] = [];
    while (i < tokens.length && tokens[i] !== ')') {
      const tok = tokens[i]!;
      if (['{', '}', '(', ';'].includes(tok)) throw Error('Invalid group');
      args.push(tok);
      i++;
    }
    if (tokens[i] !== ')') throw Error('Invalid group');
    i++;
    if (tokens[i] === ';') {
      // Argument-only declaration without children (e.g. `values (...);`); it carries no value.
      i++;
      return { key, args: args.map(a => decode(a)) };
    }
    if (tokens[i] !== '{') throw Error('Invalid Liberty declaration');
    i++;
    const children: LibertyNode[] = [];
    while (tokens[i] !== '}') {
      if (i >= tokens.length) throw Error('Unterminated group');
      children.push(decl());
    }
    i++;
    return { key, args: args.map(a => decode(a)), children };
  }
  const node = decl();
  if (i !== tokens.length || node.key !== 'cell' || node.args.length !== 1 || !node.children) throw Error('Invalid cell');
  return node;
}

function childrenOf(node: LibertyNode): LibertyNode[] {
  if (!node.children) throw Error('Invalid Liberty group');
  return node.children;
}
function attr(node: LibertyNode, key: string): string | undefined {
  const found = childrenOf(node).filter(n => n.key === key && n.value !== undefined);
  if (!found.length) return undefined;
  if (found.length > 1) throw Error('Missing or ambiguous ' + key);
  return found[0]!.value;
}
function requiredAttr(node: LibertyNode, key: string): string {
  const value = attr(node, key);
  if (value === undefined) throw Error('Missing or ambiguous ' + key);
  return value;
}
function nodeName(node: LibertyNode): string {
  if (node.args.length !== 1) throw Error('Invalid Liberty group name');
  return node.args[0]!;
}
function pinNodes(cellChildren: LibertyNode[]): LibertyNode[] {
  const pins = cellChildren.filter(n => n.key === 'pin');
  for (const pin of pins) if (pin.args.length !== 1 || !pin.children) throw Error('Invalid pin inventory');
  const names = pins.map(pinName);
  if (new Set(names).size !== names.length) throw Error('Invalid pin inventory');
  return pins;
}
function pinName(pin: LibertyNode): string { return nodeName(pin); }
type Direction = 'input' | 'output' | 'inout';
function directionOf(pin: LibertyNode): Direction {
  const direction = requiredAttr(pin, 'direction');
  if (direction !== 'input' && direction !== 'output' && direction !== 'inout') throw Error('Unsupported pin direction');
  return direction;
}
function rejectThreeState(pin: LibertyNode): void {
  if (childrenOf(pin).some(n => n.key === 'three_state')) throw Error('Tristate unsupported');
}

// --- Boolean evaluation (kept byte-equivalent with the legacy combinational verifier) ---
function evaluateBoolean(expr: string, inputs: string[], bits: boolean[]): boolean {
  const t = expr.match(BOOLEAN_TOKEN) ?? [];
  if (t.join('') !== expr.replace(/\s/g, '')) throw Error('Unsupported Boolean syntax');
  let i = 0;
  function unary(): boolean {
    if (t[i] === '!' || t[i] === '~') { i++; return !unary(); }
    let value: boolean;
    if (t[i] === '(') { i++; value = or(); if (t[i++] !== ')') throw Error('Unbalanced expression'); }
    else {
      const index = inputs.indexOf(t[i++] ?? '');
      if (index < 0) throw Error('Unknown Boolean pin');
      value = bits[index]!;
    }
    while (t[i] === "'") { i++; value = !value; }
    return value;
  }
  function and(): boolean { let value = unary(); while (t[i] === '&' || t[i] === '*') { i++; const rhs = unary(); value = value && rhs; } return value; }
  function xor(): boolean { let value = and(); while (t[i] === '^') { i++; const rhs = and(); value = value !== rhs; } return value; }
  function or(): boolean { let value = xor(); while (t[i] === '|' || t[i] === '+') { i++; const rhs = xor(); value = value || rhs; } return value; }
  const result = or();
  if (i !== t.length) throw Error('Trailing expression');
  return result;
}

/** Evaluate a zero-input constant expression. Throws unless it is literally 0 or 1. */
function constantExpression(expr: string): 0 | 1 {
  const s = expr.replace(/\s/g, '');
  function fail(): never { throw Error('Static tie function is not constant'); }
  let i = 0;
  function primary(): 0 | 1 {
    let value: 0 | 1;
    const ch = s[i];
    if (ch === '!' || ch === '~') { i++; value = primary() ? 0 : 1; }
    else if (ch === '(') { i++; value = or(); if (s[i++] !== ')') fail(); }
    else if (ch === '0' || ch === '1') { value = ch === '0' ? 0 : 1; i++; }
    else fail();
    while (s[i] === "'") { i++; value = value ? 0 : 1; }
    return value;
  }
  function and(): 0 | 1 { let value = primary(); while (s[i] === '&' || s[i] === '*') { i++; const rhs = primary(); value = value && rhs ? 1 : 0; } return value; }
  function xor(): 0 | 1 { let value = and(); while (s[i] === '^') { i++; const rhs = and(); value = value !== rhs ? 1 : 0; } return value; }
  function or(): 0 | 1 { let value = xor(); while (s[i] === '|' || s[i] === '+') { i++; const rhs = xor(); value = value || rhs ? 1 : 0; } return value; }
  const value = or();
  if (i !== s.length) fail();
  return value;
}

function expressionIdentifiers(expr: string): string[] {
  const tokens = expr.match(BOOLEAN_TOKEN) ?? [];
  if (tokens.join('') !== expr.replace(/\s/g, '')) throw Error('Unsupported Boolean syntax');
  return tokens.filter(token => /^[A-Za-z_]/.test(token));
}

/** A control expression that must be exactly `PIN`, `!PIN`, `~PIN` or a postfix-negated variant. */
function simpleControl(expr: string, what: string): { pin: string; negated: boolean } {
  const s = expr.replace(/\s/g, '');
  let i = 0;
  let negated = false;
  if (s[i] === '!' || s[i] === '~') { negated = true; i++; }
  let name = '';
  while (i < s.length && /[A-Za-z0-9_$]/.test(s[i]!)) { name += s[i]!; i++; }
  if (!/^[A-Za-z_][A-Za-z0-9_$]*$/.test(name)) throw Error('Unsupported Liberty ' + what + ' expression');
  while (s[i] === "'") { i++; negated = !negated; }
  if (i !== s.length) throw Error('Unsupported Liberty ' + what + ' expression');
  return { pin: name, negated };
}
function asyncControl(expr: string): { pin: string; negated: boolean } {
  try { return simpleControl(expr, 'clear/preset'); } catch { throw Error('Liberty clear/preset polarity differs'); }
}
function stateReference(fnExpr: string, args: string[]): boolean {
  const normalized = fnExpr.replace(/\s/g, '');
  return args.some(arg => normalized === arg || normalized === '!' + arg || normalized === '~' + arg || normalized === arg + "'");
}
function staticTiePowerGround(cellChildren: LibertyNode[], inoutPins: LibertyNode[]): { powerPin: string; groundPin: string } {
  const pgPins = cellChildren.filter(n => n.key === 'pg_pin');
  if (pgPins.length) {
    for (const pg of pgPins) if (pg.args.length !== 1 || !pg.children) throw Error('Invalid pg_pin inventory');
    const power = pgPins.filter(pg => attr(pg, 'pg_type') === 'primary_power').map(pinName);
    const ground = pgPins.filter(pg => attr(pg, 'pg_type') === 'primary_ground').map(pinName);
    if (power.length !== 1 || ground.length !== 1) throw Error('Liberty power/ground pins missing or ambiguous');
    return { powerPin: power[0]!, groundPin: ground[0]! };
  }
  if (inoutPins.length !== 2) throw Error('Liberty power/ground pins missing or ambiguous');
  const power = inoutPins.filter(pin => /VDD|VPWR|VCC/i.test(pinName(pin))).map(pinName);
  const ground = inoutPins.filter(pin => /VSS|VGND|GND/i.test(pinName(pin))).map(pinName);
  if (power.length !== 1 || ground.length !== 1) throw Error('Liberty power/ground pins missing or ambiguous');
  return { powerPin: power[0]!, groundPin: ground[0]! };
}

function verifyCombinational(cellChildren: LibertyNode[], fn: ResearchFunction): {
  pins: VerifiedResearchCell['pins']; constantLogic: 0 | 1 | null; details: Record<string, string>;
} {
  if (cellChildren.some(n => ['ff', 'latch', 'statetable'].includes(n.key))) throw Error('Unsupported special/sequential cell');
  const pins = pinNodes(cellChildren);
  const inputs: string[] = [];
  const outputs: LibertyNode[] = [];
  for (const pin of pins) {
    const direction = directionOf(pin);
    if (direction === 'input') inputs.push(pinName(pin));
    else if (direction === 'output') outputs.push(pin);
    else throw Error('Unsupported pin direction');
  }
  if (outputs.length !== 1 || inputs.length !== (fn === 'NAND2' ? 2 : 1)) throw Error('Unexpected function pins');
  const out = outputs[0]!;
  rejectThreeState(out);
  const expression = requiredAttr(out, 'function');
  for (let n = 0; n < (1 << inputs.length); n++) {
    const bits = inputs.map((_, index) => Boolean(n & (1 << index)));
    const expected = fn === 'INV' ? !bits[0] : fn === 'BUF' ? bits[0]! : !(bits[0] && bits[1]);
    if (evaluateBoolean(expression, inputs, bits) !== expected) throw Error('Liberty function differs from requirement');
  }
  return {
    pins: { inputs, outputs: [pinName(out)], clocks: [], data: [], enable: [], asyncControl: null },
    constantLogic: null,
    details: { function: expression },
  };
}

function verifyStaticTie(cellChildren: LibertyNode[], fn: ResearchFunction, options: VerifyResearchCellOptions): {
  pins: VerifiedResearchCell['pins']; constantLogic: 0 | 1 | null; details: Record<string, string>;
} {
  const expected: 0 | 1 = fn === 'TIEHI' ? 1 : 0;
  for (const key of ['ff', 'latch', 'statetable', 'timing']) {
    if (cellChildren.some(n => n.key === key)) throw Error('Static tie cell must not contain ' + key + ' groups');
  }
  const pins = pinNodes(cellChildren);
  const inputs: string[] = [];
  const outputs: LibertyNode[] = [];
  const inoutPins: LibertyNode[] = [];
  for (const pin of pins) {
    const direction = directionOf(pin);
    if (direction === 'input') inputs.push(pinName(pin));
    else if (direction === 'output') outputs.push(pin);
    else inoutPins.push(pin);
  }
  if (inputs.length) throw Error('Static tie cell must not have input pins');
  if (!outputs.length) throw Error('Static tie cell requires exactly one constant output');
  for (const pin of outputs) rejectThreeState(pin);
  const constants = outputs.map(pin => ({ pin: pinName(pin), value: constantExpression(requiredAttr(pin, 'function')) }));
  let outputPin: string;
  if (options.allowSiblingConstantOutputs) {
    // Official anchor: one output with the expected constant, every sibling output a valid constant.
    const matching = constants.filter(entry => entry.value === expected);
    if (matching.length !== 1) throw Error('Static tie function is not constant ' + expected);
    outputPin = matching[0]!.pin;
  } else {
    if (outputs.length !== 1) throw Error('Static tie cell requires exactly one constant output');
    if (constants[0]!.value !== expected) throw Error('Static tie function is not constant ' + expected);
    outputPin = constants[0]!.pin;
  }
  const { powerPin, groundPin } = staticTiePowerGround(cellChildren, inoutPins);
  return {
    pins: { inputs: [], outputs: outputs.map(pinName), clocks: [], data: [], enable: [], asyncControl: null },
    constantLogic: expected,
    details: { function: constants.find(entry => entry.pin === outputPin)!.value === 1 ? '1' : '0', outputPin, constant: String(expected), powerPin, groundPin },
  };
}

function verifySequential(cellChildren: LibertyNode[], fn: ResearchFunction): {
  pins: VerifiedResearchCell['pins']; constantLogic: 0 | 1 | null; details: Record<string, string>;
} {
  for (const key of ['latch', 'statetable']) {
    if (cellChildren.some(n => n.key === key)) throw Error('Sequential cell must not contain ' + key + ' groups');
  }
  const ffs = cellChildren.filter(n => n.key === 'ff');
  if (ffs.length !== 1) throw Error('Sequential cell requires exactly one ff group');
  const ff = ffs[0]!;
  const ffChildren = childrenOf(ff);
  for (const child of ffChildren) {
    if (!['clocked_on', 'next_state', 'clear', 'preset'].includes(child.key)) throw Error('Unsupported FF attribute: ' + child.key);
  }
  if (!ff.args.length) throw Error('Liberty FF state missing');
  const clockedOn = requiredAttr(ff, 'clocked_on');
  const nextState = requiredAttr(ff, 'next_state');
  const clear = attr(ff, 'clear');
  const preset = attr(ff, 'preset');
  let controlExpression: string;
  if (fn === 'DFF_RESET') {
    if (clear === undefined) throw Error('DFF_RESET requires clear');
    if (preset !== undefined) throw Error('DFF_RESET must not have preset');
    controlExpression = clear;
  } else {
    if (preset === undefined) throw Error('DFF_SET requires preset');
    if (clear !== undefined) throw Error('DFF_SET must not have clear');
    controlExpression = preset;
  }
  const pins = pinNodes(cellChildren);
  const inputs: string[] = [];
  const outputs: LibertyNode[] = [];
  for (const pin of pins) {
    const direction = directionOf(pin);
    if (direction === 'input') inputs.push(pinName(pin));
    else if (direction === 'output') outputs.push(pin);
    else throw Error('Unsupported pin direction');
  }
  if (outputs.length !== 1) throw Error('Sequential cell requires exactly one output pin');
  const out = outputs[0]!;
  rejectThreeState(out);
  const outFunction = requiredAttr(out, 'function');
  if (!stateReference(outFunction, ff.args)) throw Error('Liberty output does not reference FF state');
  const clock = simpleControl(clockedOn, 'clocked_on');
  if (!inputs.includes(clock.pin)) throw Error('Liberty clock pin differs');
  const dataPins = [...new Set(expressionIdentifiers(nextState))];
  if (dataPins.length !== 1 || !inputs.includes(dataPins[0]!)) throw Error('Liberty data pin differs');
  const dataPin = dataPins[0]!;
  if (dataPin === clock.pin) throw Error('Liberty clock and data pins coincide');
  const asyncPin = asyncControl(controlExpression);
  if (!inputs.includes(asyncPin.pin)) throw Error('Liberty async control pin differs');
  if (asyncPin.pin === clock.pin || asyncPin.pin === dataPin) throw Error('Liberty async control pin conflicts');
  const activeLevel: 'low' | 'high' = asyncPin.negated ? 'low' : 'high';
  return {
    pins: {
      inputs,
      outputs: [pinName(out)],
      clocks: [clock.pin],
      data: [dataPin],
      enable: [],
      asyncControl: { pin: asyncPin.pin, kind: fn === 'DFF_RESET' ? 'reset' : 'set', activeLevel },
    },
    constantLogic: null,
    details: {
      state: ff.args[0]!,
      clockedOn,
      nextState,
      outputPin: pinName(out),
      clockEdge: clock.negated ? 'falling' : 'rising',
      activeLevel,
      ...(fn === 'DFF_RESET' ? { clear: controlExpression } : { preset: controlExpression }),
    },
  };
}

export function dffInternalPowerGroupCount(master:string, block:string):number {
  const cell = parseLibertyCell(block);
  if (nodeName(cell)!==master || !childrenOf(cell).some(node=>node.key==='ff')) {
    throw Error('Expected selected DFF cell');
  }
  return pinNodes(childrenOf(cell)).reduce((total,pin)=>
    total+childrenOf(pin).filter(node=>node.key==='internal_power').length,0);
}

/** Structural check of M02 reset/set FF timing groups in the published Liberty. */
export function auditResearchDffTiming(master: string, block: string) {
  try {
    const nodes = childrenOf(parseLibertyCell(block));
    const ff = nodes.find(node => node.key === 'ff');
    if (!ff) return [];
    const kind = attr(ff, 'clear') === undefined ? 'DFF_SET' : 'DFF_RESET';
    const { pins, details } = verifySequential(nodes, kind);
    const direction = details.clockEdge;
    const expected = [
      { name: pins.outputs[0], type: direction + '_edge', tables: ['cell_rise', 'cell_fall', 'rise_transition', 'fall_transition'] },
      { name: pins.data[0], type: 'setup_' + direction, tables: ['rise_constraint', 'fall_constraint'] },
      { name: pins.data[0], type: 'hold_' + direction, tables: ['rise_constraint', 'fall_constraint'] },
    ];
    const pinList = pinNodes(nodes);
    const issues: string[] = [];
    if (nodes.some(node => node.key === 'timing')) issues.push('Timing group declared outside a pin.');
    for (const item of expected) {
      const pin = pinList.find(node => pinName(node) === item.name)!;
      const arcs = childrenOf(pin).filter(node => node.key === 'timing' &&
        attr(node, 'timing_type') === item.type && attr(node, 'related_pin') === pins.clocks[0]);
      const missing = item.tables.filter(table => !arcs.some(arc => childrenOf(arc).some(node =>
        node.key === table && node.children?.some(value => value.key === 'values' && value.args.length > 0))));
      if (missing.length) issues.push(`${item.name} lacks ${item.type} tables from ${pins.clocks[0]}: ${missing.join(', ')}.`);
    }
    return issues.map(message => ({master, message}));
  } catch {
    return [{master, message: 'Unable to inspect the timing groups for this cell.'}];
  }
}

function verifyTransparentLatch(cellChildren: LibertyNode[]): {
  pins: VerifiedResearchCell['pins']; constantLogic: 0 | 1 | null; details: Record<string, string>;
} {
  for (const key of ['ff', 'statetable']) {
    if (cellChildren.some(n => n.key === key)) throw Error('Latch cell must not contain ' + key + ' groups');
  }
  const latches = cellChildren.filter(n => n.key === 'latch');
  if (latches.length !== 1) throw Error('Transparent-latch cell requires exactly one latch group');
  const latch = latches[0]!;
  const latchChildren = childrenOf(latch);
  for (const child of latchChildren) {
    if (!['data_in', 'enable'].includes(child.key)) throw Error('Unsupported latch attribute: ' + child.key);
  }
  if (!latch.args.length) throw Error('Liberty latch state missing');
  const dataIn = requiredAttr(latch, 'data_in');
  const enableExpression = requiredAttr(latch, 'enable');
  const pins = pinNodes(cellChildren);
  const inputs: string[] = [];
  const outputs: LibertyNode[] = [];
  for (const pin of pins) {
    const direction = directionOf(pin);
    if (direction === 'input') inputs.push(pinName(pin));
    else if (direction === 'output') outputs.push(pin);
    else throw Error('Unsupported pin direction');
  }
  if (outputs.length !== 1) throw Error('Transparent-latch cell requires exactly one output pin');
  const out = outputs[0]!;
  rejectThreeState(out);
  const outFunction = requiredAttr(out, 'function');
  if (!stateReference(outFunction, latch.args)) throw Error('Liberty output does not reference latch state');
  const dataPins = [...new Set(expressionIdentifiers(dataIn))];
  if (dataPins.length !== 1 || !inputs.includes(dataPins[0]!)) throw Error('Liberty data pin differs');
  const dataPin = dataPins[0]!;
  let enable: { pin: string; negated: boolean };
  try { enable = simpleControl(enableExpression, 'enable'); } catch { throw Error('Liberty enable polarity differs'); }
  if (!inputs.includes(enable.pin)) throw Error('Liberty enable pin differs');
  if (enable.pin === dataPin) throw Error('Liberty enable and data pins coincide');
  if (!enable.negated) throw Error('LATCH_N requires an active-low enable');
  return {
    pins: {
      inputs,
      outputs: [pinName(out)],
      clocks: [],
      data: [dataPin],
      enable: [enable.pin],
      asyncControl: null,
    },
    constantLogic: null,
    details: {
      state: latch.args[0]!,
      dataIn,
      enable: enableExpression,
      enablePolarity: 'low',
      outputPin: pinName(out),
    },
  };
}

/**
 * Verify one Liberty cell block against a research function and class semantics.
 * Throws `Error` with a specific message when the block does not implement the
 * required function/class, or when the declaration is ambiguous.
 */
export function verifyResearchCell(
  block: string,
  master: string,
  fn: ResearchFunction,
  options: VerifyResearchCellOptions = {},
): VerifiedResearchCell {
  const cell = parseLibertyCell(block);
  const cellName = cell.args[0]!;
  if (cellName !== master) throw Error('Cell identity differs');
  const cellChildren = childrenOf(cell);
  for (const key of SPECIAL_KEYS) {
    if (cellChildren.some(n => n.key === key)) throw Error('Unsupported special/sequential cell');
  }
  for (const node of cellChildren) {
    if (node.children && !ALLOWED_GROUPS.has(node.key)) throw Error('Unsupported Liberty group: ' + node.key);
  }
  const kind = researchCellClass(fn);
  let verified: { pins: VerifiedResearchCell['pins']; constantLogic: 0 | 1 | null; details: Record<string, string> };
  if (kind === 'combinational') verified = verifyCombinational(cellChildren, fn);
  else if (kind === 'static-tie') verified = verifyStaticTie(cellChildren, fn, options);
  else if (kind === 'sequential') verified = verifySequential(cellChildren, fn);
  else verified = verifyTransparentLatch(cellChildren);
  return { function: fn, kind, master, pins: verified.pins, constantLogic: verified.constantLogic, details: verified.details };
}
