import { describe, expect, test } from 'vitest';
import { buildAcgNativePlan } from '../../server/modules/acgCellgen/nativePlan.ts';

const identity = {
  profile: 'sky130-legacy', cellName: 'research_hierarchical_latch',
  variables: { cell_height_tracks: 9, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: 'fold', vth0Scale: 1 },
  controls: { cell_height_tracks: 'unavailable', pin_access_count: 'unavailable', pin_offset_phase: 'unavailable', tx_arrangement: 'unavailable', vth0Scale: 'unavailable' },
  imageDigest: '0'.repeat(64), nativeProfileSha256: '1'.repeat(64), sourceHashes: { netlist: 'c'.repeat(64), generationConfig: 'd'.repeat(64) },
} as never;
const tool = (toolId: string, executablePath: string, timeoutSeconds = 1800) => ({
  id: toolId, toolId, moduleId: 'acg-char-bridge', revision: 1, enabled: true, rootPath: null, executablePath, interpreterPath: null,
  entryPoint: null, workingDirectory: null, timeoutSeconds, maxConcurrency: 1, environmentNames: [], versionProbeArgv: [],
  adapterId: 'native', adapterVersion: '1', capturedAt: new Date().toISOString(),
});
const tools = [tool('acg-pex-python', '/usr/bin/python3'), tool('acg-char-python', '/usr/bin/python3')];
const bindings = {
  imageId: 'a'.repeat(64), imageDigest: identity.imageDigest, containerStorage: { graphRoot: '/tmp/g', runRoot: '/tmp/r', xdgRuntimeDir: '/tmp/x' },
  nativeProfileSha256: identity.nativeProfileSha256, referenceScale: 1, substrate: 'VSS',
  lefWriterPath: '/p/lef_writer.py', modelVariantScriptPath: '/p/mv.py', pvScriptPath: '/p/pv.py', pexScriptPath: '/p/pex.py', charBridgeScriptPath: '/p/char_bridge.py',
  drcDeckPath: '/p/drc', feolDeckPath: '/p/feol', lvsDeckPath: '/p/lvs', klayoutPath: '/usr/bin/klayout',
  staticChar: undefined, latchProducer: { path: '/p/latch_producer.py', sha256: 'b'.repeat(64) },
};

describe('transparent-latch characterization plan', () => {
  test('plans a single declared-latch producer step on the char interpreter', () => {
    const plan = buildAcgNativePlan('char-bridge', identity, '/tmp/ws', tools as never, bindings as never, undefined, 'transparent-latch');
    expect(plan.steps.map((step) => step.id)).toEqual(['char-bridge']);
    const step = plan.steps[0]!;
    expect(step.process!.toolConfigurationId).toBe('acg-char-python');
    expect(step.process!.argv.slice(0, 6)).toEqual(['/p/latch_producer.py', '--input', 'work/char-request.json', '--output', 'output/acg-char-bridge']);
    expect(step.process!.expectedOutputs).toContain('output/acg-char-bridge/manifest.json');
    expect(step.process!.timeoutSeconds).toBe(1800);
  });

  test('fails closed when the declared latch producer is not bound', () => {
    expect(() => buildAcgNativePlan('char-bridge', identity, '/tmp/ws', tools as never, { ...bindings, latchProducer: undefined } as never, undefined, 'transparent-latch')).toThrow(/Transparent latch characterization binding/);
  });
});
