import { describe, expect, test, vi } from 'vitest';
import { buildAcgNativePlan } from '../../server/modules/acgCellgen/nativePlan.ts';

const identity = {
  profile: 'sky130-legacy', cellName: 'sky130_inverter',
  variables: { cell_height_tracks: 9, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: 'fold', vth0Scale: 1 },
  controls: { cell_height_tracks: 'unavailable', pin_access_count: 'unavailable', pin_offset_phase: 'unavailable', tx_arrangement: 'unavailable', vth0Scale: 'unavailable' },
  imageDigest: '0'.repeat(64), nativeProfileSha256: '1'.repeat(64), sourceHashes: { netlist: 'c'.repeat(64), generationConfig: 'd'.repeat(64) },
} as never;
const tool = (toolId: string, executablePath: string, timeoutSeconds = 1800) => ({
  id: toolId, toolId, moduleId: 'acg-cellgen', revision: 1, enabled: true, rootPath: null, executablePath, interpreterPath: null,
  entryPoint: null, workingDirectory: null, timeoutSeconds, maxConcurrency: 1, environmentNames: [], versionProbeArgv: [],
  adapterId: 'native', adapterVersion: '1', capturedAt: new Date().toISOString(),
});
const tools = [tool('acg-cellgen-podman', '/usr/bin/podman'), tool('acg-model-python', '/usr/bin/python3'), tool('acg-lef-podman', '/usr/bin/podman'), tool('acg-pv-podman', '/usr/bin/podman')];
const bindings = {
  imageId: 'a'.repeat(64), imageDigest: identity.imageDigest, containerStorage: { graphRoot: '/tmp/g', runRoot: '/tmp/r', xdgRuntimeDir: '/tmp/x' },
  nativeProfileSha256: identity.nativeProfileSha256, referenceScale: 1, substrate: 'VSS',
  lefWriterPath: '/p/lef_writer.py', modelVariantScriptPath: '/p/mv.py', pvScriptPath: '/p/pv.py', pexScriptPath: '/p/pex.py', charBridgeScriptPath: '/p/char_bridge.py',
  drcDeckPath: '/p/drc', feolDeckPath: '/p/feol', lvsDeckPath: '/p/lvs', klayoutPath: '/usr/bin/klayout',
  pdkRoot: '/pdk', pdkInventory: { path: '/pdk/inv.json', sha256: 'e'.repeat(64) },
} as never;

describe('autocell container memory safety limits', () => {
  test.each(['generate', 'lef', 'pv'] as const)('%s podman step enforces cgroup memory/pids limits', (stage) => {
    const plan = buildAcgNativePlan(stage, identity, '/tmp/ws', tools as never, bindings as never, stage === 'pv' ? 'sky130_inverter' : undefined);
    const argv = plan.steps[0]!.process!.argv;
    const memory = argv.indexOf('--memory');
    expect(memory).toBeGreaterThanOrEqual(0);
    expect(argv[memory + 1]).toBe('16g');
    expect(argv).toContain('--memory-swap');
    expect(argv[argv.indexOf('--memory-swap') + 1]).toBe('16g');
    expect(argv[argv.indexOf('--pids-limit') + 1]).toBe('512');
    expect(argv).not.toContain('--cgroups=disabled');
  });
});

test.each(['generate', 'lef', 'pv'] as const)('bounded M02 %s uses the shared Podman parent', (stage) => {
  vi.stubEnv('M02_CAMPAIGN_SLICE', 'm02campaign.slice');
  try {
    const plan = buildAcgNativePlan(stage, identity, '/tmp/ws', tools as never, bindings as never, stage === 'pv' ? 'sky130_inverter' : undefined);
    const argv = plan.steps[0]!.process!.argv;
    expect(argv[argv.indexOf('run') + 1]).toBe('--cgroup-parent=m02campaign.slice');
    expect(argv).not.toContain('--cgroups=disabled');
  } finally {
    vi.unstubAllEnvs();
  }
});
