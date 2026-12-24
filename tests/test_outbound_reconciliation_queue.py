"""Isolated unit coverage for read-only outbound unknown reconciliation."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from models.schemas import OutboundMessageRecord
from psyche.outbound_reconciliation import OutboundReconciler
from psyche.persistence import PsycheDatabase


class FixtureDevice:
    def __init__(self, responses=None, error=None):
        self.config = SimpleNamespace(bot_qq="10000")
        self.responses = responses or {}
        self.error = error
        self.queries = []

    def query_message(self, message_id, timeout_sec=3):
        self.queries.append((str(message_id), timeout_sec))
        if self.error:
            raise self.error
        return self.responses.get(str(message_id), {
            "status": "found", "is_mock": False, "message_id": str(message_id), "message_type": "private",
            "sender_id": "10000", "content": "sample", "target_id": "20000",
        })


class FixtureRegistry:
    def __init__(self, device):
        self.device = device

    def get_device(self, channel):
        return self.device if channel == "qq" else None


class OutboundReconciliationQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="psyche-outbound-reconcile-")
        self.db = PsycheDatabase(str(Path(self.temp.name) / "isolated.sqlite3"))
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        self.db.close()
        self.temp.cleanup()

    def add_unknown(self, outbound_id, *, platform_id=None, created_at=100, content="sample", contact_id="20000"):
        self.db.save_outbound_message(OutboundMessageRecord(
            outbound_id=outbound_id,
            session_id="session-fixture",
            contact_id=contact_id,
            channel="qq",
            source_event_id="event-" + outbound_id,
            content=content,
            status="unknown",
            platform_id=platform_id,
            failure_reason="fixture_unknown",
            attempts=1,
            created_at=created_at,
            updated_at=created_at,
        ))

    def reconciliation_row(self, outbound_id):
        with self.db._get_connection() as conn:
            row = conn.execute(
                "SELECT state, attempts, next_at, reason FROM outbound_reconciliation WHERE outbound_id=?",
                (outbound_id,),
            ).fetchone()
        return dict(row) if row else None

    def outbound_status(self, outbound_id):
        return self.db.get_outbound_message(outbound_id).status

    def event_rows(self, outbound_id):
        with self.db._get_connection() as conn:
            rows = conn.execute(
                "SELECT origin, status, evidence_json, created_at FROM outbound_reconciliation_events "
                "WHERE outbound_id=? ORDER BY id",
                (outbound_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def test_missing_platform_id_stays_unknown_and_moves_to_manual(self):
        self.add_unknown("out-missing", platform_id=None)
        device = FixtureDevice()
        reconciler = OutboundReconciler(self.db, FixtureRegistry(device))

        result = reconciler.tick(now=100, limit=4)

        self.assertEqual(result, [{
            "outbound_id": "out-missing", "state": "manual",
            "reason": "missing_platform_id", "retry_allowed": False,
        }])
        self.assertEqual(device.queries, [])
        self.assertEqual(self.outbound_status("out-missing"), "unknown")
        self.assertEqual(self.reconciliation_row("out-missing")["state"], "manual")
        event = self.event_rows("out-missing")[0]
        self.assertEqual(event["origin"], "automatic_disposition")
        self.assertEqual(json.loads(event["evidence_json"])["reason"], "missing_platform_id")

    def test_matching_platform_evidence_accepts_once_without_sending(self):
        self.add_unknown("out-match", platform_id="123")
        device = FixtureDevice()
        reconciler = OutboundReconciler(self.db, FixtureRegistry(device))

        result = reconciler.tick(now=100, limit=4)
        second = reconciler.tick(now=101, limit=4)

        self.assertEqual(result[0]["state"], "verified")
        self.assertEqual(second, [])
        self.assertEqual(device.queries, [("123", 3)])
        self.assertEqual(self.outbound_status("out-match"), "accepted")
        row = self.reconciliation_row("out-match")
        self.assertEqual((row["state"], row["attempts"]), ("verified", 1))
        event = self.event_rows("out-match")[0]
        evidence = json.loads(event["evidence_json"])
        self.assertEqual((event["origin"], event["status"]), ("platform_query", "verified"))
        self.assertEqual(evidence["observation"]["message_id"], "123")
        self.assertFalse(evidence["retry_allowed"])

    def test_wrong_sender_content_target_or_mock_evidence_never_accepts(self):
        variants = {
            "sender": {"sender_id": "other"},
            "content": {"content": "different"},
            "target": {"target_id": "99999"},
            'missing_target': {'target_id': None},
            'group_scope': {'message_type': 'group'},
            'missing_scope': {'message_type': None},
            "mock": {"is_mock": True},
        }
        responses = {}
        for name, change in variants.items():
            message_id = str(200 + len(responses))
            responses[message_id] = {
                "status": "found", "is_mock": False, "message_id": message_id, "message_type": "private",
                "sender_id": "10000", "content": "sample", "target_id": "20000",
                **change,
            }
            self.add_unknown("out-wrong-" + name, platform_id=message_id)
        device = FixtureDevice(responses=responses)
        reconciler = OutboundReconciler(self.db, FixtureRegistry(device))

        result = reconciler.tick(now=100, limit=8)

        self.assertEqual(len(result), len(variants))
        self.assertEqual(len(device.queries), len(variants))
        for name in variants:
            outbound_id = "out-wrong-" + name
            self.assertEqual(self.outbound_status(outbound_id), "unknown", name)
            self.assertEqual(self.reconciliation_row(outbound_id)["state"], "retry", name)
            self.assertEqual(self.event_rows(outbound_id)[0]["status"], "retry", name)

    def test_query_error_backoff_attempts_survive_rebuild_and_exhaust_to_manual(self):
        self.add_unknown("out-error", platform_id="321")
        device = FixtureDevice(error=TimeoutError("fixture timeout"))
        reconciler = OutboundReconciler(self.db, FixtureRegistry(device), max_attempts=2)

        first = reconciler.tick(now=100, limit=4)
        row_after_first = self.reconciliation_row("out-error")
        rebuilt = OutboundReconciler(self.db, FixtureRegistry(device), max_attempts=2)
        before_due = rebuilt.tick(now=119, limit=4)
        row_before_due = self.reconciliation_row("out-error")
        second = rebuilt.tick(now=120, limit=4)

        self.assertEqual(first[0]["state"], "retry")
        self.assertEqual((row_after_first["attempts"], row_after_first["next_at"]), (1, 120))
        self.assertEqual(before_due, [])
        self.assertEqual(row_before_due["attempts"], 1)
        self.assertEqual(second[0]["state"], "manual")
        final_row = self.reconciliation_row("out-error")
        self.assertEqual((final_row["state"], final_row["attempts"]), ("manual", 2))
        self.assertEqual(len(device.queries), 2)
        self.assertEqual(self.outbound_status("out-error"), "unknown")
        self.assertEqual([row["status"] for row in self.event_rows("out-error")], ["retry", "manual"])
        self.assertEqual(json.loads(self.event_rows("out-error")[-1]["evidence_json"])["reason"], "query_error:TimeoutError")

    def test_existing_manual_row_does_not_consume_limit_or_starve_eligible_row(self):
        # The historical/manual row sorts first so the test exercises tick's scan limit behavior.
        self.add_unknown("out-manual-old", platform_id=None, created_at=101)
        self.add_unknown("out-new-eligible", platform_id="456", created_at=100)
        device = FixtureDevice()
        reconciler = OutboundReconciler(self.db, FixtureRegistry(device))
        first = reconciler.tick(now=110, limit=1)
        self.assertEqual(first[0]["state"], "manual")

        result = reconciler.tick(now=111, limit=1)

        self.assertEqual([item["outbound_id"] for item in result], ["out-new-eligible"])
        self.assertEqual(result[0]["state"], "verified")
        self.assertEqual(device.queries, [("456", 3)])
        self.assertEqual(self.outbound_status("out-manual-old"), "unknown")
        self.assertEqual(self.outbound_status("out-new-eligible"), "accepted")
        self.assertEqual(self.reconciliation_row("out-manual-old")["state"], "manual")


if __name__ == "__main__":
    unittest.main()
