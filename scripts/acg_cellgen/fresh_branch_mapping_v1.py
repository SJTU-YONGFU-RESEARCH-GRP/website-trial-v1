"""Fresh, current-run paired RTL mapping preparation.

No historical netlist/ODB input, staged coordinator registration or admission.
Preparation never launches EDA. Execution requires an exact owner lease and
bounded singleton allocation. Tiny evidence does not admit a production run.
"""
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow
from support_role_resolver import lef_blocks, lib_groups

SCHEMA = 'acg.fresh-branch-mapping.v1'
POLICY = {
    'schemaVersion': SCHEMA,
    'kernel': 'locked ORFS synth_canonicalize.tcl and synth.tcl',
    'target': '1_2_yosys.v only; no OpenROAD synth/finish target',
    'clock': 'one literal create_clock on one get_ports source; ns -> ps',
    'abcDriverRole': 'smallest-area eligible noninverting single-input buffer',
    'driverStrength': 'minimum Liberty area, then lexicographic master/pin',
    'abcLoadFf': 5.0,
    'abcLoadScope': 'common synthesis exploration load; not 40 fF repair ceiling',
    'latch': 'selected-library simple D latch; both polarities if available; no fallback',
    'synthesis': 'flattened; no retiming; no arithmetic swap; no borrowed checkpoint',
    'clockGate': 'common CLKGATE_MAP_FILE disabled; source negative-level latch plus AND mapped to each selected library, no HD-only clock-gate fallback',
    'sdcScope': 'ABC target period only; full I/O/exception restoration is a later stage',
    'eligibility': 'diagnostic only; no logical-equivalence or whole-flow claim',
}
BOUNDS = dict(nativeSecondsPerCall=[300, 300], cleanupSecondsPerCall=3,
              serialCalls=2, wallSeconds=900, threads=1, noRetry=True)
TINY_BOUNDS = dict(nativeSecondsPerCall=[60, 60], cleanupSecondsPerCall=3,
                   serialCalls=2, wallSeconds=180, threads=1, noRetry=True)
TINY_RTL = '''module fresh_mapping_tiny(input clk_i, rst_ni, gate_ni, d_i,
 output reg q_o, output reg l_o, output hi_o, lo_o);
 always @(posedge clk_i or negedge rst_ni)
   if (!rst_ni) q_o <= 1'b0; else q_o <= d_i ^ l_o;
 always @* if (!gate_ni) l_o = d_i;
 assign hi_o = 1'b1;
 assign lo_o = 1'b0;
endmodule
'''
NAME = r'[A-Za-z_][A-Za-z0-9_$]*'
TOOL_KEYS = {'schemaVersion', 'flowRoot', 'flowInventory', 'make', 'yosys',
             'abc', 'python', 'openroad', 'runtimeRefs', 'abcLoadSource'}
REQUIRED_FLOW = ('Makefile', 'settings.mk', 'scripts/synth.tcl',
                 'scripts/synth_canonicalize.tcl', 'scripts/synth_preamble.tcl',
                 'scripts/synth.sh', 'scripts/variables.yaml',
                 'platforms/sky130hd/config.mk')


def digest(value):
    return proof.digest(value)


def ref(path):
    return proof.reference(path)


def checked(value):
    return proof.checked(value)


def read(value):
    return proof.read(value)


def write_new(path, value):
    return flow.write_new(path, value)


def ident(value):
    if not isinstance(value, str) or not re.fullmatch(NAME, value):
        raise ValueError('unsupported identifier')
    return value


def safe_path(path):
    p = Path(path)
    if not p.is_absolute() or p.resolve() != p or not re.fullmatch(r'[-A-Za-z0-9_./]+', str(p)):
        raise ValueError('canonical shell/Tcl-safe absolute path required')
    return p


def clock_policy(text):
    """Deliberately accept a small, explicit SDC subset for period extraction.

    Other simple SDC commands are retained by hash but NOT claimed applied here.
    Dynamic Tcl, clock generation, multiple clocks and non-ns units are rejected.
    """
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if ';' in line or '\\' in line or '$' in line or '{*}' in line:
            raise ValueError('dynamic/multicommand SDC is unsupported')
        if re.match(r'(?:source|eval|uplevel|proc|if|foreach|for|while|set)\b', line):
            raise ValueError('dynamic SDC clock context unsupported')
        if re.match(r'(?:create_generated_clock|set_units|set_cmd_units)\b', line):
            raise ValueError('generated clock or SDC unit override unsupported')
        lines.append(line)
    clocks = [s for s in lines if re.search(r'\bcreate_clock\b', s)]
    # The locked Ibex SDC places the port collection before the options.
    clocks = [re.sub(r'^(create_clock)\s+(\[get_ports\s+(?:\{'+NAME+r'\}|'+NAME+r')\])\s+(.+)$',
                     r'\1 \3 \2', line) for line in clocks]
    if len(clocks) != 1:
        raise ValueError('exactly one explicit target clock required')
    match = re.fullmatch(
        r'create_clock\s+-name\s+('+NAME+r')\s+-period\s+([0-9]+(?:\.[0-9]+)?)'
        r'(?:\s+-waveform\s+\{([0-9.]+)\s+([0-9.]+)\})?'
        r'\s+\[get_ports\s+(?:\{('+NAME+r')\}|('+NAME+r'))\]', clocks[0])
    if not match:
        raise ValueError('unsupported explicit target clock syntax')
    name, period, rise, fall, braced, bare = match.groups()
    period = float(period)
    if not math.isfinite(period) or period <= 0:
        raise ValueError('positive finite clock period required')
    waveform = [0.0, period/2] if rise is None else [float(rise), float(fall)]
    if not all(math.isfinite(x) for x in waveform) or not 0 <= waveform[0] < waveform[1] < period:
        raise ValueError('invalid target clock waveform')
    return dict(name=name, source=braced or bare, periodNs=period,
                periodPs=period*1000, waveformNs=waveform, sdcTimeUnit='ns',
                fullSdcApplied=False)


