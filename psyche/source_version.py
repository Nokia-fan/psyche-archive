"""Fingerprint on-disk source without configuration secrets.

This records a snapshot at construction time; it does not prove that a running
process loaded every module from those bytes. Freeze and restart for that claim.
"""
import hashlib
from pathlib import Path


def source_fingerprint(root=None):
    root = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    paths = [root / name for name in ('api.py', 'server.py', 'orchestrator.py', 'config.py',
                                    'run_snowluma_qq.py', 'cli.py')]
    for directory in ('psyche', 'models', 'devices', 'psyche_acceptance', 'computer_runtime', 'tools'):
        paths.extend((root / directory).rglob('*.py'))
    digest = hashlib.sha256()
    for path in sorted(set(paths)):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()
