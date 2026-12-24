"""
tests/test_gap_reproduction_deliberation_zero_calls.py - 工单 0: 缺口复现与兼容性验证

复现目标:
1. 确认已有普通 Web 对话和模拟 QQ 私聊各可完成一次正常来回 (兼容性基线)
2. 经正常心跳产生沉思任务后，检查服务进程是否实际消费:
   - 现状: 任务停留在 deliberation_tasks 表中，status='running'，但没有工作器消费，模型/工具调用数 calls_count 均为 0
   - 预期: 服务拥有受控的后台工作器，能自动领取任务、执行单轮或多轮思考并推进落盘
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from orchestrator import Orchestrator
from api import PsycheAgentAPI
from devices.registry import DeviceRegistry
from devices.qq.device import QQDevice, QQDeviceConfig
from models.schemas import DeliberationTaskRecord


class TestGapReproductionDeliberationZeroCalls(unittest.TestCase):

    def setUp(self):
        self.ts = int(time.time() * 1000)
        self.state_file = f"tests/temp_test_gap_state_{self.ts}.json"
        self.db_file = f"tests/temp_test_gap_db_{self.ts}.db"

        # 隔离配置
        llm_cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn_params = DynamicHyperparams()

        # 注册模拟 QQ 设备
        registry = DeviceRegistry()
        qq_cfg = QQDeviceConfig(
            bot_qq="10000",
            allowed_users=["user_kuanrong"],
            is_mock=True
        )
        qq_dev = QQDevice(config=qq_cfg)
        registry.register_device(qq_dev)

        self.orch = Orchestrator(
            dyn_params=dyn_params,
            llm_config=llm_cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False,
            device_registry=registry
        )

        self.api = PsycheAgentAPI(self.orch)

    def tearDown(self):
        for f in [self.state_file, self.db_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    def test_01_web_and_qq_compatibility_roundtrip(self):
        """验证已有普通 Web 对话与模拟 QQ 私聊各自正常完成一次来回"""
        # 1. Web 对话来回
        web_res = self.api.chat("你好，我是 Web 端用户")
        self.assertIn("response", web_res)
        self.assertTrue(len(web_res.get("response", "")) > 0)
        web_session = self.orch.session_id

        # 2. 模拟 QQ 私聊来回
        qq_payload = {
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "message_id": 9001,
            "user_id": "user_kuanrong",
            "raw_message": "宽容在 QQ 上向你问好",
            "self_id": "10000",
            "time": int(time.time())
        }
        qq_res = self.api.handle_qq_inbound(qq_payload)
        self.assertEqual(qq_res.get("status"), "replied")
        qq_session = qq_res.get("session_id")
        self.assertNotEqual(qq_session, web_session, "QQ 与 Web 会话必须严格隔离")

        # 验证数据库中出站审计
        outbound = self.orch.db.list_outbound_messages(channel="qq", limit=5)
        self.assertTrue(len(outbound) >= 1)

    def test_02_gap_reproduction_deliberation_tasks_unconsumed(self):
        """
        复现当前缺口:
        心跳触发产生了沉思任务 (DeliberationTask)，
        在现有的周期巡检中，只执行了 tick_proactive_tasks()，
        导致任务在数据库中 calls_count 为 0，从未被消费。
        """
        # 1. 模拟静息条件或高联结驱力触发心跳登记沉思任务
        self.orch.id_engine.state.drives.eros_connection = 0.85
        monologue = self.orch.heartbeat.tick(force_trigger=True)

        # 查询数据库中的沉思任务
        tasks = self.orch.db.list_deliberation_tasks(status="running", limit=10)
        self.assertTrue(len(tasks) >= 1, "心跳应当成功登记了沉思任务")

        target_task = tasks[0]
        self.assertEqual(target_task.status, "running")
        # 现状确认: 初始调用数为 0
        self.assertEqual(target_task.budget.tool_calls_used, 0)
        self.assertEqual(target_task.version, 1)

        # 模拟现有的 server.py 后台心跳循环持续运行若干周期
        for _ in range(3):
            time.sleep(0.05)
            self.api.tick_proactive_tasks()

        # 重新从数据库读取该任务
        reloaded_task = self.orch.db.get_deliberation_task(target_task.task_id)
        self.assertIsNotNone(reloaded_task)

        # 【现场缺口复现断言】
        # 现状 (Current Gap): 任务没有后台工作器消费，tool_calls_used 依然为 0，版本依然为 1
        self.assertEqual(reloaded_task.budget.tool_calls_used, 0, "当前服务没有沉思工作器，调用数保持为0 (复现缺口)")
        self.assertEqual(reloaded_task.version, 1, "当前服务未对该任务做任何状态转移与版本递增")
        print(f"\n[GAP_CONFIRMED] Task {reloaded_task.task_id} remained unconsumed: tool_calls_used={reloaded_task.budget.tool_calls_used}, version={reloaded_task.version}")

    def test_03_gap_resolved_by_deliberation_worker(self):
        """
        验证工单 1 闭环解决缺口:
        启动后台 DeliberationWorker 后，心跳登记的沉思任务被自动抢占消费，
        tool_calls_used 从 0 变为 >= 1，version 递增落盘。
        """
        # 启动工作器
        worker = self.orch.deliberation_worker
        worker.start()

        # 触发心跳登记
        self.orch.id_engine.state.drives.eros_connection = 0.90
        self.orch.heartbeat.tick(force_trigger=True)

        # 等待后台工作器自动消费
        consumed_task = None
        for _ in range(30):
            time.sleep(0.1)
            tasks = self.orch.db.list_deliberation_tasks(limit=5)
            if tasks and tasks[0].budget.tool_calls_used >= 1:
                consumed_task = tasks[0]
                break

        worker.stop()

        self.assertIsNotNone(consumed_task, "后台工作器应当自动消费沉思任务")
        self.assertGreaterEqual(consumed_task.budget.tool_calls_used, 1, "调用数已从 0 推进到 >= 1")
        self.assertGreaterEqual(consumed_task.version, 2, "任务版本已递增并持久化提交")
        print(f"\n[GAP_RESOLVED] Task {consumed_task.task_id} successfully consumed: tool_calls_used={consumed_task.budget.tool_calls_used}, version={consumed_task.version}")


if __name__ == "__main__":
    unittest.main()