def attr(body, name):
    # Attribute grammar accepts compact Liberty as well as pretty-printed files.
    matches = re.findall(r'(?<![A-Za-z0-9_])'+re.escape(name)+
                         r'\s*:\s*(?:"([^"]*)"|([^;"]+))\s*;', body)
    if len(matches) != 1:
        raise ValueError('expected one Liberty attribute: '+name)
    return (matches[0][0] or matches[0][1]).strip()


def direct_groups(body, kind):
    """Only immediate group children; ignore HD test_cell/internal pin copies."""
    mask = re.sub(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*',
                  lambda m: ' '*len(m.group()), body)
    depth, levels = 0, []
    for char in mask:
        levels.append(depth)
        depth += (char == '{')-(char == '}')
        if depth < 0:
            raise ValueError('unbalanced Liberty body')
    if depth:
        raise ValueError('unbalanced Liberty body')
    result = {}
    pattern = r'(?<![A-Za-z0-9_])'+kind+r'\s*\(\s*"?('+NAME+r')"?\s*\)\s*\{'
    for match in re.finditer(pattern, body):
        if levels[match.start()] != 0:
            continue
        opening = match.end()-1
        closing = opening+1
        while closing < len(mask) and not (mask[closing] == '}' and levels[closing] == 1):
            closing += 1
        name = match.group(1)
        if closing == len(mask) or name in result:
            raise ValueError('duplicate/incomplete direct Liberty group')
        result[name] = body[opening+1:closing]
    return result


def function(body):
    value = attr(body, 'function').strip()
    while value.startswith('(') and value.endswith(')'):
        value = value[1:-1].strip()
    return value


def interface(liberty, lef):
    """Derive output master whitelist and a shared semantic driver policy."""
    cells = lib_groups(liberty, 'cell')
    macros = lef_blocks(lef, 'MACRO')
    if not cells or len(re.findall(r'\bcell\s*\(', liberty)) != len(cells):
        raise ValueError('missing/duplicate/unsupported Liberty cell declarations')
    masters, drivers, latches, ties, excluded = {}, [], {}, {'0': [], '1': []}, {}
    for name, body in cells.items():
        ident(name)
        if name not in macros:
            raise ValueError('selected Liberty master missing selected LEF: '+name)
        pins = direct_groups(body, 'pin')
        pins = {p: b for p, b in pins.items() if attr(b, 'direction').lower() != 'internal'}
        lpins = lef_blocks(macros[name], 'PIN')
        if not pins:
            excluded[name] = 'physical support; no Liberty signal pins'
            continue
        directions = {}
        for pin, pbody in pins.items():
            ident(pin)
            direction = attr(pbody, 'direction').lower()
            if direction not in ('input', 'output', 'inout') or pin not in lpins:
                raise ValueError('selected signal interface mismatch')
            ld = re.findall(r'(?im)^\s*DIRECTION\s+(\w+)\s*;', lpins[pin])
            if len(ld) != 1 or ld[0].lower() != direction:
                raise ValueError('selected LEF direction mismatch')
            directions[pin] = direction
        for pin, pbody in lpins.items():
            if pin not in pins and not re.search(r'(?im)^\s*USE\s+(POWER|GROUND)\s*;', pbody):
                raise ValueError('undeclared selected LEF signal pin')
        try:
            area = float(attr(body, 'area'))
        except (TypeError, ValueError):
            raise ValueError('finite positive library area required')
        if not math.isfinite(area) or area <= 0:
            raise ValueError('finite positive library area required')
        eligible = not re.search(r'\bdont_use\s*:\s*true\s*;', body, re.I)
        if not eligible:
            excluded[name] = 'selected Liberty dont_use'
            continue
        masters[name] = directions
        inputs = sorted(p for p, d in directions.items() if d == 'input')
        outputs = sorted(p for p, d in directions.items() if d == 'output')
        seq = re.search(r'\b(?:ff|latch|ff_bank|latch_bank)\s*\(', body)
        if any(not re.search(r'\bfunction\s*:', pins[p]) for p in outputs):
            excluded[name] = 'unsupported output without explicit function'
            masters.pop(name)
            continue
        if eligible and not seq and len(inputs) == len(outputs) == 1:
            if function(pins[outputs[0]]) == inputs[0]:
                drivers.append((area, name, inputs[0], outputs[0]))
        if not seq and not inputs:
            for pin in outputs:
                val = function(pins[pin])
                if val in ties:
                    ties[val].append((area, name, pin))
        if eligible and re.search(r'\blatch\s*\(', body):
            from generic_latch_map import _latch
            try:
                state, spec = _latch(body)
            except ValueError:
                excluded[name] = 'unsupported selected latch semantics'
                masters.pop(name)
                continue
            data = spec['data_in']
            enable = spec['enable']
            polarity = 'N' if enable.startswith('!') else 'P'
            gate = enable[1:] if polarity == 'N' else enable
            if (set(inputs) != {data, gate} or len(outputs) != 1
                    or attr(pins[outputs[0]], 'function') != state):
                excluded[name] = 'unsupported selected latch interface'
                masters.pop(name)
                continue
            candidate = (area, name, data, gate, outputs[0])
            if polarity not in latches or candidate < latches[polarity]:
                latches[polarity] = candidate
    if not drivers:
        raise ValueError('no eligible same-role ABC buffer driver')
    if not latches:
        raise ValueError('selected library lacks supported latch mapping')
    if any(not v for v in ties.values()):
        raise ValueError('selected library lacks actual constant output roles')
    area, master, pin, output = min(drivers)
    return dict(masters=masters, excluded=excluded,
        ties={v: dict(master=min(items)[1], output=min(items)[2]) for v, items in ties.items()},
        driver=dict(master=master, input=pin, output=output,
        areaUm2=area, role=POLICY['abcDriverRole'], strengthPolicy=POLICY['driverStrength']),
        latches={p: dict(master=v[1], data=v[2], enable=v[3], output=v[4])
                 for p, v in sorted(latches.items())})


