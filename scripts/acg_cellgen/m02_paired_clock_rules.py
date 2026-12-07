"""Build two reversible, standard-clock-rule controls for a selected sampled Ibex pair."""
import argparse
from collections import Counter
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
import tempfile

from m02_compare_finished_coordinate import native_metrics
from m02_sampled_alignment import checked, read, ref, replay_pair_inputs, run_tcl
from m02_finish_replayed_pair import (copy_checkpoint, routing_command, routing_log_lines, routing_progress,
    run_stage, save, supply_counts, verify_cts_constraints, verify_guides, verify_routing_handoff)


def prepare_database(side, output, script, source, binary):
    source_ref = ref(source)
    work = Path(tempfile.mkdtemp(prefix=side+'-',dir=output))
    standard, inventory = work/'standard.odb', work/'rules.txt'
    clear_log, restore_log = work/'standard.log',work/'restore.log'
    run_tcl(binary,script,source,clear_log,M02_CLOCK_MODE='standard',
            M02_CLOCK_INVENTORY=str(inventory),M02_PROBE_OUTPUT=str(standard))
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        restored = Path(tmp)/'restored.odb'
        run_tcl(binary,script,standard,restore_log,M02_CLOCK_MODE='restore',
                M02_CLOCK_INVENTORY=str(inventory),M02_PROBE_OUTPUT=str(restored))
        digest = ref(restored)['sha256']
    if digest != source_ref['sha256']:
        raise ValueError('Clock-rule restoration changed the native placement database')
    rules = [line.rsplit(' ',1) for line in inventory.read_text().splitlines()]
    if len({name for name,_ in rules}) != len(rules):
        raise ValueError('A clock net appears more than once')
    standard_ref = ref(standard)
    if bool(rules) != (standard_ref['sha256'] != digest):
        raise ValueError('Clock-rule inventory and physical database change disagree')
    return dict(source=source_ref,executable=ref(binary),standard=standard_ref,
                          inventory=ref(inventory),clearLog=ref(clear_log),restoreLog=ref(restore_log),
                          changedClocks=len(rules),countsByRule=dict(Counter(rule for _,rule in rules)),
                          restoredSha256=digest)



def placed_clock_progress(placement, directory):
    receipt = directory/'cts.json'
    if not receipt.is_file():
        return None
    stage = read(receipt)
    if stage['placement'] != placement or checked(placement) != directory/'placed.json':
        raise ValueError('Clock tree refers to another branch placement')
    constraints = checked(read(directory/'placed.json')['constraints'])
    database = checked(stage['output'])
    recorded = read(directory/'clock-readback.json')
    if (database != constraints.with_name('4_cts.odb') or recorded['database'] != stage['output']
            or checked(recorded['constraints']) != database.with_suffix('.sdc')):
        raise ValueError('Clock-tree database or constraints differ from the selected placement')
    verify_cts_constraints(constraints,database.with_suffix('.sdc'))
    log = checked(recorded['log'])
    if log.parent != directory or not re.fullmatch(r'check-clock-placement-[0-9]+\.log',log.name):
        raise ValueError('Clock-tree verification log belongs to another run')
    counts = {}
    for line in log.read_text().splitlines():
        if line.startswith('M02_CLOCK_'):
            key, value = line.split()
            if key in counts:
                raise ValueError('Duplicate clock-tree readback count')
            counts[key] = int(value)
    for name, label in [('instances','INSTANCES'),('branches','BRANCHES'),('loadPins','LOAD_PINS')]:
        if counts.get('M02_CLOCK_'+label) != recorded[name] or recorded[name] <= 0:
            raise ValueError('Invalid clock-tree readback for '+name)
    return dict(receipt=ref(receipt),database=stage['output'],constraints=recorded['constraints'],
                log=recorded['log'],branches=recorded['branches'],loadPins=recorded['loadPins'])


def selected_checkpoint(release, coordinate):
    from m02_finish_replayed_pair import fixed_routing_root
    entry = read(release/'delivered-web-qualifications.json')[coordinate]

    def archived(binding):
        path = (release/binding['path']).resolve()
        if release not in path.parents:
            raise ValueError('Selected artifact is outside the release directory')
        return checked(dict(path=str(path),sha256=binding['sha256']))

    web_file = archived(entry)
    web = read(web_file)
    delivery = archived(entry['delivery'])
    record = read(delivery)
    inputs = archived(entry['backendInputs'])
    pulse = read(checked(record['ibexPulseReadback']))
    if (web['coordinate']!=coordinate or web['candidate']!=entry['candidate']
            or record['candidate']!=web['candidate'] or record['qualification']!=ref(web_file)
            or pulse['inputs']!=ref(inputs) or read(inputs)['coordinate']!=coordinate):
        raise ValueError('Ibex inputs and web selection refer to different candidates')
    progress = dict(coordinate=coordinate,candidate=web['candidate'],web=ref(web_file),delivery=ref(delivery))
    floorplans = [path for path in delivery.parent.rglob('delivery-ibex-floorplan.json')
                  if read(path)['delivery']==ref(delivery) and read(path)['candidate']==web['candidate']]
    if not floorplans:
        return dict(progress,status='awaiting-floorplan')
    floorplan, = floorplans
    physical = read(floorplan)
    if (read(checked(physical['floorplan']))['source']!=physical['synthesis']
            or read(checked(physical['synthesis']))['inputs']!=physical['inputs']
            or read(checked(physical['inputs']))['coordinate']!=coordinate):
        raise ValueError('Ibex floorplan differs from the selected candidate inputs')
    progress['floorplan'] = ref(floorplan)
    placement = floorplan.parent/'delivery-paired-placement.json'
    if not placement.exists():
        return dict(progress,status='awaiting-paired-placement')
    pair = read(placement)
    if (pair['candidate']!=web['candidate'] or pair['floorplanDelivery']!=ref(floorplan)
            or pair['libraries']['coordinate']!=coordinate):
        raise ValueError('Paired placement differs from selected candidate')
    root = checked(pair['branches']['research']).parent.parent
    if root.parent!=floorplan.parent:
        raise ValueError('Paired placement belongs to another physical run')
    checkpoint = fixed_routing_root(root,'met2',4,False)/'checkpoint-both-cts.json'
    progress['placement'] = ref(placement)
    progress['clockTrees'] = {}
    for side, placement_ref in pair['branches'].items():
        tree = placed_clock_progress(placement_ref,root/side)
        if tree:
            progress['clockTrees'][side] = tree
    if not checkpoint.exists():
        return dict(progress,status='awaiting-paired-cts')
    if set(progress['clockTrees']) != {'research','official'}:
        raise ValueError('Routing checkpoint is missing its original branch clock tree')
    cts = read(checkpoint)
    if (cts['stage']!='cts' or cts['branch']!='both' or cts['libraries']!=pair['libraries']
            or set(cts['completed'])!={'official','research'}):
        raise ValueError('Clock trees differ from selected library pair')
    for side, binding in cts['completed'].items():
        if (binding['sha256'] != progress['clockTrees'][side]['receipt']['sha256']
                or checked(pair['branches'][side])!=root/side/'placed.json'
                or checked(binding)!=checkpoint.parent/side/'cts.json'
                or read(checked(binding))['placement']!=pair['branches'][side]):
            raise ValueError('Clock tree and placement differ on '+side)
    return dict(progress,status='ready',checkpoint=ref(checkpoint))


