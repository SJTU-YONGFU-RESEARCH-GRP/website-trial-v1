#!/usr/bin/env python3
"""Selected-branch ORFS support binding. Parse evidence never admits a flow."""
import hashlib
import json
import os
import signal
import subprocess
from pathlib import Path
from support_role_materializer_v2 import materialize, SAFE
from support_role_resolver import ROLES
from support_role_make_capture_v1 import reference

MARK = 'ACG_SUPPORT_INTEGRATION_V1_'
HELPERS = ('support_role_integration_v1.py', 'support_role_materializer_v2.py',
           'support_role_resolver.py', 'support_role_make_capture_v1.py')
UNPROVEN = [
    'candidate-bound support physical, adjacency, pin-access and characterization qualification',
    'native CTS inverter and automatic antenna selection/consumption',
    'source-derived site, tap procedure and PDN application/PG connectivity',
    'recursive Make and native tool consumption (post-run evidence, not a pre-run prerequisite)',
]
PRE_RUN_UNAVAILABLE = 'candidate-bound support physical/characterization qualification and source-derived site/PDN capability verifier'

def derive(tech, lef, liberty, policy, stages):
    """Pure derivation; synthetic test declarations are never qualification."""
    if (type(stages) is not dict or set(stages) != {'schemaVersion','cts','antenna'}
        or stages['schemaVersion'] != 'acg.support-flow-policy.v1'
        or stages['cts'] != 'required'
        or stages['antenna'] not in ('required','disabled-by-frozen-flow')):
        raise ValueError('explicit common flow stage policy required; Ibex CTS is mandatory')
    required = {'cts_buffer','cts_inverter'}
    if stages['antenna'] == 'required':
        required.add('antenna')
    if not required.issubset(policy.get('requiredRoles', [])):
        raise ValueError('common role policy omits required CTS/antenna roles')
    result, _ = materialize(tech, lef, liberty, policy)
    bindings = dict(result['makeBindings'])
    bindings['CTS_BUF_LIST'] = result['roles']['cts_buffer'][0]['cell']
    # CTS_ARGS can bypass CTS_BUF_LIST altogether. Antenna selection is automatic
    # in this pinned ORFS; do not invent a nonexistent DIODE_CELL selector.
    bindings['CTS_ARGS'] = ''
    disabled = stages['antenna'] == 'disabled-by-frozen-flow'
    for key in ('SKIP_ANTENNA_REPAIR','SKIP_ANTENNA_REPAIR_PRE_GRT','SKIP_ANTENNA_REPAIR_POST_DRT'):
        bindings[key] = '1' if disabled else '0'
    for value in bindings.values():
        if any(not SAFE.fullmatch(word) for word in value.split()) and value not in ('0','1'):
            raise ValueError('unsafe derived support identifier')
    return dict(result, schemaVersion='acg.support-integration.v1',
                stagePolicy=stages, makeBindings=bindings, unresolved=UNPROVEN,
                diagnosticOnly=True, eligibleForFlow=False)

def bind_variables(variables, report):
    bindings = report['makeBindings']
    # Platform defaults are replaced; caller attempts to supply competing values
    # are rejected rather than interpreted as part of branch variation.
    for key, value in bindings.items():
        if key in variables and variables[key] != value:
            raise ValueError('conflicting support variable: ' + key)
    if report['stagePolicy']['antenna'] == 'disabled-by-frozen-flow':
        for key in ('SKIP_ANTENNA_REPAIR','SKIP_ANTENNA_REPAIR_PRE_GRT','SKIP_ANTENNA_REPAIR_POST_DRT'):
            if variables.get(key) != '1':
                raise ValueError('antenna disable must already be explicit in frozen variables')
    return dict(variables, **bindings)

