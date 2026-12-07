"""Offline provenance contract for two fresh, common-policy physical runs.

This is not an admission producer. In particular, a prepared request, structural
CTS receipt or a user supplied PASS cannot establish final-flow eligibility.
"""
import ast
import hashlib
import importlib
import json
import math
import re
from pathlib import Path

SCHEMA = 'acg.paired-staged-flow.v2'
BRANCHES = ('reference', 'treatment')
STAGES = ('rtl-map', 'initial-placement', 'repair', 'floorplan', 'placement',
          'cts', 'domain-pg', 'global-route', 'detail-route', 'fill-export',
          'final-gds', 'ppa')
ADAPTERS = {
    'rtl-map': 'fresh_branch_mapping_v1',
    'initial-placement': 'fresh_initial_placement_v1',
    'repair': 'fresh_pre_cts_repair_v1',
    'floorplan': 'fresh_repaired_area_floorplan_v1',
    'placement': 'fresh_repaired_area_placement_v1',
    'cts': 'fresh_cts_v1',
}
UNSUPPORTED = {stage: 'No reviewed current-run adapter: '+stage for stage in STAGES if stage not in ADAPTERS}
POLICY = {
    'schemaVersion': 'acg.paired-staged-common-policy.v2',
    'substitution': ['liberty', 'lef'],
    'repair': {'maxTransitionNs': 0.5, 'maxCapacitancePf': 0.04, 'maxFanout': 20},
    'units': 'common_eda_units_v1 actual units and setRC readback in each producer',
    'stimulus': {'inputTransitionNs': 0.1, 'clockTransitionNs': 0.1},
    'floorplan': {'utilization': 0.30, 'aspectRatio': 1, 'marginUm': 1,
                  'formula': 'repaired_area_floorplan_v3.floorplan',
                  'area': 'actual repaired instances excluding authenticated prior taps',
                  'orientation': 'R0', 'scaleCoordinates': False},
    'tap': {'algorithm': 'tap_reservation_v2', 'source': 'selected merged LEF',
            'reservation': 'derived current-run output'},
    'placement': {'algorithm': 'full GPL warmstart then diamond', 'seed': 0,
                  'padding': 0, 'forceCenter': False, 'incremental': False,
                  'densityFormula': 'physical_bringup_placement.placement_density',
                  'densityInputs': 'actual native lower bound and actual row occupation',
                  'maxDisplacementUm': [516, 272]},
    'cts': {'algorithm': 'fresh_cts_v1 paired bounded controller',
            'clockPolicy': 'shared SDC; restored scoped case/activity'},
    'route': {'algorithm': 'common pinned ORFS flow; no branch-specific overrides',
              'seed': 0, 'resize': False},
    'barrier': 'both branches authenticated before successor preparation',
    'restarts': 'never redispatch an attempted stage',
}
COMMON_REFS = ('sdc', 'rc', 'activity', 'case', 'technologyLef', 'commonGds',
               'toolchain', 'tracks', 'floorplanFixture', 'physicalSupport')
BOUNDS = {
    'rtl-map': dict(nativeSecondsPerCall=[300,300],cleanupSecondsPerCall=3,serialCalls=2,wallSeconds=900,threads=1,noRetry=True),
    'initial-placement': dict(nativeSecondsPerCall=[300,300],cleanupSecondsPerCall=4,serialCalls=2,wallSeconds=660,threads=1,noRetry=True),
    'repair': dict(nativeSecondsPerCall=[180,180],cleanupSecondsPerCall=3,serialCalls=2,wallSeconds=600,threads=1,noRetry=True),
    'floorplan': dict(nativeSecondsPerCall=[60,60],cleanupSecondsPerCall=3,serialCalls=2,wallSeconds=300,threads=1,noRetry=True),
    'placement': dict(nativeSecondsPerCall=[900,900],cleanupSecondsPerCall=3,serialCalls=2,wallSeconds=2100,threads=1,noRetry=True),
    'cts': dict(branchNativeSeconds=900,cleanupSeconds=4,serialCalls=2,wallSeconds=2100,threads=1,noRetry=True),
}



