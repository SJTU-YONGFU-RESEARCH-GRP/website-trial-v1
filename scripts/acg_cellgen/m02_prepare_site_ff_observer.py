"""Prepare a source-only FF observer for a site recipe. Does not run EDA tools."""
import argparse
import hashlib
import json
from pathlib import Path

PREPARATION_SHA = '323b8bfcbc569eefdca5a29cea8812eee3579782fd70f068001c030f95f31232'


def reference(path):
    return {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def checked(ref):
    path = Path(ref['path'])
    if path != path.resolve() or reference(path) != ref:
        raise ValueError(f'Changed source {path}')
    return path


def retain(path, data):
    if path != path.resolve():
        raise ValueError(f'Noncanonical observer file {path}')
    try:
        with path.open('xb') as stream:
            stream.write(data)
    except FileExistsError:
        if path.read_bytes() != data:
            raise ValueError(f'Conflicting observer file {path}')
    return reference(path)


def prepare(preparation, site, output):
    reviewed = json.loads(checked({'path': str(preparation), 'sha256': PREPARATION_SHA}).read_text())
    upstream = {checked(file).name: file for file in reviewed['files']}
    binding = json.loads(checked(upstream['domain-source-binding.json']).read_text())
    site_data = json.loads(site.read_text())
    config = json.loads(checked(site_data['config']).read_text())
    recipe = json.loads(checked(site_data['recipe']).read_text())
    allowed = {r['path']: r for r in config['dispatch']['closure']}
    helpers = recipe['helperClosure']
    for ref in helpers:
        if allowed.get(ref['path']) != ref:
            raise ValueError('Recipe helper outside configured dispatch closure')
        checked(ref)
    producers = [r for r in helpers if Path(r['path']).name == 'fresh_cts_v1.py']
    if len(producers) != 1:
        raise ValueError('One recipe CTS producer required')
    legacy_scripts = Path(binding['producerDirectory']).parent
    site_scripts = Path(producers[0]['path']).parent.parent
    paths = {Path(r['path']) for r in helpers}
    for ref in binding['closure']:
        path = checked(ref)
        if path.parent == preparation.parent or ref == binding['runtimeManifest']:
            continue
        if site_scripts / path.relative_to(legacy_scripts) not in paths:
            raise ValueError(f'Site recipe lacks observer dependency {path.name}')
    output.mkdir(parents=True, exist_ok=True)
    run = site_data.get('run')
    if run and json.loads(checked(run).read_bytes())['recipe'] != site_data['recipe']:
        raise ValueError('Observer run uses a different recipe')
    sources = list(helpers)
    if run:
        sources.append(run)
    for ref in binding['closure']:
        original = checked(ref)
        if original.parent == preparation.parent:
            data = original.read_bytes()
            if original.name == 'fresh_context.py':
                hook = b' pair=producer.verify(stage_input,receipt_ref)'
                if data.count(hook) != 1:
                    raise ValueError('Unexpected context restore implementation')
                data = data.replace(hook, b' from domain_producer import require_site_stage\n require_site_stage(stage_input)\n' + hook)
            sources.append(retain(output / original.name, data))
    sources.extend([site_data['config'], site_data['recipe']])
    rebound = dict(schemaVersion='acg.ff.site-observer-source-binding.v1',
                   producer=producers[0], producerDirectory=str(Path(producers[0]['path']).parent),
                   closure=sources, recipe=site_data['recipe'], run=run, scope='Host preparation only')
    encoded = (json.dumps(rebound, indent=2) + '\n').encode()
    pinned = retain(output / 'domain-source-binding.json', encoded)
    template = checked(upstream['domain_producer.py']).read_text()
    old = upstream['domain-source-binding.json']['sha256']
    if template.count(old) != 1:
        raise ValueError('Unexpected observer binding template')
    template = template.replace(old, pinned['sha256'])
    template += """
def require_site_stage(stage_ref):
 binding=json.loads(checked(BINDING).read_bytes())
 stage=json.loads(checked(stage_ref).read_bytes())
 if stage.get('stage')!='cts' or stage.get('recipe')!=binding['recipe']:
  raise ValueError('Expected CTS stage from bound recipe')
 run_ref=binding['run']
 if run_ref is not None:
  run=json.loads(checked(run_ref).read_bytes())
  if stage.get('run')!=run_ref or stage.get('runId')!=run['runId']:
   raise ValueError('CTS stage belongs to a different run')
"""
    return retain(output / 'domain_producer.py', template.encode())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('preparation', 'site', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.preparation.resolve(), args.site.resolve(), args.output.resolve())))