def latch_map(spec):
    """Module names match the locked ORFS get_dfflegalize_args parser.

    Native acceptance is intentionally held until the tiny installed test proves
    this actual Yosys/ORFS map path; host rendering is not API validation.
    """
    lines = []
    for polarity, item in spec['latches'].items():
        lines.append('module $_DLATCH_'+polarity+'_ (input E, input D, output Q);\n'
                     '  '+item['master']+' _TECHMAP_REPLACE_ (.'+item['data']+
                     '(D), .'+item['enable']+'(E), .'+item['output']+'(Q));\nendmodule')
    return '\n'.join(lines)+'\n'


def toolchain(tool_ref):
    value = read(tool_ref)
    version = value.get('schemaVersion')
    expected = TOOL_KEYS if version == 'acg.fresh-mapping-toolchain.v1' else TOOL_KEYS|{'frontend'}
    if version not in ('acg.fresh-mapping-toolchain.v1','acg.fresh-mapping-toolchain.v2') or set(value) != expected:
        raise ValueError('explicit fresh mapping toolchain manifest required')
    root = safe_path(value['flowRoot'])
    inv = value['flowInventory']
    if not isinstance(inv, dict) or not set(REQUIRED_FLOW) <= set(inv):
        raise ValueError('incomplete locked synthesis kernel closure')
    for name, sha in inv.items():
        relative = Path(name)
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError('unsafe flow inventory entry')
        checked(dict(path=str(root/relative), sha256=sha))
    for key in ('make', 'yosys', 'abc', 'python', 'openroad'):
        safe_path(checked(value[key]))
    if not isinstance(value['runtimeRefs'], list) or not value['runtimeRefs']:
        raise ValueError('observed executable/runtime closure required')
    for item in value['runtimeRefs']:
        checked(item)
    source = checked(value['abcLoadSource'])
    if source != root/'platforms/sky130hd/config.mk' or not re.search(
            r'(?m)^export ABC_LOAD_IN_FF\s*=\s*5\s*$', source.read_text()):
        raise ValueError('5 fF synthesis-load source differs')
    return value