def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def _reference(path):
    p = Path(path)
    if not p.is_absolute() or p.is_symlink() or p.resolve() != p:
        raise ValueError('canonical absolute regular file required')
    if not p.is_file():
        raise ValueError('regular file required')
    h = hashlib.sha256()
    with p.open('rb') as stream:
        for chunk in iter(lambda: stream.read(65536), b''):
            h.update(chunk)
    return dict(path=str(p), sha256=h.hexdigest())


# The reviewed helper is copied byte-for-byte and pinned by helper_closure.
import contextvars
import functools
import verification_transaction_v1 as transaction
_ACTIVE = contextvars.ContextVar('paired_verification_transaction',default=None)


def reference(path):
    active=_ACTIVE.get()
    if active is None:return _reference(path)
    p=Path(path)
    item=active['refs'].get(str(p))
    if item is None:raise ValueError('verification read outside complete fence: '+str(p))
    return dict(item)


def references(value):
    if isinstance(value,dict):
        if set(value)=={'path','sha256'}:yield value
        else:
            for v in value.values():yield from references(v)
    elif isinstance(value,(list,tuple)):
        for v in value:yield from references(v)


def transaction_verifier(function):
    """Only decorate pure verification; NEVER prepare, execute, or publish."""
    @functools.wraps(function)
    def wrapped(*args,**kwargs):
        active=_ACTIVE.get()
        if active is None:return function(*args,**kwargs)
        refs=list(references([args,kwargs]))
        for r in refs:checked(r)
        request=refs[0]['path'] if refs else active['run']['path']
        return active['tx'].verify(operation=function.__module__+'.'+function.__qualname__,
            request=request,stage=active['stage'],run=active['run']['path'],
            source=str(Path(function.__code__.co_filename).resolve()),policy=active['policy'],
            arguments=[args,kwargs],check=lambda:function(*args,**kwargs))
    return wrapped



def stage_verifier(stage):
    """Explicit pure producer boundary; never wrap prepare/execute/publication.

    A direct native deep=False request check remains shallow. Controller-side
    deep checks discover the full closure once, de-duplicate all nested verifier
    calls, and observe process groups freshly after the exit fence.
    """
    def decorate(function):
        cached=transaction_verifier(function)
        @functools.wraps(function)
        def wrapped(*args,**kwargs):
            if __import__('inspect').signature(function).bind_partial(*args,**kwargs).arguments.get('deep') is False:return function(*args,**kwargs)
            if _ACTIVE.get() is not None:return cached(*args,**kwargs)
            first=args[0]
            value=read(first) if isinstance(first,dict) and set(first)=={'path','sha256'} else first
            if not isinstance(value,dict) or 'run' not in value:raise ValueError('pure stage boundary needs actual run identity')
            run_ref=value['run']
            result=fenced_evaluate(run_ref,stage,lambda:cached(*args,**kwargs))
            fresh_result_process_checks(result)
            import paired_staged_flow_v1 as flow
            run=read(run_ref);root=Path(run['root'])
            for previous in STAGES[:STAGES.index(stage)]:
                if (flow.stage_path(root,previous)/'dispatch.json').is_file():flow.verify_cleanup(run_ref,previous)
            return result
        return wrapped
    return decorate


def fresh_result_process_checks(value):
    if isinstance(value,dict):
        if 'pgid' in value:
            pgid=value['pgid']
            if type(pgid) is not int or pgid<=0 or live_group_members(pgid):raise ValueError('fresh owned process-group check failed')
        for item in value.values():fresh_result_process_checks(item)
    elif isinstance(value,(list,tuple)):
        for item in value:fresh_result_process_checks(item)

