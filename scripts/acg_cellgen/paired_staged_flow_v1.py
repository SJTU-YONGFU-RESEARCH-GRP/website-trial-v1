"""Offline pair-stage dispatcher. Not wired to API/runtime or admission.

Native execution is explicit through dispatch_stage and requires an exact reviewed
owner allocation. No running scheduler issuance service is required.
Fresh adapters are registered for the implemented structural prefix only.
There is deliberately no receipt/checkpoint import operation.
"""
import sys
# The frozen outer supervisor sanitizes its environment. Disable local bytecode
# before importing the pinned producer closure in this dedicated controller.
sys.dont_write_bytecode = True
import contextlib
import contextvars
import fcntl
import json
import os
import uuid
import hashlib
import base64
import math
import signal
import subprocess
import time
from pathlib import Path
import paired_stage_provenance_v1 as proof


def write_new(path, value):
    if proof._ACTIVE.get() is not None:
        raise RuntimeError('publication inside verification transaction')
    p = Path(path)
    if not p.is_absolute() or p.resolve() != p:
        raise ValueError('canonical exclusive output required')
    with p.open('x') as stream:
        stream.write(json.dumps(value, indent=2, allow_nan=False) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    return proof.reference(p)


def create_recipe(common, branches, output):
    proof.validate_inputs(common, branches)
    recipe = dict(schemaVersion=proof.SCHEMA, common=common, branches=branches,
                  policy=proof.POLICY, stageOrder=list(proof.STAGES),
                  bounds=proof.BOUNDS, helperClosure=proof.helper_closure())
    recipe['commonLockSha256'] = proof.digest(proof.lock_value(recipe))
    return write_new(output, recipe)


def create_run(recipe_ref, output_root, resource_pool_ref=None):
    recipe = proof.validate_recipe(recipe_ref)
    if resource_pool_ref is not None:validate_resource_pool(resource_pool_ref)
    root = Path(output_root)
    if not root.is_absolute() or root.resolve() != root:
        raise ValueError('canonical fresh run root required')
    root.mkdir(mode=0o700, parents=False, exist_ok=False)
    return write_new(root / 'run.json', dict(schemaVersion=proof.SCHEMA,
        runId=str(uuid.uuid4()), root=str(root), recipe=recipe_ref, resourcePool=resource_pool_ref,
        commonLockSha256=recipe['commonLockSha256'], eligibleForFlow=False,
        eligibleForPpa=False))


@proof.transaction_verifier
def context(run_ref):
    run = proof.read(run_ref)
    if set(run) != {'schemaVersion', 'runId', 'root', 'recipe', 'commonLockSha256',
                    'eligibleForFlow', 'eligibleForPpa', 'resourcePool'}:
        raise ValueError('run fields differ')
    root = Path(run['root'])
    if (run['schemaVersion'] != proof.SCHEMA or str(uuid.UUID(run['runId'])) != run['runId']
            or proof.checked(run_ref) != root / 'run.json'
            or root.resolve() != root or run['eligibleForFlow'] is not False
            or run['eligibleForPpa'] is not False):
        raise ValueError('run identity/root/scope differs')
    if run['resourcePool'] is not None:validate_resource_pool(run['resourcePool'])
    recipe = proof.validate_recipe(run['recipe'])
    if run['commonLockSha256'] != recipe['commonLockSha256']:
        raise ValueError('run common lock differs')
    return run, recipe, root


_LOCKED_ROOTS=contextvars.ContextVar('paired_locked_roots',default=frozenset())

@contextlib.contextmanager
def locked(root):
    """Re-entrant within one synchronous coordinator operation, OS-exclusive."""
    key=str(root);current=_LOCKED_ROOTS.get()
    if key in current:
        yield
        return
    with (root / '.coordinator.lock').open('a') as handle:
        fcntl.flock(handle,fcntl.LOCK_EX)
        token=_LOCKED_ROOTS.set(current|{key})
        try:yield
        finally:_LOCKED_ROOTS.reset(token)


def validate_resource_pool(pool_ref):
    pool=proof.read(pool_ref)
    if (set(pool)!={'schemaVersion','allowedCPUs','maxConcurrent','threadsPerNative','lockRoot','externalOwners'}
            or pool['schemaVersion']!='acg.fresh-stage-resource-pool.v1'
            or pool['allowedCPUs']!=list(range(10,20)) or pool['maxConcurrent']!=10
            or pool['threadsPerNative']!=1):raise ValueError('exact reviewed distinct-core pool required')
    path=Path(pool['lockRoot'])
    if not path.is_absolute() or path.resolve()!=path or not path.is_dir():raise ValueError('existing canonical shared CPU lock root required')
    owners=pool['externalOwners']
    if not isinstance(owners,list) or any(set(x)!={'cpu','owner'} or type(x['cpu']) is not int or x['cpu'] not in pool['allowedCPUs'] for x in owners):raise ValueError('explicit pinned external CPU owners required')
    if len({x['cpu'] for x in owners})!=len(owners):raise ValueError('ambiguous external CPU owners')
    for item in owners:proof.checked(item['owner'])
    return pool


def _prior_cpu_owner_clean(owner_path, cpu):
    """Durable owner pointer survives dispatcher SIGKILL and released flock."""
    if not owner_path.exists():return True
    if owner_path.is_symlink():raise ValueError('CPU owner pointer cannot be a symlink')
    old=proof.read(proof.reference(owner_path))
    if set(old)!={'claim'}:raise ValueError('malformed durable CPU owner')
    claim=proof.read(old['claim'])
    if (set(claim)!={'schemaVersion','run','stage','pool','cpu','ownerPid'}
            or claim['schemaVersion']!='acg.fresh-stage-cpu-claim.v1' or claim['cpu']!=cpu):
        raise ValueError('durable CPU claim identity differs')
    # Cleanup recovery deliberately avoids current scientific source validation.
    old_run=proof.read(claim['run']);old_root=Path(old_run['root'])
    if proof.checked(claim['run'])!=old_root/'run.json' or old_root.resolve()!=old_root:
        raise ValueError('CPU owner run root differs')
    expected=stage_path(old_root,claim['stage'])/'cpu-claim.json'
    if proof.checked(old['claim'])!=expected:raise ValueError('CPU claim outside owning attempt')
    release=expected.with_name('cpu-release.json')
    if not release.is_file():return False
    value=proof.read(proof.reference(release))
    if (set(value)!={'schemaVersion','claim','status','cleanup'}
            or value['schemaVersion']!='acg.fresh-stage-cpu-release.v1'
            or value['claim']!=old['claim'] or value['status']!='OWNED_SUPERVISOR_CLEAN'):
        raise ValueError('durable CPU release differs')
    # Re-run real supervisor/native identity + current absence, never trust a
    # historical release status or the now-dead dispatcher's PID.
    import fresh_stage_cleanup_reaudit_v1 as cleanup_only
    return cleanup_only.verify_release(old['claim'],value['cleanup'])==value['cleanup']


def acquire_cpu(run_ref,stage):
    """Private allocation. Durable attempt identity outlives the parent flock."""
    run,_,root=context(run_ref)
    if run['resourcePool'] is None:raise NotImplementedError('run has no reviewed CPU resource pool')
    pool=validate_resource_pool(run['resourcePool']);blocked={x['cpu'] for x in pool['externalOwners']}
    for cpu in pool['allowedCPUs']:
        if cpu in blocked:continue
        lock_path=Path(pool['lockRoot'])/('cpu-%d.lock'%cpu)
        if lock_path.is_symlink():raise ValueError('CPU owner lock cannot be a symlink')
        handle=lock_path.open('a+');keep=False
        try:
            try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:continue
            owner_path=Path(pool['lockRoot'])/('cpu-%d-owner.json'%cpu)
            if not _prior_cpu_owner_clean(owner_path,cpu):continue
            claim=write_new(stage_path(root,stage)/'cpu-claim.json',dict(schemaVersion='acg.fresh-stage-cpu-claim.v1',
                run=run_ref,stage=stage,pool=run['resourcePool'],cpu=cpu,ownerPid=os.getpid()))
            # Publish and fsync durable ownership BEFORE starting any process.
            temporary=owner_path.with_name(owner_path.name+'.'+str(os.getpid()))
            with temporary.open('x') as stream:
                json.dump(dict(claim=claim),stream);stream.flush();os.fsync(stream.fileno())
            os.replace(temporary,owner_path)
            directory=os.open(str(owner_path.parent),os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(directory)
            finally:os.close(directory)
            keep=True
            return dict(cpu=cpu,claim=claim,handle=handle)
        finally:
            if not keep:handle.close()
    raise RuntimeError('reviewed CPU pool exhausted or prior ownership/cleanup ambiguous')


def release_cpu(allocation,cleanup_ref):
    """Only a freshly reproduced owned cleanup receipt releases the CPU."""
    claim_ref=allocation['claim'];claim=proof.read(claim_ref)
    actual=cleanup_receipt(claim['run'],claim['stage'])
    if actual!=cleanup_ref:raise ValueError('CPU release cleanup differs from actual owned attempt')
    result=write_new(Path(claim_ref['path']).with_name('cpu-release.json'),dict(
        schemaVersion='acg.fresh-stage-cpu-release.v1',claim=claim_ref,
        status='OWNED_SUPERVISOR_CLEAN',cleanup=actual))
    allocation['handle'].close()
    return result


def stage_path(root, stage):
    if stage not in proof.STAGES:
        raise ValueError('unknown stage')
    return root / ('%02d-%s' % (proof.STAGES.index(stage), stage))


def cancelled(root, run_ref):
    path = root / 'cancel.json'
    if path.exists():
        item = proof.read(proof.reference(path))
        if item.get('run') != run_ref:
            raise ValueError('cancellation belongs to another run')
        return True
    return False


def predecessor(run_ref, stage):
    run, _, root = context(run_ref)
    index = proof.STAGES.index(stage)
    if not index:
        return None
    prev = proof.STAGES[index - 1]
    # Recursive re-evaluation, including both branches and cleanup; never
    # authorize a barrier solely from a stored stage status.
    actual = verify_stage(run_ref, prev)
    seal = proof.reference(stage_path(root, prev) / 'verified.json')
    if proof.read(seal) != actual:
        raise ValueError('published predecessor seal does not reproduce')
    return seal


def identity(run_ref, stage, previous):
    run, _, _ = context(run_ref)
    return dict(schemaVersion=proof.SCHEMA, run=run_ref, runId=run['runId'],
                recipe=run['recipe'], commonLockSha256=run['commonLockSha256'],
                stage=stage, predecessor=previous)


def validate_intent(run_ref, stage, previous):
    _, _, root = context(run_ref)
    folder = stage_path(root, stage)
    intent_ref = proof.reference(folder / 'intent.json')
    item = proof.read(intent_ref)
    expected = identity(run_ref, stage, previous)
    if any(item.get(k) != v for k, v in expected.items()):
        raise ValueError('cross-run/stage/recipe/predecessor intent differs')
    input_ref = proof.reference(folder / 'stage-input.json')
    if item.get('stageInput') != input_ref or proof.read(input_ref) != expected:
        raise ValueError('immutable stage input identity differs')
    if item.get('status') == 'UNSUPPORTED':
        if item != dict(expected, stageInput=input_ref, status='UNSUPPORTED', reason=proof.UNSUPPORTED.get(stage)):
            raise ValueError('unsupported intent differs')
        return intent_ref, item
    if (stage not in proof.ADAPTERS or set(item) != set(expected) | {
            'stageInput', 'status', 'producerRequest', 'nativeRoot', 'bounds', 'adapter'}
            or item['status'] != 'PREPARED'
            or item['adapter'] != proof.ADAPTERS[stage]
            or item['bounds'] != proof.BOUNDS[stage]
            or item['nativeRoot'] != str(folder / 'native')):
        raise ValueError('prepared adapter/path/bounds differ')
    proof.owned(item['producerRequest'], folder / 'prepared')
    # Existing producers already carry deep predecessor provenance. Require
    # the immediate pair edge too, rather than accepting a historical request.
    prior = proof.read(previous) if previous is not None else None
    request = proof.read(item['producerRequest'])
    if request.get('bounds') != proof.BOUNDS[stage]:
        raise ValueError('producer actual bounds differ from production recipe')
    if previous is None:
        if request.get('intent') != input_ref:
            raise ValueError('first producer must bind this current-run stage input')
        return intent_ref, item
    if request.get('stageInput') != input_ref or request.get('predecessor') != previous:
        raise ValueError('producer current-run predecessor differs')
    keys = {'floorplan': ('repairRequest', 'repairReceipt'),
            'placement': ('floorplanRequest', 'floorplanReceipt'),
            'cts': ('placementRequest', 'placementReceipt')}.get(stage)
    if keys and (request.get(keys[0]) != prior['producerRequest']
                 or request.get(keys[1]) != prior['producerReceipt']):
        raise ValueError('producer request imports a different predecessor')
    if proof.producer(stage).BOUNDS != proof.BOUNDS[stage]:
        raise ValueError('producer budget changed')
    return intent_ref, item


def prepare_stage(run_ref, stage):
    _, recipe, root = context(run_ref)
    with locked(root):
        if cancelled(root, run_ref):
            raise RuntimeError('cancellation blocks dispatch/preparation')
        previous = predecessor(run_ref, stage)
        folder = stage_path(root, stage)
        if folder.exists():
            # A crash after exclusive directory creation cannot cause an
            # implicit second preparation or native attempt on restart.
            return validate_intent(run_ref, stage, previous)[0]
        folder.mkdir()
        item = identity(run_ref, stage, previous)
        input_ref = write_new(folder / 'stage-input.json', item)
        item['stageInput'] = input_ref
        if stage not in proof.ADAPTERS:
            item.update(status='UNSUPPORTED', reason=proof.UNSUPPORTED[stage])
        else:
            prior = proof.read(previous) if previous is not None else None
            request = proof.prepare_producer(stage, recipe, prior,
                                             folder / 'prepared' / 'request.json', input_ref)
            item.update(status='PREPARED', producerRequest=request,
                        nativeRoot=str(folder / 'native'), bounds=proof.BOUNDS[stage],
                        adapter=proof.ADAPTERS[stage])
        result = write_new(folder / 'intent.json', item)
        validate_intent(run_ref, stage, previous)
        return result


def _launch_supervisor(spec_ref,run_ref,root):
    """Actual parent wait witness. Never accepts process evidence from a client."""
    import fresh_invocation_supervisor_v1 as supervisor
    spec=proof.read(spec_ref)
    argv=[spec['python']['path'],str(Path(supervisor.__file__).absolute()),spec_ref['path'],spec_ref['sha256']]
    start=time.monotonic();process=None;identity=None;received=[];timed_out=False
    signals={signal.SIGTERM,signal.SIGINT,signal.SIGALRM};handlers={};cleaning=False
    prior_mask=signal.pthread_sigmask(signal.SIG_BLOCK,signals)
    prior_affinity=os.sched_getaffinity(0)
    def cancel(sig,frame):received.append(sig)
    log=Path(spec['output']).parent/'supervisor-parent.log'
    try:
        for sig in signals:handlers[sig]=signal.signal(sig,cancel)
        os.sched_setaffinity(0,{spec['cpu']})
        try:
            with log.open('xb') as stream:
                process=subprocess.Popen(argv,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True,
                    preexec_fn=lambda:signal.pthread_sigmask(signal.SIG_SETMASK,prior_mask))
                fields=Path('/proc/%d/stat'%process.pid).read_text().rsplit(')',1)[1].split()
                identity=dict(pid=process.pid,pgid=process.pid,startTicks=fields[19])
        finally:
            os.sched_setaffinity(0,prior_affinity)
            signal.pthread_sigmask(signal.SIG_SETMASK,prior_mask)
        # Reserve cleanup within the SAME externally measured whole wall bound.
        deadline=start+spec['wallSeconds'];stop=deadline-spec['cleanupSeconds']
        while process.poll() is None:
            if received or cancelled(root,run_ref):
                if not received:received.append(signal.SIGTERM)
                break
            if time.monotonic()>=stop:timed_out=True;break
            time.sleep(min(.1,max(0,stop-time.monotonic())))
    finally:
        cleaning=True
        signal.pthread_sigmask(signal.SIG_BLOCK,signals)
        try:
            if process is not None:
                # Give the standalone subreaper its cleanup reserve first.
                if process.poll() is None:
                    try:os.killpg(process.pid,signal.SIGTERM)
                    except ProcessLookupError:pass
                    try:process.wait(timeout=max(.01,start+spec['wallSeconds']-time.monotonic()-.1))
                    except subprocess.TimeoutExpired:pass
                # Always close the registered group even after leader exit.
                try:os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                try:process.wait(timeout=.1)
                except subprocess.TimeoutExpired:pass
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK,prior_mask)
            for sig,handler in handlers.items():signal.signal(sig,handler)
    if process is None or identity is None:raise RuntimeError('supervisor launch identity unavailable; CPU remains owned')
    absent=not proof.live_group_members(identity['pgid'])
    witness=dict(argv=argv,exitCode=process.returncode,elapsedSeconds=time.monotonic()-start,
        timedOut=timed_out,cancelled=bool(received),groupAbsent=absent)
    completion_path=Path(spec['output'])/'completion.json'
    if not completion_path.is_file():raise RuntimeError('supervisor completion unavailable; CPU remains owned')
    return dict(spec=spec_ref,completion=proof.reference(completion_path),parentExit=witness,
                supervisorIdentity=identity)


def dispatch_stage(run_ref,stage):
    """One internally owned attempt; no lease or process proof supplied by caller."""
    import fresh_invocation_supervisor_v1 as supervisor
    if proof._ACTIVE.get() is not None:raise RuntimeError('native authorization inside verification transaction')
    _,recipe,root=context(run_ref)
    with locked(root):
        if cancelled(root,run_ref):raise RuntimeError('cancelled: no dispatch')
        previous=predecessor(run_ref,stage)
        intent_ref,intent=validate_intent(run_ref,stage,previous)
        if intent['status']!='PREPARED':raise NotImplementedError(intent['reason'])
        folder=stage_path(root,stage)
        if (folder/'dispatch.json').exists():raise RuntimeError('attempt already dispatched; no automatic retry')
        if Path(intent['nativeRoot']).exists():raise ValueError('exclusive native output already exists')
        allocation=acquire_cpu(run_ref,stage)
        lease=proof.owner_lease(stage,intent['producerRequest'],intent['nativeRoot'],allocation['cpu'])
        lease_ref=write_new(folder/'owner-lease.json',lease)
        proof.validate_owner_lease(stage,intent['producerRequest'],lease_ref,intent['nativeRoot'])
        dispatch_ref=write_new(folder/'dispatch.json',dict(identity(run_ref,stage,previous),intent=intent_ref,
            lease=lease_ref,controllerPid=os.getpid(),status='ATTEMPTED_NO_AUTOMATIC_RETRY'))
        tools=proof.read(recipe['common']['toolchain'])
        # Complete immutable execution inputs before native launch; newly generated
        # process outputs are not passed off as preexisting source authority.
        inputs=proof.discover_closure(run_ref,stage)
        spec=supervisor.specification(intent['producerRequest'],lease_ref,tools['python'],
            proof.reference(Path(__file__).absolute()),stage,intent['nativeRoot'],allocation['cpu'],
            proof.BOUNDS[stage]['wallSeconds'],folder/'supervisor',lease,inputs=inputs,cleanup_seconds=3)
        spec_ref=write_new(folder/'supervisor-spec.json',spec)
    # Native does not hold the coordinator publication lock; cancel can commit.
    observation=_launch_supervisor(spec_ref,run_ref,root)
    with locked(root):
        write_new(folder/'supervisor-exit.json',dict(schemaVersion='acg.fresh-stage-supervisor-exit.v1',
            run=run_ref,stage=stage,dispatch=dispatch_ref,**observation))
        # Cleanup and resource release are independent of scientific PASS.
        clean=cleanup_receipt(run_ref,stage)
        release_cpu(allocation,clean)
        supervisor.verify(spec_ref,observation['completion'],observation['parentExit'])
        if cancelled(root,run_ref):raise RuntimeError('cancelled: no successor publication')
        candidate=check_stage(run_ref,stage)
        return dict(execution=dict(dispatch=dispatch_ref,spec=spec_ref,
            completion=observation['completion'],parentObservation=proof.reference(folder/'supervisor-exit.json'),
            cleanup=clean),candidate=candidate)


@proof.transaction_verifier
def evaluate_stage(run_ref, stage, receipt_ref=None):
    _, recipe, root = context(run_ref)
    previous = predecessor(run_ref, stage)
    intent_ref, intent = validate_intent(run_ref, stage, previous)
    if intent['status'] != 'PREPARED':
        raise NotImplementedError(intent['reason'])
    folder = stage_path(root, stage)
    dispatch_ref = proof.reference(folder / 'dispatch.json')
    dispatch = proof.read(dispatch_ref)
    expected = dict(identity(run_ref, stage, previous), intent=intent_ref)
    if (set(dispatch) != set(expected) | {'lease', 'controllerPid', 'status'}
            or any(dispatch.get(k) != v for k, v in expected.items())
            or dispatch['status'] != 'ATTEMPTED_NO_AUTOMATIC_RETRY'
            or type(dispatch['controllerPid']) is not int or dispatch['controllerPid'] <= 0):
        raise ValueError('dispatch identity differs')
    proof.checked(dispatch['lease'])
    actual_ref = proof.reference(Path(intent['nativeRoot']) / 'receipt.json')
    if receipt_ref is not None and receipt_ref != actual_ref:
        raise ValueError('receipt/checkpoint injection outside exclusive stage output')
    receipt = proof.read(actual_ref)
    if receipt.get('lease') != dispatch['lease']:
        raise ValueError('actual receipt used a different scheduler lease')
    branches = proof.verify_native(stage, recipe, intent['producerRequest'],
                                   actual_ref, intent['nativeRoot'])
    # Recheck all shared inputs/helper bytes after potentially expensive native
    # artifact reads. Both branches must succeed before publishing this seal.
    context(run_ref)
    proof.checked(intent_ref)
    proof.checked(actual_ref)
    result = dict(identity(run_ref, stage, previous), status='VERIFIED_PAIR_STAGE',
                  intent=intent_ref, dispatch=dispatch_ref,
                  producerRequest=intent['producerRequest'], producerReceipt=actual_ref,
                  branches=branches, eligibleForFlow=False, eligibleForPpa=False)
    return result



def check_stage(run_ref,stage):
    """Read-only host result. It cannot publish a successor authorization seal."""
    if proof._ACTIVE.get() is not None:
        return evaluate_stage(run_ref,stage)
    _,_,root=context(run_ref)
    with locked(root):
        if cancelled(root,run_ref):raise ValueError('cancelled run cannot be checked as ready')
        result=proof.fenced_evaluate(run_ref,stage,lambda:evaluate_stage(run_ref,stage))
        for current in proof.STAGES[:proof.STAGES.index(stage)+1]:
            verify_cleanup(run_ref,current)
            supervisor_cleanup(run_ref,current)
        if cancelled(root,run_ref):raise ValueError('cancelled during read-only stage verification')
        data=(json.dumps(result,indent=2,allow_nan=False)+'\n').encode('utf-8')
        return dict(path=str(stage_path(root,stage)/'verified.json'),sha256=hashlib.sha256(data).hexdigest(),
                    bytesBase64=base64.b64encode(data).decode('ascii'))


def verify_stage(run_ref, stage, receipt_ref=None):
    """Read-only scientific evaluation; only the owner journal publishes seals.

    Nested producer calls return provisional values inside the complete fence.
    An existing seal is checked for consistency but is never created here.
    """
    if proof._ACTIVE.get() is not None:
        return evaluate_stage(run_ref, stage, receipt_ref)
    _, _, root = context(run_ref)
    with locked(root):
        if cancelled(root, run_ref):
            raise ValueError('cancelled run cannot verify a stage')
        result = proof.fenced_evaluate(run_ref, stage,
            lambda: evaluate_stage(run_ref, stage, receipt_ref))
        # Always repeat live observations outside memoization. Every ancestor
        # is checked because cached scientific success never proves cleanup.
        for current in proof.STAGES[:proof.STAGES.index(stage)+1]:
            verify_cleanup(run_ref,current)
            supervisor_cleanup(run_ref,current)
        if cancelled(root, run_ref):
            raise ValueError('cancellation blocks stage verification')
        path = stage_path(root,stage) / 'verified.json'
        if path.exists():
            if proof.read(proof.reference(path)) != result:
                raise ValueError('verified stage mutated or no longer reproduces')
        return result

def request_cancel(run_ref, reason):
    _, _, root = context(run_ref)
    if not isinstance(reason, str) or not reason:
        raise ValueError('cancellation reason required')
    with locked(root):
        path = root / 'cancel.json'
        if not path.exists():
            write_new(path, dict(run=run_ref, reason=reason))
    return cancellation_status(run_ref)


def seal_terminal(run_ref, stage, intent, previous):
    """Observe immutable native receipt/log bytes on controller return, even FAIL."""
    _, _, root = context(run_ref)
    folder = stage_path(root, stage)
    receipt_path = Path(intent['nativeRoot']) / 'receipt.json'
    receipt_ref, logs = None, {}
    if receipt_path.is_file():
        receipt_ref = proof.reference(receipt_path)
        receipt = proof.read(receipt_ref)
        for branch in receipt.get('branches', {}):
            if branch not in proof.BRANCHES:
                continue
            name = branch + ('-place' if stage == 'placement' else '') + '.log'
            log_path = Path(intent['nativeRoot']) / (branch+'/native.log' if stage=='rtl-map' else name)
            if log_path.is_file():
                logs[branch] = proof.reference(log_path)
    write_new(folder / 'terminal.json', dict(identity(run_ref, stage, previous),
        dispatch=proof.reference(folder / 'dispatch.json'), producerReceipt=receipt_ref,
        nativeLogs=logs, status='CONTROLLER_RETURNED_NOT_A_SCIENTIFIC_VERDICT'))


def verify_cleanup(run_ref, stage):
    _, _, root = context(run_ref)
    folder = stage_path(root,stage)
    stored = proof.read(proof.reference(folder/'intent.json'))
    previous = stored['predecessor']
    intent_ref,intent = validate_intent(run_ref,stage,previous)
    dispatch_ref = proof.reference(folder / 'dispatch.json')
    dispatch = proof.read(dispatch_ref)
    expected = dict(identity(run_ref, stage, previous), intent=intent_ref)
    if (any(dispatch.get(k) != v for k, v in expected.items())
            or dispatch.get('status') != 'ATTEMPTED_NO_AUTOMATIC_RETRY'):
        raise ValueError('cleanup dispatch identity differs')
    terminal = proof.read(proof.reference(folder / 'terminal.json'))
    expected = identity(run_ref, stage, previous)
    if (set(terminal) != set(expected) | {'dispatch', 'producerReceipt', 'nativeLogs', 'status'}
            or any(terminal.get(k) != v for k, v in expected.items())
            or terminal['dispatch'] != dispatch_ref
            or terminal['status'] != 'CONTROLLER_RETURNED_NOT_A_SCIENTIFIC_VERDICT'):
        raise ValueError('terminal observer identity differs')
    if terminal['producerReceipt'] is None:
        # A controller can fail during host preflight before a producer receipt
        # exists. Only the authenticated whole-invocation descendant audit can
        # establish cleanup in that case; no scientific result is manufactured.
        whole=supervisor_cleanup(run_ref,stage)
        if (whole['result'].get('status') == 'SUCCESS' or terminal['nativeLogs']
                or (Path(intent['nativeRoot'])/'receipt.json').exists()):
            raise ValueError('missing producer receipt contradicts completed controller artifacts')
        return dict(status='FAILED_CONTROLLER_OWNED_TREE_CLEAN',
            supervisorObservation=whole['observation'],producerReceipt=None,
            eligibleForFlow=False,eligibleForPpa=False)
    expected_path = Path(intent['nativeRoot']) / 'receipt.json'
    if proof.checked(terminal['producerReceipt']) != expected_path:
        raise ValueError('terminal receipt is outside this stage')
    result = proof.verify_terminal_cleanup(stage, intent['producerRequest'],
        terminal['producerReceipt'], dispatch['lease'], intent['nativeRoot'], terminal['nativeLogs'])
    context(run_ref)
    return result



def supervisor_cleanup(run_ref, stage):
    """Authenticate parent-owned observation plus fresh supervisor/native absence.

    This is deliberately separate from scientific SUCCESS. The record is written
    only by dispatch after actual wait; no CLI operation accepts a witness object.
    """
    import fresh_invocation_supervisor_v1 as supervisor
    _, _, root = context(run_ref)
    folder = stage_path(root, stage)
    intent_ref = proof.reference(folder/'intent.json')
    intent = proof.read(intent_ref)
    dispatch_ref = proof.reference(folder/'dispatch.json')
    dispatch = proof.read(dispatch_ref)
    observed_ref = proof.reference(folder/'supervisor-exit.json')
    observed = proof.read(observed_ref)
    expected = {'schemaVersion','run','stage','dispatch','spec','completion','parentExit','supervisorIdentity'}
    if (set(observed) != expected or observed['schemaVersion'] != 'acg.fresh-stage-supervisor-exit.v1'
            or observed['run'] != run_ref or observed['stage'] != stage
            or observed['dispatch'] != dispatch_ref):
        raise ValueError('supervisor parent observation identity differs')
    spec = proof.read(observed['spec'])
    if (spec['request'] != intent['producerRequest'] or spec['lease'] != dispatch['lease']
            or spec['stage'] != stage or spec['nativeRoot'] != intent['nativeRoot']
            or spec['runner'] != proof.reference(Path(__file__).absolute())):
        raise ValueError('supervisor spec differs from exact dispatched stage')
    proof.owned(observed['spec'],folder)
    proof.owned(observed['completion'],folder/'supervisor')
    identity = observed['supervisorIdentity']
    if (set(identity) != {'pid','pgid','startTicks'} or type(identity['pid']) is not int
            or identity['pid'] <= 0 or identity['pgid'] != identity['pid']
            or not isinstance(identity['startTicks'],str) or not identity['startTicks'].isdigit()):
        raise ValueError('supervisor OS identity missing')
    # PG absence also covers a surviving child after the supervisor leader exits.
    if proof.live_group_members(identity['pgid']):
        raise ValueError('owned supervisor group remains live')
    check = getattr(supervisor,'verify_cleanup',None)
    if check is None:
        raise NotImplementedError('reviewed failure-safe whole-supervisor cleanup verifier is not integrated')
    result = check(observed['spec'],observed['completion'],observed['parentExit'])
    # Rehash parent evidence after the potentially expensive actual audit.
    proof.checked(observed_ref)
    return dict(observation=observed_ref, spec=observed['spec'],completion=observed['completion'],
                supervisorIdentity=identity, result=result)


def cleanup_receipt(run_ref, stage):
    """Immutable cleanup identity; an existing seal never replaces fresh OS checks."""
    if proof._ACTIVE.get() is not None:
        raise RuntimeError('cleanup publication inside verification transaction')
    _, _, root = context(run_ref)
    with locked(root):
        native = verify_cleanup(run_ref,stage)
        supervisor = supervisor_cleanup(run_ref,stage)
        folder = stage_path(root,stage)
        result = dict(schemaVersion='acg.fresh-stage-cleanup.v1',run=run_ref,stage=stage,
            intent=proof.reference(folder/'intent.json'),dispatch=proof.reference(folder/'dispatch.json'),
            terminal=proof.reference(folder/'terminal.json'),native=native,supervisor=supervisor,
            status='OWNED_ATTEMPT_CLEAN',eligibleForFlow=False,eligibleForPpa=False)
        path = folder/'cleanup.json'
        if path.exists():
            ref = proof.reference(path)
            if proof.read(ref) != result:raise ValueError('immutable cleanup receipt no longer reproduces')
            return ref
        return write_new(path,result)



def no_inner_attempt_receipt(run_ref, stage):
    """Locked absence only; outer authenticated tree cleanup is still required.

    This distinct evidence never stands in for an inner process/lease cleanup,
    stage success, or successor seal. The journal combines it with its actual
    outer transport cleanup while holding the attempt ownership fence.
    """
    if proof._ACTIVE.get() is not None:
        raise RuntimeError('cleanup publication inside verification transaction')
    _, _, root = context(run_ref)
    with locked(root):
        folder = stage_path(root, stage)
        intent_ref = proof.reference(folder/'intent.json')
        intent = proof.read(intent_ref)
        if any(intent.get(k) != v for k,v in identity(run_ref,stage,intent['predecessor']).items()):
            raise ValueError('no-inner intent identity differs')
        if intent['nativeRoot'] != str(folder/'native'):
            raise ValueError('no-inner native root differs')
        absent = ('cpu-claim.json','dispatch.json','owner-lease.json','supervisor-spec.json',
                  'supervisor-exit.json','terminal.json','cleanup.json','cpu-release.json','native')
        for name in absent:
            path = folder/name
            if path.exists() or path.is_symlink():
                raise ValueError('inner attempt ownership/artifact exists: '+name)
        value = dict(schemaVersion='acg.fresh-no-inner-attempt.v1',run=run_ref,stage=stage,
            intent=intent_ref,absentPaths=[str(folder/name) for name in absent],
            status='NO_INNER_ATTEMPT_NOT_A_PROCESS_CLEANUP',requiresOuterCleanup=True,
            eligibleForFlow=False,eligibleForPpa=False)
        path=folder/'no-inner-attempt.json'
        if path.exists():
            ref=proof.reference(path)
            if proof.read(ref)!=value:raise ValueError('no-inner absence evidence differs')
            return ref
        return write_new(path,value)

def cancellation_status(run_ref):
    _, _, root = context(run_ref)
    if not cancelled(root, run_ref):
        return dict(status='NOT_CANCELLED', pendingStages=[])
    pending = []
    for stage in proof.STAGES:
        if (stage_path(root, stage) / 'dispatch.json').exists():
            try:
                # Requires actual concrete verifier/native cleanup, not a
                # caller's cleanup boolean or an absent controller PID.
                verify_cleanup(run_ref, stage)
                supervisor_cleanup(run_ref, stage)
            except Exception:
                pending.append(stage)
    return dict(status='CANCEL_PENDING_OWNED_CLEANUP' if pending else 'CANCELLED_CLEAN',
                pendingStages=pending)


def verify_final(run_ref):
    """Fail closed until actual final adapters exist, even for forged PASS JSON."""
    _, _, root = context(run_ref)
    if cancelled(root, run_ref):
        raise ValueError('cancelled run cannot be final')
    for stage in proof.STAGES:
        verify_stage(run_ref, stage)
    # Every current concrete producer is structural-only. A future final
    # adapter must authenticate both final GDS/PPA, domain/PG and common lock.
    raise NotImplementedError('No reviewed full-chain final GDS/PPA/domain/PG verifier; diagnostic-only is ineligible')


def controller(stage,request_ref,lease_ref,native_root):
    """Dedicated bounded child entry. It never publishes verified.json."""
    if proof._ACTIVE.get() is not None:raise RuntimeError('native authorization inside verification transaction')
    request=proof.read(request_ref)
    run_ref=request.get('run')
    if not isinstance(run_ref,dict):raise ValueError('controller requires current-run request')
    _,_,root=context(run_ref)
    if stage not in proof.ADAPTERS or cancelled(root,run_ref):raise ValueError('cancelled or unsupported controller stage')
    stored=proof.read(proof.reference(stage_path(root,stage)/'intent.json'))
    previous=stored['predecessor']
    intent_ref,intent=validate_intent(run_ref,stage,previous)
    if intent['producerRequest']!=request_ref or intent['nativeRoot']!=native_root:raise ValueError('controller exact request/native root differs')
    dispatch=proof.read(proof.reference(stage_path(root,stage)/'dispatch.json'))
    if dispatch.get('intent')!=intent_ref or dispatch.get('lease')!=lease_ref:raise ValueError('controller dispatch/lease differs')
    proof.validate_owner_lease(stage,request_ref,lease_ref,native_root)
    lease=proof.read(lease_ref)
    if os.sched_getaffinity(0)!={lease['cpu']}:raise ValueError('controller singleton affinity differs')
    try:
        proof.producer(stage).execute(request_ref,lease_ref,native_root)
    except BaseException as original:
        try:
            seal_terminal(run_ref,stage,intent,previous)
        except BaseException as sealing:
            # Never replace the actual producer error with secondary evidence I/O.
            original.__context__ = sealing
        raise
    else:
        seal_terminal(run_ref,stage,intent,previous)
    result=proof.fenced_evaluate(run_ref,stage,lambda:evaluate_stage(run_ref,stage))
    verify_cleanup(run_ref,stage)
    if cancelled(root,run_ref):raise RuntimeError('cancelled before controller completion')
    return dict(status='CONTROLLER_VERIFIED_NOT_PUBLISHED',stage=stage,run=run_ref,
                producerReceipt=result['producerReceipt'],eligibleForFlow=False,eligibleForPpa=False)


def _main(argv):
    if len(argv)!=7 or argv[0]!='_controller':raise SystemExit('dedicated _controller stage request SHA lease SHA nativeRoot required')
    _,stage,request_path,request_sha,lease_path,lease_sha,native_root=argv
    return controller(stage,dict(path=request_path,sha256=request_sha),dict(path=lease_path,sha256=lease_sha),native_root)


if __name__=='__main__':
    import sys
    print(json.dumps(_main(sys.argv[1:]),sort_keys=True,allow_nan=False),flush=True)
