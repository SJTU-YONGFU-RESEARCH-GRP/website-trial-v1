"""Bind the archived latch observer to a site recipe; prepare sources only."""
import argparse
import json
from pathlib import Path

from m02_prepare_site_ff_observer import checked, reference, retain

PREPARATION_SHA = '1aaaad42aef20bfbe1f424499273dc1e0b26b4e5740d9fbe210cc1857c683ebe'


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Unexpected archived source: ' + old)
    return text.replace(old, new)


def prepare(preparation, site, context, output):
    meta = json.loads(checked({'path': str(preparation), 'sha256': PREPARATION_SHA}).read_bytes())
    original = {checked(r).name: checked(r) for r in meta['files']}
    package = json.loads(site.read_bytes())
    recipe = json.loads(checked(package['recipe']).read_bytes())
    binding_ref = reference(context / 'domain-source-binding.json')
    binding = json.loads(checked(binding_ref).read_bytes())
    if binding.get('run') != package.get('run'):
        raise ValueError('Latch and trigger observer runs differ')
    if any(r not in binding['closure'] for r in [package['config'], package['recipe'], *recipe['helperClosure']]):
        raise ValueError('Observer and site recipe differ')
    deps = json.loads(checked(meta['dependencies']).read_bytes())
    for r in deps['sources']:
        checked(r)
    retained = checked(meta['retainedDependencies'])
    historical = json.loads(retained.read_bytes())['sources']
    sources = [*binding['closure'], binding_ref, reference(context / 'domain_producer.py'), *historical]
    for r in sources:
        checked(r)
    output.mkdir(parents=True, exist_ok=True)
    def save(name, data):
        return retain(output / name, data.encode() if isinstance(data, str) else data)
    save('retained-dependencies.json', retained.read_bytes())
    def jsonfile(name, value):
        return save(name, json.dumps(value, indent=2)+'\n')
    unique = {r['path']: r for r in sources}
    dependencies = jsonfile('dependencies.json', dict(schemaVersion='acg.latch.replay-dependencies.v1',
                                                      sources=[unique[p] for p in sorted(unique)]))
    runtime_root = checked(binding['producer']).parent.parent
    manifest = jsonfile('site-runtime.json', dict(root=str(runtime_root), recipe=package['recipe'],
                                                  context=str(context), run=package.get('run')))
    source = original['runtime_binding.py'].read_text()
    a, b = source.index('MANIFEST='), source.index('def checked(')
    source = source[:a] + 'MANIFEST='+repr(manifest)+'\nLIVE=Path('+repr(str(Path(__file__).resolve().parent.parent))+')\nCONTEXT=Path('+repr(str(context))+')\n\n'+source[b:]
    a,b = source.index('    if m['),source.index('    return m')
    source=source[:a]+source[b:]
    source=source[:source.index('    recipe=json.loads')] + """    expected=manifest()['recipe']
    if stage.get('stage')!='cts' or stage['recipe']!=expected:raise ValueError('expected CTS stage of the site recipe')
    run_ref=manifest().get('run')
    if run_ref is not None and (stage.get('run')!=run_ref or stage.get('runId')!=json.loads(checked(run_ref).read_bytes())['runId']):
        raise ValueError('CTS stage belongs to a different run')
    recipe=json.loads(checked(expected).read_bytes())
    for ref in recipe['helperClosure']:checked(ref)
    return expected
"""
    runtime=save('runtime_binding.py', source)
    save('evidence.py', original['evidence.py'].read_bytes())
    save('latch_domain.py', original['latch_domain.py'].read_bytes())
    # Preserve lease, deadline, process identity and cleanup checks from the fixed FF verifier.
    acquisition=checked(next(r for r in binding['closure'] if r['path']==str(context/'acquisition.py')))
    base=acquisition.read_text()
    verify=base[base.index('def verify(envelope,'):]
    verify=replace(verify,'checkpoint,library,binary):','checkpoint,library,binary,source_refs,validate_entry):')
    verify=replace(verify,"request['sourceRefs']!=required_sources()", "request['sourceRefs']!=source_refs")
    start=verify.index(" if spec['argv']!=")
    end=verify.index('\n',start)
    verify=verify[:start]+" validate_entry(request,branch,binary,envelope['stageInput'],envelope['pairedCtsReceipt'],output)"+verify[end:]
    verify=replace(verify,"guard_ref,spec['nativeSpec']","guard_ref,spec['script']")
    lifecycle=save('latch_acquisition.py',"from pathlib import Path\nfrom integration import read,checked,number\n\n"+verify.replace('acg.ff.observer-', 'acg.latch.observer-'))
    producer=original['producer.py'].read_text()
    producer=replace(producer,reference(original['runtime_binding.py'])['sha256'],runtime['sha256'])
    producer=replace(producer,"'runtime_binding':", "'latch_acquisition': "+repr(lifecycle['sha256'])+", 'runtime_binding':")
    producer=replace(producer,"FRESH=ev.W/'fresh_cts_v1.py'","FRESH=Path("+repr(binding['producer']['path'])+")")
    producer=replace(producer,"(str(ev.W),str(INTEGRATION))","(str(FRESH.parent),str(INTEGRATION))")
    producer=replace(producer,meta['dependencies']['sha256'],dependencies['sha256'])
    a,b=producer.index('    required_sources='),producer.index('    libraries=')
    producer=producer[:a]+"""    required_sources=acquisition_sources(source_request,r['stageInput'],r['pairedCtsReceipt'],pair['effective']['openroad'])
"""+producer[b:]
    producer=replace(producer,"refs+=acquisition.verify(r,branch,oref,actual['checkpoint'],selected['library'],pair['effective']['openroad'])","refs+=_local('latch_acquisition').verify(r,branch,oref,actual['checkpoint'],selected['library'],pair['effective']['openroad'],required_sources,validate_entry)")
    helper="""def prepare_entry(stage,receipt,branch,out,binary,script):
    if branch not in ('reference','treatment'):raise ValueError('unknown branch')
    ev.checked(stage);ev.checked(receipt);ev.checked(binary)
    runtime.require_matching_recipe(stage)
    record=ev.read(receipt)
    if record.get('stageInput')!=stage or record.get('status')!='PAIRED_FRESH_STRUCTURAL_CTS':
        raise ValueError('latch command requires the matching CTS receipt')
    if out.resolve()!=out or script.resolve()!=script:raise ValueError('canonical observer paths required')
    data=entry_script(stage,receipt,branch,out).encode()
    try:
        with script.open('xb') as stream:stream.write(data)
    except FileExistsError:
        if script.read_bytes()!=data:raise ValueError('existing latch script differs')
    ref=ev.reference(script)
    return dict(output=str(out),binary=binary,script=ref,argv=expected_argv(binary,ref))

def acquisition_sources(request,stage,receipt,binary):
    refs=[ev.reference(HERE/name) for name in ('producer.py','evidence.py','runtime_binding.py','latch_domain.py','latch_acquisition.py')]
    refs += [DEPENDENCIES,ev.RETAINED_DEPS,runtime.MANIFEST,*ev.verify_dependencies(DEPENDENCIES)['sources']]
    if set(request['branches'])!={'reference','treatment'}:raise ValueError('both latch branches required')
    for branch,spec in request['branches'].items():
        script=spec['script'];output=Path(spec['output'])
        if output.resolve()!=output or ev.checked(script).read_text()!=entry_script(stage,receipt,branch,output) or spec['argv']!=expected_argv(binary,script):raise ValueError('latch branch entry differs')
        refs.append(script)
    unique={r['path']:r for r in refs}
    for r in unique.values():ev.checked(r)
    return [unique[k] for k in sorted(unique)]

"""
    return save('producer.py', replace(producer,'def observe_request(request_ref):',helper+'def observe_request(request_ref):'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('preparation','site','context','output'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    print(json.dumps(prepare(*(getattr(args,k).resolve() for k in ('preparation','site','context','output')))))
