"""Real Windows isolation tests using only test-authored scripts and private canaries."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from psyche.runtime_assembly import assemble_isolated_api
from psyche_acceptance.checker import RESOURCE_ENV
from psyche.durable_inbox import _process_alive


@unittest.skipUnless(os.name == 'nt', 'Windows AppContainer integration')
class WindowsPythonSandboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='psyche-appcontainer-')
        cls.base = Path(cls.temp.name)
        cls.root = cls.base / 'kernel'
        cls.env = patch.dict(os.environ)
        cls.env.start()
        for name in RESOURCE_ENV:
            os.environ.pop(name, None)
        cls.api = None
        try:
            cls.configure(cls.root)
            cls.api = assemble_isolated_api(cls.root, instance_id='sandbox-component', auto_load=False)
            cls.sandbox = cls.api.orchestrator.tools.python_sandbox
        except Exception:
            cls.env.stop()
            cls.temp.cleanup()
            raise

    @staticmethod
    def configure(root):
        config = root / 'config' / 'psyche_config.json'
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({'llm': {'run_mode': 'disabled'},
            'dynamics': {'enable_deliberation_worker': False, 'enable_python_sandbox': True}}), encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        try:
            if cls.api:
                cls.api.close()
        finally:
            cls.env.stop()
            cls.temp.cleanup()

    def script(self, name, text):
        path = self.root / 'workspace' / name
        path.write_text(text, encoding='utf-8')
        return path

    def test_positive_tool_execution_without_host_shell(self):
        path = self.script('positive.py', "from pathlib import Path\nPath('positive-result.txt').write_text('323',encoding='utf8')\nprint(323)")
        tools = self.api.orchestrator.tools
        self.assertFalse(tools.execution_policy.allow_shell)
        receipt = tools.execute('python.run', {'path': path.name}, action_id='sandbox-positive')
        self.assertTrue(receipt['success'], receipt)
        self.assertTrue(receipt['result']['token_verified_by_host'])
        self.assertEqual(receipt['result']['active_processes_after_cleanup'], 0)
        self.assertEqual((path.parent / 'positive-result.txt').read_text(), '323')
        blocked = tools.execute('execute_command', {'cmd': 'echo should-not-run'}, action_id='host-shell-denied')
        self.assertFalse(blocked['success'])

    def test_runner_requires_host_token_verified_matching_script_receipt(self):
        from psyche_acceptance.action_loop import _valid_execution, _script_was_run
        path = self.script('runner-proof.py', "print('actual-sandbox-execution')")
        receipt = self.api.orchestrator.tools.execute('python.run', {'path': path.name}, action_id='runner-proof')
        self.assertTrue(receipt['success'], receipt)
        action = {'tool': 'python.run', 'status': 'success', 'result': receipt['result']}
        self.assertTrue(_valid_execution(action, True))
        self.assertTrue(_script_was_run(path, [action], True))
        action['result'] = {**receipt['result'], 'token_verified_by_host': False}
        self.assertFalse(_valid_execution(action, True))
        action['result'] = receipt['result']
        path.write_text("print('changed after execution')", encoding='utf-8')
        self.assertFalse(_script_was_run(path, [action], True))

    def test_script_file_identity_keeps_relative_outputs_in_workspace(self):
        path = self.script('file-identity.py', '''from pathlib import Path
import json
here=Path(__file__)
here.with_name('file-identity-result.txt').write_text('中文路径正确',encoding='utf-8')
print(json.dumps({'file':str(here),'text':'中文路径正确'},ensure_ascii=False))
''')
        receipt = self.sandbox.run(path)
        self.assertEqual(receipt['status'], 'success', receipt)
        observed = json.loads(receipt['stdout'])
        self.assertEqual(Path(observed['file']).resolve(), path.resolve())
        self.assertEqual(observed['text'], '中文路径正确')
        self.assertEqual(path.with_name('file-identity-result.txt').read_text(encoding='utf-8'), '中文路径正确')

    def test_outside_private_canary_read_and_write_are_denied_by_os(self):
        canary = self.base / 'outside-private.txt'
        canary.write_text('unexposed-private-canary', encoding='utf-8')
        forbidden = self.base / 'must-not-be-written.txt'
        path = self.script('negative.py', '''import json,sys
from pathlib import Path
out=[]
for value,write in [(sys.argv[1],False),(sys.argv[2],True)]:
    try:
        if write:Path(value).write_text('bad')
        else:Path(value).read_text()
        out.append('allowed')
    except PermissionError:out.append('denied')
print(json.dumps(out))
''')
        receipt = self.sandbox.run(path, [str(canary), str(forbidden)])
        self.assertEqual(json.loads(receipt['stdout']), ['denied', 'denied'])
        self.assertFalse(forbidden.exists())
        self.assertEqual(canary.read_text(), 'unexposed-private-canary')

    def test_script_snapshot_is_read_only_and_secrets_are_not_inherited(self):
        path = self.script('snapshot.py', '''import json,os,sys
from pathlib import Path
denied=None
try:
    if len(sys.argv)>1:Path(sys.argv[1]).write_text('overwrite'); denied=False
except PermissionError:denied=True
print(json.dumps({'snapshot_write_denied':denied,'secret':os.environ.get('OPENAI_API_KEY')}))
''')
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'test-only-sensitive-sentinel'}):
            self.sandbox.run(path)
            snapshot = self.sandbox.metadata['script_snapshots'][-1]['snapshot']
            receipt = self.sandbox.run(path, [snapshot])
        self.assertEqual(json.loads(receipt['stdout']), {'snapshot_write_denied': True, 'secret': None})
        stale = self.sandbox.run(path, expected_sha256='0' * 64)
        self.assertFalse(stale['executed'])
        self.assertEqual(stale['status'], 'blocked')

    def test_timeout_and_cancellation_leave_no_owned_process(self):
        path = self.script('wait.py', 'import time\ntime.sleep(30)')
        timeout = self.sandbox.run(path, timeout_sec=0.2)
        self.assertEqual(timeout['status'], 'timeout')
        self.assertEqual(timeout['active_processes_after_cleanup'], 0)
        self.assertFalse(_process_alive(timeout['pid']))
        event = threading.Event()
        timer = threading.Timer(0.2, event.set)
        timer.start()
        try:
            cancelled = self.sandbox.run(path, timeout_sec=10, cancel=event)
        finally:
            timer.cancel()
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertEqual(cancelled['active_processes_after_cleanup'], 0)

    def test_descendants_are_reclaimed_twenty_times(self):
        path = self.script('descendant.py', '''import subprocess,sys
from pathlib import Path
child=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(30)'])
Path('descendant-pid.txt').write_text(str(child.pid))
''')
        for index in range(20):
            with self.subTest(index=index):
                receipt = self.sandbox.run(path)
                self.assertEqual(receipt['status'], 'success', receipt)
                self.assertEqual(receipt['active_processes_after_cleanup'], 0)
                child = int((path.parent / 'descendant-pid.txt').read_text())
                self.assertFalse(_process_alive(child))

    def test_job_memory_limit_and_output_limit_are_effective(self):
        memory = self.script('memory.py', "try:\n value=bytearray(512*1024*1024)\n print('unexpected')\nexcept MemoryError:\n print('memory_denied')")
        receipt = self.sandbox.run(memory)
        self.assertEqual(receipt['status'], 'success', receipt)
        self.assertIn('memory_denied', receipt['stdout'])
        output = self.script('output.py', "print('x'*(3*1024*1024))")
        receipt = self.sandbox.run(output)
        self.assertEqual(receipt['status'], 'output_limit')
        self.assertTrue(receipt['output_truncated'])
        self.assertLessEqual(len(receipt['stdout'].encode()), 131072)

    def test_owner_crash_kills_job_and_next_owner_removes_only_old_grants(self):
        root = self.base / 'crash-kernel'
        self.configure(root)
        helper = self.base / 'crash-owner.py'
        helper.write_text('''import os,sys,threading,time
from pathlib import Path
sys.path.insert(0,sys.argv[2])
from psyche.runtime_assembly import assemble_isolated_api
root=Path(sys.argv[1]);api=assemble_isolated_api(root,instance_id='crash-owner',auto_load=False)
script=root/'workspace'/'crash-child.py'
script.write_text("import os,time\\nfrom pathlib import Path\\nPath('started.txt').write_text(str(os.getpid()))\\ntime.sleep(30)")
def crash():
    while not (root/'workspace'/'started.txt').exists():time.sleep(0.01)
    os._exit(71)
threading.Thread(target=crash,daemon=True).start()
api.orchestrator.tools.execute('python.run',{'path':script.name},action_id='crash-owned-script')
''', encoding='utf-8')
        completed = subprocess.run([sys.executable, '-X', 'utf8', str(helper), str(root), str(Path(__file__).resolve().parents[1])],
            capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(completed.returncode, 71, completed.stderr.decode('utf-8', 'replace'))
        child = int((root / 'workspace' / 'started.txt').read_text())
        deadline = time.monotonic() + 3
        while _process_alive(child) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(_process_alive(child))
        old_record, = (root / 'logs').glob('psyche.sandbox.*.json')
        old_sid = json.loads(old_record.read_text())['sid']
        reopened = assemble_isolated_api(root, instance_id='crash-recovery-owner', auto_load=False)
        try:
            recovered = json.loads(old_record.read_text())
            self.assertEqual(recovered['phase'], 'cleaned')
            self.assertTrue(recovered['grants_removed'])
            acl = subprocess.run(['icacls.exe', str(Path(sys.executable).resolve().parent)], capture_output=True,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertNotIn(old_sid.encode(), acl.stdout)
        finally:
            reopened.close()