def frontend_policy(common, tools):
    """Common source-bound frontend, no inherited options or branch overrides."""
    if 'frontend' not in tools:
        if common['top'] == 'ibex_core':
            raise ValueError('Ibex requires explicit source-bound slang frontend')
        return dict(frontend='', includeDirectories=[], defines=[], sourceManifest=None)
    descriptor = read(tools['frontend'])
    if (set(descriptor) != {'schemaVersion','frontend','sourceManifest','preambleSource','defines'}
        or descriptor['schemaVersion'] != 'acg.fresh-synthesis-frontend.v1'
        or descriptor['frontend'] != 'slang' or descriptor['defines'] != ['SYNTHESIS']):
        raise ValueError('unsupported explicit common synthesis frontend')
    manifest = read(descriptor['sourceManifest'])
    if (manifest.get('schemaVersion') != 'acg.ibex-source-candidate.v1'
        or manifest.get('sourceConfigFrontend') != 'slang'
        or manifest.get('top') != common['top'] or manifest.get('rtl') != common['rtl']):
        raise ValueError('ordered source manifest/top differs from current locked RTL')
    config_path = checked(manifest['sourceConfig'])
    if config_path != Path(tools['flowRoot'])/'designs/sky130hd/ibex/config.mk':
        raise ValueError('frontend config outside pinned synthesis kernel')
    config = config_path.read_text()
    required = [
        r'(?m)^export SYNTH_HDL_FRONTEND\s*=\s*slang\s*$',
        r'(?m)^export DESIGN_NAME\s*=\s*ibex_core\s*$',
        r'\$\(sort \$\(wildcard \$\(DESIGN_HOME\)/src/ibex_sv/\*\.sv\)\)',
        r'\$\(DESIGN_HOME\)/src/ibex_sv/syn/rtl/prim_clock_gating\.v',
        r'\$\(DESIGN_HOME\)/src/ibex_sv/vendor/lowrisc_ip/prim/rtl/']
    if not all(re.search(pattern, config) for pattern in required):
        raise ValueError('pinned Ibex frontend/source/include policy differs')
    rtl = [safe_path(checked(item)) for item in manifest['rtl']]
    if (len(rtl) != 21 or rtl[:-1] != sorted(rtl[0].parent.glob('*.sv'))
        or any(p.suffix != '.sv' or p.parent != rtl[0].parent for p in rtl[:-1])
        or rtl[-1] != rtl[0].parent/'syn/rtl/prim_clock_gating.v'):
        raise ValueError('exact config-derived 20 sorted SV plus clock-gate source order required')
    include = safe_path(manifest['includeDirectory'])
    if include != rtl[0].parent/'vendor/lowrisc_ip/prim/rtl':
        raise ValueError('pinned Ibex include directory differs')
    included = [safe_path(checked(item)) for item in manifest['includeFiles']]
    actual = sorted(include.iterdir())
    if (not included or sorted(included) != actual or len(set(included)) != len(included)
        or any(p.parent != include or not p.is_file() or p.is_symlink() for p in actual)):
        raise ValueError('exact include directory closure differs')
    preamble = checked(descriptor['preambleSource'])
    if (preamble != Path(tools['flowRoot'])/'scripts/synth_preamble.tcl'
        or descriptor['preambleSource']['sha256'] != tools['flowInventory']['scripts/synth_preamble.tcl']):
        raise ValueError('frontend preamble outside locked kernel')
    text = preamble.read_text()
    if ('-D SYNTHESIS --keep-hierarchy --compat=vcs --ignore-assertions --top' not in text
        or 'yosys read_slang {*}$slang_args' not in text):
        raise ValueError('pinned built-in slang invocation/define policy differs')
    return dict(frontend='slang', includeDirectories=[str(include)], defines=['SYNTHESIS'],
        sourceManifest=descriptor['sourceManifest'], descriptor=tools['frontend'],
        preambleSource=descriptor['preambleSource'],
        argumentPolicy=['-D','SYNTHESIS','--keep-hierarchy','--compat=vcs','--ignore-assertions','--top'],
        preprocessingScope='Exact pinned source path; actual elaboration still required; no equivalence claim')


def context(intent_ref):
    intent = read(intent_ref)
    run, recipe, root = flow.context(intent['run'])
    expected = flow.identity(intent['run'], 'rtl-map', None)
    if any(intent.get(k) != v for k, v in expected.items()):
        raise ValueError('current run/recipe/rtl-map intent differs')
    folder = flow.stage_path(root, 'rtl-map')
    if checked(intent_ref) != folder/'stage-input.json':
        raise ValueError('mapping intent outside current-run stage')
    # Immutable identity-only input avoids a hash cycle with final coordinator intent.
    if set(intent) != set(expected):
        raise ValueError('exact fresh bootstrap stage input required')
    return intent, run, recipe, folder


def execution_profile(common):
    if common['top'] != 'fresh_mapping_tiny':
        return 'paired-rtl-map', BOUNDS
    if len(common['rtl']) != 1 or checked(common['rtl'][0]).read_text() != TINY_RTL:
        raise ValueError('tiny profile requires the exact adapter-owned RTL')
    return 'tiny-kernel-map', TINY_BOUNDS


@proof.stage_verifier('rtl-map')
def derived(intent_ref):
    intent, run, recipe, folder = context(intent_ref)
    common = recipe['common']
    tools = toolchain(common['toolchain'])
    ident(common['top'])
    for item in common['rtl']:
        safe_path(checked(item))
    clock = clock_policy(checked(common['sdc']).read_text())
    frontend = frontend_policy(common, tools)
    profile, bounds = execution_profile(common)
    branches = {}
    for name in proof.BRANCHES:
        b = recipe['branches'][name]
        spec = interface(checked(b['liberty']).read_text(), checked(b['lef']).read_text())
        branches[name] = dict(library=b['liberty'], lef=b['lef'], interface=spec)
    return dict(schemaVersion=SCHEMA, intent=intent_ref, run=intent['run'],
        runId=run['runId'], recipe=run['recipe'], commonLockSha256=run['commonLockSha256'],
        policy=POLICY, policyDigest=digest(POLICY), bounds=bounds, executionProfile=profile,
        common=common, toolchain=tools, frontend=frontend, clock=clock, branches=branches,
        adapter=ref(__file__), helperClosure=proof.helper_closure(),
        parserSources=[ref(Path(__file__).parent/name) for name in
                       ('support_role_resolver.py', 'generic_latch_map.py',
                        'physical_bringup_prepare.py')],
        nativeRoot=str(folder/'native'), eligibleForFlow=False, eligibleForPpa=False)