def initial_access_inventory(selected, log):
    from m02_sampled_alignment import classes

    if not log.is_file():
        return dict(state='awaiting-initial-routing-log')
    progress = routing_progress(log,current_pass=True)
    if progress.get('routingPass') != 1 or 'uniqueInstances' not in progress:
        return dict(state='initial-pass-count-unavailable',native=progress)
    database = checked(selected['standard'])
    executable = checked(selected['executable'])
    with tempfile.TemporaryDirectory() as work:
        inventory = classes(executable,database,Path(work),'initial')
    if inventory['total'] != progress['uniqueInstances']:
        raise ValueError('Placed access class inventory differs from native global routing count')
    return dict(state='verified',database=selected['standard'],executable=selected['executable'],
                script=inventory['script'],native=progress,total=inventory['total'],byMaster=inventory['byMaster'])


def stage_lock_held(path):
    if path.is_file():
        with path.open('rb') as handle:
            try:
                fcntl.flock(handle,fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    return False


def fixed_control_progress(checkpoint, *, access_inventory=False):
    """Inspect the selected control without preparing a run or waiting for its locks."""
    receipt = checkpoint.parent/'fixed-standard-clock-control'/'inputs.json'
    if not receipt.exists():
        return None
    control = read(receipt)
    if control['checkpoint']!=ref(checkpoint) or set(control['branches'])!={'official','research'}:
        raise ValueError('Fixed progress belongs to a different paired control')
    branches = {}
    for side, selected in control['branches'].items():
        root = Path(selected['standard']['path']).parent
        if root.parent!=receipt.parent:
            raise ValueError('Fixed progress branch is outside the selected control')
        prior = None
        for stem, success in [('routing','global-route-verified'),('detail','detail-route-verified'),('finish','finish-verified')]:
            request, result = root/(stem+'-inputs.json'), root/(stem+'-result.json')
            if not request.exists():
                if result.exists():
                    raise ValueError('Fixed progress result has no request')
                branches[side] = dict(stage=stem,state='awaiting-inputs')
                break
            job = read(request)
            if stem=='detail':
                matches = job['globalRoute']==prior
            else:
                matches = job['control']==ref(receipt) and job['side']==side
                matches = matches and (job['input']==selected['standard'] if stem=='routing' else job['detail']==prior)
            if not matches:
                raise ValueError('Fixed progress request differs from selected branch')
            state = branches[side] = dict(stage=stem,request=ref(request))
            if not result.exists():
                state['state'] = 'awaiting-terminal-receipt'
                if stage_lock_held(root/(stem+'.lock')):
                    state['state'] = 'worker-lock-held'
                if stem=='routing':
                    log = root/('resume.log' if (root/'routing-before-resume.json').is_file() else 'run.log')
                elif stem=='detail':
                    log = root/'detail.log'
                else:
                    log = None
                if log is not None and log.is_file():
                    state['nativeProgress'] = routing_progress(log,current_pass=True)
                break
            terminal = read(result)
            if terminal['request']!=state['request'] or terminal['status'] not in (success,'failed'):
                raise ValueError('Fixed progress terminal receipt differs from its request')
            prior = ref(result)
            state.update(state=terminal['status'],result=prior)
            if terminal['status']=='failed':
                if (stem == 'routing' and 'savedPinAccess' in terminal and 'restart' not in terminal
                        and stage_lock_held(root/'routing.lock')):
                    state['state'] = 'worker-lock-held'
                    if (root/'resume.log').is_file():
                        state['nativeProgress'] = routing_progress(root/'resume.log',current_pass=True)
                    break
                state['error'] = terminal['error']
                if stem=='detail' and checked(terminal['log'])==root/'detail.log':
                    state['nativeProgress'] = routing_progress(root/'detail.log',current_pass=True)
                break
        if access_inventory and (root/'routing-inputs.json').is_file():
            branches[side]['initialAccessInventory'] = initial_access_inventory(selected,root/'run.log')
    return dict(control=ref(receipt),branches=branches)


def prepare_fixed(checkpoint):
    pair = read(checkpoint)
    if pair['stage']!='cts' or pair['branch']!='both' or set(pair['completed'])!={'official','research'}:
        raise ValueError('Expected a paired fixed-coordinate CTS receipt')
    script = Path(__file__).with_name('m02_clock_rule_control.tcl').resolve()
    folder = checkpoint.parent/'fixed-standard-clock-control'
    folder.mkdir(exist_ok=True)
    receipt = folder/'inputs.json'
    with (folder/'prepare.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        existing = read(receipt) if receipt.exists() else None
        if existing and (existing['checkpoint']!=ref(checkpoint) or existing['script']!=ref(script)):
            raise ValueError('Fixed clock control has a different checkpoint or script')
        branches = {}
        for side in ('official','research'):
            cts = checked(pair['completed'][side])
            if cts!=checkpoint.parent/side/'cts.json':
                raise ValueError('CTS checkpoint belongs to another branch')
            original = read(cts)
            source = checked(original['output'])
            program, = [arg.split('=',1)[1] for arg in original['command'] if arg.startswith('OPENROAD_EXE=')]
            binary = Path(program)
            if existing:
                row = existing['branches'][side]
                if row['source']!=original['output'] or row['executable']!=ref(binary) or row['restoredSha256']!=row['source']['sha256']:
                    raise ValueError('Fixed clock control does not match original inputs')
                for key in ('standard','inventory','clearLog','restoreLog'):
                    checked(row[key])
            else:
                branches[side] = prepare_database(side,folder,script,source,binary)
        if not existing:
            save(receipt,dict(checkpoint=ref(checkpoint),coordinate=pair['libraries']['coordinate'],
                              script=ref(script),branches=branches))
        return receipt


def prepare(comparison):
    manifest = comparison.parent.parent/'paired-placement.json'
    snapshot = read(comparison)
    output = comparison.parent/'standard-clock-rule-control'
    output.mkdir(exist_ok=True)
    script = Path(__file__).with_name('m02_clock_rule_control.tcl').resolve()
    with (output/'prepare.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        receipt = output/'inputs.json'
        if receipt.exists():
            saved = read(receipt)
            if saved['comparison'] != ref(comparison) or saved['script'] != ref(script):
                raise ValueError('Clock-rule control differs from selected alignment or rule policy')
            for side, branch in snapshot['branches'].items():
                row = saved['branches'][side]
                if row['source'] != branch['alignedDatabase'] or row['executable'] != branch['executable']:
                    raise ValueError('Clock-rule control refers to another branch')
                for key in ('source','executable','standard','inventory','clearLog','restoreLog'):
                    checked(row[key])
            return receipt
        replay_pair_inputs(comparison,manifest)
        branches = {}
        for side in ('official','research'):
            branch = snapshot['branches'][side]
            source = checked(branch['alignedDatabase'])
            binary = checked(branch['executable'])
            branches[side] = prepare_database(side,output,script,source,binary)
        save(receipt,dict(comparison=ref(comparison),script=ref(script),point=snapshot['point'],
                          seed=snapshot['seed'],branches=branches))
        return receipt


def fixed_route_inputs(control, side, work):
    from m02_finish_replayed_pair import routing_constraints
    pair = read(checked(control['checkpoint']))
    cts = checked(pair['completed'][side])
    original = cts.parent
    baseline = original/'grt.json'
    if baseline.exists():
        inputs = read(baseline)
    else:
        manifest = original.parent/'planned-both-routing.json'
        if manifest.exists():
            planned = read(manifest)
            plan = checked(planned['branches'][side])
            if planned['checkpoint']!=control['checkpoint'] or plan!=original/'planned-global-route.json':
                raise ValueError('Staged routing command belongs to another checkpoint or branch')
            inputs = read(plan)
        else:
            matches = []
            for failure in original.glob('grt-*.failure.json'):
                entry = read(failure)
                if entry['inputCheckpoint']==ref(cts) and entry['branch']==side and entry['stage']=='grt':
                    matches.append(entry['inputs'])
            if not matches or any(record!=matches[0] for record in matches):
                raise ValueError('Missing or ambiguous baseline routing inputs for '+side)
            inputs = matches[0]
    database = checked(inputs['clockDatabase'])
    if (control['branches'][side]['source']!=read(cts)['output'] or
            inputs['placement']!=ref(original/'placed.json')):
        raise ValueError('Fixed route refers to another clock or placement')
    sdc = checked(routing_constraints(original,'grt',read(cts),inputs['clockDatabase']))
    command = inputs['command']
    assignment = 'WORK_HOME='+str(original/'work')
    hook = checked(inputs['supplyHook'])
    binary = checked(control['branches'][side]['executable'])
    if (command.count(assignment)!=1 or command[-1]!='do-grt' or
            'PRE_GLOBAL_ROUTE_TCL='+str(hook) not in command or 'OPENROAD_EXE='+str(binary) not in command):
        raise ValueError('Fixed control requires the original global route command')
    # Reopen old controls with their recorded hook. New met2 controls save
    # the completed access database before starting global routing.
    wrapper = Path(__file__).with_name('m02_checkpoint_clock_control.tcl').resolve()
    prior = work.parent/'routing-inputs.json'
    digest_hook = wrapper.with_name('m02_checkpoint_clock_digest.tcl')
    if not prior.exists() or read(prior)['supplyHook']['path']==str(digest_hook):
        wrapper = digest_hook
    if (hook == wrapper.with_name('m02_pre_grt_supplies.tcl') and
            'VIA_IN_PIN_MIN_LAYER=met2' in command and
            (not prior.exists() or read(prior)['supplyHook']['path']==str(wrapper))):
        command = ['PRE_GLOBAL_ROUTE_TCL='+str(wrapper) if arg=='PRE_GLOBAL_ROUTE_TCL='+str(hook) else arg
                   for arg in command]
        hook = wrapper
    variant = database.parent.relative_to(original/'work/results')
    return cts, database, sdc, variant, hook, ['WORK_HOME='+str(work) if arg==assignment else arg for arg in command]


def host_boot():
    machine = Path('/etc/machine-id').read_text().strip()
    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    if not re.fullmatch(r'[0-9a-f]{32}', machine) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot):
        raise ValueError('Invalid host boot identity')
    return dict(machine=hashlib.sha256(machine.encode()).hexdigest(), boot=boot)


def interrupted_access(root, request):
    owner = root/'routing-host.json'
    if not owner.is_file():
        return None
    started, current = read(owner), host_boot()
    if (started['request'] != ref(request) or started['machine'] != current['machine']
            or started['boot'] == current['boot']):
        return None
    database, log = root/'pin-access.odb', root/'run.log'
    if not database.is_file() or not database.stat().st_size or not log.is_file():
        return None
    artifact = ref(database)
    lines = log.read_text(errors='replace').splitlines()
    saved = 'M02_PIN_ACCESS_SAVED '+str(database)
    digest = 'M02_PIN_ACCESS_SHA256 '+artifact['sha256']
    if (lines.count(saved)!=1 or lines.count(digest)!=1 or lines.index(saved)>=lines.index(digest)
            or '[INFO DRT-0166] Complete pin access.' not in lines[:lines.index(saved)]):
        return None
    return dict(status='failed', request=ref(request), log=ref(log), savedPinAccess=artifact,
                interruptedHost=ref(owner), error='Host rebooted before the global-route receipt was written')


def completed_global_hashes(log):
    if not log.is_file():
        return None
    from collections import deque
    with log.open(errors='replace') as stream:
        tail = deque((line.rstrip() for line in stream if line.strip()),maxlen=2)
    if len(tail) == 2:
        db = re.fullmatch(r'5_1_grt\s+\.odb\s+\d+\s+\d+\s+([0-9a-f]{20})',tail[0])
        sdc = re.fullmatch(r'5_1_grt\s+\.sdc\s+([0-9a-f]{20})',tail[1])
        if db and sdc:
            return {'.odb':db[1],'.sdc':sdc[1]}
    return None


def native_summary_hash(path):
    checksum = hashlib.sha1()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024),b''):
            checksum.update(chunk)
    return checksum.hexdigest()[:20]


