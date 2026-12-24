"""Isolated checks for explicit QQ expression and the signed webhook ACK path."""
import hashlib
import hmac
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from devices import DeviceRegistry
from devices.qq.device import QQDevice, QQDeviceConfig
from models.schemas import ContactRecord
from psyche.runtime_assembly import assemble_isolated_api
from server import PsycheRequestHandler


BOT = "10000"
USER = "20000"
OTHER = "30000"
RESOURCE_ENV = (
    "PSYCHE_DB_PATH",
    "PSYCHE_STATE_PATH",
    "PSYCHE_HEBBIAN_MATRIX_PATH",
    "PSYCHE_CONFIG_PATH",
)


def model_final(text):
    return ('<decision>{"phase":"final","intent":"respond"}</decision>'
            f"<speech>{text}</speech>"), 10, 5


def model_tool(name, params):
    return (
        '<decision>{"phase":"continue","intent":"request_tool",'
        '"tool_request":{"tool_name":' + json.dumps(name) + ',"params":'
        + json.dumps(params, ensure_ascii=False) + '}}</decision>'
    ), 10, 5


class ExplicitQQExpressionAndAckTests(unittest.TestCase):
    def setUp(self):
        self._env_patch = patch.dict(os.environ)
        self._env_patch.start()
        for name in RESOURCE_ENV:
            os.environ.pop(name, None)
        self.temp = tempfile.TemporaryDirectory(prefix="psyche-qq-expression-")
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name) / "run"
        self.root.mkdir()
        self.paths = {
            "db": self.root / "db" / "psyche.sqlite3",
            "state": self.root / "state" / "psyche.json",
            "matrix": self.root / "matrix" / "hebbian.npy",
            "config": self.root / "config" / "psyche_config.json",
            "workspace": self.root / "workspace",
            "skills": self.root / "skills",
            "logs": self.root / "logs",
            "outbound": self.root / "outbound",
        }
        self.paths["config"].parent.mkdir(parents=True, exist_ok=True)
        self.paths["config"].write_text(json.dumps({
            "llm": {"run_mode": "openai", "openai_api_key": "fixture-key"},
            "dynamics": {"embedding_dim": 64, "enable_deliberation_worker": False},
        }), encoding="utf-8")
        self.registry = DeviceRegistry()
        self.device = QQDevice(QQDeviceConfig(
            bot_qq=BOT,
            allowed_users=[USER],
            is_mock=True,
            enable_human_bubbles=False,
        ))
        self.registry.register_device(self.device)
        self.api = assemble_isolated_api(
            self.root,
            instance_id="qq-explicit-expression-test",
            resource_paths={key: str(path) for key, path in self.paths.items()},
            device_registry=self.registry,
            auto_load=False,
        )
        self.api.orchestrator.meta_judge.should_trigger = lambda *args, **kwargs: False
        self.assertEqual(self.api.llm_config.run_mode.value, "openai")
        self.assertEqual(self.api.llm_config.openai_api_key, "fixture-key")
        self.addCleanup(self._close_runtime)
        self.addCleanup(self._env_patch.stop)

    def _close_runtime(self):
        self.api.close()

    @staticmethod
    def payload(message_id, content="请处理这条消息", user_id=USER):
        return {
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "self_id": BOT,
            "user_id": user_id,
            "message_id": message_id,
            "raw_message": content,
            "time": time.time(),
            "sender": {"user_id": user_id, "nickname": "fixture-user"},
        }

    def process_inbox_event(self, message_id, model_responses, content="请处理这条消息", user_id=USER):
        inbox = self.api.initialize_qq_inbox()
        accepted = inbox.accept(self.payload(message_id, content=content, user_id=user_id))
        self.assertEqual(accepted["status"], "accepted")
        with patch.object(self.api.orchestrator.ego, "_generate_openai", side_effect=model_responses):
            self.assertTrue(inbox.run_once())
        return accepted

    def process_direct_sdk_event(self, message_id, content):
        gateway = self.api.orchestrator.external_gateway
        with patch.object(self.api.orchestrator.ego, "_generate_openai",
                          return_value=model_final("我看到了这条消息。")) as model:
            result = gateway.handle_inbound_message(
                channel="qq", bot_account=BOT, sender_id=USER,
                platform_message_id=message_id, content=content,
                raw_data={"source": "direct-sdk-fixture"},
            )
        model.assert_called_once()
        self.assertEqual(result["status"], "kernel_step_persisted")
        self.assertFalse(result["automatic_reply"])
        db = self.api.orchestrator.db
        self.assertEqual(db.list_outbound_messages(channel="qq"), [])
        self.assertEqual(db.list_pending_expression_intents(limit=20, now_ts=time.time()), [])
        self.assertEqual(self.device.get_outbox_history(), [])
        return result

    def test_direct_sdk_ordinary_final_speech_is_not_an_automatic_reply(self):
        self.process_direct_sdk_event("sdk-ordinary", "请确认你看到了吗？")

    def test_direct_sdk_dnd_rule_is_persisted_without_automatic_confirmation(self):
        result = self.process_direct_sdk_event(
            "sdk-dnd-rule", "请每天晚上10点到早上8点不要打扰我",
        )
        self.assertIsNotNone(result["inbound_event_id"])
        with self.api.orchestrator.db._get_connection() as conn:
            rows = conn.execute(
                "SELECT kind,status FROM contact_rules WHERE status='active'",
            ).fetchall()
        self.assertTrue(rows, "the user's quiet-hours rule should still be stored")

    def test_direct_sdk_diagnostic_question_cannot_bypass_expression_gate(self):
        # Let the read-only paired-contact diagnostic recognize this fixture
        # request; explicit-expression gating must still route through the
        # normal decision path and never send its final speech automatically.
        self.device.config.is_mock = False
        self.process_direct_sdk_event("sdk-diagnostic", "我是谁")

    def test_final_speech_without_explicit_send_never_creates_or_dispatches_outbound(self):
        self.process_inbox_event(
            "expression-no-send",
            [model_final("我已理解这条消息。")],
            content="请告诉我你是否理解",
        )

        self.assertEqual(self.device.get_outbox_history(), [])
        self.assertEqual(self.api.orchestrator.db.list_outbound_messages(channel="qq"), [])
        self.assertEqual(
            self.api.orchestrator.db.list_pending_expression_intents(limit=20, now_ts=time.time()),
            [],
        )

    def test_explicit_send_is_persisted_then_dispatched_once_by_runtime(self):
        body = "这是一条明确授权的测试表达"
        self.process_inbox_event(
            "expression-explicit-send",
            [
                model_tool("qq.send_message", {"target": USER, "content": body}),
                model_final("表达意图已登记。"),
            ],
            content="请把测试表达发给我",
        )

        db = self.api.orchestrator.db
        dispatch_now = time.time()
        pending = db.list_pending_expression_intents(limit=20, now_ts=dispatch_now)
        self.assertEqual(len(pending), 1)
        intent = pending[0]
        self.assertEqual((intent.target, intent.content, intent.status), (USER, body, "pending"))
        self.assertEqual(db.list_outbound_messages(channel="qq"), [])
        self.assertEqual(self.device.get_outbox_history(), [])

        contact = db.get_contact(USER)
        self.assertIsNotNone(contact)
        contact.quiet_hours = []
        db.save_contact(contact)
        runtime = self.api.orchestrator.heartbeat.runtime
        with patch.object(self.device, "execute_action", wraps=self.device.execute_action) as dispatch:
            count = runtime._dispatch_pending_expression_intents(now_ts=dispatch_now)
            count_again = runtime._dispatch_pending_expression_intents(now_ts=dispatch_now + 1)

        self.assertEqual((count, count_again), (1, 0))
        dispatch.assert_called_once()
        self.assertEqual(len(self.device.get_outbox_history()), 1)
        sent = self.device.get_outbox_history()[0]
        self.assertEqual((sent["target"], sent["content"], sent["action_type"]),
                         (USER, body, "proactive_send"))
        self.assertEqual(db.get_expression_intent(intent.intent_id).status, "simulated")

    def test_explicit_send_to_non_current_contact_is_blocked_before_intent(self):
        self.process_inbox_event(
            "expression-wrong-audience",
            [model_tool("qq.send_message", {"target": OTHER, "content": "不可投递"})],
            content="只允许向当前联系人表达",
        )

        db = self.api.orchestrator.db
        self.assertEqual(db.list_pending_expression_intents(limit=20, now_ts=time.time()), [])
        self.assertEqual(db.list_outbound_messages(channel="qq"), [])
        self.assertEqual(self.device.get_outbox_history(), [])
        task = db.get_active_task("sess_qq_10000_20000")
        self.assertIsNotNone(task)
        self.assertIn("expression_audience_not_authorized", task.stop_reason or "")

    def test_signed_http_ack_and_runtime_status_ignore_held_orchestrator_lock(self):
        secret = "fixture-webhook-secret"
        old_account = os.environ.get("PSYCHE_QQ_ACCOUNT")
        old_secret = os.environ.get("PSYCHE_QQ_WEBHOOK_SECRET")
        os.environ["PSYCHE_QQ_ACCOUNT"] = BOT
        os.environ["PSYCHE_QQ_WEBHOOK_SECRET"] = secret
        handler = type("IsolatedPsycheRequestHandler", (PsycheRequestHandler,), {"agent_api": self.api})
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        httpd.daemon_threads = True
        serving = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        serving.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(serving.join, 3)
        self.addCleanup(httpd.shutdown)

        payload = self.payload("signed-ack-lock", content="锁持有期间应快速接收")
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        signature = "sha1=" + hmac.new(secret.encode(), raw, hashlib.sha1).hexdigest()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"

        try:
            with self.api.orchestrator._lock:
                started = time.perf_counter()
                request = urllib.request.Request(
                    base + "/api/qq/inbound", data=raw,
                    headers={"Content-Type": "application/json", "X-Signature": signature},
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=3.5) as response:
                    ack_status = response.status
                    ack = json.loads(response.read().decode("utf-8"))
                ack_elapsed = time.perf_counter() - started

                status_started = time.perf_counter()
                with urllib.request.urlopen(base + "/api/runtime/status", timeout=3.5) as response:
                    status_http = response.status
                    status_body = json.loads(response.read().decode("utf-8"))
                status_elapsed = time.perf_counter() - status_started
        finally:
            if old_account is None:
                os.environ.pop("PSYCHE_QQ_ACCOUNT", None)
            else:
                os.environ["PSYCHE_QQ_ACCOUNT"] = old_account
            if old_secret is None:
                os.environ.pop("PSYCHE_QQ_WEBHOOK_SECRET", None)
            else:
                os.environ["PSYCHE_QQ_WEBHOOK_SECRET"] = old_secret

        self.assertEqual(ack_status, 200)
        self.assertLess(ack_elapsed, 2.0, f"signed webhook ACK took {ack_elapsed:.3f}s")
        self.assertEqual(ack["status"], "accepted")
        self.assertTrue(ack["persisted"])
        self.assertEqual(status_http, 200)
        self.assertLess(status_elapsed, 3.0, f"runtime status took {status_elapsed:.3f}s")
        self.assertIn("run_mode", status_body)
        self.assertEqual(self.api.orchestrator.db.get_outbound_by_source_event(ack["inbound_event_id"]), None)


if __name__ == "__main__":
    unittest.main()
