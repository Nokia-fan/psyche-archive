"""Isolated persistence and scheduling tests for ExperienceJournal."""
import json
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from api import PsycheAgentAPI
from models.schemas import TaskRecord, TaskStateEnum
from psyche_acceptance.checker import RESOURCE_ENV


class ExperienceJournalCursorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="experience-journal-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "run-root"
        self.root.mkdir()
        self.env_patch = patch.dict(os.environ)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        for name in RESOURCE_ENV:
            os.environ.pop(name, None)

    def open_api(self, *, mode="disabled", daily_limit=3):
        config = self.root / "config" / "psyche_config.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({
            "llm": {"run_mode": mode},
            "dynamics": {
                "enable_deliberation_worker": False,
                "autonomous_candidate_daily_limit": daily_limit,
            },
        }), encoding="utf-8")
        api = PsycheAgentAPI(run_root=str(self.root), instance_id="journal-test-" + mode,
                             auto_load=False)
        self.addCleanup(self.close_api, api)
        return api

    @staticmethod
    def close_api(api):
        api.close()

    def save_task(self, api, *, status=TaskStateEnum.BLOCKED, task_id="task-a", session="session-a"):
        task = TaskRecord(
            task_id=task_id,
            session_id=session,
            source_event_id="event-source-1",
            goal="验证真实未完成经历",
            status=status,
            last_error="受限 fixture：执行器返回非零",
            stop_reason="受限 fixture：需要新的独立证据",
            pending_items=["检查实际产物"],
            attempted_actions=[{"tool": "test.fixture", "status": "failed"}],
        )
        api.orchestrator.db.save_task(task)
        return task

    def query(self, api, sql, params=()):
        with api.orchestrator.db._get_connection() as conn:
            return conn.execute(sql, params).fetchall()

    def test_save_task_atomically_records_concrete_blocked_experience_once(self):
        api = self.open_api()
        self.save_task(api)
        events = self.query(api, "SELECT task_id,session_id,payload_json FROM runtime_experience_events")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["task_id"], "task-a")
        self.assertEqual(events[0]["session_id"], "session-a")
        payload = json.loads(events[0]["payload_json"])
        self.assertEqual(payload["status"], "blocked")
        self.assertEqual(payload["stop_reason"], "受限 fixture：需要新的独立证据")
        self.assertEqual(payload["last_error"], "受限 fixture：执行器返回非零")

        self.save_task(api)
        self.assertEqual(len(self.query(api, "SELECT seq FROM runtime_experience_events")), 1)

    def test_event_write_rolls_back_with_task_write(self):
        api = self.open_api()
        journal = api.orchestrator.experience_journal
        append = journal.append_in_transaction

        def append_then_abort(conn, task):
            append(conn, task)
            raise RuntimeError("injected transaction abort")

        with patch.object(journal, "append_in_transaction", side_effect=append_then_abort):
            with self.assertRaisesRegex(RuntimeError, "injected transaction abort"):
                self.save_task(api, task_id="rolled-back")
        self.assertIsNone(api.orchestrator.db.get_task("rolled-back"))
        self.assertEqual(self.query(api, "SELECT seq FROM runtime_experience_events"), [])

    def test_ingest_cursor_and_candidate_survive_new_factory_reconstruction(self):
        api = self.open_api()
        self.save_task(api)
        journal = api.orchestrator.experience_journal
        self.assertEqual(journal.ingest(), 1)
        self.assertEqual(journal.ingest(), 0)
        cursor_before = self.query(api, "SELECT last_seq FROM runtime_experience_cursors WHERE consumer='candidate_builder'")[0][0]
        candidates_before = self.query(api, "SELECT candidate_id,state,event_seq FROM runtime_experience_candidates")
        self.assertEqual(len(candidates_before), 1)
        candidate_id = candidates_before[0]["candidate_id"]
        self.assertEqual(candidates_before[0]["state"], "pending")

        self.close_api(api)
        api = self.open_api()
        self.assertEqual(api.orchestrator.experience_journal.ingest(), 0)
        cursor_after = self.query(api, "SELECT last_seq FROM runtime_experience_cursors WHERE consumer='candidate_builder'")[0][0]
        candidates_after = self.query(api, "SELECT candidate_id,state,event_seq FROM runtime_experience_candidates")
        self.assertEqual(cursor_after, cursor_before)
        self.assertEqual([dict(row) for row in candidates_after], [dict(row) for row in candidates_before])
        self.assertEqual(candidates_after[0]["candidate_id"], candidate_id)

    def test_needs_input_experience_waits_for_user(self):
        api = self.open_api()
        self.save_task(api, status=TaskStateEnum.NEEDS_INPUT, task_id="needs-input")
        self.assertEqual(api.orchestrator.experience_journal.ingest(), 1)
        rows = self.query(api, "SELECT state,reason FROM runtime_experience_candidates")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["state"], "waiting_user")
        self.assertEqual(rows[0]["reason"], "waiting_for_original_user")

    def test_disabled_mode_waits_for_model_without_calling_it(self):
        api = self.open_api(mode="disabled")
        self.save_task(api)
        with patch.object(api.orchestrator.deliberation_engine, "register_wakeup",
                          side_effect=AssertionError("must not schedule or call a model")) as register:
            self.assertEqual(api.orchestrator.experience_journal.schedule_one(), {"status": "waiting_model"})
        register.assert_not_called()
        self.assertEqual(self.query(api, "SELECT state FROM runtime_experience_candidates")[0][0], "pending")

    def test_openai_mode_registers_stable_wakeup_for_original_session_without_model_call(self):
        api = self.open_api(mode="openai")
        self.save_task(api, task_id="openai-task", session="original-session")
        journal = api.orchestrator.experience_journal
        candidate = journal.schedule_one()
        self.assertEqual(candidate["status"], "scheduled")
        row = self.query(api, """SELECT c.candidate_id,c.deliberation_id,e.session_id
            FROM runtime_experience_candidates c JOIN runtime_experience_events e ON e.seq=c.event_seq""")[0]
        wake = self.query(api, "SELECT task_id,scope,trigger_id FROM deliberation_wakeups")[0]
        self.assertEqual(wake["scope"], "original-session")
        self.assertEqual(wake["trigger_id"], row["candidate_id"])
        self.assertEqual(wake["task_id"], row["deliberation_id"])
        expected_stable_id = "delib_learning_" + hashlib.sha256(
            f"experience_candidate:original-session:{row['candidate_id']}:experience_candidate".encode()
        ).hexdigest()[:24]
        self.assertEqual(wake["task_id"], expected_stable_id)
        self.assertEqual(row["session_id"], "original-session")
        self.assertEqual(journal.schedule_one()["status"], "idle")
        self.assertEqual(len(self.query(api, "SELECT task_id FROM deliberation_wakeups")), 1)

    def test_resolved_original_task_does_not_create_deliberation_task(self):
        api = self.open_api(mode="openai")
        task = self.save_task(api, task_id="resolved-source", session="source-session")
        task.status = TaskStateEnum.COMPLETED
        api.orchestrator.db.save_task(task)
        result = api.orchestrator.experience_journal.schedule_one()
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(self.query(api, "SELECT state,reason FROM runtime_experience_candidates")[0]["state"], "resolved")
        self.assertEqual(len(self.query(api, "SELECT task_id FROM deliberation_wakeups")), 0)

    def test_zero_daily_budget_stays_waiting_budget(self):
        api = self.open_api(mode="openai", daily_limit=0)
        self.save_task(api)
        result = api.orchestrator.experience_journal.schedule_one()
        self.assertEqual(result["status"], "waiting_budget")
        self.assertEqual(result["reason"], "candidate_daily_limit")
        self.assertEqual(self.query(api, "SELECT state FROM runtime_experience_candidates")[0][0], "pending")
        self.assertEqual(len(self.query(api, "SELECT task_id FROM deliberation_wakeups")), 0)


if __name__ == "__main__":
    unittest.main()
