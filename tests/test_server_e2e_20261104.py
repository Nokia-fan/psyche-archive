"""
tests/test_server_e2e_20261104.py - Web 控制台 HTTP 路由端到端验收测试
验证新增的 P0 / P1 / P2 HTTP 路由在真实 HTTP 交互下的连通性与数据契约
"""
import os
import sys
import json
import hashlib
import hmac
import http.client
import time
import socket
import unittest
import threading
import tempfile
import urllib.request
import urllib.parse
from unittest.mock import patch
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from orchestrator import Orchestrator
from api import PsycheAgentAPI
from server import PsycheRequestHandler


def find_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class TestServerE2E(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.ts = int(time.time() * 1000)
        cls.temp = tempfile.TemporaryDirectory(prefix='psyche-http-e2e-')
        os.makedirs(os.path.join(cls.temp.name,'config'))
        with open(os.path.join(cls.temp.name,'config','psyche_config.json'),'w',encoding='utf-8') as config_file:
            json.dump({'llm':{'run_mode':'mock'},'dynamics':{'enable_continuous_cognition':False,'enable_deliberation_worker':False}},config_file)
        # Isolate every persistent resource, including matrix and lexicon.
        cls.api = PsycheAgentAPI(run_root=cls.temp.name,instance_id='http-e2e',auto_load=False)
        cls.state_file = cls.api.orchestrator.state_file
        cls.db_file = os.path.join(cls.temp.name,'db','psyche_history.db')
        cls.matrix_file = cls.api.orchestrator.matrix_file
        PsycheRequestHandler.agent_api = cls.api

        cls.port = find_free_port()
        cls.server = ThreadingHTTPServer(('127.0.0.1', cls.port), PsycheRequestHandler)
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.api.close()
        cls.temp.cleanup()
        for f in [cls.state_file, cls.state_file + ".tmp", cls.db_file, cls.matrix_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    def _http_get(self, path: str):
        url = f"{self.base_url}{path}"
        req = urllib.request.Request(url, headers={"User-Agent": "E2ETest"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = resp.read().decode("utf-8")
            return json.loads(data)

    def _http_post(self, path: str, payload: dict):
        url = f"{self.base_url}{path}"
        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data_bytes,
            headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "E2ETest"}
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = resp.read().decode("utf-8")
            return json.loads(data)

    def test_signed_qq_chunked_webhook(self):
        body = b'{"post_type":"meta_event","meta_event_type":"heartbeat"}'
        signature = "sha1=" + hmac.new(b"test-secret", body, hashlib.sha1).hexdigest()
        with patch.dict(os.environ, {"PSYCHE_QQ_WEBHOOK_SECRET": "test-secret"}):
            for supplied, expected in ((signature, 200), ("sha1=invalid", 403)):
                with self.subTest(status=expected):
                    conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                    try:
                        conn.request(
                            "POST", "/api/qq/inbound", body=(body[:12], body[12:]),
                            headers={"X-Signature": supplied, "Transfer-Encoding": "chunked"},
                            encode_chunked=True,
                        )
                        response = conn.getresponse()
                        self.assertEqual(response.status, expected)
                        if expected == 200:
                            self.assertEqual(json.load(response)["status"], "ignored")
                    finally:
                        conn.close()

    def test_01_p0_messages_and_round_details(self):
        """测试 P0 消息分页、单条消息查询与轮次快照"""
        # 1. 触发一轮对话
        chat_res = self._http_post("/api/chat", {"message": "Hello E2E Test on P0"})
        self.assertIn("speech", chat_res)

        # 2. 查询消息分页
        paged = self._http_get("/api/messages?page=1&page_size=10")
        self.assertGreaterEqual(paged["total"], 2)
        user_msg = next((m for m in paged["items"] if m["role"] == "user"), None)
        self.assertIsNotNone(user_msg)
        self.assertIn("Hello E2E Test", user_msg["content"])

        # 3. 按 ID 查询单条消息
        single = self._http_get(f"/api/message?message_id={user_msg['message_id']}")
        self.assertEqual(single["message_id"], user_msg["message_id"])
        self.assertEqual(single["content"], user_msg["content"])

        # 4. 查询轮次详情与三份快照
        rnd_info = self._http_get("/api/round/details")
        self.assertIn("state_before", rnd_info)
        self.assertIn("state_fast_pass", rnd_info)
        self.assertIn("state_after", rnd_info)
        self.assertIn("current_budget_config", rnd_info)
        self.assertTrue(rnd_info["is_mock"])

    def test_02_p1_tasks_endpoints(self):
        """测试 P1 任务列表与活动任务接口"""
        # 1. 获取活动任务
        active = self._http_get("/api/task/active")
        # 前一轮对话已收敛完成，活动任务可能为 None
        res = self._http_get("/api/tasks")
        self.assertIn("tasks", res)
        tasks = res["tasks"]
        self.assertIsInstance(tasks, list)
        self.assertGreaterEqual(len(tasks), 1)
        t0 = tasks[0]
        self.assertIn("task_id", t0)
        self.assertIn("budget", t0)

        # 2. 按 ID 查询任务
        t_detail = self._http_get(f"/api/task?task_id={t0['task_id']}")
        self.assertEqual(t_detail["task_id"], t0["task_id"])

    def test_03_p2_relation_endpoints(self):
        """测试 P2 联系人、偏好规则评估与触达/反馈查询"""
        # 1. 添加联系人
        contact_payload = {
            "contact_id": "contact_e2e_charlie",
            "name": "Charlie E2E",
            "allowed_channels": ["qq", "console"],
            "quiet_hours": [],
            "cooldown_interval": 300.0,
            "channel_affinity": {"qq": 0.8},
            "context_affinity": {"tech": {"qq": 0.9}}
        }
        add_res = self._http_post("/api/relation/contact", contact_payload)
        self.assertEqual(add_res["status"], "success")

        # 2. 获取联系人列表
        contacts_res = self._http_get("/api/relation/contacts")
        self.assertIn("contacts", contacts_res)
        contacts = contacts_res["contacts"]
        self.assertTrue(any(c["contact_id"] == "contact_e2e_charlie" for c in contacts))

        # 3. 评估触达通道 (GET) - 初始状态下联结驱力较低应返回 wait
        eval_res1 = self._http_get("/api/relation/evaluate?context_tag=tech")
        self.assertIn("action", eval_res1)
        self.assertEqual(eval_res1["action"], "wait")

        # 调高联结驱力后再次评估应产生主动触达
        self.api.orchestrator.id_engine.state.drives.eros_connection = 0.65
        eval_res2 = self._http_get("/api/relation/evaluate?context_tag=tech")
        self.assertIn("action", eval_res2)
        self.assertIn(eval_res2["action"], ("outreach", "outreach_delivered"))
        self.assertEqual(eval_res2["contact_id"], "contact_e2e_charlie")
        self.assertEqual(eval_res2["channel"], "qq")

        # 4. 查询触达历史与反馈
        attempts_res = self._http_get("/api/relation/attempts")
        self.assertIn("attempts", attempts_res)
        self.assertIsInstance(attempts_res["attempts"], list)

        feedbacks_res = self._http_get("/api/relation/feedbacks")
        self.assertIn("feedbacks", feedbacks_res)
        self.assertIsInstance(feedbacks_res["feedbacks"], list)


if __name__ == "__main__":
    unittest.main()
