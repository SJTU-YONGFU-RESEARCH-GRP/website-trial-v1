"""Transaction-local memoization for immutable, explicitly fenced verifications.

The caller must discover the COMPLETE transitive artifact and verifier-source closure.
This helper cannot prove closure completeness. Results are provisional until the
context exits successfully; no publication or native authorization inside it.
Live process checks are always separate and must run immediately before publication.
"""
import copy
import hashlib
import json
import os
import stat
from pathlib import Path


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False, ensure_ascii=True)


def _read_ref(ref):
    if not isinstance(ref, dict) or set(ref) != {'path', 'sha256'}:
        raise ValueError('reference must contain only path and sha256')
    path, expected = ref['path'], ref['sha256']
    if not isinstance(path, str) or not os.path.isabs(path):
        raise ValueError('absolute path required')
    if not isinstance(expected, str) or len(expected) != 64 or any(c not in '0123456789abcdef' for c in expected):
        raise ValueError('invalid SHA256')
    # Reject all symlinks, including parent components; bind the spelled path.
    p = Path(path)
    if str(p) != path or p.resolve(strict=True) != p:
        raise ValueError('noncanonical path or symlink')
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError('regular file required')
        with os.fdopen(fd, 'rb', closefd=False) as f:
            h = hashlib.sha256()
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                h.update(chunk)
            digest = h.hexdigest()
        after = os.fstat(fd)
        current = os.stat(path, follow_symlinks=False)
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns) or (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_ctime_ns):
            raise ValueError('artifact changed during read')
        if digest != expected:
            raise ValueError('artifact hash mismatch: ' + path)
        return (path, digest, after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
    finally:
        os.close(fd)


class VerificationTransaction:
    """Single-use, synchronous transaction. Cache only deterministic checks."""
    def __init__(self, refs):
        self.refs = copy.deepcopy(refs)
        if not isinstance(self.refs, list) or not self.refs:
            raise ValueError('nonempty complete closure required')
        paths = [r.get('path') for r in self.refs if isinstance(r, dict)]
        if len(paths) != len(self.refs) or len(set(paths)) != len(paths):
            raise ValueError('invalid or duplicate references')
        self._state = 'new'
        self._cache = {}
        self._active = set()

    def _fingerprint(self):
        return tuple(sorted(_read_ref(r) for r in self.refs))

    def __enter__(self):
        if self._state != 'new':
            raise RuntimeError('transaction is single-use')
        self._state = 'entering'
        try:
            self._snapshot = self._fingerprint()
        except BaseException:
            self._state = 'closed'
            raise
        self._state = 'active'
        return self

    def verify(self, *, operation, request, stage, run, source, policy, arguments, check):
        if self._state != 'active':
            raise RuntimeError('transaction is not active')
        for x in (operation, request, stage, run, source, policy):
            if not isinstance(x, str) or not x:
                raise ValueError('complete verifier identity required')
        # Source and request must be actual references from this fence, preventing
        # an accidentally reused operation identity from crossing source/request.
        fenced = {entry[0] for entry in self._snapshot}
        if source not in fenced or request not in fenced:
            raise ValueError('request and verifier source must be fenced')
        key = _canonical([operation, request, stage, run, source, policy, arguments])
        if key in self._active:
            raise ValueError('verification cycle')
        if key not in self._cache:
            self._active.add(key)
            try:
                result = check()
                self._cache[key] = copy.deepcopy(result)
            finally:
                self._active.remove(key)
        return copy.deepcopy(self._cache[key])

    def __exit__(self, exc_type, exc, tb):
        try:
            # Verify even on exception: mutation must never result in a PASS.
            if self._fingerprint() != self._snapshot:
                raise ValueError('transaction closure changed')
        finally:
            self._cache.clear()
            self._active.clear()
            self._state = 'closed'
        return False


def verify_then_publish(refs, compute, live_check, publish):
    """Fence computation, then always perform a fresh live check before publish.

    Callbacks must not publish, spawn native work, or create approval/seals during
    compute. The caller still owns completeness and synchronization of its inputs.
    """
    with VerificationTransaction(refs) as tx:
        result = compute(tx)
    if live_check() is not True:
        raise ValueError('fresh live check did not pass')
    return publish(result)
