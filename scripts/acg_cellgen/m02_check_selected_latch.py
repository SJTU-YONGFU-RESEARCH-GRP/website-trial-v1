"""Replay a measured latch export against the Liberty actually selected by a Web candidate."""
from pathlib import Path
import subprocess
import sys
import tempfile

from m02_7t_dff_catalog import read, load, ref
from m02_archive_library_views import tokens
from m02_ibex_finish_from_floorplan import checked
from m02_verify_latch_publication import paired_scope_matches, published_pulse
from measured_characterization_v1 import check_library_context
from support_role_resolver import lib_groups


def manifest_output(manifest_ref, role):
    manifest_path = checked(manifest_ref)
    binding = read(manifest_path)['outputs'][role]
    # Relocated workflows can retain the output beside the manifest.
    adjacent = manifest_path.with_name({'result':'result.json','liberty':'candidate.lib'}[role])
    if adjacent.is_file():
        return checked(dict(path=str(adjacent), sha256=binding['sha256']))
    return checked(binding)


def published_comparison(cell, request, replay):
    evidence = cell['evidence']
    saved_ref = evidence['pathComparison']
    saved = load(saved_ref)
    regenerated = load(replay['comparison'])
    if (saved['request']['sha256'] != ref(request)['sha256']
            or regenerated['request']['sha256'] != saved['request']['sha256']
            or any(saved[k] != regenerated[k] for k in ('pathRecords','relativeDifferences','unmeasuredLimits','eligibleForFlow'))
            or not paired_scope_matches(read(request),saved)):
        raise ValueError('Published latch comparison differs from waveform-based producer replay')
    views = {}
    for side, role in [('direct','directLiberty'),('independent','independentLiberty')]:
        stored = evidence[role]
        checked(stored)
        if stored['sha256'] != saved['views'][side]['sha256'] or stored['sha256'] != ref(checked(replay[side]))['sha256']:
            raise ValueError('Published latch '+side+' Liberty differs from replay')
        views[side] = stored
    return dict(comparison=saved_ref,views=views,verifiedMetrics=len(saved['relativeDifferences']),
                unmeasuredLimits=saved['unmeasuredLimits'])


def selected_latch(library, plan_file):
    receipt = read(library/'receipt.json')
    item, = [v for v in receipt['preparation']['items'] if v['function']=='LATCH_N']
    master = item['actualMaster']
    assembly = load(receipt['preparation']['assembly']['manifest'])
    cell, = [v for v in assembly['selection']['cells'] if v['masterName']==master]
    if cell['workflowId'] != item['childWorkflowId']:
        raise ValueError('Latch assembly belongs to another workflow')
    char = load(cell['evidence']['characterization'])
    manifest_ref = cell['evidence'].get('charManifest',char['manifest'])
    if manifest_ref['sha256'] != char['manifest']['sha256']:
        raise ValueError('Published latch manifest differs from the parsed result')
    manifest = load(manifest_ref)
    request = checked(char['request'])
    catalog = load(receipt['catalog'])
    entry, = [v for v in catalog['cells'] if v['id']==item['binding']['catalogEntry'] and v['master']==master]
    runtime = load(entry['config'])['charRuntime']
    producer = checked(runtime['latchProducer']).resolve()
    if producer not in {Path(__file__).with_name(name).resolve() for name in ('latch_producer.py','m02_paired_latch_producer.py')}:
        raise ValueError('Unrecognized latch measurement producer')
    cfg = runtime['coordinateTemplates'][str(receipt['settings']['scale'])]
    plan = read(plan_file)
    selected = checked(plan['branches']['treatment']['liberty'])
    params=load(cfg)
    if (cfg['sha256']!=ref(request)['sha256'] or not char['accepted'] or
            manifest['inputRequest']['sha256']!=cfg['sha256'] or manifest['outputs']['liberty']['sha256']!=cell['liberty']['sha256']):
        raise ValueError('Unbound latch source')
    if 'transparentControl' not in load(params['testedHighPulse']):
        source=checked(cell['liberty']).read_text()
        candidate=selected.read_text()
        check_library_context(candidate,source)
        if tokens(lib_groups(candidate,'cell')[master])!=tokens(lib_groups(source,'cell')[master]):
            raise ValueError('Historical latch changed in candidate')
        return dict(master=master,workflow=cell['workflowId'],coordinate=receipt['coordinate'],plan=ref(plan_file),
                    selectedLiberty=ref(selected),request=ref(request),characterization=cell['evidence']['characterization'],
                    testedHighPulse=None,status='archived-cell-matches-without-verified-isolation-control',
                    limitations=manifest['limitations'])
    if (cfg['sha256'] != char['request']['sha256'] or not char['accepted'] or
            manifest['producer'] != ref(producer) or char['producer'] != ref(producer) or
            manifest['inputRequest']['sha256'] != ref(request)['sha256']):
        raise ValueError('Wrong latch request or producer')
    with tempfile.TemporaryDirectory() as temp:
        out = Path(temp)/'replay'
        subprocess.run([sys.executable,str(producer),'--input',str(request),'--output',str(out)],
                       check=True,capture_output=True,text=True,timeout=120)
        rebuilt = read(out/'manifest.json')
        for role in ('liberty','result'):
            if rebuilt['outputs'][role]['sha256'] != manifest['outputs'][role]['sha256']:
                raise ValueError('Replayed latch output differs: '+role)
        if (rebuilt['recordCount'] != char['records'] or char['records'] != manifest['recordCount'] or
                cell['liberty']['sha256'] != rebuilt['outputs']['liberty']['sha256']):
            raise ValueError('Latch workflow views differ from measured outputs')
        paired = {}
        if 'pathComparison' in rebuilt or char.get('pairedViews'):
            if not char.get('pairedViews') or 'pathComparison' not in rebuilt:
                raise ValueError('Published latch paired view status differs from replay')
            paired['publishedPaths'] = published_comparison(cell, request, rebuilt['pathComparison'])
        text = selected.read_text()
        source = (out/'candidate.lib').read_text()
        check_library_context(text,source)
        if tokens(lib_groups(text,'cell')[master]) != tokens(lib_groups(source,'cell')[master]):
            raise ValueError('Selected latch differs from replayed measurements')
        pulse = published_pulse(read(request),selected)
    return dict(master=master,workflow=cell['workflowId'],coordinate=receipt['coordinate'],plan=ref(plan_file),
                selectedLiberty=ref(selected),request=ref(request),characterization=cell['evidence']['characterization'],
                measuredManifest=manifest_ref,outputSha256={k:v['sha256'] for k,v in manifest['outputs'].items()},
                records=char['records'],**pulse,**paired,
                limitations=manifest['limitations'])
