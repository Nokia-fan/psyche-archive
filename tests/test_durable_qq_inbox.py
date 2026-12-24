"""Durable QQ inbox acceptance, deduplication, recovery, and error handling."""
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest

from psyche.durable_inbox import DurableQQInbox, _process_alive
from psyche.persistence import PsycheDatabase


class DeviceConfig:
    bot_qq = "10000"
    is_mock = True


class QQDeviceFixture:
    config = DeviceConfig()

    @staticmethod
    def is_user_allowed(sender):
        return str(sender) == "20000"


class DeviceRegistryFixture:
    def __init__(self):
        self.qq = QQDeviceFixture()

    def get_device(self, channel):
        return self.qq if channel == "qq" else None


class GatewayFixture:
    def __init__(self, db):
        self.db = db
        self.device_registry = DeviceRegistryFixture()
        self.allowed = {"20000"}
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block_handler = False
        self.raise_handler = False
        self.calls = []
        self._lock = threading.Lock()

    def is_user_allowed(self, sender, channel="qq"):
        return channel == "qq" and str(sender) in self.allowed

    def handle_inbound_message(self, payload, *, channel, _persisted_event_id,
                               _require_explicit_expression):
        with self._lock:
            self.calls.append((dict(payload), channel, _persisted_event_id,
                               _require_explicit_expression))
        self.entered.set()
        if self.block_handler:
            self.release.wait(timeout=5)
        if self.raise_handler:
            raise RuntimeError("fixture handler failure")
        return {"status": "fixture_done", "event_id": _persisted_event_id}


class DurableQQInboxTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="durable-qq-inbox-")
        self.addCleanup(self.temp.cleanup)
        self.db = PsycheDatabase(str(Path(self.temp.name) / "db" / "inbox.sqlite"))
        self.addCleanup(self.db.close)
        self.gateway = GatewayFixture(self.db)
        self.inbox = DurableQQInbox(self.gateway)

    @staticmethod
    def payload(message_id="1", **overrides):
        body = {
            "post_type": "message", "message_type": "private",
            "self_id": "10000", "user_id": "20000",
            "message_id": message_id, "message": "  local inbox test  ",
        }
        body.update(overrides)
        return body

    def rows(self):
        with self.db._get_connection() as conn:
            inbound = conn.execute("SELECT * FROM inbound_events ORDER BY event_id").fetchall()
            jobs = conn.execute("SELECT * FROM qq_inbox_jobs ORDER BY event_id").fetchall()
        return inbound, jobs

    def test_accept_ack_returns_while_handler_is_blocked_and_persists_first(self):
        self.gateway.block_handler = True
        self.inbox.start()
        try:
            started = time.perf_counter()
            accepted = self.inbox.accept(self.payload())
            elapsed = time.perf_counter() - started
            self.assertLess(elapsed, 0.5, f"accept blocked for {elapsed:.3f}s")
            self.assertEqual(accepted["status"], "accepted")
            self.assertTrue(accepted["persisted"])
            self.assertTrue(self.gateway.entered.wait(2), "handler did not start")

            inbound, jobs = self.rows()
            self.assertEqual(len(inbound), 1)
            self.assertEqual(inbound[0]["status"], "received")
            self.assertEqual(inbound[0]["platform_message_id"], "1")
            self.assertEqual(inbound[0]["content"], "local inbox test")
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0]["state"], "processing")
            self.assertEqual(jobs[0]["attempts"], 1)
        finally:
            self.gateway.release.set()
            self.inbox.stop(timeout=3)

        inbound, jobs = self.rows()
        self.assertEqual(jobs[0]["state"], "done")
        self.assertEqual(inbound[0]["status"], "processed")
        self.assertEqual(len(self.gateway.calls), 1)

    def test_duplicate_event_creates_one_job_and_calls_handler_once(self):
        first = self.inbox.accept(self.payload(message_id="duplicate-1"))
        second = self.inbox.accept(self.payload(message_id="duplicate-1"))
        self.assertEqual(first["status"], "accepted")
        self.assertEqual(second["status"], "duplicate")
        self.assertEqual(first["inbound_event_id"], second["inbound_event_id"])

        self.assertTrue(self.inbox.run_once())
        self.assertFalse(self.inbox.run_once())
        inbound, jobs = self.rows()
        self.assertEqual((len(inbound), len(jobs)), (1, 1))
        self.assertEqual(jobs[0]["state"], "done")
        self.assertEqual(jobs[0]["attempts"], 1)
        self.assertEqual(len(self.gateway.calls), 1)

    def test_reconstructed_inbox_processes_persisted_queued_job(self):
        accepted = self.inbox.accept(self.payload(message_id="restart-1"))
        self.assertEqual(accepted["queue_state"], "queued")
        _, jobs_before = self.rows()
        self.assertEqual(jobs_before[0]["state"], "queued")

        restarted = DurableQQInbox(self.gateway)
        self.assertTrue(restarted.run_once())
        _, jobs_after = self.rows()
        self.assertEqual(jobs_after[0]["state"], "done")
        self.assertEqual(jobs_after[0]["attempts"], 1)
        self.assertEqual(len(self.gateway.calls), 1)

    def test_wrong_account_group_unallowed_and_missing_ids_are_rejected(self):
        invalid = (
            self.payload(message_id="wrong-bot", self_id="99999"),
            self.payload(message_id="group", message_type="group"),
            self.payload(message_id="blocked-user", user_id="30000"),
            self.payload(message_id="",),
            self.payload(message_id="missing-user", user_id=""),
            self.payload(message_id="missing-account", self_id=""),
        )
        for candidate in invalid:
            with self.subTest(candidate=candidate):
                self.assertEqual(self.inbox.accept(candidate)["status"], "ignored")
        inbound, jobs = self.rows()
        self.assertEqual(inbound, [])
        self.assertEqual(jobs, [])
        self.assertEqual(self.gateway.calls, [])

    def test_handler_exception_blocks_job_without_blind_retry(self):
        self.gateway.raise_handler = True
        self.assertEqual(self.inbox.accept(self.payload(message_id="raises"))["status"], "accepted")
        self.assertTrue(self.inbox.run_once())
        self.assertFalse(self.inbox.run_once())
        _, jobs = self.rows()
        self.assertEqual(jobs[0]["state"], "blocked")
        self.assertEqual(jobs[0]["error_type"], "RuntimeError")
        self.assertEqual(jobs[0]["attempts"], 1)
        self.assertEqual(len(self.gateway.calls), 1)

    def test_current_process_pid_is_not_misclassified_as_dead(self):
        # On Windows this exercises read-only OpenProcess/GetExitCodeProcess;
        # it deliberately does not use os.kill(pid, 0).
        self.assertTrue(_process_alive(os.getpid()))


if __name__ == "__main__":
    unittest.main()