def route_control(receipt, side, timeout, wait=False, preflight=False):
    control = read(receipt)
    selected = control['branches'][side]
    work_root = checked(selected['standard']).parent
    with (work_root/'routing.lock').open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX if wait else fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return dict(side=side,state='already-scheduled',directory=str(work_root))
        outcome = work_root/'routing-result.json'
        failure = None
        if outcome.exists():
            result = read(outcome)
            if result['request'] != ref(work_root/'routing-inputs.json') or checked(result['log']) != work_root/('resume.log' if 'restart' in result else 'run.log'):
                raise ValueError('Clock-rule routing evidence belongs to another attempt')
            if result['status']=='global-route-verified':
                checked(result['database'])
                checked(result['guide'])
            if 'restart' in result:
                checked(result['restart']['database'])
                checked(result['restart']['failure'])
            if result['status']=='failed' and 'savedPinAccess' in result and 'checkpoint' in control:
                failure = result
            else:
                return result
        hashes = None
        if failure is None and (work_root/'routing-inputs.json').exists():
            if not (work_root/'routing-before-resume.json').exists():
                hashes = completed_global_hashes(work_root/'run.log')
            if not hashes and 'checkpoint' in control:
                failure = interrupted_access(work_root, work_root/'routing-inputs.json')
            if failure is None and not hashes:
                raise ValueError('Prior clock-rule route has no terminal receipt; inspect its native log')
        work = work_root/'work'
        if 'checkpoint' in control:
            cts, source, sdc, variant, hook, command = fixed_route_inputs(control,side,work)
        else:
            branch = read(checked(control['comparison']))['branches'][side]
            cts = checked(branch['cts'])
            base = read(cts)['command']
            if base[-2:] != ['run','do-4_cts'] or base.count('WORK_HOME='+str(cts.parent/'work'))!=1:
                raise ValueError('Clock control requires the original native CTS work directory')
            source = checked(branch['database'])
            original = cts.parent/'work'
            variant = source.parent.relative_to(original/'results')
            clock = read(cts.parent/'clock-readback.json')
            sdc = checked(clock['constraints'])
            if clock['database'] != branch['database'] or sdc != source.with_suffix('.sdc'):
                raise ValueError('Clock-rule control constraints belong to another CTS checkpoint')
            verify_cts_constraints(checked(read(cts.parent/'placed.json')['constraints']),sdc)
            hook = Path(__file__).with_name('m02_pre_grt_supplies.tcl').resolve()
            command = routing_command([('WORK_HOME='+str(work) if arg=='WORK_HOME='+str(original) else arg)
                                       for arg in base[:-2]],['do-grt'],hook)
        results = work/'results'/variant
        if hashes and not all((results/name).is_file() for name in (source.name,sdc.name)):
            raise ValueError('Missing staged input for completed global route')
        results.mkdir(parents=True,exist_ok=True)
        copy_checkpoint(checked(selected['standard']),results/source.name)
        copy_checkpoint(sdc,results/sdc.name)
        capture = {}
        env = dict(os.environ,PATH=str(cts.parent/'locked-bin')+os.pathsep+os.environ['PATH'])
        if hook.name in ('m02_checkpoint_clock_control.tcl','m02_checkpoint_clock_digest.tcl'):
            output = work_root/'pin-access.odb'
            if output.exists() and failure is None and not hashes:
                raise ValueError('Existing clock-control pin access checkpoint requires its original run receipt')
            env['M02_PIN_ACCESS_OUTPUT'] = str(output)
            capture = dict(accessOutput=str(output),accessWriter=ref(hook.with_name('m02_save_pin_access.tcl')),
                           railHook=ref(hook.with_name('m02_pre_grt_supplies.tcl')))
            if hook.name=='m02_checkpoint_clock_digest.tcl':
                capture['accessHook'] = ref(hook.with_name('m02_checkpoint_clock_control.tcl'))
                capture['digestWriter'] = ref(hook.with_name('m02_pin_access_digest.tcl'))
            native = Path(command[command.index('-C')+1])/'scripts/global_route.tcl'
            capture.update(nativeStage=ref(native),liberty=ref(Path(next(a.split('=',1)[1] for a in command
                                                                    if a.startswith('LIB_FILES=')))))
        req = work_root/'routing-inputs.json'
        request = dict(control=ref(receipt),side=side,clock=ref(sdc),input=selected['standard'],
                       command=command,supplyHook=ref(hook),timeoutSeconds=timeout,**capture)
        if hashes:
            previous = read(req)
            if previous != dict(request,timeoutSeconds=previous['timeoutSeconds']):
                raise ValueError('Completed global route differs from the selected request')
            for ext,digest in hashes.items():
                if native_summary_hash(results/('5_1_grt'+ext)) != digest:
                    raise ValueError('Global route output differs from native summary: '+ext)
        restart = {}
        restored = None
        if failure is not None:
            from m02_finish_replayed_pair import resumed_routing_command, write_access_resume_stage
            previous = read(req)
            if previous != dict(request,timeoutSeconds=previous['timeoutSeconds']):
                raise ValueError('Clock-control inputs changed since the failed route')
            if checked(failure['savedPinAccess'])!=output or checked(failure['log'])!=work_root/'run.log':
                raise ValueError('Checkpoint belongs to another clock control')
            marker = 'M02_PIN_ACCESS_SAVED '+str(output)
            saved = 0
            completed_access = False
            with (work_root/'run.log').open(errors='replace') as stream:
                for line in stream:
                    line = line.rstrip('\r\n')
                    if line == '[INFO DRT-0166] Complete pin access.' and not saved:
                        completed_access = True
                    if line == marker:
                        saved += 1
            if saved != 1 or not completed_access:
                raise ValueError('Missing completed pin access in the failed attempt')
            # Restoring identical access points cannot change a completed congestion result.
            if outcome.is_file() and terminal_layer_congestion(work_root/'run.log') is not None:
                return failure
            restored = results/output.name
            copy_checkpoint(output,restored)
            stage = work_root/'resume-global.tcl'
            write_access_resume_stage(native,stage,restored)
            command = resumed_routing_command(command,stage,native)
            archived = work_root/'routing-before-resume.json'
            if archived.exists() and read(archived)!=failure:
                raise ValueError('Archived failure differs from the original attempt')
            if not archived.exists():
                save(archived,failure)
            restart = dict(restart=dict(failure=ref(archived),database=ref(restored),stage=ref(stage),
                                        command=command,timeoutSeconds=timeout))
        if preflight:
            plan = dict(control=ref(receipt),side=side,clock=ref(results/sdc.name),database=ref(results/source.name),
                        command=command,supplyHook=ref(hook),**capture,**restart)
            options = dict(arg.split('=',1) for arg in command if '=' in arg)
            dry = subprocess.run([command[0],'-n',*command[1:]],capture_output=True,text=True,timeout=30,check=True)
            target = '5_1_grt' if restored else 'do-5_1_grt'
            if target not in dry.stdout:
                raise ValueError('Native flow does not resolve the global routing target')
            with tempfile.TemporaryDirectory() as scratch:
                probe = Path(scratch)/'read.tcl'
                probe.write_text('read_liberty $::env(M02_LIB)\nread_db $::env(M02_CTS)\nread_sdc $::env(M02_SDC)\n'
                                 'puts "M02_CLOCKS [llength [all_clocks]]"\nputs "M02_TOP [[ord::get_db_block] getName]"\n')
                liberty = Path(options['LIB_FILES'])
                lines = run_tcl(checked(selected['executable']),probe,restored or results/source.name,Path(scratch)/'check.log',
                                M02_LIB=str(liberty),M02_SDC=str(results/sdc.name))
                clocks, = [int(line.split()[1]) for line in lines if line.startswith('M02_CLOCKS ')]
                if clocks<1 or 'M02_TOP ibex_top' not in lines:
                    raise ValueError('Staged control is missing its Ibex design or clock')
            plan.update(liberty=ref(liberty),clockCount=clocks,top='ibex_top',nativeMakeTarget=command[-1] if restored else 'do-5_1_grt')
            save(work_root/'routing-preflight.json',plan)
            return dict(side=side,state='prepared',plan=ref(work_root/'routing-preflight.json'))
        if failure is None and not hashes:
            save(req,request)
        log = work_root/('resume.log' if restored else 'run.log')
        if log.exists() and not hashes:
            raise ValueError('Interrupted clock-control route requires inspection: '+str(log))
        if failure is None and not hashes and 'accessHook' in capture:
            save(work_root/'routing-host.json',dict(request=ref(req),**host_boot()))
        print(req,flush=True)
        try:
            if not hashes:
                run_stage(command,env,log,timeout)
            args = dict(arg.split('=',1) for arg in command if '=' in arg)
            native = work/'logs'/variant/'5_1_grt.log'
            lines = routing_log_lines(native,routing_progress(native),int(args['NUM_CORES']))
            verify_routing_handoff(lines,results,'grt',ref(Path(args['LIB_FILES'])),database=restored)
            if restored and (lines.count('M02_PIN_ACCESS_RESTORED '+restored.name)!=1
                             or any(line.startswith('pin_access ') for line in lines)):
                raise ValueError('Native log does not confirm the recovered pin access pass')
            db, guide = results/'5_1_grt.odb',results/'route.guide'
            verified = verify_guides(db,guide,str(checked(selected['executable'])))
            result = dict(status='global-route-verified',database=ref(db),guide=ref(guide),
                          guideReadback=verified,supplies=supply_counts(log,require_grid=True))
        except Exception as exc:
            if hashes:
                raise
            recovery = {}
            if not restart and capture and output.is_file() and output.stat().st_size:
                if log.read_text(errors='replace').splitlines().count('M02_PIN_ACCESS_SAVED '+str(output))==1:
                    recovery['savedPinAccess'] = ref(output)
            save(outcome,dict(status='failed',request=ref(req),log=ref(log),error=str(exc),**recovery,**restart))
            raise
        save(outcome,dict(**result,request=ref(req),log=ref(log),**restart))
        return read(outcome)


