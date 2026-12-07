"""Actual script bootstrap must not mutate pinned bytecode cache identities."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def test_actual_controller_bootstrap_disables_local_bytecode():
    source = Path(__file__).with_name('paired_staged_flow_v1.py').resolve()
    with tempfile.TemporaryDirectory() as folder:
        cache = Path(folder) / 'cache'
        env = dict(os.environ)
        env.pop('PYTHONDONTWRITEBYTECODE', None)
        env['PYTHONPYCACHEPREFIX'] = str(cache)
        result = subprocess.run([sys.executable, str(source)], env=env,
                                capture_output=True, timeout=30)
        assert result.returncode != 0
        assert b'dedicated _controller' in result.stderr
        # The interpreter may cache stdlib before this script starts; no source
        # in the scientific adapter closure may create bytecode during bootstrap.
        local = cache / str(source.parent).lstrip('/')
        assert not local.exists() or not list(local.rglob('*.pyc'))