def render_config(request, branch, root, config):
    """All make inputs are adapter-generated; no inherited branch overrides."""
    root, config = safe_path(root), safe_path(config)
    b = request['branches'][branch]
    d = b['interface']['driver']
    common = request['common']
    frontend = request.get('frontend', frontend_policy(common, request['toolchain']))
    values = dict(DESIGN_NAME=common['top'], DESIGN_NICKNAME='fresh_'+branch,
        PLATFORM='sky130hd', VERILOG_FILES=' '.join(str(safe_path(checked(r))) for r in common['rtl']),
        SDC_FILE=str(safe_path(checked(common['sdc']))), NUM_CORES='1',
        ABC_CLOCK_PERIOD_IN_PS=format(request['clock']['periodPs'], '.17g'),
        ABC_DRIVER_CELL=d['master'], ABC_LOAD_IN_FF='5',
        LIB_FILES=str(safe_path(checked(b['library']))), DFF_LIB_FILE=str(checked(b['library'])),
        BC_LIB_FILES=str(checked(b['library'])), WC_LIB_FILES=str(checked(b['library'])),
        TC_LIB_FILES=str(checked(b['library'])), SC_LEF=str(checked(b['lef'])),
        TECH_LEF=str(checked(common['technologyLef'])),
        SYNTH_SCRIPT=str(root/'mapping-wrapper.tcl'), LATCH_MAP_FILE=str(root/'latch-map.v'),
        RESULTS_DIR=str(root/'results'), OBJECTS_DIR=str(root/'objects'),
        LOG_DIR=str(root/'logs'), REPORTS_DIR=str(root/'reports'),
        YOSYS_EXE=request['toolchain']['yosys']['path'], ABC_EXE=request['toolchain']['abc']['path'],
        PYTHON_EXE=request['toolchain']['python']['path'], ADDER_MAP_FILE='',
        ADDITIONAL_LIBS='', ADDITIONAL_LEFS='', ADDITIONAL_GDS='', GDS_FILES='',
        DONT_USE_CELLS=' '.join(sorted(b['interface']['excluded'])),
        TIEHI_CELL_AND_PORT=b['interface']['ties']['1']['master']+' '+b['interface']['ties']['1']['output'],
        TIELO_CELL_AND_PORT=b['interface']['ties']['0']['master']+' '+b['interface']['ties']['0']['output'],
        MIN_BUF_CELL_AND_PORTS=d['master']+' '+d['input']+' '+d['output'],
        SYNTH_HIERARCHICAL='0', SYNTH_INSBUF='0',
        SWAP_ARITH_OPERATORS='', SYNTH_WRAPPED_OPERATORS='', ABC_AREA='0',
        SYNTH_NETLIST_FILES='', SYNTH_CHECKPOINT='',
        DFF_MAP_FILE='', CLKGATE_MAP_FILE='', AUTO_MEMORIES='0', LEC_CHECK='0',
        SYNTH_HDL_FRONTEND=frontend['frontend'],
        VERILOG_INCLUDE_DIRS=' '.join(frontend['includeDirectories']), VERILOG_DEFINES='',
        SYNTH_SLANG_ARGS='',
        VERILOG_TOP_PARAMS='', SYNTH_BLACKBOXES='', YOSYS_FLAGS='-Q -T')
    # These are command-line assignments too: platform/config files cannot
    # silently replace a selected library, driver, checkpoint or shared period.
    text = '\n'.join('export '+k+' := '+v for k, v in sorted(values.items()))+'\n'
    # synth.tcl imports pass commands only inside synth_preamble.tcl. Our
    # earlier port witness therefore uses explicit yosys commands; JSON also
    # requires process lowering (json.cc), which does not change top ports.
    wrapper = ('yosys read_rtlil {'+str(root/'results/1_1_yosys_canonicalize.rtlil')+'}\n'
               'yosys hierarchy -check -top '+common['top']+'\n'
               'yosys proc\n'
               'yosys write_json {'+str(root/'results/elaborated.json')+'}\n'
               'yosys design -reset\nyosys scratchpad -set abc.exe '+request['toolchain']['abc']['path']+'\n'
               'source {'+str(root/'flow/scripts/synth.tcl')+'}\n'
               'yosys write_json {'+str(root/'results/mapped.json')+'}\n')
    argv = [request['toolchain']['make']['path'], '--no-print-directory',
            '-C', str(root/'flow'), 'DESIGN_CONFIG='+str(config)]
    argv += [k+'='+v for k, v in sorted(values.items())]
    argv += [str(root/'results/1_2_yosys.v')]
    return dict(config=text, wrapper=wrapper, latchMap=latch_map(b['interface']),
                argv=argv, target=str(root/'results/1_2_yosys.v'),
                environment=dict(PATH=':'.join(sorted({
                    str(Path(request['toolchain'][k]['path']).parent) for k in ('yosys','abc','python')
                })) + ':/usr/bin:/bin', LC_ALL='C', PYTHONNOUSERSITE='1',
                PYTHONDONTWRITEBYTECODE='1',
                OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1'))


def prepare(intent_ref, output):
    """Host-only preparation; no make, Yosys, OpenROAD or subprocess invocation."""
    request = derived(intent_ref)
    folder = Path(output)
    if not folder.is_absolute() or folder.resolve() != folder:
        raise ValueError('canonical exclusive preparation directory required')
    stage = Path(request['nativeRoot']).parent
    if folder != stage/'prepared':
        raise ValueError('preparation must belong to current mapping stage')
    folder.mkdir(exist_ok=False)
    request['rendered'] = {}
    for branch in proof.BRANCHES:
        native = Path(request['nativeRoot'])/branch
        rendered = render_config(request, branch, native, native/'config.mk')
        request['rendered'][branch] = rendered
    result = write_new(folder/'request.json', request)
    recheck(result)
    return result


@proof.stage_verifier('rtl-map')
def recheck(request_ref):
    request = read(request_ref)
    expected = derived(request['intent'])
    expected['rendered'] = {b: render_config(expected, b,
        Path(expected['nativeRoot'])/b, Path(expected['nativeRoot'])/b/'config.mk')
        for b in proof.BRANCHES}
    if request != expected:
        raise ValueError('fresh mapping request/source/policy/rendering changed')
    if checked(request_ref) != Path(request['nativeRoot']).parent/'prepared/request.json':
        raise ValueError('mapping request outside current-run stage')
    return request


def port_signature(module):
    result = {}
    for name, port in module.get('ports', {}).items():
        if port.get('direction') not in ('input', 'output', 'inout') or not port.get('bits'):
            raise ValueError('invalid top port signature')
        result[name] = dict(direction=port['direction'], width=len(port['bits']),
                            offset=port.get('offset', 0), upto=port.get('upto', 0))
    if not result:
        raise ValueError('missing top ports')
    return result


def validate_mapped(model, spec, top, elaborated, clock):
    """Replay the actual Yosys JSON, never trust a reported master histogram."""
    from physical_bringup_prepare import mapped_module
    raw = json.dumps(model).encode()
    module = mapped_module(raw, top)
    histogram = {}
    unused_outputs = {}
    for name, cell in module['cells'].items():
        typ = cell['type']
        if typ == '$scopeinfo':
            continue
        if typ not in spec['masters']:
            raise ValueError('undeclared/unsupported mapped master')
        declared = spec['masters'][typ]
        connected = set(cell['connections'])
        missing = set(declared)-connected
        if connected-set(declared) or any(declared[p] != 'output' for p in missing):
            raise ValueError('mapped selected pin inventory differs')
        # hilomap.cc sets only its selected constant-output port. Other declared
        # outputs may float; inputs/inouts and connected-pin directions may not.
        tie_outputs = {v['output'] for v in spec['ties'].values() if v['master'] == typ}
        if tie_outputs and (not connected or not connected <= tie_outputs):
            raise ValueError('mapped tie must use authenticated constant output roles')
        if cell.get('port_directions') != {p:declared[p] for p in connected}:
            raise ValueError('mapped selected pin directions differ')
        if missing:
            unused_outputs[name] = sorted(missing)
        histogram[typ] = histogram.get(typ, 0)+1
    if not histogram:
        raise ValueError('empty mapped design')
    original = elaborated.get('modules', {}).get(top, {})
    signature = port_signature(original)
    if port_signature(module) != signature:
        raise ValueError('mapped top ports differ from current elaborated RTL')
    if signature.get(clock['source']) != dict(direction='input', width=1, offset=0, upto=0):
        raise ValueError('target clock must be one original scalar input port')
    return dict(histogram=histogram, ports=module['ports'], portSignature=signature,
                unusedDeclaredOutputs=unused_outputs,
                noUnmappedCells=True, logicalEquivalenceProved=False)





def validate_lease(request_ref, request, lease_ref, output, live=False):
    value = read(lease_ref)
    expected = dict(schemaVersion='acg.fresh-mapping-allocation.v1',
        task=request['executionProfile'], request=request_ref,
        output=str(output), bounds=request['bounds'], threads=1)
    if set(value) != set(expected) | {'cpu'} or any(value.get(k) != v for k,v in expected.items()):
        raise ValueError('exact fresh mapping task/request/output/bounds lease required')
    if type(value['cpu']) is not int or value['cpu'] < 0:
        raise ValueError('one explicit scheduler CPU required')
    if live and sorted(os.sched_getaffinity(0)) != [value['cpu']]:
        raise ValueError('actual affinity differs from singleton lease')
    return value


def group_members(pgid):
    result = []
    for p in Path('/proc').glob('[0-9]*/stat'):
        try:
            fields = p.read_text().rsplit(')', 1)[1].split()
            if int(fields[2]) == pgid and fields[0] != 'Z':
                result.append(int(p.parent.name))
        except (OSError, ValueError, IndexError):
            continue
    return sorted(result)


def run_native(rendered, log, seconds, process, cpu):
    """Owned session, exact clean environment, timeout and <=3s cleanup."""
    child = None
    started = time.monotonic()
    old = {}
    def cancel(sig, frame):
        raise RuntimeError('mapping controller interrupted: '+str(sig))
    for sig in (signal.SIGTERM, signal.SIGINT):
        old[sig] = signal.signal(sig, cancel)
    try:
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, set(old) | {signal.SIGALRM})
        try:
            with Path(log).open('xb') as stream:
                child = subprocess.Popen(rendered['argv'], stdout=stream,
                    stderr=subprocess.STDOUT, env=rendered['environment'],
                    start_new_session=True,
                    preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_SETMASK, mask))
                process.update(pid=child.pid, pgid=child.pid, argv=rendered['argv'],
                    environment=rendered['environment'], cpu=cpu,
                    launchAffinity=sorted(os.sched_getaffinity(child.pid)))
                print(json.dumps(dict(native=process)), flush=True)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        if process['launchAffinity'] != [cpu]:
            raise ValueError('native process escaped singleton affinity')
        process['exitCode'] = child.wait(timeout=seconds)
        if process['exitCode'] != 0:
            raise RuntimeError('mapping native exit '+str(process['exitCode']))
    finally:
        cleanup_mask = signal.pthread_sigmask(signal.SIG_BLOCK, set(old) | {signal.SIGALRM})
        try:
            if child:
                cleanup = time.monotonic()
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(child.pid, sig)
                    except ProcessLookupError:
                        break
                    if sig == signal.SIGTERM:
                        time.sleep(0.1)
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
                members = group_members(child.pid)
                process.update(groupAbsent=not members, liveMembers=members,
                    elapsedSeconds=time.monotonic()-started,
                    cleanupSeconds=time.monotonic()-cleanup)
                if members or process['cleanupSeconds'] > 3:
                    raise RuntimeError('native mapping cleanup incomplete or over bound')
        finally:
            for sig, handler in old.items():
                signal.signal(sig, handler)
            signal.pthread_sigmask(signal.SIG_SETMASK, cleanup_mask)