def selected_support_audit(manifest, report):
    """Bind the whole role map, not just a permissive list of master names.

    The catalog is a common, hash-bound plan input, never qualification evidence.
    Both branch input identities are bound before checking this branch's derived
    roles. Empty optional roles are explicit; extra roles/providers fail closed.
    """
    catalog_ref = manifest.get('commonMasterCatalog')
    if type(catalog_ref) is not dict or set(catalog_ref) != {'path','sha256'}:
        raise ValueError('common support master catalog reference required')
    checked = reference(catalog_ref['path'], catalog_ref['sha256'])
    catalog = json.loads(Path(checked['resolved']).read_text())
    if (type(catalog) is not dict or set(catalog) != {'schemaVersion','commonGdsSha256','branches'}
        or catalog['schemaVersion'] != 'acg.paired-support-master-catalog.v1'
        or catalog['commonGdsSha256'] != manifest.get('commonGdsSha256')):
        raise ValueError('support master catalog common identity differs')
    branches = catalog['branches']; bindings = manifest.get('supportBranchBindings')
    if (type(branches) is not dict or set(branches) != {'reference','treatment'}
        or type(bindings) is not dict or set(bindings) != set(branches)):
        raise ValueError('complete support catalog branch bindings required')
    for branch, entry in branches.items():
        if (type(entry) is not dict or set(entry) != {'liberty','lef','roles'}
            or type(bindings[branch]) is not dict or set(bindings[branch]) != {'liberty','lef'}):
            raise ValueError('invalid support master catalog branch')
        for key in ('liberty','lef'):
            ref = entry[key]
            if (type(ref) is not dict or set(ref) != {'path','sha256'}
                or ref != bindings[branch][key]):
                raise ValueError('support master catalog branch identity differs')
        roles = entry['roles']
        if type(roles) is not dict or set(roles) != ROLES:
            raise ValueError('unknown or missing support catalog role')
        for providers in roles.values():
            if type(providers) is not list:
                raise ValueError('invalid catalog role providers')
            seen = set()
            for provider in providers:
                if type(provider) is not dict or set(provider) != {'cell','pin','inputPin'}:
                    raise ValueError('invalid support catalog provider')
                if (type(provider['cell']) is not str or not SAFE.fullmatch(provider['cell'])
                    or any(value is not None and (type(value) is not str or not SAFE.fullmatch(value))
                           for value in (provider['pin'],provider['inputPin']))):
                    raise ValueError('invalid support catalog identifier')
                item = tuple(provider[k] for k in ('cell','pin','inputPin'))
                if item in seen:
                    raise ValueError('duplicate support catalog provider')
                seen.add(item)
    branch = manifest['branch']
    if branch not in branches:
        raise ValueError('unknown selected support branch')
    entry = branches[branch]; audit = manifest['closureAudit']
    for key, group in (('liberty','customLibertyFiles'),('lef','customLefFiles')):
        if audit[group] != [entry[key]]:
            raise ValueError('catalog does not bind selected branch closure')
    order = lambda p: (p['cell'],p['pin'] or '',p['inputPin'] or '')
    actual = {role:sorted(({k:p[k] for k in ('cell','pin','inputPin')}
                          for p in providers), key=order)
              for role, providers in report['roles'].items()}
    expected = {role:sorted(providers,key=order) for role,providers in entry['roles'].items()}
    if actual != expected:
        raise ValueError('derived support roles differ from common master catalog')
    masters = sorted({p['cell'] for providers in actual.values() for p in providers})
    if 'supportMasters' in audit and audit['supportMasters'] != masters:
        raise ValueError('static or hidden support masters differ from selected branch')
    report['inputs']['masterCatalog'] = checked
    report['supportMasters'] = masters
    recheck(report)
    return dict(audit, supportMasters=masters)

def prepare(manifest, variables, destination):
    """Read only pinned common policy and the branch's audited selected inputs."""
    config = manifest.get('supportRoleIntegration')
    keys = {'schemaVersion','technologyLef','rolePolicy','flowPolicy','helpers'}
    if (type(config) is not dict or set(config) != keys or
        config['schemaVersion'] != 'acg.support-integration-input.v1'):
        raise ValueError('hash-bound support role integration is required')
    helpers = config['helpers']
    if type(helpers) is not list or len(helpers) != len(HELPERS):
        raise ValueError('complete support helper source closure required')
    for name, ref in zip(HELPERS, helpers):
        checked = reference(ref['path'], ref['sha256'])
        if Path(checked['resolved']) != Path(__file__).with_name(name).resolve():
            raise ValueError('support helper source differs')
    refs = {}
    for key in ('technologyLef','rolePolicy','flowPolicy'):
        ref = config[key]
        refs[key] = reference(ref['path'], ref['sha256'])
    audit = manifest['closureAudit']
    for key, group, selected in (
        ('lef','customLefFiles','selectedLefSha256'),
        ('liberty','customLibertyFiles','selectedLibertySha256')):
        if len(audit[group]) != 1 or audit[group][0]['sha256'] != manifest[selected]:
            raise ValueError('support inputs must be exact selected branch closure')
        ref = audit[group][0]
        refs[key] = reference(ref['path'], ref['sha256'])
    read = lambda key: Path(refs[key]['resolved']).read_text()
    result = derive(read('technologyLef'),read('lef'),read('liberty'),
                    json.loads(read('rolePolicy')),json.loads(read('flowPolicy')))
    result.update(inputs=refs, helperSources=helpers, planSha256=manifest['planSha256'],
                  branch=manifest['branch'])
    if manifest.get('researchAdmission') is not None:
        result['researchAdmission'] = manifest['researchAdmission']
    bound = bind_variables(variables, result)
    selected_support_audit(manifest, result)
    recheck(result)
    Path(destination).write_text(json.dumps(result, indent=2, sort_keys=True)+'\n')
    return result, bound

