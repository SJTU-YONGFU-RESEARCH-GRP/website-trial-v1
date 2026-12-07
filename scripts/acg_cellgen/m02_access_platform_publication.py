"""Submit an access-cell workflow and verify the stored layout, model, and measurement."""
from hashlib import sha256
from pathlib import Path
from math import isfinite
import subprocess

from m02_7t_dff_catalog import load, read, ref, save
from m02_ibex_finish_from_floorplan import checked
from m02_platform_environment import platform_env

tools=Path(__file__).resolve().parent

def stored_artifact(storage, artifact):
    path = (storage/artifact['relativePath']).resolve(strict=True)
    if storage not in path.parents or artifact['storedSha256'] != artifact['sha256']:
        raise ValueError('Invalid stored artifact')
    return checked(dict(path=str(path),sha256=artifact['sha256']))


def verify_capacitance_policy(measured, published, run=None):
    policy = measured.get('capacitanceReduction')
    order = measured.get('capacitanceMergeOrder')
    if order != published.get('capacitanceMergeOrder') or order not in (None, 'physical-v1'):
        raise ValueError('Platform capacitor merge order differs from measured extraction')
    if policy != published.get('capacitanceReduction'):
        raise ValueError('Platform capacitance reduction differs from the measured extraction')
    database_replay = 'inputLvsDatabase' in published or 'measuredExtraction' in published
    if order is not None and (policy is not None or not database_replay):
        raise ValueError('Physical merge order requires reduced database replay')
    if policy is None and not database_replay:
        return
    if policy is not None and policy != {'mode':'retain-all','minimumFf':0.0}:
        raise ValueError('Unverified full-RC platform extraction')
    if not database_replay:
        if measured['extractor']['sha256'] != published['extractor']['sha256']:
            raise ValueError('Unverified full-RC platform extraction')
        return
    # Database replay uses a separately inventoried driver. Bind the change to the
    # selected catalog configuration and the exact offline extraction it names.
    if not run:
        raise ValueError('Missing platform configuration for LVS database replay')
    from pex_kpex import measured_database
    entry, = [c for c in load(run['catalog'])['cells'] if c['id'] == run['cell']
              and c['config']['sha256'] == run['configSha256']]
    cfg = load(entry['config'])
    runtime = cfg['charRuntime']
    template = load(runtime['pexTemplate'])
    if template.get('capacitanceMergeOrder') != order:
        raise ValueError('Platform configuration differs from measured capacitor merge order')
    if policy is None and (template.get('preserveSmallCapacitances') is not False
                           or type(published.get('workerPythonHashSeed')) is not int
                           or published['workerPythonHashSeed'] != 0):
        raise ValueError('Reduced database replay requires the pinned worker hash seed')
    source = template.get('measuredExtraction')
    selected = cfg['cell']['extractionEvidence']
    if policy is None:
        # Both reduced extractions must replay the same original GDS-derived database.
        if (source != measured.get('measuredExtraction') or load(selected) != measured
                or measured.get('inputLvsDatabase') != published.get('inputLvsDatabase')
                or type(measured.get('workerPythonHashSeed')) is not int or measured['workerPythonHashSeed'] != 0
                or measured['extractor'] != published['extractor']):
            raise ValueError('Reduced extraction baseline differs from the platform replay')
    elif source != selected or load(source) != measured:
        raise ValueError('Database replay differs from the selected measurement')
    if (not source or source != published.get('measuredExtraction')
            or runtime['pexDriver'] != published['extractor']
            or cfg['assets']['pexDriver'] != runtime['pexDriver'] or published['gdsSha256'] != measured['gdsSha256']):
        raise ValueError('Database replay differs from the selected source or driver')
    checked(runtime['pexDriver'])
    request = dict(template, gds=cfg['cell']['gds'], cell=cfg['cell']['subckt'],
                   ports=published['ports'], substrateNet=published['substrateParameter']['lvs_sub'])
    if ref(measured_database(request)) != published.get('inputLvsDatabase'):
        raise ValueError('Platform replay used a different measured LVS database')