def materialize(request, branch):
    root = Path(request['nativeRoot'])/branch
    root.mkdir(exist_ok=False)
    tools = request['toolchain']
    # Copy only authenticated source bytes; no symlinks to a mutable flow tree.
    for name, sha in tools['flowInventory'].items():
        source = checked(dict(path=str(Path(tools['flowRoot'])/name), sha256=sha))
        dest = root/'flow'/name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        dest.chmod(source.stat().st_mode & 0o777)
    rendered = request['rendered'][branch]
    for name, key in (('config.mk','config'), ('mapping-wrapper.tcl','wrapper'),
                      ('latch-map.v','latchMap')):
        (root/name).write_text(rendered[key])
    return root


def check_execution_files(request, branch):
    root = Path(request['nativeRoot'])/branch
    rendered = request['rendered'][branch]
    for name, key in (('config.mk','config'), ('mapping-wrapper.tcl','wrapper'),
                      ('latch-map.v','latchMap')):
        if (root/name).read_text() != rendered[key]:
            raise ValueError('actual synthesis configuration/wrapper changed')
    for name, sha in request['toolchain']['flowInventory'].items():
        checked(dict(path=str(root/'flow'/name), sha256=sha))
    expected = 'set_driving_cell '+request['branches'][branch]['interface']['driver']['master']+'\nset_load 5\n'
    if (root/'objects/abc.constr').read_text() != expected:
        raise ValueError('actual ABC driver/load constraint differs')
    return root


