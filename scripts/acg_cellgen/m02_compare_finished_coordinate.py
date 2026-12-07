"""Compare a verified coordinate finish against the frozen official same-condition Ibex run."""
import argparse
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
import subprocess

from m02_ibex_finish_from_floorplan import checked, paired_settings, save
from m02_ibex_finish_evidence import inspect, verify_native_seeds
from m02_ibex_synthesis_from_export import experiment_identity, verify_backend_views
from m02_7t_dff_catalog import read, ref

ROOT = Path(__file__).resolve().parents[2]
CONTROL = ROOT/'evidence/acg-m02-paired-real-run-v1'


def native_metrics(record):
    work,variant = Path(record['work']),Path(record['variant'])
    if inspect(work,variant) != record:
        raise ValueError('Native finish bytes or metrics changed')
    return metrics_from_inspection(record)


def metrics_from_inspection(record):
    work,variant = Path(record['work']),Path(record['variant'])
    sta = Path('reports')/variant/'6_finish.rpt'
    timing_report = (work/sta).read_bytes()
    if hashlib.sha256(timing_report).hexdigest() != record['nativeArtifacts'][str(sta)]['sha256']:
        raise ValueError('Timing report changed after finish inspection')
    code = ("import {readFileSync} from 'node:fs';"
            "import {parsePairedTimingReport} from './server/modules/acgCellgen/pairedTiming.ts';"
            "console.log(JSON.stringify(parsePairedTimingReport(readFileSync(0,'utf8'))));")
    output = subprocess.check_output(['node','--experimental-strip-types','--input-type=module','-e',code],
                                     cwd=ROOT,input=timing_report)
    timing = json.loads(output)
    metrics = dict(record['nativeMetrics'],routerDrcCount=record['routerDrcCount'],
                   minimumClockPeriodNs=timing['minimumClockPeriodNs'],maxFrequencyMHz=timing['maxFrequencyMHz'])
    if len(metrics)!=8 or not all(math.isfinite(v) for v in metrics.values()):
        raise ValueError('Eight finite native metrics required')
    return metrics


def verify_reference_products(record, branch):
    work = Path(branch['outputDir'])/'work'
    if Path(record['work']).resolve() != work.resolve():
        raise ValueError('Official native metrics belong to a different work directory')
    variant = Path(record['variant'])
    products = {'def.def':('results','6_final.def'), 'gds.gds':('results','6_final.gds'),
                'spef.spef':('results','6_final.spef'), 'sta.rpt':('reports','6_finish.rpt'),
                'ir.txt':('logs','6_report.log'), 'route-drc-metrics.json':('logs','5_2_route.json')}
    for published,(folder,name) in products.items():
        archived = branch['artifacts'][published]
        if record['nativeArtifacts'][str(Path(folder)/variant/name)] != {
                'bytes':archived['sizeBytes'],'sha256':archived['sha256']}:
            raise ValueError('Official native product differs from published reference: '+published)


def verified_reference_metrics(record, branch):
    verify_reference_products(record,branch)
    return native_metrics(record)