def verify_stored_characterization_inputs(characterization, artifacts):
    for role in ('gds', 'extractedNetlist', 'extractionEvidence'):
        if characterization['artifacts'][role]['sha256'] != ref(artifacts[role])['sha256']:
            raise ValueError('Stored characterization refers to a different input: '+role)


def verify_characterization_replay(run, replay, measured_extraction=None):
    stage, = [item for item in run['workflow']['stages'] if item['kind']=='char-bridge']
    storage = Path(run['storageRoot']).resolve(strict=True)
    artifacts = {}
    for role in ('characterization','extractedNetlist','extractionEvidence'):
        artifact, = [a for a in stage['artifacts'] if a['role']==role]
        artifacts[role] = stored_artifact(storage,artifact)
    for role in ('extractedNetlist','extractionEvidence'):
        if replay['artifacts'][role] != ref(artifacts[role]):
            raise ValueError('Replay uses a different platform extraction: '+role)
    if measured_extraction is not None:
        verify_capacitance_policy(measured_extraction,read(artifacts['extractionEvidence']),run)
    stored = read(artifacts['characterization'])
    generated, = [a for stage in run['workflow']['stages'] if stage['kind']=='generate'
                  for a in stage['artifacts'] if a['role']=='gds']
    artifacts['gds'] = stored_artifact(storage, generated)
    verify_stored_characterization_inputs(stored, artifacts)
    checked(replay['artifacts']['gds'])
    if (replay['artifacts']['gds']['sha256'] != generated['sha256']
            or read(artifacts['extractionEvidence'])['gdsSha256'] != generated['sha256']):
        raise ValueError('Replayed geometry differs from the stored layout')
    conditions = stored['artifacts']['characterizationConditionsCanonicalJson']
    digest = sha256(conditions.encode()).hexdigest()
    if (replay['artifacts']['characterizationConditionsCanonicalJson'] != conditions
            or any(result['artifacts']['conditionsSha256'] != digest for result in (stored, replay))):
        raise ValueError('Replayed measurement conditions differ from stored characterization')
    if (any(result['accepted'] is not True or result['code']!='PASS' for result in (stored, replay))
            or any(replay['kpi_snapshot'][k]!=stored['kpi_snapshot'][k]
                   for k in ('directMetrics','libcharxMetrics'))):
        raise ValueError('Replayed values differ from stored characterization')


def measured_platform_metrics(measurement_file, workflow_file):
    """Compare offline and platform-owned values at the same sample and extraction settings."""
    measurement = read(measurement_file)
    run = read(workflow_file)
    if (run['pointId'] != measurement['point'] or run['design'] != measurement['design']
            or run['identity']['variables'] != measurement['variables']):
        raise ValueError('Platform and offline measurements belong to different samples')
    stages = run['workflow']['stages']
    if ([stage['kind'] for stage in stages] != ['generate','model-variant','lef','pv','char-bridge']
            or any(stage['status']!='succeeded' for stage in stages)):
        raise ValueError('Expected a successful five-stage workflow')
    storage = Path(run['storageRoot']).resolve(strict=True)
    artifacts = {a['role']: stored_artifact(storage,a) for stage in stages for a in stage['artifacts']}
    offline = load(measurement['result'])
    platform = read(artifacts['characterization'])
    verify_stored_characterization_inputs(platform, artifacts)
    extraction = read(artifacts['extractionEvidence'])
    if (offline['artifacts']['gds']['sha256'] != ref(artifacts['gds'])['sha256']
            or extraction['extractedNetlistSha256'] != ref(artifacts['extractedNetlist'])['sha256']
            or extraction['gdsSha256'] != offline['artifacts']['gds']['sha256']
            or ref(artifacts['modelVariant'])['sha256'] != measurement['model']['sha256']
            or offline['artifacts']['characterizationConditionsCanonicalJson']
               != platform['artifacts']['characterizationConditionsCanonicalJson']
            or not all(r['accepted'] and r['code']=='PASS' for r in (offline,platform))):
        raise ValueError('Geometry, model or electrical conditions differ between measurements')
    verify_capacitance_policy(load(measurement['extraction']),extraction,run)
    delta = {}
    for method in ('directMetrics','libcharxMetrics'):
        a,b = [r['kpi_snapshot'][method] for r in (offline,platform)]
        if a.keys()!=b.keys() or len(a)!=measurement['pairedMetrics']:
            raise ValueError('Different measured metric grids: '+method)
        if not a or not all(isinstance(v,(int,float)) and not isinstance(v,bool) and isfinite(v)
                            for metrics in (a,b) for v in metrics.values()):
            raise ValueError('Invalid electrical measurement: '+method)
        differences = {}
        for key, offline_value in a.items():
            platform_value = b[key]
            scale = max(abs(offline_value), abs(platform_value))
            differences[key] = abs(offline_value - platform_value) / scale if scale else 0
        worst = max(sorted(differences), key=differences.get)
        delta[method] = dict(count=len(a), equalValues=sum(value==b[key] for key,value in a.items()),
                             maximumRelativeDifference=differences[worst])
        if differences[worst]:
            delta[method]['largestDifference'] = dict(metric=worst, offline=a[worst], platform=b[worst])
    return dict(offline=ref(measurement_file),workflow=ref(workflow_file),characterization=ref(artifacts['characterization']),
                metricsByMethod=delta)