def validate_tiny(request, observation):
    if request['executionProfile'] != 'tiny-kernel-map':
        return
    spec = observation['interface']
    hist = observation['validation']['histogram']
    required = {v['master'] for v in spec['ties'].values()}
    required.add(spec['latches']['N']['master'])
    if not required <= set(hist):
        raise ValueError('tiny actual mapped constants/latch path not exercised')
    # The tiny positive-edge reset register must remain a selected sequential cell.
    cells = lib_groups(checked(observation['library']).read_text(), 'cell')
    if not any(re.search(r'\bff\s*\(', cells[n]) for n in hist):
        raise ValueError('tiny actual selected FF path not exercised')


def branch_observation(request, branch):
    root = check_execution_files(request, branch)
    paths = dict(mappedJson=root/'results/mapped.json',
                 mappedVerilog=root/'results/1_2_yosys.v',
                 elaboratedJson=root/'results/elaborated.json',
                 canonicalRtlil=root/'results/1_1_yosys_canonicalize.rtlil',
                 abcConstraints=root/'objects/abc.constr')
    output = {key: ref(path) for key,path in paths.items()}
    validation = validate_mapped(json.loads(paths['mappedJson'].read_text()),
        request['branches'][branch]['interface'], request['common']['top'],
        json.loads(paths['elaboratedJson'].read_text()), request['clock'])
    if not paths['mappedVerilog'].read_text().strip():
        raise ValueError('missing actual mapped Verilog')
    output.update(interface=request['branches'][branch]['interface'],
        library=request['branches'][branch]['library'], lef=request['branches'][branch]['lef'],
        validation=validation, clock=request['clock'])
    validate_tiny(request, output)
    return output


def process_ok(process, rendered, seconds, cpu):
    if (not isinstance(process, dict) or process.get('argv') != rendered['argv']
        or process.get('environment') != rendered['environment']
        or process.get('exitCode') != 0 or process.get('groupAbsent') is not True
        or process.get('liveMembers') != [] or process.get('cpu') != cpu
        or process.get('launchAffinity') != [cpu]
        or type(process.get('pid')) is not int or process['pid'] <= 0
        or process.get('pgid') != process['pid']):
        raise ValueError('native process/argv/environment/cleanup evidence differs')
    for key, bound in (('elapsedSeconds', seconds+3), ('cleanupSeconds', 3)):
        v = process.get(key)
        if isinstance(v, bool) or not isinstance(v, (int,float)) or not math.isfinite(v) or not 0 <= v <= bound:
            raise ValueError('native elapsed/cleanup bound differs')


