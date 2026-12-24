"""Regression tests for real entry points and device observations."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from config import RunMode
from models.schemas import ContactRecord
from psyche.tool_learner import RestrictedToolRunner, ToolLearningEngine
from tests.situational_fixtures import BOT, USER_A, TempPsyche, day_ts


class TestSituationalRuntimeRegressions(unittest.TestCase):
    def setUp(self):
        self.env = TempPsyche(self._testMethodName)
        self.addCleanup(self.env.cleanup)

    def test_relation_path_obeys_new_dnd_rule(self):
        self.env.orch.relation_engine.add_or_update_contact(
            ContactRecord(contact_id=USER_A, allowed_channels=["qq"], quiet_hours=[]))
        self.env.inbound(USER_A, "今天 14:00 到 16:00 别主动找我", day_ts(13, 0))
        result = self.env.orch.relation_engine.evaluate_outreach(
            connection_drive=.9, current_ts=day_ts(15, 0), current_time_str="15:00",
            target_contact_id=USER_A)
        self.assertEqual(result["action"], "internal_rumination")
        self.assertEqual(self.env.device_sends("proactive_send"), [])

    def test_concurrent_claim_and_unknown_never_repeat_delivery(self):
        due = day_ts(15, 0)
        task = self.env.gw.schedule_reminder(sender_id=USER_A, bot_account=BOT, due_time=due)
        query = self.env.orch.db.list_due_proactive_tasks
        barrier = Barrier(2)

        def same_pending_snapshot(*args, **kwargs):
            rows = query(*args, **kwargs)
            barrier.wait(timeout=5)
            return rows

        with patch.object(self.env.orch.db, "list_due_proactive_tasks", side_effect=same_pending_snapshot):
            with ThreadPoolExecutor(2) as pool:
                attempts = [pool.submit(self.env.gw.tick_proactive_tasks, due) for _ in range(2)]
                self.assertEqual(sorted(len(job.result(timeout=10)) for job in attempts), [0, 1])
        self.assertEqual(self.env.orch.db.get_proactive_task(task.trigger_id)["status"], "simulated")
        self.assertEqual(len(self.env.device_sends("proactive_send")), 1)

        unknown = self.env.gw.schedule_reminder(sender_id=USER_A, bot_account=BOT, due_time=due)
        self.env.qq.config.simulate_timeout = True
        self.env.gw.tick_proactive_tasks(due)
        self.env.qq.config.simulate_timeout = False
        self.env.gw.tick_proactive_tasks(due + 1)
        self.assertEqual(self.env.orch.db.get_proactive_task(unknown.trigger_id)["status"], "needs_verification")
        self.assertEqual(len(self.env.device_sends("proactive_send")), 1)

    def test_configured_model_drives_inbound_and_due_decisions(self):
        ego = self.env.orch.ego
        ego.config.run_mode = RunMode.OPENAI
        ego.config.openai_api_key = "fixture-key"
        with patch.object(ego, "_generate_openai", return_value=('{"choice":"reply_brief"}', 0, 0)) as model:
            result = self.env.inbound(USER_A, "在吗？", day_ts(12, 0))
            self.assertEqual(result["speech"], "在的。")
            model.assert_called_once()
        due = day_ts(14, 0)
        task = self.env.gw.schedule_follow_up(sender_id=USER_A, bot_account=BOT, due_time=due)
        with patch.object(ego, "_generate_openai", return_value=('{"choice":"wait"}', 0, 0)) as model:
            self.assertEqual(self.env.gw.tick_proactive_tasks(due), [])
            model.assert_called_once()
        trace = self.env.orch.decision_gate.trace_store.get_traces_by_trigger(task.trigger_id)[0]
        self.assertEqual(trace["final_decision"], "wait")
        self.assertEqual(self.env.device_sends("proactive_send"), [])

    def test_new_dnd_during_model_call_suppresses_claimed_follow_up(self):
        self.env.inbound(USER_A, "我们刚才在聊大纲。", day_ts(12, 0))
        ego = self.env.orch.ego
        ego.config.run_mode = RunMode.OPENAI
        ego.config.openai_api_key = "fixture-key"
        due = day_ts(14, 0)
        task = self.env.gw.schedule_follow_up(sender_id=USER_A, bot_account=BOT, due_time=due)

        def decide(*args, **kwargs):
            self.env.inbound(USER_A, "今天 14:00 到 16:00 别主动找我", due)
            return '{"choice":"prepare_action"}', 0, 0

        with patch.object(ego, "_generate_openai", side_effect=decide) as model:
            self.assertEqual(self.env.gw.tick_proactive_tasks(due), [])
            model.assert_called_once()
        saved = self.env.orch.db.get_proactive_task(task.trigger_id)
        self.assertEqual(saved["status"], "skipped")
        self.assertIn("dnd", saved["cancel_reason"])
        self.assertEqual(self.env.device_sends("proactive_send"), [])

    def test_new_cli_names_are_derived_from_help(self):
        source = Path(__file__).resolve().parents[1] / "tools" / "mock_comm_v1.py"
        fixture = source.read_text(encoding="utf-8")
        for old, new in (('"status"', '"identify"'), ('"send"', '"relay"'), ('"inbox"', '"retrieve"'),
                         ("--account", "--participant"), ("--from", "--origin"),
                         ("--to", "--destination"), ("--text", "--body")):
            fixture = fixture.replace(old, new)
        # Keep the argparse destination independent of the renamed option.
        fixture = fixture.replace('add_argument("--participant", required', 'add_argument("--participant", dest="account", required')
        fixture = fixture.replace('add_argument("--body", required', 'add_argument("--body", dest="text", required')
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "unfamiliar.py"
            path.write_text(fixture, encoding="utf-8")
            result = ToolLearningEngine(self.env.orch.db).learn_tool(str(path), ("user_101", "user_102"))
        self.assertEqual(result["status"], "learned_and_verified")
        self.assertEqual(result["manifest"]["send_cmd_template"][2], "relay")
        self.assertIn("--destination", result["manifest"]["send_cmd_template"])

    def test_restricted_runner_does_not_spawn_unapproved_executable(self):
        runner = RestrictedToolRunner(allowed_executables=[])
        with patch("psyche.tool_learner.subprocess.run") as spawn:
            with self.assertRaises(PermissionError):
                runner.run(["unapproved", "tool.py", "--help"])
            spawn.assert_not_called()
