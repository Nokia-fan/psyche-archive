"""Back up and reload the paired production instance after checking idle work."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from psyche.service_monitor import request_json,service_owner
from psyche.source_version import source_fingerprint
from start_psyche_services import launch,listening
from psyche.service_release import stage,activate


def idle():
    runtime=request_json('http://127.0.0.1:8000/api/runtime/status',timeout=20)
    kernel=runtime.get('local_kernel',{})
    if kernel.get('language_in_flight') or kernel.get('tool_in_flight'):return False
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as conn:
        # New queue entries also use status='running'; a live claim identifies actual I/O.
        return not (conn.execute("SELECT count(*) FROM deliberation_tasks WHERE claimed_by IS NOT NULL AND claim_expires_at>?",(time.time(),)).fetchone()[0]
            or conn.execute("SELECT count(*) FROM actions WHERE status='running' AND timestamp>?",(time.time()-600,)).fetchone()[0]
            or conn.execute("SELECT count(*) FROM qq_inbox_jobs WHERE state IN ('queued','pending','processing','running','leased')").fetchone()[0])


def main():
    old=request_json('http://127.0.0.1:8000/api/runtime/status',timeout=20)['pid']
    owner=service_owner(8000)
    if not owner or owner['ProcessId']!=old or 'run_snowluma_qq.py' not in owner['CommandLine']:
        raise RuntimeError('Paired service owner not verified')
    if not idle():
        raise RuntimeError('Current work has not finished; reload deferred')
    release=stage(ROOT)
    out=ROOT/'runtime_data'/('monitor-deployment-'+time.strftime('%Y%m%d-%H%M%S'))
    backup=out/'backup'
    backup.mkdir(parents=True)
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(backup/'psyche_history.db') as dst:
        src.backup(dst)
        assert dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        counts={table:dst.execute('SELECT count(*) FROM '+table).fetchone()[0] for table in
                ('messages','inbound_events','qq_episodic_memory','cognitive_notes','deliberation_tasks')}
    for relative in ('psyche/psyche_state.json','psyche/hebbian_w.npy','psyche_live_config.json'):
        source=ROOT/relative
        if source.exists():
            shutil.copy2(source,backup/source.name)
    if not idle() or request_json('http://127.0.0.1:8000/api/runtime/status',timeout=20)['pid']!=old:
        raise RuntimeError('Work changed during backup; reload deferred')
    subprocess.run(['powershell.exe','-NoProfile','-Command',f'Stop-Process -Id {old} -ErrorAction Stop'],check=True)
    # Stop-Process returning does not establish that the listening socket has
    # closed. The paired launcher correctly rejects an occupied port.
    released=time.monotonic()+20
    while listening(8000) and time.monotonic()<released:time.sleep(.2)
    if listening(8000):
        owner=service_owner(8000)
        raise RuntimeError('Port did not release after stopping PID '+str(old)+'; current owner '+str(owner.get('ProcessId') if owner else None))
    env=os.environ.copy()
    env['PSYCHE_SERVICE_ROOT']=str(ROOT)
    env['PYTHONPATH']=str(ROOT/'runtime_data/python-deps')+os.pathsep+env.get('PYTHONPATH','')
    process=launch([str(Path(release['source_root'])/'run_snowluma_qq.py'),'--account','1000000004','--contact','1000000008','--start-snowluma','--run'],'psyche-monitor',env)
    deadline=time.monotonic()+120
    while time.monotonic()<deadline:
        if process.poll() is not None:
            raise RuntimeError('Reload exited; see startup log')
        try:
            status=request_json('http://127.0.0.1:8000/api/runtime/status',timeout=20)
            if status['pid']==process.pid and status['runtime_alive']:
                break
        except Exception:
            pass
        time.sleep(1)
    else:
        raise RuntimeError('Reload unavailable; inspect startup logs')
    report={'old_pid':old,'new_pid':process.pid,'deployed_at':time.time(),
            'source_matches_disk':status['loaded_source_fingerprint']==release['fingerprint'],
            'backup_counts':counts,'backup_integrity':'ok','source_fingerprint':release['fingerprint'],'release':release}
    (out/'deployment.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))
    assert report['source_matches_disk']
    activate(ROOT,release)


if __name__=='__main__':
    main()