def preflight_downstream(receipt, side, through):
    from m02_finish_replayed_pair import STAGES, research_stream_options, verify_run_conditions

    control = read(receipt)
    root = checked(control['branches'][side]['standard']).parent
    work = root/'work'
    cts, _, _, variant, hook, global_command = fixed_route_inputs(control,side,work)
    if global_command[-2:] != ['PRE_GLOBAL_ROUTE_TCL='+str(hook),'do-grt']:
        raise ValueError('Unexpected fixed global route target')
    base = global_command[:-2]
    placement = read(checked(read(cts.parent/'placed.json')['inputs']))
    conditions = verify_run_conditions(base,placement['settings'])
    commands = [('detail',[*base,'do-5_2_route'],'flow.sh 5_2_route detail_route')]
    if through=='finish':
        options = research_stream_options(base,root) if side=='research' else []
        stream = work/'results'/variant/'6_final.gds'
        commands.append(('finish',[*base,*options,*STAGES[-1][1]],str(stream)))
    resolved = {}
    for name,command,expected in commands:
        dry = subprocess.run([command[0],'-n',*command[1:]],capture_output=True,text=True,timeout=30,check=True)
        if expected not in dry.stdout:
            raise ValueError('Native flow does not resolve the selected '+name+' target')
        resolved[name] = dict(command=command,expected=expected,makeOutputSha256=hashlib.sha256(dry.stdout.encode()).hexdigest())
    output = root/(through+'-preflight.json')
    save(output,dict(control=ref(receipt),side=side,conditions=conditions,stages=resolved))
    return dict(side=side,state='prepared',through=through,plan=ref(output))


