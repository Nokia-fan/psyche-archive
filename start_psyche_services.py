"""Start the existing local Psyche, QQ and computer runtime without duplicates."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parent
LOGS = ROOT / 'runtime_data' / 'service-startup'
PYTHON = sys.executable


def listening(port):
    with socket.socket() as probe:
        probe.settimeout(.5)
        return probe.connect_ex(('127.0.0.1', port)) == 0


def launch(arguments, name, env=None):
    env=dict(os.environ if env is None else env)
    env['NO_PROXY']=','.join(filter(None,[env.get('NO_PROXY',env.get('no_proxy','')),'127.0.0.1,localhost,::1']))
    LOGS.mkdir(parents=True, exist_ok=True)
    with (LOGS / (name + '.stdout.log')).open('ab') as stdout, (LOGS / (name + '.stderr.log')).open('ab') as stderr:
        return subprocess.Popen([PYTHON, '-X', 'utf8', '-u', *arguments], cwd=ROOT,
            env=env, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def wait_port(port, process, timeout=45):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if listening(port):
            return
        if process.poll() is not None:
            raise RuntimeError(f'Service on {port} exited; see {LOGS}')
        time.sleep(.5)
    raise RuntimeError(f'Service on {port} did not become ready; see {LOGS}')


def main():
    os.chdir(ROOT)
    env = os.environ.copy()
    env['PSYCHE_SERVICE_ROOT']=str(ROOT)
    dependency_dir = ROOT / 'runtime_data' / 'python-deps'
    if dependency_dir.is_dir():
        env['PYTHONPATH'] = str(dependency_dir) + os.pathsep + env.get('PYTHONPATH', '')
    if not listening(8765):
        process = launch(['-m', 'computer_runtime', 'serve', '--workspace', 'runtime_workspace',
                          '--data-dir', 'runtime_data', '--host', '127.0.0.1', '--port', '8765', '--allow-host-read'], 'computer-runtime', env)
        wait_port(8765, process)
    gateway_args = ['run_snowluma_qq.py', '--account', '1000000004', '--contact', '1000000008', '--start-snowluma']
    subprocess.run([PYTHON, '-X', 'utf8', *gateway_args], cwd=ROOT, check=True, timeout=75)
    if not listening(8000):
        from psyche.service_release import launcher
        process = launch([launcher(ROOT),*gateway_args[1:], '--run', *sys.argv[1:]], 'psyche', env)
        wait_port(8000, process, timeout=60)
    from computer_runtime.client import ComputerRuntimeClient
    token = (ROOT/'runtime_data/token.txt').read_text(encoding='utf-8').strip()
    health = ComputerRuntimeClient(token=token).health()
    from psyche.local_http import urlopen
    with urlopen('http://127.0.0.1:8000/api/runtime/status', timeout=8) as response:
        status = json.load(response)
    with urlopen('http://127.0.0.1:8000/api/autonomy/acceptance/snapshot', timeout=8) as response:
        snapshot = json.load(response)
    report = {'checked_at': time.time(), 'runtime_pid': status.get('pid'),
              'runtime_alive': status.get('runtime_alive'), 'backends': health['backends'],
              'capabilities': snapshot.get('capabilities', {}),
              'scope': 'local service readiness and QQ login; not model generation or autonomous acceptance'}
    LOGS.mkdir(parents=True, exist_ok=True)
    (LOGS/'last-start.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report['runtime_alive'] or not all(b['ready'] for b in health['backends'].values()):
        raise RuntimeError('Some backends are not ready; inspect the report and logs above')
    if not report['capabilities'].get('computer_use'):
        raise RuntimeError('Computer runtime is running, but Psyche has not connected to it; retry after 15 seconds')
    launch(['tools/monitor_services.py','--watch'],'service-monitor',env)
    print('Psyche, QQ and computer runtime are ready. Services continue in the background.')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'Startup incomplete: {exc}', file=sys.stderr)
        sys.exit(1)
