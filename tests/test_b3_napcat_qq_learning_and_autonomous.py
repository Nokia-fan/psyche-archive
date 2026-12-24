"""B3 acceptance: independent local HTTP peers, normal ingress, and scheduled QQ use."""
import hmac
import json
import os
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.request import Request, urlopen

from devices.qq.device import QQDevice, QQDeviceConfig
from psyche.onebot_learner import LocalOneBotTransport, OneBotLearner
from tests.situational_fixtures import BOT, USER_A, TempPsyche, day_ts


# Deliberately use different endpoint names from the prewritten QQ adapter.
ONEBOT_DOC = """\
POST /check_connection: online status.
POST /deliver_direct: send private message with user_id and message; data.message_id.
POST /read_thread: private history, takes user_id.
Webhook pushes private messages.
"""
TEST_ENDPOINTS = ("/check_connection", "/deliver_direct", "/read_thread", "/get_status")


@contextmanager
def local_server(handler):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def gateway(account, inboxes, receipts, *, drop_delivery=False):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path in ("/check_connection", "/get_status"):
                data = {"online": True}
            elif self.path == "/deliver_direct":
                recipient = str(body["user_id"])
                mid = len(receipts) + 1
                msg = body["message"]
                item = {"message_id": mid, "sender": {"user_id": int(account)},
                        "raw_message": msg[0]["data"]["text"] if isinstance(msg, list) else msg}
                receipts.append((account, recipient, mid))
                if not drop_delivery:
                    inboxes[recipient].append(item)
                data = {"message_id": mid}
            elif self.path == "/read_thread":
                data = {"messages": [msg for msg in inboxes[account]
                                     if str(msg["sender"]["user_id"]) == str(body["user_id"])]}
            else:
                self.send_error(404)
                return
            response = json.dumps({"status": "ok", "data": data}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    with local_server(Handler) as origin:
        yield LocalOneBotTransport(origin, allowed_endpoints=TEST_ENDPOINTS)


class TestB3NapCatQQLearningAndAutonomous(unittest.TestCase):
    def setUp(self):
        self.env = TempPsyche(self._testMethodName)
        self.addCleanup(self.env.cleanup)
        self.inboxes = {BOT: [], USER_A: []}
        self.receipts = []

    def _configure_qq(self, transport):
        self.env.orch.device_registry.register(QQDevice(QQDeviceConfig(
            bot_qq=BOT, allowed_users=[USER_A], is_mock=False,
            onebot_http_url=transport.origin, enable_human_bubbles=False,
            learned_onebot_allowed_endpoints=TEST_ENDPOINTS,
        )))

    def _post_signed_callback(self, incoming):
        from api import PsycheAgentAPI
        from server import PsycheRequestHandler

        class Handler(PsycheRequestHandler):
            agent_api = PsycheAgentAPI(orchestrator=self.env.orch)

        event = {**incoming, "post_type": "message", "message_type": "private", "sub_type": "friend",
                 "self_id": int(BOT), "user_id": int(USER_A), "time": day_ts(12, 0)}
        data = json.dumps(event).encode("utf-8")
        secret = "local-test-only"
        signature = "sha1=" + hmac.new(secret.encode(), data, "sha1").hexdigest()
        with patch.dict(os.environ, PSYCHE_QQ_WEBHOOK_SECRET=secret, PSYCHE_QQ_ACCOUNT=BOT), local_server(Handler) as origin:
            request = Request(origin + "/api/qq/inbound", data=data,
                              headers={"X-Signature": signature, "Content-Type": "application/json"})
            with urlopen(request, timeout=5) as response:
                return json.load(response)

    def test_empty_docs_cannot_create_skill(self):
        learner = OneBotLearner(self.env.orch.db)
        with self.assertRaises(ValueError):
            learner.learn_from_documentation("")
        self.assertEqual(learner.skill_store.list_active_skills(), [])

    def test_prepare_command_uses_qq_read_only_and_saves_draft(self):
        from api import PsycheAgentAPI

        with gateway(BOT, self.inboxes, self.receipts) as bot:
            self._configure_qq(bot)
            self.env.orch.tools.prepare_qq_chat = self.env.gw.prepare_qq_chat
            api = PsycheAgentAPI(orchestrator=self.env.orch)
            result = api.chat("/qq 准备聊天")["tool_result"]["result"]
            self.assertEqual(result["status"], "ready")
            self.assertFalse(result["sent"])
            self.assertEqual(self.receipts, [])
            record = self.env.orch.db.get_action_audit(result["draft_id"])
            self.assertEqual((record.execution_status, record.target, record.content), ("drafted", USER_A, result["draft"]))

    def test_gateway_success_without_peer_receipt_cannot_activate(self):
        learner = OneBotLearner(self.env.orch.db)
        spec = learner.learn_from_documentation(ONEBOT_DOC)
        with gateway(BOT, self.inboxes, self.receipts, drop_delivery=True) as bot, gateway(
            USER_A, self.inboxes, self.receipts
        ) as peer:
            with self.assertRaisesRegex(ValueError, "independently observed"):
                learner.verify_and_activate(spec, bot=bot, peer=peer, bot_qq=BOT, peer_qq=USER_A)
        self.assertEqual(learner.skill_store.list_active_skills(), [])

    def test_restart_reuses_learned_endpoints_for_inbound_and_due_follow_up(self):
        learner = OneBotLearner(self.env.orch.db)
        spec = learner.learn_from_documentation(ONEBOT_DOC)
        with gateway(BOT, self.inboxes, self.receipts) as bot, gateway(USER_A, self.inboxes, self.receipts) as peer:
            skill = learner.verify_and_activate(spec, bot=bot, peer=peer, bot_qq=BOT, peer_qq=USER_A)
            self.assertEqual(set(skill.verification), {"inbound", "outbound"})
            self.env.restart()
            self._configure_qq(bot)

            # Exercise the same signed HTTP callback that NapCat uses.
            peer_ack = peer.call(spec.send_endpoint, {"user_id": int(BOT), "message": "在吗？"})
            incoming = self.inboxes[BOT][-1]
            reply = self._post_signed_callback(incoming)
            self.assertEqual(incoming["message_id"], peer_ack["data"]["message_id"])
            self.assertEqual(reply["platform_receipt"]["data"]["skill_id"], skill.skill_id)
            self.assertEqual(str(self.inboxes[USER_A][-1]["message_id"]), reply["platform_receipt"]["platform_id"])

            due = day_ts(14, 0)
            task = self.env.gw.schedule_follow_up(sender_id=USER_A, bot_account=BOT, due_time=due,
                                                   content="按约定汇报进度")
            reports = self.env.gw.tick_proactive_tasks(now_ts=due)
            self.assertEqual(len(reports), 1)
            self.assertEqual(reports[0].receipt.data["skill_id"], skill.skill_id)
            self.assertEqual(reports[0].task.trigger_id, task.trigger_id)
            self.assertIn("按约定汇报进度", self.inboxes[USER_A][-1]["raw_message"])

            dnd = self.env.inbound(USER_A, "今天 15:00 到 17:00 别主动找我", day_ts(14, 30), message_id=9001)
            self.assertEqual(dnd["contact_rule"]["status"], "rule_created")
            count = len(self.inboxes[USER_A])
            due = day_ts(16, 0)
            self.env.gw.schedule_follow_up(sender_id=USER_A, bot_account=BOT, due_time=due, content="不要发送")
            self.assertEqual(self.env.gw.tick_proactive_tasks(now_ts=due), [])
            self.assertEqual(len(self.inboxes[USER_A]), count)
            self.env.inbound(USER_A, "在吗？", due, message_id=9002)
            self.assertEqual(len(self.inboxes[USER_A]), count + 1)


if __name__ == "__main__":
    unittest.main()