def recovered_detail_result(root, work, variant, command, seed):
    """Recover a missing receipt only after the native wrapper recorded the finished database."""
    from m02_aligned_detail_route import detail_outputs
    log = root/'detail.log'
    database = work/'results'/variant/'5_2_route.odb'
    last = ''
    recorded_write = False
    with log.open() as stream:
        for line in stream:
            if line.strip():
                last = line.rstrip()
                recorded_write |= last == 'write_db '+str(database)
    summary = re.fullmatch(r'5_2_route\s+\.odb\s+\d+\s+\d+\s+([0-9a-f]{20})',last)
    if not recorded_write or summary is None:
        raise ValueError('Interrupted detailed route has no final database summary')
    if native_summary_hash(database) != summary[1]:
        raise ValueError('Interrupted detailed route database differs from its final summary')
    return dict(status='detail-route-verified',output=detail_outputs(work,variant,command,seed),
                request=ref(root/'detail-inputs.json'),log=ref(log))


def detail_control(receipt, side, timeout, wait=False):
    from m02_aligned_detail_route import detail_outputs, handoff
    control = read(receipt)
    selected = control['branches'][side]
    root = checked(selected['standard']).parent
    work = root/'work'
    global_receipt = root/'routing-result.json'
    result = read(global_receipt)
    request_file = checked(result['request'])
    request = read(request_file)
    if (request_file != root/'routing-inputs.json' or request['control'] != ref(receipt)
            or request['side'] != side or request['input'] != selected['standard']
            or result['status'] != 'global-route-verified'):
        raise ValueError('Detailed route requires a verified global route for this clock-rule control')
    hook = Path(__file__).with_name('m02_pre_grt_supplies.tcl').resolve()
    if 'checkpoint' in control:
        cts, _, original_clock, expected_variant, hook, expected = fixed_route_inputs(control,side,work)
        original = cts.parent
        settings = dict(arg.split('=',1) for arg in expected if '=' in arg)
        seed = int(settings['OR_SEED'])
    else:
        snapshot = read(checked(control['comparison']))
        if control['seed']!=snapshot['seed']:
            raise ValueError('Clock-rule routing seed differs from the selected pair')
        seed = control['seed']
        cts = checked(snapshot['branches'][side]['cts'])
        original = cts.parent
        original_clock = checked(read(original/'clock-readback.json')['constraints'])
        base = read(cts)['command'][:-2]
        expected = routing_command([('WORK_HOME='+str(work) if arg=='WORK_HOME='+str(original/'work') else arg)
                                    for arg in base],['do-grt'],hook)
        expected_variant = checked(read(cts)['output']).parent.relative_to(original/'work/results')
    database = checked(result['database'])
    variant = database.parent.relative_to(work/'results')
    staged = database.with_name('4_cts.odb')
    clock = database.with_name('4_cts.sdc')
    if (variant!=expected_variant or ref(staged)['sha256']!=selected['standard']['sha256']
            or checked(request['clock'])!=original_clock or ref(clock)['sha256']!=request['clock']['sha256']
            or request['supplyHook']!=ref(hook)):
        raise ValueError('Staged clock-rule database, constraints or policy differ from selected branch')
    if request['command'] != expected or checked(result['guide']) != database.with_name('route.guide'):
        raise ValueError('Clock-rule route command or guide differs from selected branch')
    with (root/'detail.lock').open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX if wait else fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return dict(side=side,state='already-scheduled',directory=str(root))
        restored = None
        if 'restart' in result:
            restored = checked(result['restart']['database'])
            failed = read(checked(result['restart']['failure']))
            if (failed['request']!=ref(request_file) or restored!=database.parent/'pin-access.odb'
                    or ref(checked(failed['savedPinAccess']))['sha256']!=result['restart']['database']['sha256']):
                raise ValueError('Restored clock-control route belongs to another request')
        inputs = handoff(work,variant,expected,clock,result['database'],result['guide']['sha256'],restored=restored)
        if expected[-2:]!=['PRE_GLOBAL_ROUTE_TCL='+str(hook),'do-grt']:
            raise ValueError('Unexpected global route target or supply hook')
        command = [*expected[:-2],'do-5_2_route']
        job = dict(globalRoute=ref(global_receipt),inputs=inputs,command=command,seed=seed)
        req = root/'detail-inputs.json'
        outcome = root/'detail-result.json'
        if req.exists() and read(req)!=job:
            raise ValueError('Saved detailed route refers to different inputs')
        if outcome.exists():
            saved = read(outcome)
            if saved['request'] != ref(req) or checked(saved['log']) != root/'detail.log':
                raise ValueError('Saved detailed route does not match selected request or log')
            if saved['status']=='detail-route-verified' and saved['output']!=detail_outputs(work,variant,command,seed):
                raise ValueError('Saved detailed route differs from native outputs')
            return saved
        if req.exists():
            recovered = recovered_detail_result(root,work,variant,command,seed)
            save(outcome,recovered)
            return recovered
        save(req,job)
        log = root/'detail.log'
        print(req,flush=True)
        try:
            env = dict(os.environ,PATH=str(original/'locked-bin')+os.pathsep+os.environ['PATH'])
            run_stage(command,env,log,timeout)
            output = detail_outputs(work,variant,command,seed)
            final = dict(status='detail-route-verified',output=output)
        except Exception as exc:
            final = dict(status='failed',error=str(exc))
        save(outcome,dict(**final,request=ref(req),log=ref(log)))
        return read(outcome)


