"""
Concurrency regression test for P0 duplicate send bug (AV2-R01 / AV2-R02 / AV2-X04).
Verifies that when foreground direct reply and background runtime dispatcher race concurrently,
or when multiple worker threads attempt to dispatch the same expression intent / inbound event,
EXACTLY ONE external delivery side-effect occurs (HTTP send count == 1).
"""
import concurrent.futures
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from devices.contracts import DeviceActionRequest, DeviceActionStatus
from devices.qq.device import QQDevice, QQDeviceConfig
from devices.registry import DeviceRegistry
from models.schemas import ContactRecord, ExpressionIntent, OutboundMessageRecord
from psyche.continuous_runtime import ContinuousRuntime
from psyche.external_gateway import ExternalGatewayService
from psyche.persistence import PsycheDatabase


class MockGatewayHandler(BaseHTTPRequestHandler):
    send_calls = []
    lock = threading.Lock()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length)
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        with MockGatewayHandler.lock:
            MockGatewayHandler.send_calls.append((self.path, payload))
            msg_id = 900000 + len(MockGatewayHandler.send_calls)

        # Simulate small network latency (50ms) to maximize chance of race conditions
        time.sleep(0.05)

        resp = {"status": "ok", "retcode": 0, "data": {"message_id": msg_id}}
        body = json.dumps(resp).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class QQSendConcurrencyRaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        MockGatewayHandler.send_calls = []
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), MockGatewayHandler)
        cls.port = cls.server.server_address[1]
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        with MockGatewayHandler.lock:
            MockGatewayHandler.send_calls.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test_concurrency.db"
        self.db = PsycheDatabase(str(self.db_path))

        # Setup QQ Device pointing to loopback mock gateway
        cfg = QQDeviceConfig(
            bot_qq="1000000004",
            allowed_users=["1000000008"],
            onebot_http_url=f"http://127.0.0.1:{self.port}",
            is_mock=False,
            enable_human_bubbles=False
        )
        self.qq_device = QQDevice(cfg)
        self.registry = DeviceRegistry()
        self.registry.register_device(self.qq_device)

        # Contact record
        self.db.save_contact(ContactRecord(
            contact_id="1000000008",
            name="TestContact",
            allowed_channels=["qq"],
            quiet_hours=[]
        ))

        # Orchestrator mock
        self.orch = SimpleNamespace(
            db=self.db,
            device_registry=self.registry,
            decision_gate=SimpleNamespace(trace_store=SimpleNamespace(record_delivery=lambda *a, **k: None)),
            _lock=threading.RLock()
        )
        self.gw = ExternalGatewayService(self.orch)
        self.orch.external_gateway = self.gw
        self.runtime = ContinuousRuntime(self.orch)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_foreground_and_background_race_results_in_exactly_one_delivery(self):
        """
        Simulates the exact overnight failure:
        1. An ExpressionIntent is created for an inbound event.
        2. Foreground _finish_reply and background _dispatch_pending_expression_intents run concurrently.
        3. Assert that ONLY ONE HTTP request is sent to QQ gateway.
        """
        now = time.time()
        event_id = "ev_in_qq_race_1001"
        intent_id = "intent_step_race_1001"
        target_user = "1000000008"
        content = "在的，有什么想聊的？"

        # Create intent initially as pending
        intent = ExpressionIntent(
            intent_id=intent_id,
            cycle_id=f"inbound_{event_id}",
            source_event_id=event_id,
            tool_id="qq.send_message",
            operation="send_message",
            target=target_user,
            content=content,
            status="pending",
            created_at=now
        )
        self.db.save_expression_intent(intent)

        # Worker 1: Foreground _finish_reply
        def foreground_worker():
            return self.gw._finish_reply(
                channel="qq",
                sender_id=target_user,
                target_session_id=f"sess_qq_1000000004_{target_user}",
                event_id=event_id,
                platform_message_id="msg_race_1001",
                reply_speech=content,
                now=now,
                cancelled_follow_ups=0,
                intent_id=intent_id
            )

        # Worker 2: Background _dispatch_pending_expression_intents
        def background_worker():
            return self.runtime._dispatch_pending_expression_intents(now_ts=now + 0.01)

        # Run both simultaneously
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            # Submit 3 foreground attempts and 5 background attempts all racing for the same intent
            futures = [
                executor.submit(foreground_worker),
                executor.submit(background_worker),
                executor.submit(background_worker),
                executor.submit(foreground_worker),
                executor.submit(background_worker),
            ]
            results = [f.result() for f in futures]

        # Verify side effects
        with MockGatewayHandler.lock:
            call_count = len(MockGatewayHandler.send_calls)
            self.assertEqual(call_count, 1, f"Expected exactly 1 external send call, got {call_count}: {MockGatewayHandler.send_calls}")

        # Check DB status
        final_intent = self.db.get_expression_intent(intent_id)
        self.assertIn(final_intent.status, ("accepted", "delivered"))

        # Check outbound messages for this event
        outbounds = [m for m in self.db.list_outbound_messages(session_id=f"sess_qq_1000000004_{target_user}")
                     if m.source_event_id == event_id]
        delivered_outbounds = [m for m in outbounds if m.status in ("accepted", "delivered")]
        self.assertEqual(len(delivered_outbounds), 1, f"Expected exactly 1 delivered outbound message, got {len(delivered_outbounds)}")

    def test_same_source_event_second_reply_is_prevented(self):
        """
        Verify that even if two completely separate dispatch calls occur with different intent IDs
        but the SAME source_event_id, the second call is blocked by source_event deduplication.
        """
        now = time.time()
        event_id = "ev_in_qq_source_dedup_2001"
        target_user = "1000000008"

        res1 = self.gw._finish_reply(
            channel="qq",
            sender_id=target_user,
            target_session_id=f"sess_qq_1000000004_{target_user}",
            event_id=event_id,
            platform_message_id="msg_2001",
            reply_speech="第一次直接回复",
            now=now,
            cancelled_follow_ups=0
        )
        self.assertIn(res1["status"], ("replied", "sent_with_receipt"))

        # Second attempt with the SAME event_id
        res2 = self.gw._finish_reply(
            channel="qq",
            sender_id=target_user,
            target_session_id=f"sess_qq_1000000004_{target_user}",
            event_id=event_id,
            platform_message_id="msg_2001",
            reply_speech="第一次直接回复",
            now=now + 1.0,
            cancelled_follow_ups=0
        )
        self.assertEqual(res2["status"], "already_replied")

        # Total external calls should still be exactly 1
        with MockGatewayHandler.lock:
            self.assertEqual(len(MockGatewayHandler.send_calls), 1)


if __name__ == "__main__":
    unittest.main()
