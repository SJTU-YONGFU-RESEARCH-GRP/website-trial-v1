"""Generate a guided candidate and run the unchanged native Sky130 route checks."""
import os
import re
import subprocess
from collections import defaultdict
from pathlib import Path
from tempfile import mkdtemp

from m02_interdigit_boolean_replay import NAME, Z3, checked, read, ref, replay, save, solve
from m02_interdigit_nand_route import execute_native_route

NETS = r'VSS|VDD|A|Y|net_1|n1'
HORIZONTAL = re.compile(r'\(declare-fun (\|(?:'+NETS+r')_h\((\d+), (\d+), (\d+)\)\|) \(\) Int\)')
EDGE = re.compile(r'\|('+NETS+r')_([hvi])\((\d+), (\d+), (\d+)\)\|')
FLOW = re.compile(r'\|('+NETS+r')(?:_\d+)?_([hv]?)\((\d+), (\d+), 1\)\|')


def spacing_clauses(formula):
    groups = defaultdict(list)
    for name,x,y,layer in HORIZONTAL.findall(formula):
        groups[int(x),int(y),int(layer)].append('(= '+name+' 1)')
    clauses = []
    for (x,y,layer),wires in groups.items():
        neighbor = groups.get((x,y+1,layer))
        if neighbor:
            clauses.append('(assert (not (and (or '+' '.join(wires)+') (or '+' '.join(neighbor)+'))))')
    if not clauses:
        raise ValueError('Missing buffer routing edges')
    return clauses


def remove_upper_islands(values):
    graph = defaultdict(set)
    for name,enabled in values.items():
        m = EDGE.fullmatch(name)
        if not enabled or not m:
            continue
        net,kind = m.group(1,2)
        x,y,z = map(int,m.group(3,4,5))
        a,b = (net,x,y,z),(net,x+(kind=='h'),y+(kind=='v'),z+(kind=='i'))
        graph[a].add(b)
        graph[b].add(a)
    islands = set()
    while graph:
        nodes = [next(iter(graph))]
        seen = set(nodes)
        for node in nodes:
            for neighbor in graph.pop(node)-seen:
                nodes.append(neighbor)
                seen.add(neighbor)
        # The buffer's port and device contacts use M1. An all-M2 signal
        # component without a via has no path to a terminal.
        if nodes[0][0] not in ('VSS','VDD') and all(z==1 for _,_,_,z in nodes):
            islands.update(seen)
    removed = []
    for name,enabled in values.items():
        m = FLOW.fullmatch(name)
        if not enabled or not m:
            continue
        net,kind = m.group(1,2)
        x,y = map(int,m.group(3,4))
        if (net,x,y,1) in islands and (net,x+(kind=='h'),y+(kind=='v'),1) in islands:
            values[name] = 0
            removed.append(name)
    return removed


def route(capture_path,timeout):
    capture = read(capture_path)
    execution = checked(capture['source'])
    original = read(execution)
    inputs = [checked(item) for item in original['inputs']]
    cmd = original['command']
    if inputs != [Path(cmd[i]) for i in (0,2,4,6,8)] or capture['inputs']!=original['inputs']:
        raise ValueError('Captured routing inputs differ from execution')
    grid = read(inputs[-1])
    if grid['cell_name']!='research_buf_2inv_v1' or grid['track_num'] not in (7,9) or grid['track_num']!=read(inputs[1])['track_num']:
        raise ValueError('Expected matching catalog buffer height')
    out = Path(mkdtemp(prefix='spacing-replay-',dir=execution.parent))
    native_formula = checked(capture['formula'])
    formula = native_formula.read_text()
    clauses = spacing_clauses(formula)
    guided = out/'guided.smt2'
    guided.write_text(formula.replace('(check-sat)','\n'.join(clauses)+'\n(check-sat)'))
    provenance = out/'capture.json'
    save(provenance,dict(capture,formula=ref(guided),nativeCapture=ref(capture_path),spacingClauses=len(clauses)))
    proof = out/'proof.json'
    replay(provenance,proof,30000)
    result = read(proof)
    if result['status']!='sat':
        return 3
    values = read(checked(result['integerVerifiedAssignment']))
    removed = remove_upper_islands(values)
    for source in (native_formula,guided):
        contents = source.read_text()
        grounded = re.sub(NAME,lambda m:str(values[m[0]]),contents[contents.index('(assert '):])
        if solve(grounded)!='sat':
            raise ValueError('Disconnected-metal cleanup failed integer verification')
    tsv = out/'values.tsv'
    with tsv.open('w') as stream:
        for name,value in values.items():
            stream.write(f'{value}\t{name[1:-1]}\n')
    adapter = out/'candidate.so'
    code = Path(__file__).with_name('m02_native_candidate.c').resolve()
    include = checked(Z3).parent.parent/'include'
    subprocess.run(['cc','-O2','-fPIC','-shared','-I',str(include),str(code),'-ldl','-o',str(adapter)],check=True)
    converter = checked(dict(path='/home/duhaochen/AutoCellGen_TY/bin/ascii2gdsii.jar',
                             sha256='b659c83e40a66aa0681eb68fbc56b50717ef9abeb131525be6f1634b59721351'))
    (out/'bin').mkdir()
    (out/'bin/ascii2gdsii.jar').symlink_to(converter)
    command = cmd[:-1]+[str(out/'native')]
    metadata = dict(command=command,inputs=original['inputs'],proof=ref(proof),nativeCapture=ref(capture_path),
                    removedUpperMetalVariables=removed,values=ref(tsv),adapter=ref(adapter),adapterSource=ref(code),converter=ref(converter),
                    timeoutSeconds=timeout,timedOut=False,returnCode=None,eligibleForFlow=False)
    env = dict(os.environ,LD_PRELOAD=str(adapter),M02_FORMULA=str(native_formula),M02_ASSIGNMENT=str(tsv))
    code = execute_native_route(out,grid['cell_name'],command,timeout,metadata,env=env)
    if code:
        return code
    from m02_buffer_route_pv import check_route
    return check_route(out/'execution.json')