def failed_characterization_report(run):
    for stage in run['workflow']['stages']:
        if stage['kind'] != 'char-bridge' or stage['status'] != 'failed':
            continue
        error = stage.get('error') or {}
        digest = (error.get('details') or {}).get('reportSha256')
        if not digest or not run.get('storageRoot'):
            return None
        job = stage['job']['id']
        if Path(job).name != job or job in ('.', '..'):
            raise ValueError('Invalid characterization job directory')
        path = Path(run['storageRoot'])/'jobs'/job/'output/acg-char-bridge/result.json'
        if not path.is_file():
            return None
        binding = dict(path=str(path), sha256=digest)
        report = load(binding)
        if report.get('accepted') is not False or report.get('code') != error.get('code'):
            raise ValueError('Characterization failure differs from workflow receipt')
        snapshot = report['kpi_snapshot']
        return dict(report=binding, issues=snapshot['diagnosis']['issues'],
                    directMetricCount=len(snapshot['directMetrics']),
                    libcharxMetricCount=len(snapshot['libcharxMetrics']))
    return None


def active_platform_runner(work):
    script=bytes(tools/'run-real-cell-workflow.mjs')
    output=b'M02_CELL_WORKFLOW_OUT='+bytes(work.resolve())
    for process in Path('/proc').glob('[0-9]*'):
        try:
            argv=(process/'cmdline').read_bytes().split(b'\0')
            if argv[1:4]==[b'--import',b'tsx',script] and output in (process/'environ').read_bytes().split(b'\0'):
                return int(process.name)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return None