def finish_identity(control):
    if 'checkpoint' not in control:
        snapshot = read(checked(control['comparison']))
        if any(control[k]!=snapshot[k] for k in ('point','seed')):
            raise ValueError('Clock-rule control and alignment select different points or seeds')
        return dict(point=control['point'],seed=control['seed'])
    pair = read(checked(control['checkpoint']))
    settings = []
    for side in ('official','research'):
        cts = read(checked(pair['completed'][side]))
        placed = read(checked(cts['placement']))
        settings.append(read(checked(placed['inputs']))['settings'])
    if settings[0]!=settings[1] or control['coordinate']!=pair['libraries']['coordinate']:
        raise ValueError('Fixed clock control requires matching pair conditions and coordinate')
    return dict(coordinate=control['coordinate'],seed=settings[0]['seed'])


def verify_final_copy(log, results):
    merged = results/'6_1_merged.gds'
    final = results/'6_final.gds'
    last = ''
    with log.open() as stream:
        for line in stream:
            if line.strip():
                last = line.rstrip()
    if last != f'cp {merged} {final}' or merged.stat().st_size == 0 or ref(merged)['sha256'] != ref(final)['sha256']:
        raise ValueError('Interrupted final stream lacks a verified final GDS copy')


def finish_control(receipt, side, detail, timeout):
    from m02_aligned_finish import measure_finish
    from m02_finish_replayed_pair import STAGES, research_stream_options

    control = read(receipt)
    identity = finish_identity(control)
    root = checked(control['branches'][side]['standard']).parent
    work = root/'work'
    detail_file = root/'detail-result.json'
    if read(detail_file)!=detail or detail['status']!='detail-route-verified':
        raise ValueError('Final stream requires this branch’s verified detailed routing result')
    job = read(checked(detail['request']))
    if checked(detail['request'])!=root/'detail-inputs.json' or checked(job['globalRoute'])!=root/'routing-result.json':
        raise ValueError('Final stream refers to another branch')
    database = checked(detail['output']['database'])
    variant = database.parent.relative_to(work/'results')
    if 'checkpoint' in control:
        cts, _, _, expected_variant, _, expected = fixed_route_inputs(control,side,work)
        original = cts.parent
        if variant!=expected_variant or job['command']!=[*expected[:-2],'do-5_2_route'] or job['seed']!=identity['seed']:
            raise ValueError('Fixed finish differs from the detailed route inputs')
        from m02_finish_replayed_pair import verify_run_conditions
        placement = read(checked(read(original/'placed.json')['inputs']))
        verify_run_conditions(job['command'][:-1],placement['settings'])
    else:
        original = checked(read(checked(control['comparison']))['branches'][side]['cts']).parent
    with (root/'finish.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        req, result, log = root/'finish-inputs.json',root/'finish-result.json',root/'finish.log'
        previous = read(req) if req.exists() else None
        base = job['command'][:-1]
        options = research_stream_options(base,root,previous['command'] if previous else None) if side=='research' else []
        command = [*base,*options,*STAGES[-1][1]]
        request = dict(control=ref(receipt),**identity,side=side,
                       detail=ref(detail_file),command=command)
        if previous is not None and previous!=request:
            raise ValueError('Final stream inputs changed')
        if result.exists():
            saved = read(result)
            if saved['request']!=ref(req) or checked(saved['log'])!=log:
                raise ValueError('Final stream receipt does not match its request or log')
            if saved['status']=='failed':
                return saved
        elif previous is not None:
            verify_final_copy(log,work/'results'/variant)
        else:
            save(req,request)
            print(req,flush=True)
            try:
                env = dict(os.environ,PATH=str(original/'locked-bin')+os.pathsep+os.environ['PATH'])
                run_stage(command,env,log,timeout)
            except Exception as exc:
                save(result,dict(status='failed',error=str(exc),request=ref(req),log=ref(log)))
                return read(result)
        try:
            proof = measure_finish(original,work,variant,command,detail['output'],identity['seed'])
        except Exception as exc:
            if previous is not None or result.exists():
                raise
            save(result,dict(status='failed',error=str(exc),request=ref(req),log=ref(log)))
            return read(result)
        final = dict(status='finish-verified',request=ref(req),log=ref(log),outputs=proof)
        if result.exists() and read(result)!=final:
            raise ValueError('Native final stream or measured outputs changed')
        if not result.exists():
            save(result,final)
        return final


def control_branch_result(receipt, control, identity, side):
    root = checked(control['branches'][side]['standard']).parent
    final = root/'finish-result.json'
    if not final.exists():
        return None
    record = read(final)
    if record['status']!='finish-verified':
        return None
    req = checked(record['request'])
    job = read(req)
    if (req!=root/'finish-inputs.json' or job['control']!=ref(receipt) or job['side']!=side
            or any(job.get(k)!=v for k,v in identity.items())
            or checked(job['detail'])!=root/'detail-result.json'):
        raise ValueError('Clock-rule final stream belongs to another comparison')
    proof = record['outputs']
    native = proof['native']
    work = root/'work'
    variant = Path(native['variant'])
    gds = checked(proof['gds'])
    if (Path(native['work'])!=work or variant.is_absolute() or '..' in variant.parts
            or gds!=work/'results'/variant/'6_final.gds'
            or native['nativeArtifacts'][str(gds.relative_to(work))]['sha256']!=proof['gds']['sha256']):
        raise ValueError('Unexpected final stream')
    if native_metrics(native)!=proof['metrics']:
        raise ValueError('Clock-rule paired metrics differ from native reports')
    return dict(receipt=ref(final),gds=proof['gds'],metrics=proof['metrics'])


def collect_control(receipt):
    control = read(receipt)
    identity = finish_identity(control)
    rows = {}
    for side in ('official','research'):
        row = control_branch_result(receipt, control, identity, side)
        if row is None:
            return None
        rows[side] = row
    official,research = (rows[s]['metrics'] for s in ('official','research'))
    if not official or set(official)!=set(research):
        raise ValueError('The native final reports have different metric sets')
    result = dict(control=ref(receipt),**identity,branches=rows,
                  researchMinusOfficial={k:research[k]-official[k] for k in official})
    paired = receipt.parent/'paired-finish.json'
    with (receipt.parent/'collection.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if paired.exists() and read(paired)!=result:
            raise ValueError('Previously collected clock-rule pair differs')
        if not paired.exists():
            save(paired,result)
    return paired


def terminal_layer_congestion(log):
    """Report the router's final overflow by layer from one immutable attempt log."""
    error = b'[ERROR GRT-0116] Global routing finished with congestion.'
    header = b'[INFO GRT-0096] Final congestion report:'
    previous_header = None
    selected = None
    offset = 0
    with log.open('rb') as stream:
        for line in stream:
            error_at = line.rfind(error)
            if error_at >= 0:
                preceding = line.rfind(header, 0, error_at)
                start = offset + preceding + len(header) if preceding >= 0 else previous_header
                selected = (start, offset + error_at)
            header_at = line.rfind(header)
            if header_at >= 0:
                previous_header = offset + header_at + len(header)
            offset += len(line)
        if selected is None:
            return None
        failure = dict(code='GRT-0116', log=ref(log))
        start, stop = selected
        if start is None:
            return failure
        stream.seek(start)
        totals = {}
        while stream.tell() < stop:
            line = stream.readline(stop - stream.tell()).decode()
            row = re.fullmatch(r'(li1|met[1-5]|Total)\s+\d+\s+\d+\s+[\d.]+%\s+\d+\s*/\s*\d+\s*/\s*(\d+)', line.strip())
            if row:
                if row[1] in totals:
                    raise ValueError('Duplicate row in final congestion table')
                totals[row[1]] = int(row[2])
                if row[1]=='Total':
                    break
        if set(totals)=={'li1','met1','met2','met3','met4','met5','Total'}:
            total = totals.pop('Total')
            if sum(totals.values())!=total:
                raise ValueError('Layer overflows differ from final routing total')
            failure.update(totalOverflow=total,overflowByLayer=totals)
    return failure


def global_congestion_failure(root, result, branch):
    """Read the terminal SKY130 layer table and spatial markers from this route."""
    from m02_sampled_routing_recovery import congestion_snapshots
    log = checked(result['log'])
    if log != root/'run.log':
        raise ValueError('Terminal log belongs to another clock-rule branch')
    failure = terminal_layer_congestion(log)
    if failure is None:
        return None
    cts = checked(branch['cts'])
    variant = checked(branch['database']).parent.relative_to(cts.parent/'work/results')
    reports = root/'work/reports'/variant
    markers, _ = congestion_snapshots(reports, include_hotspots=True, final_only=True)
    if markers:
        marker, = markers
        artifact = ref(reports/'congestion.rpt')
        if marker['sha256']!=artifact['sha256']:
            raise ValueError('Final congestion markers changed during readback')
        failure.update(markerReport=artifact,hotspots=marker['hotspots'],directions=marker['directions'])
    return failure


def campaign_control(comparison, manifest, *, execute, timeout, global_timeout=None):
    from m02_sampled_routing_recovery import find_router
    snapshot, placement = read(comparison), read(manifest)
    if (comparison.name!='comparison.json' or not comparison.parent.match('paired-alignment-*')
            or comparison.parent.parent!=manifest.parent or snapshot['placement']!=ref(manifest)
            or any(snapshot[k]!=placement[k] for k in ('point','seed'))):
        raise ValueError('Clock control belongs to another sampled placement')
    command = [sys.executable,str(Path(__file__).resolve()),str(comparison),'--route','both',
               '--through','finish','--wait-existing','--timeout',str(timeout)]
    if global_timeout is not None:
        command.extend(['--global-timeout', str(global_timeout)])
    if execute:
        subprocess.run(command,check=True)
    status = dict(point=snapshot['point'],seed=snapshot['seed'],comparison=ref(comparison),command=command)
    receipt = comparison.parent/'standard-clock-rule-control/inputs.json'
    if not receipt.exists():
        return dict(status,state='awaiting-preparation')
    control = read(receipt)
    if (control['comparison']!=ref(comparison) or control['point']!=snapshot['point']
            or control['seed']!=snapshot['seed']):
        raise ValueError('Clock-rule preparation differs from selected alignment')
    branches = {}
    for side, row in control['branches'].items():
        branch = snapshot['branches'][side]
        root = checked(row['standard']).parent
        if row['source']!=branch['alignedDatabase'] or root.parent!=receipt.parent:
            raise ValueError('Clock-rule branch differs from selected geometry')
        state = branches[side] = dict(stage='global',state='awaiting-inputs')
        for stage,stem,script,product in [('global','routing','global_route.tcl','5_1_grt.json'),
                                          ('detail','detail','detail_route.tcl','5_2_route.json'),
                                          ('finish','finish',None,None)]:
            req, terminal = root/(stem+'-inputs.json'),root/(stem+'-result.json')
            if not req.exists():
                if terminal.exists():
                    raise ValueError('Terminal clock-rule receipt has no request')
                branches[side]=dict(stage=stage,state='awaiting-inputs')
                break
            job = read(req)
            if stage=='detail':
                if checked(job['globalRoute'])!=root/'routing-result.json':
                    raise ValueError('Clock-rule detail request refers to another global route')
            elif job['control']!=ref(receipt) or job['side']!=side:
                raise ValueError('Clock-rule request refers to another side or policy')
            state=dict(stage=stage,inputs=ref(req))
            branches[side]=state
            if terminal.exists():
                result=read(terminal)
                if result['request']!=ref(req):
                    raise ValueError('Terminal clock-rule receipt refers to another request')
                expected = {'global':'global-route-verified','detail':'detail-route-verified','finish':'finish-verified'}
                if result['status'] not in ('failed',expected[stage]):
                    raise ValueError('Unexpected terminal state for '+stage)
                state.update(state=result['status'],result=ref(terminal))
                if result['status']=='failed':
                    state['error']=result['error']
                    if stage=='global':
                        congestion=global_congestion_failure(root,result,branch)
                        if congestion:
                            state['congestion']=congestion
                    break
                continue
            state['state']='awaiting-terminal-receipt'
            if script:
                args=dict(a.split('=',1) for a in job['command'] if '=' in a)
                cts=checked(branch['cts'])
                variant=checked(branch['database']).parent.relative_to(cts.parent/'work/results')
                target=root/'work/logs'/variant/product
                if Path(args['WORK_HOME'])!=root/'work' or ref(Path(args['OPENROAD_EXE']))!=branch['executable']:
                    raise ValueError('Clock-rule router differs from the selected branch')
                worker=find_router(Path(args['OPENROAD_EXE']),args['NUM_CORES'],script,target)
                if worker:
                    state.update(state='routing',worker=worker)
            break
    pair=receipt.parent/'paired-finish.json'
    if pair.exists() and (not all(r['state']=='finish-verified' for r in branches.values())
                          or collect_control(receipt)!=pair):
        raise ValueError('Clock-rule comparison has no matching verified branch results')
    if execute and not pair.exists():
        raise ValueError('Completed clock-rule workflow has no paired final report')
    return dict(status,control=ref(receipt),branches=branches,pairedFinish=ref(pair) if pair.exists() else None)


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('comparison',type=Path,help='Comparison, fixed CTS checkpoint, or release directory with --coordinate')
    cli.add_argument('--coordinate',choices=('h7-v095','h7-v105','h9-v095','h9-v105'),help='Resolve the currently delivered fixed candidate; omit --route for read-only progress')
    cli.add_argument('--fixed-cts',action='store_true',help='Prepare reversible standard-clock databases from a fixed-coordinate paired CTS checkpoint')
    cli.add_argument('--route',choices=('official','research','both'))
    cli.add_argument('--timeout',type=int,default=1800,help='Time limit in seconds for each native stage')
    cli.add_argument('--global-timeout',type=int,help='Override the limit for initial pin access and global routing')
    cli.add_argument('--through',choices=('global','detail','finish'),default='global')
    cli.add_argument('--preflight',action='store_true',help='Stage the fixed CTS control and verify the selected branch routing command')
    cli.add_argument('--wait-existing',action='store_true',help='Join an active route before advancing it')
    cli.add_argument('--access-inventory',action='store_true',help='Read the initial placed access patterns by cell master for each selected branch')
    args = cli.parse_args()
    if args.access_inventory and (not args.coordinate or args.route):
        cli.error('--access-inventory requires a coordinate in read-only mode')
    if args.coordinate:
        args.fixed_cts = True
    if args.through!='global' and not args.route:
        cli.error('continuation requires --route')
    if args.timeout < 1 or (args.global_timeout is not None and args.global_timeout < 1):
        cli.error('Stage time limits must be positive')
    if args.preflight and not (args.fixed_cts and args.route):
        cli.error('--preflight requires --fixed-cts and --route')
    source = args.comparison.resolve(strict=True)
    if args.coordinate:
        selected = selected_checkpoint(source,args.coordinate)
        if not args.route and 'checkpoint' in selected:
            progress = fixed_control_progress(checked(selected['checkpoint']),access_inventory=args.access_inventory)
            if progress is not None:
                selected['standardClockControl'] = progress
        print(json.dumps(selected,indent=2),flush=True)
        if not args.route:
            cli.exit()
        if selected['status']!='ready':
            cli.exit(2,'Selected candidate is '+selected['status']+'\n')
        source = checked(selected['checkpoint'])
    receipt = prepare_fixed(source) if args.fixed_cts else prepare(source)
    print(receipt,flush=True)
    if args.route:
        failed = []
        publish_layouts = False
        for side in (('official','research') if args.route=='both' else (args.route,)):
            try:
                state = route_control(receipt,side,args.global_timeout or args.timeout,args.wait_existing,args.preflight)
            except Exception as exc:
                # A recorded terminal routing failure leaves the independent side runnable.
                row = read(receipt)['branches'][side]
                result = checked(row['standard']).parent/'routing-result.json'
                if not result.exists() or read(result).get('status') != 'failed':
                    raise
                state = read(result)
                if state.get('error') != str(exc):
                    raise
            if args.preflight and args.through!='global' and (state.get('state')=='prepared' or state.get('status')=='global-route-verified'):
                state = preflight_downstream(receipt,side,args.through)
            elif args.through in ('detail','finish') and state.get('status')=='global-route-verified':
                state = detail_control(receipt,side,args.timeout,args.wait_existing)
            if args.through=='finish' and state.get('status')=='detail-route-verified':
                state = finish_control(receipt,side,state,args.timeout)
                if state.get('status')=='finish-verified':
                    pair = collect_control(receipt)
                    publish_layouts = bool(args.coordinate)
                    if pair:
                        print(pair,flush=True)
            print(state,flush=True)
            if state.get('state')=='already-scheduled':
                break
            if state.get('status')=='failed':
                publish_layouts |= bool(args.coordinate and not args.preflight)
                failed.append(side)
        if publish_layouts:
            from m02_release_state_delivery import refresh_fixed_layouts
            refresh_fixed_layouts(args.comparison.resolve(strict=True))
        if failed:
            raise SystemExit('Clock-rule route failed: '+', '.join(failed))
