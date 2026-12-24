"""Connection health and recovery for the user's running local services."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import urllib.request
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]


def request_json(url, *, token=None, body=None, timeout=5):
    headers={'Accept':'application/json','User-Agent':'Psyche/1.0'}
    if token:
        headers['Authorization']='Bearer '+token
    data=None if body is None else json.dumps(body).encode('utf-8')
    if data is not None:
        headers['Content-Type']='application/json'
    from psyche.local_http import urlopen
    with urlopen(urllib.request.Request(url,data=data,headers=headers),timeout=timeout) as response:
        return json.load(response)


def probe_services(root=ROOT, request=request_json, now=None):
    now=time.time() if now is None else now
    root=Path(root)
    services={}
    def probe(name, fn):
        started=time.monotonic()
        try:
            services[name]=fn()
        except Exception as exc:
            services[name]={'state':'unreachable','error_type':type(exc).__name__}
        services[name]['latency_ms']=round((time.monotonic()-started)*1000,1)
    def psyche():
        status=request('http://127.0.0.1:8000/api/runtime/status')
        cognition=status.get('ongoing_cognition')
        if cognition is None:
            snap=request('http://127.0.0.1:8000/api/autonomy/acceptance/snapshot')
            cognition=snap.get('business',{}).get('ongoing_cognition',{})
        alive=bool(status.get('runtime_alive'))
        return {'state':'ok' if alive and (not cognition.get('enabled') or cognition.get('worker_alive')) else 'unhealthy',
                'pid':status.get('pid'),'runtime_alive':alive,'cognition':cognition,
                'token_idle':status.get('token_idle', {}),
                'model_calls':status.get('model_calls', {'enabled': True}),
                'local_kernel':status.get('local_kernel', {'enabled':False}),
                'loaded_source_fingerprint':status.get('loaded_source_fingerprint')}
    def computer():
        token=(root/'runtime_data/token.txt').read_text(encoding='utf-8').strip()
        health=request('http://127.0.0.1:8765/v1/health',token=token)
        backends={k:bool(v.get('ready')) for k,v in health.get('backends',{}).items()}
        return {'state':'ok' if health.get('ready') and backends and all(backends.values()) else 'unhealthy','backends':backends}
    def qq():
        # Reuse the existing paired-account configuration; never copy tokens to logs.
        from run_snowluma_qq import settings,DEFAULT_SNOWLUMA
        listener,_=settings(DEFAULT_SNOWLUMA,'1000000004','1000000008',8000)
        origin='http://127.0.0.1:'+str(listener['port'])
        status=request(origin+'/get_status',token=listener['accessToken'],body={})
        login=request(origin+'/get_login_info',token=listener['accessToken'],body={})
        online=status.get('status')=='ok' and status.get('data',{}).get('online') is True
        paired=str(login.get('data',{}).get('user_id'))=='1000000004'
        return {'state':'ok' if online and paired else 'offline','online':online,'paired_account_matches':paired}
    probe('psyche',psyche)
    probe('computer',computer)
    probe('qq',qq)
    try:
        with closing(sqlite3.connect((root/'psyche/psyche_history.db').resolve().as_uri()+'?mode=ro',uri=True)) as conn:
            row=conn.execute("SELECT status,timestamp FROM model_calls WHERE caller IN ('deliberation','memory_consolidation','legacy_archive','autonomous_learning','local_symbolization') ORDER BY timestamp DESC LIMIT 1").fetchone()
            success=conn.execute("SELECT MAX(timestamp) FROM model_calls WHERE status='remote_success'").fetchone()[0]
            activities=[dict(zip(('session_id','resume_at','status'),r)) for r in conn.execute('''SELECT c.session_id,c.resume_at,t.status
                FROM cognitive_sessions c LEFT JOIN deliberation_tasks t ON t.task_id=c.active_task_id''')]
        waiting=bool(activities) and all(a['status']=='waiting' and a['resume_at']>now for a in activities)
        age=max(0,now-row[1]) if row else None
        model_state=('recovering' if row and row[0] in ('remote_failed','parse_error') else
                     'waiting' if waiting else 'stalled' if age is not None and age>600 else
                     'ok' if row and row[0]=='remote_success' else 'recovering' if row else 'unobserved')
        kernel=services.get('psyche',{}).get('local_kernel',{})
        if kernel.get('enabled') and not kernel.get('model_required',True):
            # Local cognition may progress for hours without a language job.
            # Absence of paid calls is not evidence of a hung model worker.
            model_state='waiting'
        idle = services.get('psyche', {}).get('token_idle', {})
        if idle.get('active') and not idle.get('pending_external_stimuli'):
            model_state = 'waiting'
        availability = services.get('psyche', {}).get('model_calls', {'enabled': True})
        if not availability['enabled']:
            model_state = 'paused'
        services['model']={'state':model_state,
                           'availability':availability,
                           'last_result':row[0] if row else None,'last_call_at':row[1] if row else None,
                           'last_success_at':success,'last_call_age_sec':age,'activities':activities,
                           'local_kernel':kernel,
                           'verification':'actual model receipts; no synthetic paid ping'}
    except Exception as exc:
        services['model']={'state':'unobserved','error_type':type(exc).__name__}
    return {'checked_at':now,'services':services,'state':'ok' if all(v['state'] in ('ok','waiting','paused') for v in services.values()) else 'degraded',
            'scope':'connection health and real receipt freshness; not business acceptance'}


def service_owner(port):
    command=f'[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); $x=Get-NetTCPConnection -State Listen -LocalPort {int(port)} -ErrorAction SilentlyContinue | Select-Object -First 1; if($x){{Get-CimInstance Win32_Process -Filter ("ProcessId="+$x.OwningProcess) | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress}}'
    result=subprocess.run(['powershell.exe','-NoProfile','-Command',command],capture_output=True,text=True,encoding='utf-8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    return json.loads(result.stdout) if result.stdout.strip() else None


def recovery_candidates(report, failures, now, grace=180):
    """A slow HTTP request is not proof that the owning process is dead."""
    ready=[]
    for name in ('psyche','computer','qq'):
        if report['services'][name]['state']=='ok':
            failures.pop(name,None)
        else:
            first=failures.setdefault(name,now)
            if now-first>=grace:ready.append(name)
    return ready


def recover_services(report, root=ROOT, candidates=None):
    """Restart only the known project-owned unavailable service, preserving other apps."""
    root=Path(root)
    actions=[]
    candidates=set(candidates) if candidates is not None else {'psyche','computer','qq'}
    for name,port,owner_marker in [('psyche',8000,'run_snowluma_qq.py'),('computer',8765,'computer_runtime'),('qq',3000,'index.mjs')]:
        if name not in candidates or report['services'][name]['state']=='ok':
            continue
        owner=service_owner(port)
        if owner:
            cmd=owner.get('CommandLine') or ''
            owned=(str(root).casefold() in cmd.casefold() or
                   (name=='psyche' and '--account 1000000004' in cmd and '--contact 1000000008' in cmd) or
                   (name=='computer' and '--workspace runtime_workspace' in cmd and '--data-dir runtime_data' in cmd) or
                   (name=='qq' and 'snowluma' in cmd.casefold()))
            if owner_marker not in cmd or not owned:
                actions.append({'service':name,'action':'owner_mismatch','pid':owner['ProcessId']})
                continue
            subprocess.run(['powershell.exe','-NoProfile','-Command',f"Stop-Process -Id {int(owner['ProcessId'])} -ErrorAction Stop"],check=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            actions.append({'service':name,'action':'stopped_unhealthy_owned_process','pid':owner['ProcessId']})
    if any(report['services'][name]['state']!='ok' for name in candidates):
        destination=root/'runtime_data/service-monitor'
        destination.mkdir(parents=True,exist_ok=True)
        with (destination/'recovery.log').open('ab') as log:
            result=subprocess.run([sys.executable,'-X','utf8',str(root/'start_psyche_services.py')],cwd=root,
                stdout=log,stderr=subprocess.STDOUT,timeout=150,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        actions.append({'action':'startup','exit_code':result.returncode})
    return actions


def watch(root=ROOT, interval=15, recover=True):
    import ctypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateMutexW.restype=ctypes.c_void_p
    mutex=kernel.CreateMutexW(None,False,'Local\\PsycheServiceMonitor')
    if ctypes.get_last_error()==183:
        kernel.CloseHandle(ctypes.c_void_p(mutex))
        return {'status':'already_running'}
    directory=Path(root)/'runtime_data/service-monitor'
    directory.mkdir(parents=True,exist_ok=True)
    previous={}
    failures={}
    next_recovery=0
    try:
        while True:
            report=probe_services(root)
            states={k:v['state'] for k,v in report['services'].items()}
            report.update(monitor_pid=os.getpid(),changed=states!=previous)
            ready=recovery_candidates(report,failures,time.monotonic())
            report['recovery_pending']={name:{'unhealthy_seconds':round(time.monotonic()-first,1),'grace_seconds':180} for name,first in failures.items()}
            if recover and time.monotonic()>=next_recovery and ready:
                next_recovery=time.monotonic()+60
                try:
                    report['recovery']=recover_services(report,root,candidates=ready)
                except Exception as exc:
                    report['recovery_error']=type(exc).__name__
            temporary=directory/'status.tmp'
            temporary.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            os.replace(temporary,directory/'status.json')
            if states!=previous or report.get('recovery') or report.get('recovery_error'):
                with (directory/'events.jsonl').open('a',encoding='utf-8') as stream:
                    stream.write(json.dumps(report,ensure_ascii=False)+'\n')
            previous=states
            time.sleep(interval)
    finally:
        kernel.CloseHandle(ctypes.c_void_p(mutex))