def recheck(report):
    for ref in list(report['inputs'].values()) + report['helperSources']:
        checked = reference(ref['path'], ref['sha256'])
        if 'resolved' in ref and checked['resolved'] != ref['resolved']:
            raise ValueError('support source resolution changed')

def probe_text(bindings):
    return ''.join('$(info '+MARK+k+'=$(strip $('+k+')))\n' for k in sorted(bindings)) + (
        '.PHONY: acg-support-config-audit\nacg-support-config-audit: ;\n')

def capture(make, flow, variables, report, destination, timeout=15):
    """Same command-line bindings as native Make, without v2 role-file overrides."""
    if type(timeout) not in (int,float) or not 0 < timeout <= 15:
        raise ValueError('support probe timeout must be at most 15 seconds')
    recheck(report)
    if any(os.environ.get(k) for k in ('MAKEFLAGS','GNUMAKEFLAGS','MFLAGS','MAKEFILES')):
        raise ValueError('inherited Make control variables are forbidden')
    paths = {'make':Path(make).resolve(strict=True), 'flowMakefile':Path(flow)/'Makefile'}
    if variables.get('DESIGN_CONFIG'):
        paths['designConfig'] = Path(variables['DESIGN_CONFIG'])
    captured = {key:reference(path, hashlib.sha256(path.read_bytes()).hexdigest())
                for key,path in paths.items()}
    destination = Path(destination)
    destination.write_text(probe_text(report['makeBindings']))
    command = [str(make),'-C',str(flow),'--no-print-directory','-n',
               '-f','Makefile','-f',str(destination)]
    command += [k+'='+str(v) for k,v in sorted(variables.items())]
    command += ['acg-support-config-audit']
    def cancel(signum, _frame):
        raise RuntimeError('support Make capture cancelled: ' + str(signum))
    watched = (signal.SIGTERM, signal.SIGINT)
    previous = {sig:signal.signal(sig, cancel) for sig in watched}
    proc = None
    try:
        # Defer cancellation across spawn/assignment so no child can escape the
        # cleanup handler in the interval before Popen returns its identity.
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, watched)
        try:
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, start_new_session=True)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        stdout, stderr = proc.communicate(timeout=timeout)
    finally:
        for sig in watched:
            signal.signal(sig, signal.SIG_IGN)
        try:
            if proc is not None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                # No unbounded wait, including on cancellation or hung pipes.
                proc.wait(timeout=1)
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        stream.close()
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
    if proc.returncode:
        raise ValueError('support Make capture failed: '+stderr[-1000:])
    values = {}
    for line in stdout.splitlines():
        if not line.startswith(MARK):
            continue
        key, sep, value = line[len(MARK):].partition('=')
        if not sep or key in values or key not in report['makeBindings']:
            raise ValueError('duplicate/unexpected support Make capture')
        values[key] = value
    if values != report['makeBindings']:
        raise ValueError('hidden/missing support Make bindings')
    recheck(report)
    for ref in captured.values():
        if reference(ref['path'],ref['sha256'])['resolved'] != ref['resolved']:
            raise ValueError('Make capture input changed')
    return dict(schemaVersion='acg.support-integration-capture.v1',
                diagnosticOnly=True, eligibleForFlow=False, argv=command,
                makeBindings=values, processExitCode=proc.returncode, inputs=captured,
                probeSha256=hashlib.sha256(destination.read_bytes()).hexdigest())

def require_native_qualification(report):
    binding = report.get('researchAdmission')
    if binding is None:
        raise ValueError('Support native admission unavailable: ' + PRE_RUN_UNAVAILABLE)
    from research_admission import require_native
    return require_native(binding, report)
