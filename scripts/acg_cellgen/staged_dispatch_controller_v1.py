"""Fixed-argv adapter for a supervised, private staged dispatch invocation."""
import sys
sys.dont_write_bytecode = True
import os
import stat
from pathlib import Path
import staged_platform_cli_v1 as cli


def main(argv):
    if len(argv) != 7 or argv[0] != '_controller':
        raise ValueError('expected fixed supervisor controller arguments')
    _, stage, command_path, command_sha, lease_path, lease_sha, native_root = argv
    # The supervisor validates lease, source, affinity and bounds before this
    # entrypoint. Command validation here is independent and checks its hash.
    import hashlib
    import json
    command = Path(command_path)
    if not command.is_absolute() or command.resolve() != command:
        raise ValueError('canonical command path required')
    fd = os.open(command, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1048576:
            raise ValueError('invalid command file')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            data = stream.read(1048577)
    finally:
        os.close(fd)
    if len(data) > 1048576:
        raise ValueError('command file too large')
    if hashlib.sha256(data).hexdigest() != command_sha:
        raise ValueError('command identity mismatch')
    value = json.loads(data)
    if value.get('operation') != 'dispatch_stage' or value.get('arguments', {}).get('stage') != stage:
        raise ValueError('dispatch stage mismatch')
    if not Path(lease_path).is_absolute() or len(lease_sha) != 64 or not Path(native_root).is_absolute():
        raise ValueError('invalid supervisor context')
    print(json.dumps(cli.execute(command_path, command_sha), allow_nan=False, separators=(',', ':')), flush=True)


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except Exception as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
        sys.exit(1)
