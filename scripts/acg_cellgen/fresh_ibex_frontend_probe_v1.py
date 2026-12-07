"""Isolated source-bound Ibex elaboration, no synthesis or mapping."""
import json
import os
from pathlib import Path
import re
import sys
sys.dont_write_bytecode = True
import time
import fresh_branch_mapping_v1 as mapping

SCHEMA = 'acg.fresh-ibex-frontend-probe.v1'
BOUNDS = dict(nativeSeconds=60, cleanupSeconds=3, wallSeconds=90, threads=1)
POLICY = dict(frontend='built-in slang', top='ibex_core',
    clockGateMap='disabled: generic source negative-level latch plus AND; no HD fallback',
    scope='elaboration/hierarchy only; no optimization, mapping, equivalence or admission')


def rendered(request):
    frontend = request['frontend']
    output = Path(request['nativeRoot'])/'elaborated.rtlil'
    args = ['read_slang', '-D', 'SYNTHESIS', '--keep-hierarchy', '--compat=vcs',
            '--ignore-assertions', '--top', request['common']['top']]
    args += ['-I'+p for p in frontend['includeDirectories']]
    args += [item['path'] for item in request['common']['rtl']]
    command = ' '.join(args)+'; hierarchy -check -top ibex_core; write_rtlil '+str(output)
    return dict(argv=[request['tools']['yosys']['path'], '-Q', '-T', '-p', command],
        environment=dict(PATH='/usr/bin:/bin', LC_ALL='C', OMP_NUM_THREADS='1',
                         OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1'))


def recheck(request_ref):
    request = mapping.read(request_ref)
    keys = {'schemaVersion','source','mapper','toolchain','common','tools','frontend',
            'policy','bounds','nativeRoot','rendered','hostCheck'}
    if set(request) != keys or request['schemaVersion'] != SCHEMA:
        raise ValueError('exact isolated frontend request required')
    if request['source'] != mapping.ref(__file__) or request['mapper'] != mapping.ref(mapping.__file__):
        raise ValueError('probe or mapper implementation changed')
    mapping.checked(request['hostCheck'])
    if request['policy'] != POLICY or request['bounds'] != BOUNDS:
        raise ValueError('frontend scope or bounds changed')
    tools = mapping.toolchain(request['toolchain'])
    if request['tools'] != tools:
        raise ValueError('toolchain materialization differs')
    if set(request['common']) != {'top','rtl'} or request['common']['top'] != 'ibex_core':
        raise ValueError('exact locked Ibex top/source input required')
    frontend = mapping.frontend_policy(request['common'], tools)
    if request['frontend'] != frontend:
        raise ValueError('frontend policy differs')
    mapping.safe_path(request['nativeRoot'])
    if request['rendered'] != rendered(request):
        raise ValueError('actual elaboration argv/environment differs')
    return request


def observation(path):
    text = Path(path).read_text()
    if re.search(r'(?m)^attribute \\blackbox 1$', text):
        raise ValueError('elaborated blackbox module is unsupported')
    match = re.search(r'(?m)^module \\ibex_core\n([\s\S]*?)^end$', text)
    if not match:
        raise ValueError('actual elaborated top module missing')
    ports = {}
    for line in match.group(1).splitlines():
        if not line.startswith('  wire ') or not re.search(r'\b(input|output|inout)\b',line):
            continue
        pin = re.search(r'\\([^ ]+)$',line)
        direction = re.findall(r'\b(input|output|inout) ([0-9]+)',line)
        width = re.findall(r'\bwidth ([0-9]+)',line)
        if not pin or len(direction) != 1 or len(width) > 1 or pin[1] in ports:
            raise ValueError('unsupported or duplicate actual top port')
        ports[pin[1]] = dict(direction=direction[0][0], width=int(width[0]) if width else 1,
                            ordinal=int(direction[0][1]))
    if not ports or ports.get('clk_i',{}).get('direction') != 'input' or ports['clk_i']['width'] != 1:
        raise ValueError('actual original scalar clock missing')
    modules = re.findall(r'(?m)^module (.+)$',text)
    return dict(top='ibex_core', ports=ports, modules=modules,
        blackboxAbsent=True, hierarchyCheckRequired=True,
        clockGateSourceIncluded=True, clockGateMappingProved=False,
        equivalenceProved=False, eligibleForFlow=False, eligibleForPpa=False)


def lease_value(request_ref, request, lease_ref, live=False):
    value = mapping.read(lease_ref)
    expected = dict(schemaVersion='acg.fresh-ibex-frontend-allocation.v1',
        task='ibex-frontend-elaboration-only',request=request_ref,
        output=request['nativeRoot'],bounds=BOUNDS,threads=1)
    if set(value) != set(expected)|{'cpu'} or any(value[k] != v for k,v in expected.items()):
        raise ValueError('exact frontend allocation required')
    if type(value['cpu']) is not int or value['cpu'] < 0:
        raise ValueError('singleton allocation required')
    if live and sorted(os.sched_getaffinity(0)) != [value['cpu']]:
        raise ValueError('actual singleton affinity differs')
    return value


def execute(request_ref, lease_ref, native_root):
    started = time.monotonic()
    request = recheck(request_ref)
    if str(native_root) != request['nativeRoot']:
        raise ValueError('exclusive native root differs')
    lease = lease_value(request_ref,request,lease_ref,live=True)
    root = Path(native_root)
    root.mkdir(exist_ok=False)
    result = dict(schemaVersion=SCHEMA,status='FAILED',request=request_ref,
        lease=lease_ref,process={},inputsUnchanged=False,eligibleForFlow=False,
        eligibleForPpa=False,preflightSeconds=time.monotonic()-started)
    try:
        mapping.run_native(request['rendered'],root/'native.log',60,result['process'],lease['cpu'])
        result.update(rtlil=mapping.ref(root/'elaborated.rtlil'),
                      observation=observation(root/'elaborated.rtlil'))
        mapping.process_ok(result['process'],request['rendered'],60,lease['cpu'])
        result['status'] = 'FRONTEND_ELABORATED_ONLY'
    except BaseException as error:
        result['error'] = type(error).__name__+': '+str(error)
    finally:
        post = time.monotonic()
        try:
            recheck(request_ref)
            mapping.checked(lease_ref)
            result['inputsUnchanged'] = True
        except BaseException as error:
            result.update(status='FAILED',postflightError=type(error).__name__+': '+str(error))
        if (root/'native.log').exists():
            result['log'] = mapping.ref(root/'native.log')
        result['postflightSeconds'] = time.monotonic()-post
        result['elapsedSeconds'] = time.monotonic()-started
        if result['elapsedSeconds'] > 90:
            result['status'] = 'FAILED'
        return mapping.write_new(root/'receipt.json',result)


def verify(request_ref,receipt_ref):
    request = recheck(request_ref)
    result = mapping.read(receipt_ref)
    lease = lease_value(request_ref,request,result['lease'])
    root = Path(request['nativeRoot'])
    if (mapping.checked(receipt_ref) != root/'receipt.json'
        or result.get('request') != request_ref
        or result.get('status') != 'FRONTEND_ELABORATED_ONLY'
        or result.get('inputsUnchanged') is not True
        or result.get('eligibleForFlow') is not False or result.get('eligibleForPpa') is not False):
        raise ValueError('actual elaboration receipt unavailable')
    mapping.process_ok(result['process'],request['rendered'],60,lease['cpu'])
    if result['log'] != mapping.ref(root/'native.log') or result['rtlil'] != mapping.ref(root/'elaborated.rtlil'):
        raise ValueError('native artifact changed')
    if result['observation'] != observation(root/'elaborated.rtlil'):
        raise ValueError('actual RTLIL observation differs')
    return result


if __name__ == '__main__':
    if len(sys.argv) != 8 or sys.argv[1:3] != ['_controller','ibex-frontend']:
        raise SystemExit('fixed supervisor controller CLI required')
    request = dict(path=sys.argv[3],sha256=sys.argv[4])
    lease = dict(path=sys.argv[5],sha256=sys.argv[6])
    receipt = execute(request,lease,sys.argv[7])
    print(json.dumps(dict(receipt=receipt)),flush=True)
    verify(request,receipt)
