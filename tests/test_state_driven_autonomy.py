import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from config import RunMode
from psyche.terminal_workspace import TerminalWorkspace
from tests.situational_fixtures import BOT, USER_A, TempPsyche


class TestStateDrivenAutonomy(unittest.TestCase):
    def setUp(self):
        self.env = TempPsyche(self._testMethodName)
        self.addCleanup(self.env.cleanup)
        self.orch = self.env.orch
        self.now = time.time()
        self.session = self.env.session_of(USER_A)
        self.orch.heartbeat.session_id = self.session

    def test_silence_is_not_a_trigger_and_an_unmet_interest_can_grow(self):
        state = self.orch.id_engine.state
        state.last_update_ts = self.now
        self.assertEqual(self.orch.heartbeat.tick(current_ts=self.now + 7200), 0)
        self.assertEqual(self.orch.db.list_deliberation_tasks(), [])
        self.orch.objet_a.target_signifier = "QQ 消息去重"
        state.drives.eros_curiosity = 0.49
        self.assertEqual(self.orch.heartbeat.tick(current_ts=self.now + 4), 0)
        self.assertEqual(self.orch.heartbeat.tick(current_ts=self.now + 1500), 1)
        task = self.orch.db.list_deliberation_tasks()[0]
        self.assertIn("QQ 消息去重", task.question)
        self.assertEqual(self.orch.heartbeat.tick(current_ts=self.now + 7200), 0)
        self.assertEqual(len(self.orch.db.list_deliberation_tasks()), 1)
        self.orch.id_engine.settle_time_decay(current_ts=self.now + 7200)
        self.assertAlmostEqual(state.drives.thanatos_nirvana, state.base_drives.thanatos_nirvana, places=4)
        self.assertEqual(self.env.device_sends(), [])

    @unittest.skipUnless(sys.platform == "win32", "uses actual Windows PowerShell")
    def test_strong_interest_can_act_immediately_and_reads_receipt(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        orch = self.orch
        orch.ego.config.run_mode = RunMode.OPENAI
        orch.terminal_workspace = TerminalWorkspace(root / "work", root / "skills", db=orch.db, bot_account=BOT,
                                                    contact_id=USER_A, reserved_ids=(), allow_host_shell=True)
        orch.deliberation_engine.host_session_id = self.session
        orch.id_engine.state.last_update_ts = self.now
        orch.id_engine.state.drives.eros_curiosity = 0.92
        orch.objet_a.target_signifier = "核实本机 PowerShell 是否可用"
        self.assertEqual(orch.heartbeat.tick(current_ts=self.now + 1), 1)

        def model(context, params):
            self.assertIn("terminal_shell", params["system_prompt"])
            receipt = json.loads(context)["last_terminal_receipt"]
            if receipt:
                self.assertEqual(receipt["status"], "success")
                self.assertEqual(receipt["result"]["stdout"], "AUTONOMOUS_REAL_TERMINAL")
                result = {"action": "finish", "judgment": "已用本机终端验证。"}
            else:
                result = {"action": "terminal_shell", "params": {"command": "Write-Output 'AUTONOMOUS_REAL_TERMINAL'"}}
            return json.dumps(result), 15, 10

        with patch.object(orch.ego, "_generate_openai", side_effect=model) as provider, patch.object(
            orch.ego, "_generate_gemini", side_effect=AssertionError("unexpected provider"),
        ):
            for expected in ("terminal_shell", "finish"):
                step = orch.deliberation_worker.run_single_turn()
                self.assertEqual(step["turn_result"]["action"], expected)
        self.assertEqual(provider.call_count, 2)
        self.assertEqual(orch.db.list_deliberation_tasks()[0].status, "completed")
        self.assertEqual(orch.vault.profile.last_resting_monologue, "已用本机终端验证。")
        self.assertEqual(self.env.device_sends(), [])

