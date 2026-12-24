"""Freeze executable source independently of the persistent service data."""
import json
import os
from pathlib import Path
import shutil
import time
from psyche.source_version import source_fingerprint


def stage(root):
    root=Path(root).resolve()
    fingerprint=source_fingerprint(root)
    destination=root/'runtime_data'/'service-releases'/fingerprint
    if not destination.exists():
        destination.mkdir(parents=True)
        for base in [root]+[root/d for d in ('psyche','models','devices','embodied','psyche_acceptance','computer_runtime','tools')]:
            for source in base.glob('*') if base==root else base.rglob('*'):
                if not source.is_file() or source.suffix not in ('.py','.html','.css','.js') or '__pycache__' in source.parts:continue
                target=destination/source.relative_to(root);target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(source,target)
    if source_fingerprint(destination)!=fingerprint:raise RuntimeError('Release snapshot is incomplete or changed')
    return {'source_root':str(destination),'fingerprint':fingerprint,'staged_at':time.time()}


def activate(root,release):
    directory=Path(root)/'runtime_data/service-releases';directory.mkdir(parents=True,exist_ok=True)
    temporary=directory/'active.tmp';temporary.write_text(json.dumps(release,indent=2),encoding='utf-8')
    os.replace(temporary,directory/'active.json')


def launcher(root):
    root=Path(root);pointer=root/'runtime_data/service-releases/active.json'
    if not pointer.exists():return str(root/'run_snowluma_qq.py')
    release=json.loads(pointer.read_text(encoding='utf-8'))
    return str(Path(release['source_root'])/'run_snowluma_qq.py')
