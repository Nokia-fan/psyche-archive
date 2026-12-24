"""Fixture-only tests for legacy action recovery evidence and send receipts."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from devices.contracts import DeviceActionReceipt, DeviceActionStatus
from models.schemas import ActionAuditRecord, IntentStatus, PendingIntentRecord
from psyche.outbound_dispatcher import OutboundDispatcher
from psyche.persistence import PsycheDatabase


BOT, TARGET = "10000", "20000"


def observed(message_id, **changes):
    result = {
        "status": "found", "is_mock": False, "message_type": "private",
        "message_id": message_id, "sender_id": BOT, "content": "fixture body",
        "target_id": TARGET,
    }
    result.update(changes)
    return result


class QueryOnlyDevice:
    def __init__(self, responses=None, error=None, is_mock=False):
        self.config = SimpleNamespace(bot_qq=BOT, is_mock=is_mock)
        self.responses = responses or {}
        self.error = error
        self.queries = []
        self.delivery_history = [{"target": TARGET, "content": "fixture body", "message_id": "local-history"}]
        self._mock_topics = {TARGET: {"content": "fixture body", "message_id": "mock-topic"}}

    def query_message(self, message_id, timeout_sec=3):
        self.queries.append((str(message_id), timeout_sec))
        if self.error:
            raise self.error
        return self.responses.get(str(message_id), observed(str(message_id)))


class FixtureRegistry:
    def __init__(self, device):
        self.device = device
        self.dispatch_calls = []
        self.receipt = None

    def get_device(self, adapter_id):
        return self.device if adapter_id == "qq" else None

    def dispatch_action(self, request, adapter_id=None):
        self.dispatch_calls.append((request, adapter_id))
        return self.receipt


class LegacyOutboundRecoveryEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="legacy-outbound-recovery-")
        self.db = PsycheDatabase(str(Path(self.temp.name) / "isolated.sqlite3"))
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.db.close()
        self.temp.cleanup()

    def add_action(self, action_id, *, platform_id=None, is_mock=False, intent_id=None,
                   target=TARGET, content="fixture body"):
        self.db.save_action_audit(ActionAuditRecord(
            action_id=action_id, intent_id=intent_id, intent_version=1 if intent_id else None,
            action_type="qq_outreach", target=target, content=content,
            execution_status="needs_verification",
            platform_receipt={"platform_id": platform_id} if platform_id else {},
            is_mock=is_mock, timestamp=time.time() - 5,
        ))

    def test_missing_platform_id_cannot_be_verified_from_local_histories(self):
        self.add_action("missing-platform")
        device = QueryOnlyDevice()
        reports = OutboundDispatcher(self.db, FixtureRegistry(device)).recover_inflight_actions(
            limit=4, minimum_age_sec=0
        )
        saved = self.db.get_action_audit("missing-platform")
        self.assertEqual(reports[0]["resolution"], "pending_manual_review")
        self.assertEqual(saved.execution_status, "pending_manual_review")
        self.assertIsNone(saved.platform_receipt.get("platform_id"))
        self.assertEqual(device.queries, [])
        self.assertNotIn("recov_", str(reports))

    def test_complete_independent_platform_evidence_is_accepted(self):
        self.add_action("verified", platform_id="msg-101", intent_id="intent-verified")
        intent = PendingIntentRecord(
            intent_id="intent-verified", kind="follow_up", target_object=TARGET,
            status=IntentStatus.OPEN, version=1,
        )
        self.db.save_pending_intent(intent)
        device = QueryOnlyDevice({"msg-101": observed("msg-101")})
        reports = OutboundDispatcher(self.db, FixtureRegistry(device)).recover_inflight_actions(
            limit=4, minimum_age_sec=0
        )
        saved = self.db.get_action_audit("verified")
        self.assertEqual(reports[0]["resolution"], "platform_query_verified")
        self.assertEqual(saved.execution_status, "accepted")
        self.assertEqual(saved.platform_receipt["origin"], "platform_query")
        self.assertEqual(device.queries, [("msg-101", 3)])
        self.assertEqual(self.db.get_pending_intent("intent-verified").status, IntentStatus.WAITING)

    def test_wrong_author_target_group_or_missing_target_stays_manual(self):
        variants = {
            "wrong-author": {"sender_id": "99999"},
            "wrong-target": {"target_id": "30000"},
            "group": {"message_type": "group"},
            "missing-target": {"target_id": None},
        }
        responses = {}
        for name, changes in variants.items():
            message_id = "msg-" + name
            self.add_action(name, platform_id=message_id)
            responses[message_id] = observed(message_id, **changes)
        device = QueryOnlyDevice(responses)
        reports = OutboundDispatcher(self.db, FixtureRegistry(device)).recover_inflight_actions(
            limit=4, minimum_age_sec=0
        )
        self.assertEqual(len(reports), 4)
        self.assertTrue(all(item["resolution"] == "pending_manual_review" for item in reports))
        for name in variants:
            self.assertEqual(self.db.get_action_audit(name).execution_status, "pending_manual_review")
        self.assertEqual(len(device.queries), 4)

    def test_mock_record_stays_simulated_even_if_device_config_is_real(self):
        self.add_action("mock-row", platform_id="msg-mock", is_mock=True)
        device = QueryOnlyDevice({"msg-mock": observed("msg-mock")}, is_mock=False)
        reports = OutboundDispatcher(self.db, FixtureRegistry(device)).recover_inflight_actions(
            limit=4, minimum_age_sec=0
        )
        saved = self.db.get_action_audit("mock-row")
        self.assertEqual(reports[0]["resolution"], "simulation_only")
        self.assertEqual(saved.execution_status, "simulated")
        self.assertEqual(device.queries, [])

    def test_query_failure_is_manual_and_never_dispatches(self):
        self.add_action("query-error", platform_id="msg-timeout")
        device = QueryOnlyDevice(error=TimeoutError("fixture timeout"))
        registry = FixtureRegistry(device)
        result = OutboundDispatcher(self.db, registry).recover_inflight_actions(limit=4, minimum_age_sec=0)
        self.assertEqual(result[0]["resolution"], "pending_manual_review")
        self.assertEqual(self.db.get_action_audit("query-error").execution_status, "pending_manual_review")
        self.assertEqual(device.queries, [("msg-timeout", 3)])
        self.assertEqual(registry.dispatch_calls, [])

    def test_accepted_receipt_is_not_failed_and_keeps_intent_waiting(self):
        intent = PendingIntentRecord(
            intent_id="intent-accepted", kind="follow_up", target_object=TARGET,
            status=IntentStatus.OPEN, version=1,
        )
        self.db.save_pending_intent(intent)
        action = ActionAuditRecord(
            action_id="accepted-action", intent_id="intent-accepted", intent_version=1,
            action_type="qq_outreach", target=TARGET, content="fixture body",
            execution_status="pending", is_mock=False, timestamp=time.time(),
        )
        self.db.save_action_audit(action)
        device = QueryOnlyDevice(is_mock=False)
        registry = FixtureRegistry(device)
        registry.receipt = DeviceActionReceipt(
            action_id="accepted-action", status=DeviceActionStatus.ACCEPTED,
            platform_id="platform-accepted", data={"is_mock": False},
        )
        dispatcher = OutboundDispatcher(self.db, registry)
        policy = SimpleNamespace(evaluate=lambda **_kwargs: SimpleNamespace(allowed=True, as_reason=lambda: "allowed"))
        with patch("psyche.contact_policy.get_contact_policy", return_value=policy):
            result = dispatcher.claim_and_execute(action)
        saved = self.db.get_action_audit("accepted-action")
        current_intent = self.db.get_pending_intent("intent-accepted")
        self.assertTrue(result["success"])
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(saved.execution_status, "accepted")
        self.assertEqual(current_intent.status, IntentStatus.WAITING)
        self.assertEqual(len(registry.dispatch_calls), 1)
        self.assertEqual(registry.dispatch_calls[0][1], "qq")


if __name__ == "__main__":
    unittest.main()