def discover_closure(run_ref,stage):
    """Fence current consumed bytes/sources; archival evidence stays byte-bound.

    Roles belong to edges, not paths. A byte-only visit never suppresses a
    separate expanding input edge to the same JSON, regardless of visit order.
    """
    if _ACTIVE.get() is not None:raise RuntimeError('closure discovery inside transaction')
    run=read(run_ref);root=Path(run['root']);pending=[(r,True) for r in [run_ref]+helper_closure()];found={};expanded=set()
    from staged_closure_namespaces_v1 import edges,consumed_edges
    import paired_staged_flow_v1 as flow
    for current in STAGES[:STAGES.index(stage)+1]:
        folder=flow.stage_path(root,current)
        if folder.exists():
            # Current producer authority comes from its sealed intent/request and
            # completed producer receipt, not a recursive walk of an active
            # controller's output directory. Lifecycle snapshots contain flattened
            # input refs whose byte-only roles must not become new authority.
            for name in ('stage-input.json','prepared/request.json','intent.json','verified.json','terminal.json'):
                path=folder/name
                if path.is_file():pending.append((_reference(path),True))
            for name in ('cpu-claim.json','dispatch.json','owner-lease.json',
                         'supervisor-spec.json','supervisor-exit.json','cleanup.json','cpu-release.json'):
                path=folder/name
                if path.is_file():pending.append((_reference(path),False))
            # Owned supervisor logs and unsealed native outputs are mutable while
            # executing. Their final refs and live identities are authenticated by
            # the independent cleanup verifier; they are never source inputs.
    while pending:
        r,expand=pending.pop()
        if not isinstance(r,dict) or set(r)!={'path','sha256'}:
            raise ValueError('exact path/hash reference required')
        # A repeated edge has the same already-checked canonical path and bytes.
        # Retain role escalation below, but do not hash shared catalog geometry
        # hundreds of times. Transaction entry/exit independently fence uniques.
        if r['path'] in found:
            if found[r['path']]!=r:raise ValueError('conflicting closure reference')
            p=Path(r['path'])
        else:
            p=checked(r);found[str(p)]=r
        if not expand or str(p) in expanded or p.suffix!='.json':continue
        expanded.add(str(p));value=read(r)
        contract=consumed_edges(value,__import__(__name__),stage)
        if contract is not None:
            children,leaves=contract
            pending.extend((leaf,False) for leaf in leaves)
            pending.extend((child,True) for child in children)
            continue
        host_refs,typed=edges(r,value,__import__(__name__))
        # Only the exact authenticated profile edge is image-local. An unrelated
        # host edge to that same JSON still expands and fails on missing assets.
        profiles={path:binding['profile'] for path,binding in typed.items()}
        pending.extend((child,child['path'] not in profiles) for child in host_refs)
        if isinstance(value,dict) and value.get('schemaVersion') in ('acg.fresh-mapping-toolchain.v1','acg.fresh-mapping-toolchain.v2'):
            base=Path(value['flowRoot'])
            for name,sha in value['flowInventory'].items():
                if Path(name).is_absolute() or '..' in Path(name).parts:raise ValueError('tool inventory path escape')
                pending.append((dict(path=str(base/name),sha256=sha),True))
    return [found[k] for k in sorted(found)]


def fenced_evaluate(run_ref,stage,compute):
    if _ACTIVE.get() is not None:return compute()
    refs=discover_closure(run_ref,stage)
    run=read(run_ref);recipe=read(run['recipe'])
    with transaction.VerificationTransaction(refs) as tx:
        token=_ACTIVE.set(dict(tx=tx,refs={r['path']:r for r in refs},run=run_ref,stage=stage,policy=recipe['commonLockSha256']))
        try:result=compute()
        finally:_ACTIVE.reset(token)
    if discover_closure(run_ref,stage)!=refs:raise ValueError('derived artifact/source closure changed')
    return result


def checked(ref):
    if not isinstance(ref, dict) or set(ref) != {'path', 'sha256'}:
        raise ValueError('exact path/hash reference required')
    if reference(ref['path']) != ref:
        raise ValueError('artifact bytes changed')
    return Path(ref['path'])