def sampled_reference_metrics(result_path, pair):
    """Bind the official runner's archived outputs and executed seed to its assigned request."""
    request = read(checked(pair['reference']))
    result = read(result_path)
    proof = result['provenance']
    identity = dict(planSha256=request['planSha256'], branch='reference')
    if (result['planIdentity'] != identity or any(proof[k] != v for k,v in identity.items())
            or any(proof[k] != request[k] for k in ('activity','seed','selectedLibertySha256',
                                                     'selectedLefSha256','commonGdsSha256'))
            or result['activity'] != request['activity']
            or proof['renderedSDCsha256'] != request['renderedSdc']['sha256']):
        raise ValueError('Official result does not match the assigned experiment')
    directory = result_path.resolve().parent
    artifacts = result['artifacts']
    def artifact(role, name):
        path = checked(artifacts[role]).resolve()
        if path != directory/'artifacts'/name:
            raise ValueError('Official artifact belongs to a different run: '+role)
        return path
    if (read(artifact('provenance','provenance.json')) != proof or
            proof['artifacts'] != {k:v for k,v in artifacts.items() if k != 'provenance'}):
        raise ValueError('Official result differs from archived provenance')
    for role,name,expected in [('activity-hook','activity-hook.tcl',pair['hooks']['PRE_FINAL_REPORT_TCL']),
                               ('report-hook','report-hook.tcl',pair['hooks']['POST_FINAL_REPORT_TCL']),
                               ('sdc','rendered.sdc',request['renderedSdc'])]:
        if ref(artifact(role,name))['sha256'] != expected['sha256']:
            raise ValueError('Official conditions changed: '+role)
    work = directory/'work'
    variant = Path(request['platform'])/request['designNickname']/'scan'
    logs = work/'logs'/variant
    seeds = verify_native_seeds(logs, logs, pair['seed'])
    published = {}
    for role,name in [('gds','gds.gds'),('def','def.def'),('spef','spef.spef'),('sta','sta.rpt'),
                      ('ir','ir.txt'),('route-drc-metrics','route-drc-metrics.json')]:
        path = artifact(role,name)
        published[name] = dict(sizeBytes=path.stat().st_size,sha256=artifacts[role]['sha256'])
    native = inspect(work,variant)
    verify_reference_products(native,dict(outputDir=str(directory),artifacts=published))
    metrics = metrics_from_inspection(native)
    if result['metrics'] != {k:v for k,v in metrics.items() if k not in ('minimumClockPeriodNs','maxFrequencyMHz')}:
        raise ValueError('Official published metrics differ from native reports')
    return metrics,seeds


def verify_final_supplies(database, executable):
    from m02_finish_replayed_pair import supply_counts
    hook = Path(__file__).with_name('m02_pre_grt_supplies.tcl').resolve()
    with tempfile.TemporaryDirectory() as temporary:
        output = Path(temporary)/'grid.log'
        with output.open('w') as stream:
            process = subprocess.run([executable,'-no_init','-threads','1','-exit','/dev/stdin'],
                           input='read_db $::env(M02_GRID_DB)\nsource $::env(M02_GRID_HOOK)\n',text=True,
                           env=dict(os.environ,M02_GRID_DB=str(database),M02_GRID_HOOK=str(hook)),
                           stdout=stream,stderr=subprocess.STDOUT,timeout=300)
        if process.returncode:
            raise ValueError(f'OpenROAD supply verification failed for {database}: {output.read_text()[-1500:]}')
        counts = supply_counts(output,require_grid=True)
    if counts['M02_PG_RECONNECTED']:
        raise ValueError(f"Final database has {counts['M02_PG_RECONNECTED']} unbound supply pins: {database}")
    return dict(database=ref(database),hook=ref(hook),checkedPins=counts['M02_PG_CHECKED'],
                connectedGrids=counts['connectedGrids'])


def fixed_reference(inputs):
    """Verify the frozen official side before spending time routing the selected library."""
    _, pair = paired_settings(inputs)
    reference = CONTROL/'native-finish-check/reference.json'
    record = read(reference)
    work = Path(record['work'])
    logs = work/'logs'/record['variant']
    executable, = [arg.split('=',1)[1] for arg in inputs['command'] if arg.startswith('OPENROAD_EXE=')]
    metrics = verified_reference_metrics(record,read(CONTROL/'receipt.json')['branches']['reference'])
    return dict(reference=ref(reference), request=pair['reference'], conditions=pair['conditions'],
                nativeSeeds=verify_native_seeds(logs,logs,pair['seed']), metrics=metrics,
                supplies=verify_final_supplies(work/'results'/record['variant']/'6_final.odb',executable))


