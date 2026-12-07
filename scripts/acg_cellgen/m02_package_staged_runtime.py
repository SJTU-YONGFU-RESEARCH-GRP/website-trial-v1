"""Bind an archived Ibex runtime and site command interface to a new private package."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(ref):
    path = Path(ref['path'])
    if path.resolve() != path:
        raise ValueError(f'Expected a canonical file: {path}')
    data = path.read_bytes()
    if digest(data) != ref['sha256']:
        raise ValueError(f'File changed: {path}')
    return data


def reference(path):
    return {'path': str(path), 'sha256': digest(path.read_bytes())}


# Archived candidate evidence binds these historical host paths by digest.
HOST_SCRIPTS = (
    'scripts/acg_cellgen/char_bridge.py',
    'scripts/acg_cellgen/measured_characterization_v1.py',
    'scripts/acg_cellgen/research_admission.py',
    'scripts/dtco/scan_libchar.py',
)


def isolated_entry(destination, selected, cli_name, controller_name, python):
    repository = Path(__file__).resolve().parents[2]
    bwrap = Path('/usr/bin/bwrap')
    prefix = [str(bwrap), '--die-with-parent', '--bind', '/', '/']
    for name in HOST_SCRIPTS:
        target = repository / name
        if not target.is_file() or target.resolve() != target:
            raise ValueError(f'Invalid historical source mount target: {target}')
        prefix.extend(['--ro-bind', selected[Path(name)]['path'], str(target)])
    entries = {'_command': selected[cli_name]['path'],
               '_controller': selected[controller_name]['path']}
    # The existing CLI and controller still validate all arguments and command hashes.
    script = ('import os, sys\n'
              f'entries = {entries!r}\n'
              'if len(sys.argv) < 2 or sys.argv[1] not in entries:\n'
              '    raise SystemExit("Expected staged command or controller")\n'
              f'argv = {prefix!r} + ["--", {python!r}, entries[sys.argv[1]], *sys.argv[1:]]\n'
              'os.execv(argv[0], argv)\n').encode()
    entry = destination / ('entry-' + digest(script) + '.py')
    if not entry.exists():
        with tempfile.NamedTemporaryFile(dir=destination) as file:
            file.write(script)
            file.flush()
            os.link(file.name, entry)
    ref = {'path': str(entry), 'sha256': digest(script)}
    read(ref)
    return ref, reference(bwrap)


def registry_dependencies(registry_ref):
    """Validate operator-pinned adapter files without importing or executing them."""
    registry = json.loads(read(registry_ref))
    roles = {'domain', 'constraints', 'power', 'latch'}
    if (registry.get('schemaVersion') != 'acg.sequential.replay-producer-registry.v1'
            or set(registry.get('producers', {})) != roles):
        raise ValueError('Expected four scientific replay adapters')
    files = {registry_ref['path']: registry_ref}
    for role in sorted(roles):
        adapter = registry['producers'][role]
        if (set(adapter) != {'source', 'closure', 'entrypoint'} or adapter['entrypoint'] != 'verify'
                or not isinstance(adapter['closure'], list)):
            raise ValueError(f'Invalid replay adapter: {role}')
        for item in [adapter['source'], *adapter['closure']]:
            if not isinstance(item, dict) or set(item) != {'path', 'sha256'}:
                raise ValueError(f'Invalid file reference: {role}')
            if files.setdefault(item['path'], item) != item:
                raise ValueError(f'Conflicting file references: {role}')
            read(item)
    return [files[name] for name in sorted(files)]


def package(destination, base_ref, manifest_ref, registry_ref=None):
    base = json.loads(read(base_ref))
    manifest = json.loads(read(manifest_ref))
    source = Path(manifest['root'])
    cli_name = Path('scripts/acg_cellgen/staged_platform_cli_v1.py')
    cli = read({'path': base['metadata']['cli'], 'sha256': base['metadata']['cliSha256']})
    verifier = cli_name.with_name('fresh_final_pair_verifier_v2.py')
    dependencies = registry_dependencies(registry_ref) if registry_ref is not None else []
    snapshot = destination / 'sources'
    with tempfile.TemporaryDirectory(dir=destination) as tmp:
        tree = Path(tmp) / 'sources'
        selected = {}
        for row in manifest['sources']:
            ref = row['snapshot']
            relative = Path(ref['path']).relative_to(source)
            if relative in selected or '..' in relative.parts:
                raise ValueError(f'Invalid runtime manifest entry: {relative}')
            data = read(ref)
            if relative == cli_name:
                data = cli
            if relative == verifier and registry_ref is not None:
                marker = b'\nTRUSTED_REGISTRY = None\n'
                if data.count(marker) != 1:
                    raise ValueError('Expected an unconfigured final verifier')
                data = data.replace(marker, ('\nTRUSTED_REGISTRY = ' + repr(registry_ref) + '\n').encode())
            path = tree / relative
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o400)
            selected[relative] = {'path':str(snapshot / relative),'sha256':digest(data)}
        if registry_ref is not None and verifier not in selected:
            raise ValueError('Missing final verifier in archived sources')
        if snapshot.exists():
            if {p.relative_to(snapshot) for p in snapshot.rglob('*') if p.is_file()} != set(selected):
                raise ValueError('Existing runtime package has different members')
            for ref in selected.values():
                read(ref)
        else:
            tree.rename(snapshot)
    closure = [selected[k] for k in sorted(selected)]
    meta, dispatch = base['metadata'], base['dispatch']
    taskset, = [r for r in dispatch['closure'] if r['path']=='/usr/bin/taskset']
    for ref in [taskset,dispatch['python'],base['resourcePool'],{'path':meta['python'],'sha256':meta['pythonSha256']}]:
        read(ref)
    if meta['python'] != dispatch['python']['path']:
        raise ValueError('Metadata and dispatch must use the same interpreter')
    controller_name = cli_name.parent / Path(dispatch['controller']['path']).name
    entry, bwrap = isolated_entry(destination, selected, cli_name, controller_name, meta['python'])
    closure.extend([entry, bwrap])
    by_path = {item['path']: item for item in closure}
    for item in dependencies:
        if by_path.setdefault(item['path'], item) != item:
            raise ValueError('Registry reference conflicts with runtime file')
        read(item)
    closure = list(by_path.values())
    meta.update(cli=entry['path'], cliSha256=entry['sha256'], closure=closure)
    for key in ('supervisor', 'launcher'):
        dispatch[key] = selected[cli_name.parent / Path(dispatch[key]['path']).name]
    dispatch['controller'] = entry
    dispatch['closure'] = closure if taskset in closure else [*closure,taskset]
    for obj,key,name in [(meta,'commandRoot','commands'),(dispatch,'root','dispatch'),(base,'runRoot','runs')]:
        path = destination / name
        path.mkdir(mode=0o700,exist_ok=True)
        obj[key] = str(path)
    data=(json.dumps(base,indent=2,sort_keys=True)+'\n').encode()
    config=destination / ('staged-'+digest(data)+'.json')
    if config.exists():
        if config.read_bytes()!=data:
            raise ValueError('Existing staged configuration changed')
    else:
        with tempfile.NamedTemporaryFile(dir=destination) as f:
            f.write(data); f.flush(); os.link(f.name,config)
    return reference(config)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('destination','base','base_sha256','manifest','manifest_sha256'):
        parser.add_argument(name)
    parser.add_argument('--registry', nargs=2, metavar=('PATH', 'SHA256'),
                        help='Bind a reviewed scientific registry to a new runtime package')
    args=parser.parse_args()
    out=Path(args.destination).resolve()
    out.mkdir(mode=0o700,parents=True,exist_ok=True)
    print(json.dumps(package(out,{'path':args.base,'sha256':args.base_sha256},
                             {'path':args.manifest,'sha256':args.manifest_sha256},
                             {'path':args.registry[0],'sha256':args.registry[1]} if args.registry else None)))