def read(ref):
    return json.loads(checked(ref).read_text())


def owned(ref, root):
    p = checked(ref)
    if not p.is_relative_to(Path(root)):
        raise ValueError('checkpoint/output is not owned by this stage')
    return p


_CLOSURE_CACHE = None


def helper_closure():
    """Pin transitive, statically imported local helpers without importing EDA."""
    global _CLOSURE_CACHE
    # Cache only the import graph. Every source byte is rehashed on every call;
    # any changed source invalidates the graph and discovers new local imports.
    if _CLOSURE_CACHE is not None:
        current = [reference(r['path']) for r in _CLOSURE_CACHE]
        if current == _CLOSURE_CACHE:
            return current
    base = Path(__file__).resolve().parent
    pending = [base / 'paired_staged_flow_v1.py', Path(__file__).resolve()]
    pending += [base / (name + '.py') for name in ADAPTERS.values()]
    # char_bridge loads this source through importlib, outside AST imports.
    pending.append(base.parent/'dtco'/'scan_libchar.py')
    seen = set()
    while pending:
        p = pending.pop().resolve()
        if p in seen:
            continue
        seen.add(p)
        tree = ast.parse(p.read_text())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name.split('.')[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module.split('.')[0]]
            for name in names:
                local = base / (name + '.py')
                if local.is_file() and local.resolve() not in seen:
                    pending.append(local)
    _CLOSURE_CACHE = [reference(p) for p in sorted(seen)]
    return [dict(r) for r in _CLOSURE_CACHE]


def producer(stage):
    if stage not in ADAPTERS:
        raise NotImplementedError(UNSUPPORTED.get(stage, 'unknown stage'))
    return importlib.import_module(ADAPTERS[stage])


def validate_inputs(common, branches):
    required = set(COMMON_REFS) | {'rtl', 'top'}
    if set(common) not in (required, required | {'nativeAccessPolicies'}):
        raise ValueError('exact shared inputs required; no checkpoint or branch override')
    if 'nativeAccessPolicies' in common:
        policies = common['nativeAccessPolicies']
        if not isinstance(policies, dict) or not policies:
            raise ValueError('nonempty common native-access policies required')
        for master, policy in policies.items():
            if (not isinstance(master, str) or not master or not isinstance(policy, dict)
                or set(policy) != {'sidecar', 'normalizedSha256', 'count', 'phase', 'profile', 'generationConfig', 'source', 'gds', 'lef'}
                or type(policy['count']) is not int or policy['count'] not in (1, 2)
                or type(policy['phase']) is not int or policy['phase'] not in (0, 1)
                or not isinstance(policy['normalizedSha256'], str)
                or not re.fullmatch('[0-9a-f]{64}', policy['normalizedSha256'])):
                raise ValueError('invalid common native-access policy')
            for name in ('sidecar', 'profile', 'generationConfig', 'source', 'gds', 'lef'):
                checked(policy[name])
    if not isinstance(common['top'], str) or not common['top']:
        raise ValueError('RTL top required')
    if not isinstance(common['rtl'], list) or not common['rtl']:
        raise ValueError('actual RTL source references required')
    for r in common['rtl']:
        if checked(r).suffix not in ('.v', '.sv'):
            raise ValueError('RTL inputs must be HDL, not a mapped checkpoint')
    for k in COMMON_REFS:
        checked(common[k])
    if checked(common['sdc']).suffix != '.sdc' or checked(common['rc']).suffix != '.tcl':
        raise ValueError('actual shared SDC and RC source required')
    toolchain_openroad(common)
    physical_support(common)
    if set(branches) != set(BRANCHES):
        raise ValueError('exactly two branches required')
    for b in BRANCHES:
        if set(branches[b]) != {'liberty', 'lef'}:
            raise ValueError('branch inputs are exactly Liberty and LEF')
        if checked(branches[b]['liberty']).suffix != '.lib' or checked(branches[b]['lef']).suffix != '.lef':
            raise ValueError('one selected merged Liberty and LEF required per branch')


