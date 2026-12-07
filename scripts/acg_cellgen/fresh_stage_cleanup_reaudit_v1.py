"""Cleanup-only recovery of an ALREADY sealed CPU release after source drift.

Does not validate science, publish, create missing seals, or authorize a stage.
Original immutable request bytes remain bound; their now changed execution
sources are not re-imported. The original supervisor reaudits OS identities.
"""
import uuid
import types
import hashlib
from pathlib import Path
import paired_stage_provenance_v1 as proof
import fresh_invocation_supervisor_v1 as supervisor

REVIEWED_SUPERVISOR_SHA256 = '166639362967592fde08a8d5845b633b639086393daf9e95d94ed8434cb3ecc3'


def _same(value, expected, message):
    if value != expected:
        raise ValueError(message)


def verify_release(claim_ref, cleanup_ref):
    claim = proof.read(claim_ref)
    if (set(claim) != {'schemaVersion','run','stage','pool','cpu','ownerPid'}
            or claim['schemaVersion'] != 'acg.fresh-stage-cpu-claim.v1'
            or type(claim['cpu']) is not int or type(claim['ownerPid']) is not int):
        raise ValueError('sealed CPU claim identity differs')
    run_ref = claim['run']; run = proof.read(run_ref)
    root = Path(run['root']); stage = claim['stage']
    if (stage not in proof.STAGES or root.resolve() != root
            or proof.checked(run_ref) != root/'run.json'
            or run['schemaVersion'] != proof.SCHEMA
            or str(uuid.UUID(run['runId'])) != run['runId']
            or run['eligibleForFlow'] is not False or run['eligibleForPpa'] is not False
            or run['resourcePool'] != claim['pool']):
        raise ValueError('sealed cleanup run identity differs')
    recipe = proof.read(run['recipe'])
    _same(run['commonLockSha256'], recipe['commonLockSha256'], 'sealed run lock differs')
    folder = root/('%02d-%s' % (proof.STAGES.index(stage),stage))
    _same(proof.checked(claim_ref), folder/'cpu-claim.json','CPU claim outside owning attempt')
    release_ref = proof.reference(folder/'cpu-release.json')
    release = proof.read(release_ref)
    _same(release, dict(schemaVersion='acg.fresh-stage-cpu-release.v1',claim=claim_ref,
        status='OWNED_SUPERVISOR_CLEAN',cleanup=cleanup_ref),'sealed CPU release differs')
    _same(proof.checked(cleanup_ref),folder/'cleanup.json','sealed cleanup path differs')
    clean = proof.read(cleanup_ref)
    if (set(clean) != {'schemaVersion','run','stage','intent','dispatch','terminal','native',
                       'supervisor','status','eligibleForFlow','eligibleForPpa'}
            or clean['schemaVersion'] != 'acg.fresh-stage-cleanup.v1'
            or clean['run'] != run_ref or clean['stage'] != stage
            or clean['status'] != 'OWNED_ATTEMPT_CLEAN'
            or clean['eligibleForFlow'] is not False or clean['eligibleForPpa'] is not False):
        raise ValueError('sealed cleanup identity/scope differs')
    original = {}
    for key in ('intent','dispatch','terminal'):
        _same(proof.checked(clean[key]),folder/(key+'.json'),'sealed '+key+' path differs')
        original[key] = proof.read(clean[key])
    intent, dispatch, terminal = (original[x] for x in ('intent','dispatch','terminal'))
    base = dict(schemaVersion=run['schemaVersion'],run=run_ref,runId=run['runId'],
        recipe=run['recipe'],commonLockSha256=run['commonLockSha256'],stage=stage,
        predecessor=intent['predecessor'])
    for item in (intent, dispatch, terminal):
        if any(item.get(k) != v for k,v in base.items()):
            raise ValueError('sealed attempt cross-run/stage/lock differs')
    _same(dispatch['intent'],clean['intent'],'sealed dispatch intent differs')
    _same(dispatch['status'],'ATTEMPTED_NO_AUTOMATIC_RETRY','sealed dispatch status differs')
    _same(terminal['dispatch'],clean['dispatch'],'sealed terminal dispatch differs')
    _same(terminal['status'],'CONTROLLER_RETURNED_NOT_A_SCIENTIFIC_VERDICT','sealed terminal status differs')
    _same(intent['nativeRoot'],str(folder/'native'),'sealed native root differs')
    proof.checked(intent['producerRequest']); proof.checked(dispatch['lease'])
    request = proof.read(intent['producerRequest']); lease = proof.read(dispatch['lease'])
    # No current helper-closure/producer validation: these bytes describe the
    # historical executed request, not a fresh scientific authorization.
    if lease.get('cpu') != claim['cpu']:
        raise ValueError('sealed CPU/lease differs')
    missing_producer = terminal['producerReceipt'] is None
    if missing_producer:
        expected_native=dict(status='FAILED_CONTROLLER_OWNED_TREE_CLEAN',
            supervisorObservation=clean['supervisor']['observation'],producerReceipt=None,
            eligibleForFlow=False,eligibleForPpa=False)
        _same(clean['native'],expected_native,'sealed failed-controller cleanup differs')
        if terminal['nativeLogs'] or (folder/'native'/'receipt.json').exists():
            raise ValueError('missing-producer cleanup contradicts actual terminal artifacts')
    else:
        proof.owned(terminal['producerReceipt'],folder/'native')
        _same(proof.checked(terminal['producerReceipt']),folder/'native'/'receipt.json','sealed native receipt path differs')
        receipt = proof.read(terminal['producerReceipt'])
        if (receipt.get('request') != intent['producerRequest'] or receipt.get('lease') != dispatch['lease']
                or receipt.get('eligibleForFlow') is not False or receipt.get('eligibleForPpa') is not False):
            raise ValueError('sealed native receipt identity differs')
        native = clean['native']
        if (native.get('status') != 'TERMINAL_NATIVE_GROUPS_CLEAN'
                or native.get('scientificStatus') != receipt.get('status')
                or native.get('eligibleForFlow') is not False or native.get('eligibleForPpa') is not False):
            raise ValueError('sealed native cleanup differs')
        items = receipt.get('branches',{})
        if set(items) not in ({'reference'},set(proof.BRANCHES)) or set(native['branches']) != set(items) or set(terminal['nativeLogs']) != set(items):
            raise ValueError('sealed native branches incomplete')
        for branch,item in items.items():
            p = item.get('process',{}); saved = native['branches'][branch]
            if (type(p.get('pid')) is not int or p['pid'] <= 0 or p.get('pgid') != p['pid']
                    or p.get('groupAbsent') is not True or p.get('liveMembers') != []
                    or saved != dict(pid=p['pid'],pgid=p['pgid'],nativeLog=terminal['nativeLogs'][branch])):
                raise ValueError('sealed native process identity differs')
            proof.owned(saved['nativeLog'],folder/'native')
            if proof.live_group_members(p['pgid']):
                raise ValueError('sealed native group remains live')
    evidence = clean['supervisor']
    _same(proof.checked(evidence['observation']),folder/'supervisor-exit.json','sealed parent observation path differs')
    observed = proof.read(evidence['observation'])
    if (observed.get('schemaVersion') != 'acg.fresh-stage-supervisor-exit.v1'
            or observed.get('run') != run_ref or observed.get('stage') != stage
            or observed.get('dispatch') != clean['dispatch']):
        raise ValueError('sealed supervisor observation identity differs')
    for key in ('spec','completion','supervisorIdentity'):
        _same(evidence[key],observed[key],'sealed supervisor '+key+' differs')
    proof.owned(evidence['spec'],folder); proof.owned(evidence['completion'],folder/'supervisor')
    spec = proof.read(evidence['spec'])
    if (spec['request'] != intent['producerRequest'] or spec['lease'] != dispatch['lease']
            or spec['stage'] != stage or spec['nativeRoot'] != intent['nativeRoot']
            or spec['cpu'] != claim['cpu'] or spec['expectedLease'] != lease):
        raise ValueError('sealed supervisor spec/CPU differs')
    identity = evidence['supervisorIdentity']
    if (set(identity) != {'pid','pgid','startTicks'} or type(identity['pid']) is not int
            or identity['pid'] <= 0 or identity['pgid'] != identity['pid']
            or not isinstance(identity['startTicks'],str) or not identity['startTicks'].isdigit()
            or proof.live_group_members(identity['pgid'])):
        raise ValueError('sealed supervisor identity/group differs')
    # A sealed historical attempt may name an identical reviewed supervisor at
    # an older immutable snapshot path. Preserve its strict source-path check;
    # never replay that spec through a different runtime's module identity.
    source = spec['source']
    source_path = proof.checked(source)
    if (source['sha256'] != REVIEWED_SUPERVISOR_SHA256
            or supervisor.ref(supervisor.__file__)['sha256'] != REVIEWED_SUPERVISOR_SHA256):
        raise ValueError('historical supervisor implementation is not reviewed')
    source_bytes = source_path.read_bytes()
    if hashlib.sha256(source_bytes).hexdigest() != source['sha256']:
        raise ValueError('historical supervisor bytes changed before loading')
    historical = types.ModuleType('_acg_sealed_cleanup_supervisor')
    historical.__file__ = str(source_path)
    exec(compile(source_bytes, str(source_path), 'exec'), historical.__dict__)
    actual = historical.verify_cleanup(evidence['spec'],evidence['completion'],observed['parentExit'])
    _same(actual,evidence['result'],'sealed supervisor cleanup result differs')
    if missing_producer and actual.get('status') == 'SUCCESS':
        raise ValueError('missing producer receipt is not a successful stage')
    # Final content fence; no generated release or science verdict.
    for ref in (claim_ref,run_ref,run['recipe'],release_ref,cleanup_ref,*[clean[x] for x in ('intent','dispatch','terminal')],
                terminal['producerReceipt'],intent['producerRequest'],dispatch['lease'],evidence['observation'],evidence['spec'],evidence['completion']):
        if ref is not None:proof.checked(ref)
    return cleanup_ref
