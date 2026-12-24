"""One kernel owner per managed run root, backed by an OS-held file lock."""
import json
import os
from pathlib import Path


class RuntimeLease:
    def __init__(self, run_root, logs_dir, instance_id):
        self.handle = None
        root = Path(run_root).resolve()
        path = (Path(logs_dir) / 'kernel-owner.lock').resolve()
        if not path.is_relative_to(root):
            raise PermissionError('Runtime lease path escapes run root')
        self.handle = path.open('a+b')
        try:
            if path.stat().st_size == 0:
                self.handle.write(b'\0')
                self.handle.flush()
            self.handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.handle.seek(1)
            self.handle.write(json.dumps({'pid': os.getpid(), 'instance_id': instance_id}).encode())
            self.handle.truncate()
            self.handle.flush()
        except Exception:
            self.handle.close()
            self.handle = None
            raise RuntimeError('Run root already has a kernel owner or cannot acquire its lease') from None

    def close(self):
        if self.handle is None:
            return
        try:
            self.handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        finally:
            self.handle.close()
            self.handle = None

    def __del__(self):
        self.close()