def physical_support(common):
    """One shared source catalog; provider choice is derived by placement."""
    value=read(common['physicalSupport'])
    if (not isinstance(value,dict) or not {'schemaVersion','contactCatalog'}<=set(value)<= {'schemaVersion','contactCatalog','export','ppa'}
        or value.get('schemaVersion')!='acg.fresh-physical-support.v1'):
        raise ValueError('exact shared physical support catalog contract required')
    checked(value['contactCatalog'])
    for name in ('export','ppa'):
        if name in value:checked(value[name])
    return value


def toolchain_openroad(common):
    """Shared mapper-owned toolchain manifest; downstream uses its exact runtime.

    The fresh mapper is responsible for the flowInventory semantic closure;
    this verifier rehashes all immutable ref objects, including runtime refs.
    """
    tools = read(common['toolchain'])
    keys = {'schemaVersion', 'flowRoot', 'flowInventory', 'make', 'yosys', 'abc',
            'python', 'openroad', 'runtimeRefs', 'abcLoadSource'}
    version=tools.get('schemaVersion') if isinstance(tools,dict) else None
    expected=keys if version=='acg.fresh-mapping-toolchain.v1' else keys|{'frontend'}
    if version not in ('acg.fresh-mapping-toolchain.v1','acg.fresh-mapping-toolchain.v2') or set(tools)!=expected:
        raise ValueError('shared source-defined mapping toolchain required')
    if version=='acg.fresh-mapping-toolchain.v2':
        frontend=read(tools['frontend'])
        if (set(frontend)!={'schemaVersion','frontend','sourceManifest','preambleSource','defines'}
                or frontend.get('schemaVersion')!='acg.fresh-synthesis-frontend.v1'
                or frontend.get('frontend')!='slang' or frontend.get('defines')!=['SYNTHESIS']):
            raise ValueError('exact shared synthesis frontend required')
        manifest=read(frontend['sourceManifest'])
        if manifest.get('schemaVersion')!='acg.ibex-source-candidate.v1':
            raise ValueError('source-defined Ibex frontend manifest required')
        checked(frontend['preambleSource'])
    def walk(value):
        if isinstance(value, dict):
            if set(value) == {'path', 'sha256'}:
                checked(value)
            else:
                for item in value.values():
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
    walk(tools)
    checked(tools['openroad'])
    return tools['openroad']


def lock_value(recipe):
    return dict(schemaVersion='acg.paired-staged-common-lock.v1',
                common=recipe['common'], policy=recipe['policy'],
                stageOrder=recipe['stageOrder'], bounds=recipe['bounds'],
                helperClosure=recipe['helperClosure'])


def validate_recipe(ref):
    recipe = read(ref)
    if set(recipe) != {'schemaVersion', 'common', 'branches', 'policy', 'stageOrder',
                       'bounds', 'helperClosure', 'commonLockSha256'}:
        raise ValueError('recipe fields differ')
    validate_inputs(recipe['common'], recipe['branches'])
    if (recipe['schemaVersion'] != SCHEMA or recipe['policy'] != POLICY
            or recipe['stageOrder'] != list(STAGES) or recipe['bounds'] != BOUNDS
            or recipe['helperClosure'] != helper_closure()
            or recipe['commonLockSha256'] != digest(lock_value(recipe))):
        raise ValueError('common recipe/policy/helper closure differs')
    return recipe


def bind_effective(recipe,effective,stage):
    if stage=='rtl-map':
        if effective.get('recipe') is None or effective.get('commonLockSha256')!=recipe['commonLockSha256']:
            raise ValueError('fresh mapping common lock differs')
        for b in BRANCHES:
            if effective['branches'][b]['library']!=recipe['branches'][b]['liberty'] or effective['branches'][b]['lef']!=recipe['branches'][b]['lef']:
                raise ValueError('mapped selected library/LEF differs')
        return
    if effective.get('setRC')!=recipe['common']['rc'] or effective.get('openroad')!=toolchain_openroad(recipe['common']):raise ValueError('common runtime/RC differs')
    for b in BRANCHES:
        item=effective['branches'][b]
        if item.get('library')!=recipe['branches'][b]['liberty'] or item.get('lefs')!=[recipe['branches'][b]['lef']] or item.get('additionalLefs')!=[] or item.get('manifest',{}).get('renderedSdc')!=recipe['common']['sdc']:
            raise ValueError('selected Liberty/LEF/SDC differs')