def verify_platform_run(out,point,entry,frozen,result,physical,measured,metric_count,replay=None):
    from m02_sample_dff_requests import pin_catalog_latches
    source = checked(frozen)
    pinned = out/('catalog-latches-'+frozen['sha256'])
    selected = None
    retry_timeout = False
    for attempt in range(1,1000):
        work=out/f'workflow-{attempt}'
        new_attempt=not work.exists()
        receipt=work/'receipt.json'
        locator=work/'run-location.json'
        recover=False
        if not new_attempt and not receipt.is_file():
            process=active_platform_runner(work)
            if process:
                raise ValueError(f'Platform attempt is still running (PID {process}): {work}')
        if not receipt.is_file() and locator.is_file():
            location=read(locator)
            recover=(location['pointId']==point and location['cell']==entry['id']
                     and Path(location['databasePath']).is_file() and Path(location['storageRoot']).is_dir())
        if new_attempt or recover:
            selected = selected or ref(pin_catalog_latches(source,pinned))
            env=dict(platform_env(),M02_KEEP_WORK='1',M02_STANDALONE_CATALOG=selected['path'],M02_CELL=entry['id'],
                     M02_CELL_DESIGN=result['design']['path'],M02_CELL_POINT=point,M02_CELL_WORKFLOW_OUT=str(work))
            env['M02_CHAR_TIMEOUT_RETRY'] = '1' if retry_timeout else '0'
            env['M02_RECOVER_RECEIPT'] = '1' if recover else '0'
            run=subprocess.run(['node','--import','tsx',str(tools/'run-real-cell-workflow.mjs')],cwd=tools.parents[1],env=env)
            if recover and run.returncode==3:
                continue
            run.check_returncode()
        if receipt.is_file():
            candidate = read(receipt)
            if (candidate['workflow']['status']=='failed' and candidate['cell']==entry['id']
                    and candidate['configSha256']==entry['config']['sha256'] and candidate['pointId']==point
                    and candidate['design']==result['design'] and candidate['identity']['variables']==result['variables']):
                diagnosis = failed_characterization_report(candidate)
                retry_timeout = bool(diagnosis and any(issue.get('exceptionType')=='TimeoutExpired'
                                                       for issue in diagnosis['issues']))
            if candidate['workflow']['status']=='awaiting-qualification' and candidate['catalog']!=frozen and selected is None:
                selected = ref(pin_catalog_latches(source,pinned))
            if (candidate['workflow']['status']=='awaiting-qualification'
                    and candidate['catalog'] in (frozen, selected) and candidate['pointId']==point
                    and candidate['design']==result['design'] and candidate['cell']==entry['id']
                    and candidate['identity']['variables']==result['variables']):
                break
        if new_attempt:
            raise ValueError('Platform attempt did not qualify for readback: '+str(work))
    else:
        raise ValueError('No successful platform run')
    run=read(receipt)
    stages=run['workflow']['stages']
    if run['catalog']==frozen:
        selected = frozen
    if (run['catalog']!=selected or run['pointId']!=point or run['identity']['variables']!=result['variables'] or
        run['cell']!=entry['id'] or [s['kind'] for s in stages]!=['generate','model-variant','lef','pv','char-bridge']):
        raise ValueError('Published selection differs')
    artifacts={}
    storage=Path(run['storageRoot']).resolve(strict=True)
    for stage in stages:
        if stage['status']!='succeeded':
            raise ValueError('Incomplete platform workflow')
        for a in stage['artifacts']:
            artifacts[a['role']]=stored_artifact(storage,a)
    for role in ('lef','gds'):
        if ref(artifacts[role])['sha256']!=physical[role]['sha256']:
            raise ValueError('Stored layout differs')
    verify_capacitance_policy(load(result['extraction']),read(artifacts['extractionEvidence']),run)
    actual=read(artifacts['characterization'])
    if (not read(artifacts['pv'])['pass'] or ref(artifacts['modelVariant'])['sha256']!=result['model']['sha256']
            or str(read(artifacts['modelVariant'])['scale'])!=str(result['variables']['vth0Scale'])
            or not actual['accepted'] or actual['code']!='PASS'):
        raise ValueError('Incomplete stored characterization')
    expected=load(result['result'])
    details={}
    if replay:
        expected,details=replay(out,entry,run,artifacts,result)
    for k in ('directMetrics','libcharxMetrics'):
        if len(actual['kpi_snapshot'][k])!=metric_count or actual['kpi_snapshot'][k]!=expected['kpi_snapshot'][k]:
            raise ValueError('Stored measurement differs: '+k)
    if 'extractionReplay' in details:
        recorded = load(details['extractionReplay'])
        if recorded != expected:
            raise ValueError('Publication references a different extraction replay')
        verify_characterization_replay(run, recorded, load(result['extraction']))
    save(out/'publication.json',dict(workflow=ref(receipt),entry=entry,measurement=ref(measured),catalog=selected,
                                     verifiedRoles=sorted(artifacts),metricsPerMethod=metric_count,**details))

