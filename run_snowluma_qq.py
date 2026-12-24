"""Run Psyche with the existing SnowLuma session and Huanling DeepSeek 0.35 key.

Default mode verifies the local gateway without sending a message. --run starts
the real service; credentials are read from existing local files, never printed.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import urllib.request

ROOT = Path(os.environ.get('PSYCHE_SERVICE_ROOT') or Path(__file__).resolve().parent).resolve()
DEFAULT_SNOWLUMA = Path('G:/Codex/2026-11-09/qq-stability/SnowLuma-v2.4.2')
CONFIG = ROOT / 'psyche_live_config.json'


def bind_paired_session(orch, account, contact):
    binding = orch.db.get_or_create_session_binding(channel='qq', bot_account=account, sender_id=contact)
    orch.heartbeat.session_id = binding.internal_session_id
    orch.deliberation_engine.host_session_id = binding.internal_session_id
    return binding.internal_session_id


def settings(root, account, contact, port):
    data = json.loads((root/'config'/f'onebot_{account}.json').read_text(encoding='utf-8-sig'))
    networks = data['networks']
    listener, = [v for v in networks['httpServers'] if v.get('enabled') and v.get('name') == 'psyche-local']
    callback, = [v for v in networks['httpClients'] if v.get('enabled') and v.get('name') == 'psyche-inbound']
    if listener['host'] != '127.0.0.1' or not listener.get('accessToken') or not callback.get('accessToken'):
        raise ValueError('A token-protected loopback SnowLuma gateway is required')
    if not account.isdecimal() or not contact.isdecimal() or account == contact:
        raise ValueError('Distinct numeric QQ account and contact required')
    if callback['url'] != f'http://127.0.0.1:{port}/api/qq/inbound':
        raise ValueError('SnowLuma callback must match the selected Psyche port')
    return listener, callback


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snowluma', type=Path, default=DEFAULT_SNOWLUMA)
    parser.add_argument('--account', required=True)
    parser.add_argument('--contact', required=True)
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--start-snowluma', action='store_true')
    parser.add_argument('--run-root', type=Path, help='Use an explicitly configured isolated runtime')
    parser.add_argument('--instance-id', help='Required with --run-root')
    parser.add_argument('--allow-shell', action='store_true', help='Opt in to host shell; not an OS sandbox')
    args = parser.parse_args()
    if args.run_root is not None:
        if not args.instance_id:
            parser.error('--run-root requires --instance-id')
        from psyche.runtime_assembly import RuntimeResources
        resources = RuntimeResources.resolve(args.run_root, instance_id=args.instance_id,
                                             allow_shell=args.allow_shell)
        if not resources.paths['config'].is_file():
            parser.error('Isolated configuration must already exist; production config is not copied')
    elif args.instance_id or args.allow_shell:
        parser.error('--instance-id and --allow-shell require --run-root')
    listener, callback = settings(args.snowluma, args.account, args.contact, args.port)
    origin = f"http://127.0.0.1:{listener['port']}"
    if args.start_snowluma:
        def listening(port):
            with socket.socket() as probe:
                probe.settimeout(.3)
                return probe.connect_ex(('127.0.0.1',port)) == 0
        if not listening(listener['port']) and not listening(5099):
            env=os.environ.copy()
            env['SNOWLUMA_HOOK_AUTOLOAD']='1'
            log_path=ROOT/'runtime_data'/'snowluma-live.log'
            log_path.parent.mkdir(exist_ok=True)
            with log_path.open('ab') as log:
                subprocess.Popen([str(args.snowluma/'node.exe'),str(args.snowluma/'index.mjs')],
                    cwd=args.snowluma,env=env,stdout=log,stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        deadline=time.monotonic()+45
        while not listening(listener['port']) and time.monotonic()<deadline:
            time.sleep(1)
    for action in ['get_login_info', 'get_status']:
        request = urllib.request.Request(origin+'/'+action, data=b'{}', headers={
            'Content-Type':'application/json', 'Authorization':'Bearer '+listener['accessToken']})
        from psyche.local_http import urlopen
        result = json.load(urlopen(request, timeout=10))
        if result.get('status') != 'ok' or result.get('retcode',0) != 0:
            raise RuntimeError('SnowLuma gateway check failed')
        if action == 'get_login_info' and str(result['data']['user_id']) != args.account:
            raise RuntimeError('SnowLuma is attached to a different QQ account')
        if action == 'get_status' and result['data'].get('online') is not True:
            raise RuntimeError('SnowLuma account is offline')
    print('SnowLuma: paired QQ account verified online.', flush=True)
    if not args.run:
        return
    with socket.socket() as probe:
        if probe.connect_ex(('127.0.0.1',args.port)) == 0:
            raise RuntimeError('Psyche port already in use; refusing to start a duplicate instance')
    key = ''
    for line in Path('G:/Hermes/.env').read_text(encoding='utf-8-sig').splitlines():
        name, sep, value = line.partition('=')
        if sep and name.strip() == 'HERMES_HUANLING_DEEPSEEK_035_KEY':
            key = value.strip().strip('\"\'')
    if not key:
        raise RuntimeError('The existing DeepSeek 0.35 key is unavailable')
    os.environ.update(OPENAI_API_KEY=key,
        PSYCHE_QQ_URL=origin, PSYCHE_QQ_ACCOUNT=args.account, PSYCHE_QQ_CONTACT=args.contact,
        PSYCHE_QQ_TOKEN=listener['accessToken'], PSYCHE_QQ_WEBHOOK_SECRET=callback['accessToken'])
    os.chdir(ROOT)
    from api import PsycheAgentAPI
    import server

    class SnowLumaAPI(PsycheAgentAPI):
        def __init__(self, **kwargs):
            if kwargs.get('run_root') is not None:
                from devices import DeviceRegistry, QQDevice, QQDeviceConfig
                registry = DeviceRegistry()
                registry.register_device(QQDevice(QQDeviceConfig(
                    bot_qq=args.account, allowed_users=["*"], is_mock=False,
                    onebot_http_url=origin, access_token=listener['accessToken'],
                    enable_human_bubbles=False)))
                kwargs['device_registry'] = registry
            super().__init__(config_path=str(CONFIG), **kwargs)
            config = self.orchestrator.device_registry.get_device('qq').config
            config.bridge_name = 'SnowLuma'
            bind_paired_session(self.orchestrator, args.account, args.contact)

    # The configuration file omits API key fields, so the standard LLMConfig
    # reads the existing key from the process environment without duplicating it.
    server.PsycheAgentAPI = SnowLumaAPI
    server.run_server(port=args.port, auto_open=False,
        run_root=str(args.run_root) if args.run_root is not None else None,
        instance_id=args.instance_id, allow_shell=args.allow_shell)


if __name__ == '__main__':
    main()