def prepare_producer(stage,recipe,predecessor,output,stage_input=None):
    if stage_input is None:raise ValueError('actual current-run stage input required')
    return producer(stage).prepare(stage_input,Path(output).parent if stage in ('rtl-map','initial-placement') else output)


@transaction_verifier
def verify_producer(stage,request,receipt):
    module=producer(stage);req=read(request)
    if stage=='rtl-map':
        if req.get('bounds')!=BOUNDS[stage] or req.get('executionProfile')!='paired-rtl-map':
            raise ValueError('mapping-only tiny evidence cannot complete production stage')
        return module.verify(request,receipt)
    if stage=='initial-placement':
        effective,branches=module.verify(req['stageInput'],receipt)
        return module.repair_inputs(request,receipt),branches
    result=module.verify(req['stageInput'],receipt)
    if not isinstance(result,dict) or result.get('request')!=request or result.get('receipt')!=receipt or result.get('eligibleForFlow') is not False or result.get('eligibleForPpa') is not False:raise ValueError('fresh producer verification identity differs')
    return result['effective'],result['branches']


def verify_native(stage,recipe,request_ref,receipt_ref,native_root):
    effective,outputs=verify_producer(stage,request_ref,receipt_ref);bind_effective(recipe,effective,stage)
    if set(outputs)!=set(BRANCHES):raise ValueError('two actual branch outputs required')
    result={}
    for b,item in outputs.items():
        if stage=='rtl-map':
            result[b]={k:item[k] for k in ('mappedJson','mappedVerilog')}
            for r in result[b].values():owned(r,Path(native_root)/b)
        else:
            folder=Path(native_root)/(b+'-place' if stage=='placement' else b)
            checkpoint=item['placedCheckpoint'] if stage=='initial-placement' else item['checkpoint']
            owned(checkpoint,folder);result[b]=dict(checkpoint=checkpoint)
    return result


def assert_finite_time(value, maximum):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= maximum:
        raise ValueError('bounded finite time required')


def native_argv(stage,request_ref,branch,native_root):
    module=producer(stage);request=read(request_ref)
    work=Path(native_root)/(branch+'-place' if stage=='placement' else branch)
    if stage=='rtl-map':return request['rendered'][branch]['argv']
    if stage=='placement':return module.stage_argv(request,request_ref,branch,work)
    if stage=='repair':return module.stage_argv(request,request_ref,branch,'insert',work)
    if stage=='initial-placement':return module.native_argv(request_ref,branch,work)
    return module.argv(request,request_ref,branch,work)


def owner_lease(stage,request_ref,native_root,cpu):
    request=read(request_ref);bound=BOUNDS[stage]
    if type(cpu) is not int or cpu<0:raise ValueError('one actual CPU required')
    if stage=='initial-placement':return producer(stage).lease_shape(request_ref,native_root,cpu)
    if stage=='rtl-map':return dict(schemaVersion='acg.fresh-mapping-allocation.v1',task=request['executionProfile'],request=request_ref,output=str(native_root),bounds=bound,threads=1,cpu=cpu)
    task={'initial-placement':'fresh-initial-placement-v1','repair':'fresh-pre-cts-repair-v1','floorplan':'fresh-repaired-area-floorplan-v1','placement':'fresh-repaired-area-placement-v1','cts':'fresh-cts-v1'}[stage]
    calls=bound.get('nativeSecondsPerCall',[bound.get('branchNativeSeconds')]*2)
    return dict(schemaVersion='acg.scheduler.allocation.v1',task=task,plan=request_ref,planSha256=request_ref['sha256'],output=str(native_root),threads=1,serialCalls=2,nativeSecondsPerCall=calls,cleanupSecondsPerCall=bound.get('cleanupSecondsPerCall',bound.get('cleanupSeconds')),wallSeconds=bound['wallSeconds'],maxSeconds=bound['wallSeconds'],noRetry=True,cpu=cpu)


