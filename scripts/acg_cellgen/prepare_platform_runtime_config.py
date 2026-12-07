#!/usr/bin/env python3
"""Prepare opt-in config from an operator-pinned source package; never start tools."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked_path(value, directory=False):
    p = Path(value)
    if not p.is_absolute() or str(p) != value or os.path.realpath(value) != value:
        raise ValueError('path must be canonical: ' + str(value))
    st = os.lstat(value)
    if not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)):
        raise ValueError('unexpected file type: ' + value)
    return p


def ref(value):
    if not isinstance(value, dict) or set(value) != {'path', 'sha256'}:
        raise ValueError('expected path/sha256 reference')
    p = checked_path(value['path'])
    actual = digest(p.read_bytes())
    if actual != value['sha256']:
        raise ValueError('hash mismatch: ' + str(p))
    return {'path': str(p), 'sha256': actual}


def closure(manifest):
    m = ref(manifest)
    data = json.loads(Path(m['path']).read_bytes())
    entries = data.get('files') if isinstance(data, dict) else None
    if entries is None and isinstance(data, dict) and isinstance(data.get('sources'), dict):
        entries = list(data['sources'].values())
    if not isinstance(entries, list) or not entries:
        raise ValueError('closure manifest must contain files array or sources map')
    result = [ref(x) for x in entries]
    if len({x['path'] for x in result}) != len(result):
        raise ValueError('duplicate closure path')
    return result


def exact(value, keys, label):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError('invalid ' + label + ' keys')


def prepare(package):
    exact(package, ['schemaVersion', 'staged', 'site'], 'package')
    if package['schemaVersion'] != 'acg.platform-runtime-source-package.v1':
        raise ValueError('unsupported source package')
    s, site = package['staged'], package['site']
    exact(s, ['metadata', 'dispatch', 'runRoot', 'resourcePool'], 'staged')
    m, d = s['metadata'], s['dispatch']
    exact(m, ['python', 'cli', 'commandRoot', 'closureManifest'], 'metadata')
    exact(d, ['python', 'supervisor', 'controller', 'launcher', 'root', 'closureManifest'], 'dispatch')
    mp, mc = ref(m['python']), ref(m['cli'])
    dc = closure(d['closureManifest'])
    if not any(x['path'] == '/usr/bin/taskset' for x in dc):
        raise ValueError('dispatch closure requires /usr/bin/taskset')
    staged = {'schemaVersion':'acg.staged-worker-config.v3',
      'metadata':{'python':mp['path'],'pythonSha256':mp['sha256'],'cli':mc['path'],'cliSha256':mc['sha256'], 'commandRoot':str(checked_path(m['commandRoot'], True)), 'closure':closure(m['closureManifest'])},
      'dispatch':{**{k:ref(d[k]) for k in ('python','supervisor','controller','launcher')},'root':str(checked_path(d['root'], True)),'closure':dc},
      'runRoot':str(checked_path(s['runRoot'], True)), 'resourcePool':ref(s['resourcePool'])}
    pool = json.loads(Path(staged['resourcePool']['path']).read_bytes())
    cpus = pool.get('allowedCPUs', [])
    excluded = {x.get('cpu') for x in pool.get('externalOwners', [])}
    if pool.get('schemaVersion') != 'acg.fresh-stage-resource-pool.v1' or pool.get('threadsPerNative') != 1 or not isinstance(cpus,list) or [x for x in cpus if x not in excluded] != [11]:
        raise ValueError('resource pool must expose CPU 11 alone')
    exact(site, ['wrapper','openroad','klayout','fixtureSource','measurementSource','fixtureClosureManifest','measurementClosureManifest','timeoutSeconds'], 'site')
    t = site['timeoutSeconds']
    if type(t) is not int or not 1 <= t <= 7200:
        raise ValueError('invalid SITE timeout')
    out = {'schemaVersion':'acg.site-pdn-runtime.v1', **{k:ref(site[k]) for k in ('wrapper','openroad','klayout','fixtureSource','measurementSource')}, 'fixtureClosure':closure(site['fixtureClosureManifest']), 'measurementClosure':closure(site['measurementClosureManifest']), 'timeoutSeconds':t}
    for name in ('fixture', 'measurement'):
        if out[name+'Source'] not in out[name+'Closure']:
            raise ValueError(name + ' source absent from closure')
    return staged, out


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--package', required=True, help='canonical operator-owned source package')
    ap.add_argument('--package-sha256', required=True)
    ap.add_argument('--output-dir', required=True, help='existing private empty directory')
    args=ap.parse_args()
    p=checked_path(args.package); raw=p.read_bytes()
    if digest(raw)!=args.package_sha256:
        raise ValueError('source package hash mismatch')
    output=checked_path(args.output_dir, True)
    st=output.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o077 or any(output.iterdir()):
        raise ValueError('output directory must be owner-private and empty')
    staged, site=prepare(json.loads(raw))
    # Recheck all source bindings before publishing either config.
    if p.read_bytes()!=raw or prepare(json.loads(raw)) != (staged, site):
        raise ValueError('source package changed during preparation')
    refs={}
    for name,obj in [('staged-worker-v3.json',staged),('site-pdn-runtime-v1.json',site)]:
        b=(json.dumps(obj,sort_keys=True,indent=2)+'\n').encode()
        target=output/name
        with open(target,'xb') as f:
            os.fchmod(f.fileno(),0o600); f.write(b); f.flush(); os.fsync(f.fileno())
        refs[name]={'path':str(target),'sha256':digest(b)}
    fd=os.open(output,os.O_RDONLY|os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)
    print(json.dumps({'status':'prepared-not-activated','sourcePackageSha256':args.package_sha256,'configs':refs},sort_keys=True))


if __name__=='__main__':
    main()