def execute(request_ref, lease_ref, output):
    """One explicit attempt; immediate branch seals; fail-stop, never retry."""
    started = time.monotonic()
    request = recheck(request_ref)
    output = safe_path(output)
    if str(output) != request['nativeRoot']:
        raise ValueError('execution output outside current run')
    lease = validate_lease(request_ref, request, lease_ref, output, live=True)
    output.mkdir(exist_ok=False)
    result = dict(schemaVersion=SCHEMA, status='FAILED', request=request_ref,
        lease=lease_ref, run=request['run'], runId=request['runId'],
        recipe=request['recipe'], commonLockSha256=request['commonLockSha256'],
        executionProfile=request['executionProfile'], branches={}, inputsUnchanged=False,
        controller=dict(pid=os.getpid(), pgid=os.getpgrp(), affinity=[lease['cpu']]),
        eligibleForFlow=False, eligibleForPpa=False)
    old_alarm = signal.getsignal(signal.SIGALRM)
    def expire(sig, frame):
        raise TimeoutError('inclusive mapping deadline')
    signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, max(.01, request['bounds']['wallSeconds']-3-(time.monotonic()-started)))
    try:
        result['preflightSeconds'] = time.monotonic()-started
        for index, branch in enumerate(proof.BRANCHES):
            phase = time.monotonic()
            root = materialize(request, branch)
            entry = dict(status='FAILED', process={})
            result['branches'][branch] = entry
            entry['materializeSeconds'] = time.monotonic()-phase
            run_native(request['rendered'][branch], root/'native.log',
                request['bounds']['nativeSecondsPerCall'][index], entry['process'], lease['cpu'])
            entry.update(branch_observation(request, branch), log=ref(root/'native.log'),
                         status='FRESH_MAPPED_DIAGNOSTIC_ONLY')
            process_ok(entry['process'], request['rendered'][branch],
                       request['bounds']['nativeSecondsPerCall'][index], lease['cpu'])
            checked(request_ref)
            entry['seal'] = write_new(root/'seal.json', dict(entry))
        if result['branches']['reference']['validation']['portSignature'] != result['branches']['treatment']['validation']['portSignature']:
            raise ValueError('paired mapped port signatures differ')
        result['status'] = 'PAIRED_FRESH_MAPPED_DIAGNOSTIC_ONLY'
    except BaseException as error:
        result['error'] = type(error).__name__+': '+str(error)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old_alarm)
        postflight = time.monotonic()
        try:
            recheck(request_ref)
            checked(lease_ref)
            result['inputsUnchanged'] = True
        except BaseException as error:
            result.update(status='FAILED', rehashError=type(error).__name__+': '+str(error))
        result['postflightSeconds'] = time.monotonic()-postflight
        result['elapsedSeconds'] = time.monotonic()-started
        if result['elapsedSeconds'] > request['bounds']['wallSeconds']:
            result.update(status='FAILED', deadlineExceeded=True)
        for branch, entry in result['branches'].items():
            log = output/branch/'native.log'
            if log.exists():
                entry['log'] = ref(log)
        receipt = write_new(output/'receipt.json', result)
    return receipt


@proof.stage_verifier('rtl-map')
def verify(request_ref, receipt_ref):
    request = recheck(request_ref)
    result = read(receipt_ref)
    root = Path(request['nativeRoot'])
    if checked(receipt_ref) != root/'receipt.json':
        raise ValueError('mapping receipt outside current run')
    identity = dict(request=request_ref, run=request['run'], runId=request['runId'],
        recipe=request['recipe'], commonLockSha256=request['commonLockSha256'],
        executionProfile=request['executionProfile'], schemaVersion=SCHEMA)
    if any(result.get(k) != v for k,v in identity.items()):
        raise ValueError('mapping receipt run/recipe/profile identity differs')
    lease = validate_lease(request_ref, request, result['lease'], root)
    if (result.get('status') != 'PAIRED_FRESH_MAPPED_DIAGNOSTIC_ONLY'
        or result.get('inputsUnchanged') is not True
        or result.get('eligibleForFlow') is not False or result.get('eligibleForPpa') is not False
        or set(result.get('branches', {})) != set(proof.BRANCHES)):
        raise ValueError('paired mapping not actually completed')
    elapsed = result.get('elapsedSeconds')
    if isinstance(elapsed,bool) or not isinstance(elapsed,(int,float)) or not math.isfinite(elapsed) or not 0 <= elapsed <= request['bounds']['wallSeconds']:
        raise ValueError('inclusive mapping bound missing/exceeded')
    branches = {}
    for index, branch in enumerate(proof.BRANCHES):
        entry = result['branches'][branch]
        observed = branch_observation(request, branch)
        if any(entry.get(k) != v for k,v in observed.items()) or entry.get('status') != 'FRESH_MAPPED_DIAGNOSTIC_ONLY':
            raise ValueError('actual mapped artifact observation differs')
        if checked(entry['log']) != root/branch/'native.log' or not checked(entry['log']).stat().st_size:
            raise ValueError('native log missing/foreign')
        process_ok(entry['process'], request['rendered'][branch],
                   request['bounds']['nativeSecondsPerCall'][index], lease['cpu'])
        if checked(entry['seal']) != root/branch/'seal.json' or read(entry['seal']) != {k:v for k,v in entry.items() if k != 'seal'}:
            raise ValueError('immediate branch seal differs')
        branches[branch] = entry
    if branches['reference']['validation']['portSignature'] != branches['treatment']['validation']['portSignature']:
        raise ValueError('paired ports differ')
    return request, branches