def validate_owner_lease(stage,request_ref,lease_ref,native_root):
    value=read(lease_ref)
    if type(value.get('cpu')) is not int or canonical(value)!=canonical(owner_lease(stage,request_ref,native_root,value['cpu'])):raise ValueError('exact owner lease/request/output/budget required')
    return value


def live_group_members(pgid):
    """Fresh read-only OS observation, independent of receipt cleanup booleans."""
    if not Path('/proc/self/stat').is_file():
        raise ValueError('Linux process cleanup observation unavailable')
    members = []
    for path in Path('/proc').glob('[0-9]*/stat'):
        try:
            fields = path.read_text().rsplit(')', 1)[1].split()
            if int(fields[2]) == pgid and fields[0] != 'Z':
                members.append(int(path.parent.name))
        except FileNotFoundError:
            continue
        except (OSError, ValueError, IndexError) as error:
            raise ValueError('process cleanup observation incomplete') from error
    return sorted(members)


def verify_terminal_cleanup(stage, request_ref, receipt_ref, lease_ref, native_root, logs):
    """Authenticate failed OR successful cleanup, without scientific promotion.

    The coordinator seals these receipt/log bytes when execute returns/raises.
    A missing process identity remains UNKNOWN; absence alone cannot invent an
    acquisition. Existing producer source owns argv/registration/group cleanup.
    """
    # Cleanup authentication is independent of scientific success and must not
    # recursively call producer.recheck/flow.verify_stage. Current request/source
    # refs are authenticated directly; scientific provenance is fenced separately.
    request=read(request_ref)
    for r in references(request):checked(r)
    validate_owner_lease(stage, request_ref, lease_ref, native_root)
    receipt = read(receipt_ref)
    if (receipt.get('request') != request_ref or receipt.get('lease') != lease_ref
            or receipt.get('eligibleForFlow') is not False
            or receipt.get('eligibleForPpa') is not False):
        raise ValueError('terminal receipt request/lease/scope differs')
    items = receipt.get('branches', {})
    if set(items) not in ({'reference'}, set(BRANCHES)) or set(logs) != set(items):
        raise ValueError('terminal ordered branch/process evidence missing')
    result = {}
    for branch, item in items.items():
        process = item.get('process', {})
        pid, pgid = process.get('pid'), process.get('pgid')
        if (type(pid) is not int or pid <= 0 or pgid != pid
                or process.get('argv') != native_argv(stage, request_ref, branch, native_root)
                or process.get('groupAbsent') is not True or process.get('liveMembers') != []):
            raise ValueError('terminal native process identity/cleanup differs')
        elapsed = process.get('elapsedSeconds')
        if type(elapsed) not in (float, int) or not math.isfinite(elapsed) or elapsed < 0:
            raise ValueError('terminal process elapsed missing')
        log_name = branch + ('-place' if stage == 'placement' else '') + '.log'
        if stage=='rtl-map':log_name=branch+'/native.log'
        if owned(logs[branch], native_root) != Path(native_root) / log_name:
            raise ValueError('terminal native log differs')
        if live_group_members(pgid):
            raise ValueError('owned native group still live despite cleanup claim')
        result[branch] = dict(pid=pid, pgid=pgid, nativeLog=logs[branch])
    checked(receipt_ref)
    checked(lease_ref)
    return dict(status='TERMINAL_NATIVE_GROUPS_CLEAN', branches=result,
                scientificStatus=receipt.get('status'), eligibleForFlow=False,
                eligibleForPpa=False)
