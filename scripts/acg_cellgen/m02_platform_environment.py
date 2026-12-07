"""Select a local Node runtime capable of loading the platform authentication module."""
import os
from pathlib import Path
import shutil
import subprocess


def platform_env(environment=None):
    env=dict(os.environ if environment is None else environment)
    current=shutil.which('node', path=env.get('PATH'))
    versions=Path(env.get('NVM_DIR') or (Path.home()/'.nvm'))/'versions/node'
    candidates=([Path(current)] if current else [])+sorted(versions.glob('v*/bin/node'),reverse=True)
    for node in candidates:
        if not os.access(node,os.X_OK):
            continue
        check=subprocess.run([str(node),'-e',"process.exit(typeof require('node:crypto').argon2Sync==='function'?0:1)"],
                             capture_output=True,timeout=10)
        if not check.returncode:
            if current!=str(node):
                env['PATH']=str(node.parent)+os.pathsep+env.get('PATH','')
            return env
    raise RuntimeError('The M02 platform requires Node with node:crypto.argon2Sync')