def compare(directory, official_result=None):
    finish = read(directory/'physical-result.json')
    layout = read(checked(finish['floorplan']))
    synth = read(checked(layout['source']))
    inputs = read(checked(synth['inputs']))
    sample = read(directory/'pair-settings.json').get('sample')
    if sample and official_result is None:
        raise ValueError('Provide the official result for the assigned DOE seed')
    settings,pair = paired_settings(inputs,sample)
    if read(directory/'pair-settings.json') != dict(pair,resolved=settings):
        raise ValueError('Finish settings differ from official reference')
    if finish['coordinate'] != inputs['coordinate'] or finish['library'] != inputs['receipt']:
        raise ValueError('Coordinate library differs from synthesis')
    receipt = read(checked(inputs['receipt']))
    identity = experiment_identity(receipt)
    if any(record.get(k) != v for record in (layout, finish, inputs) for k,v in identity.items()):
        raise ValueError('Sample differs between floorplan, synthesis inputs and finish')
    if receipt['coordinate'] != finish['coordinate'] or receipt['preparation']['status'] != 'constructed':
        raise ValueError('Expected a constructed coordinate library')
    _,_,views = verify_backend_views(Path(inputs['receipt']['path']).parent,inputs)
    if {k:ref(v) for k,v in views.items()} != inputs['views']:
        raise ValueError('Library views differ from synthesis')
    work = (directory/'work').resolve()
    upstream, = [Path(v.split('=',1)[1]) for v in inputs['command'] if v.startswith('WORK_HOME=')]
    variant = checked(layout['database']).parent.relative_to(upstream/'results')
    products = dict(place='3_place.odb',cts='4_cts.odb',grt='5_1_grt.odb',route='5_route.odb',finish='6_final.gds')
    for target in ('place','cts','grt','route','finish'):
        stage = read(directory/(target+'.json'))
        if checked(stage['output']).resolve() != work/'results'/variant/products[target]:
            raise ValueError('Stage output belongs to another run')
        if any(stage.get(k) != v for k,v in identity.items()):
            raise ValueError('Experiment differs at '+target)
        if (stage['source'] != finish['floorplan'] or stage['command'][-1] != target
                or not all(k+'='+v in stage['command'] for k,v in settings.items())):
            raise ValueError('Physical stage settings differ at '+target)
    native = finish['result']
    if Path(native['work']).resolve() != work or Path(native['variant']) != variant:
        raise ValueError('Final data belongs to a different work directory')
    logs = work/'logs'/variant
    seeds = dict(research=verify_native_seeds(logs,logs,pair['seed']))
    executable, = [v.split('=',1)[1] for v in inputs['command'] if v.startswith('OPENROAD_EXE=')]
    if official_result is None:
        control = fixed_reference(inputs)
        reference = checked(control['reference'])
        official = control['metrics']
        seeds['official'] = control['nativeSeeds']
        official_supplies = control['supplies']
    else:
        reference = official_result.resolve()
        official,seeds['official'] = sampled_reference_metrics(reference,pair)
        request = read(checked(pair['reference']))
        official_db = reference.parent/'work/results'/request['platform']/request['designNickname']/'scan/6_final.odb'
        official_supplies = verify_final_supplies(official_db,executable)
    supplies = dict(official=official_supplies,
                    research=verify_final_supplies(work/'results'/variant/'6_final.odb',executable))
    treatment = native_metrics(native)
    return dict(**identity,finalSupplies=supplies,nativeSeeds=seeds,settings=ref(directory/'pair-settings.json'),
                reference=ref(reference),treatment=ref(directory/'physical-result.json'),
                official=official,research=treatment,researchMinusOfficial={k:treatment[k]-v for k,v in official.items()})


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    parser.add_argument('--official-result', type=Path, help='Official result.json for the assigned experiment')
    args=parser.parse_args()
    directory=args.directory.resolve()
    save(directory/'paired-comparison.json',compare(directory,args.official_result))
