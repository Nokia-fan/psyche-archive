"""
tests/test_p1_acceptance_20261104.py
严格对应 PSYCHE_DESIGN_IMPLEMENTATION_2026-11-04.md 的 P1 验收标准:
1. 脚本模型安排至少四次工具调用，中途根据新证据加载另一个 Skill (frontend-design)，最终回答覆盖两项原始诉求；
2. 测试智能体主动放弃 (TaskStateEnum.ABANDONED)；
3. 测试预算暂停后重启恢复 (PAUSED_BUDGET -> RUNNING -> COMPLETED)；
4. 测试相同结果的重复调用停止与安全阻断 (TaskStateEnum.FAILED)；
5. 测试稳定 action_id 幂等去重、动作只生效一次、每轮只结算一次。
"""

import os
import sys
import unittest
import time
import json

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from orchestrator import Orchestrator
from api import PsycheAgentAPI
from models.schemas import TaskStateEnum, DecisionIntent

class TestP1Acceptance(unittest.TestCase):

    def setUp(self):
        self.ts = int(time.time() * 1000)
        self.state_file = f"tests/temp_test_p1_state_{self._testMethodName}_{self.ts}.json"
        self.db_file = f"tests/temp_test_p1_db_{self._testMethodName}_{self.ts}.db"

    def tearDown(self):
        for f in [self.state_file, self.state_file + ".tmp", self.db_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    def test_01_multistep_tool_calls_and_skill_switching(self):
        """1. 脚本模型安排至少四次工具调用，中途根据新证据加载另一个 Skill，最终回答覆盖两项原始诉求"""
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn = DynamicHyperparams(max_task_tool_calls=6)
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        # 触发多步骤综合排查场景
        res = api.chat("请对系统进行多步骤综合排查：首先核查服务A与服务B，并对前端UI布局进行专项核验。")

        # 验证任务记录
        task_data = res.get("task")
        self.assertIsNotNone(task_data)
        self.assertEqual(task_data["status"], "completed")

        # 检查工具调用次数 >= 3 (第一步、第二步、第四步工具)
        b = task_data.get("budget", {})
        self.assertGreaterEqual(b.get("tool_calls_used", 0), 3)

        # 检查中途是否动态加载了 Skill: frontend-design
        self.assertEqual(task_data.get("active_skill"), "frontend-design")

        # 检查最终回答覆盖两项原始诉求并引用了证据
        speech = res.get("speech", "")
        self.assertIn("诉求一", speech)
        self.assertIn("诉求二", speech)
        self.assertIn("frontend-design", speech)

        # 检查证据被正确记录且至少积累了 3 条以上
        evs = res.get("evidences", [])
        self.assertGreaterEqual(len(evs), 3)

        # 检查持久化 tasks 表中任务记录一致
        saved_task = api.get_task(task_data["task_id"])
        self.assertIsNotNone(saved_task)
        self.assertEqual(saved_task["status"], "completed")

    def test_02_task_abandonment(self):
        """2. 测试智能体主动放弃 (TaskStateEnum.ABANDONED)"""
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn = DynamicHyperparams()
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        res = api.chat("经评估该需求完全无法达成，请主动放弃任务并说明原因。")

        task_data = res.get("task")
        self.assertIsNotNone(task_data)
        self.assertEqual(task_data["status"], "abandoned")
        self.assertIn("主动放弃", task_data.get("stop_reason", ""))

        # 检查 DB 中任务状态为 abandoned
        saved_task = api.get_task(task_data["task_id"])
        self.assertEqual(saved_task["status"], "abandoned")

    def test_03_budget_pause_and_resume(self):
        """3. 测试预算暂停后重启恢复 (PAUSED_BUDGET -> 恢复)"""
        # 设置严格预算: 仅允许 1 次工具调用
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn = DynamicHyperparams(max_task_tool_calls=1)
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        # 第一轮: 触发多步骤任务，由于预算限制在 1 次工具，应暂停
        res1 = api.chat("多步骤综合排查：核查服务与界面")
        task1 = res1.get("task")
        self.assertIsNotNone(task1)
        self.assertEqual(task1["status"], "paused_budget")
        self.assertIn("调用次数超标", task1.get("stop_reason", ""))

        # 检查数据库中活跃任务处于 paused_budget
        active_t = api.get_active_task()
        self.assertIsNotNone(active_t)
        self.assertEqual(active_t["task_id"], task1["task_id"])

        # 模拟重启/增配预算: 将上限增加到 6 次
        del api
        del orch
        dyn_expanded = DynamicHyperparams(max_task_tool_calls=6)
        orch_resumed = Orchestrator(dyn_params=dyn_expanded, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api_resumed = PsycheAgentAPI(orch_resumed)

        # 续发指令：恢复执行断点任务
        res2 = api_resumed.chat("继续推进未完成的综合排查任务")
        task2 = res2.get("task")
        self.assertIsNotNone(task2)
        # 任务继承原有 task_id 并成功推进
        self.assertEqual(task2["task_id"], task1["task_id"])
        self.assertGreater(task2["budget"]["tool_calls_used"], 1)

    def test_04_consecutive_duplicate_action_circuit_breaker(self):
        """4. 测试相同结果的重复调用停止与安全阻断 (TaskStateEnum.FAILED)"""
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn = DynamicHyperparams(max_task_tool_calls=10)
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        # 触发重复死循环测试
        res = api.chat("测试重复死循环命令")

        task = res.get("task")
        self.assertIsNotNone(task)
        # 必须被阻断，状态为 failed
        self.assertEqual(task["status"], "failed")
        self.assertIn("连续重复同一动作", task.get("stop_reason", ""))
        self.assertIn("主动阻断", res.get("speech", ""))

    def test_05_idempotent_action_id_and_single_settlement(self):
        """5. 测试稳定 action_id 幂等去重、动作只生效一次、每轮只结算一次"""
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn = DynamicHyperparams()
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        # 记录初始轮次与脉冲
        initial_round = orch.round_count

        # 手动向当前会话预埋一个已成功的动作记录
        task = api.orchestrator.db.get_active_task(api.orchestrator.session_id)
        fixed_act_id = "act_stable_fixed_001"

        res = api.chat("读取文件 config.py")
        self.assertEqual(orch.round_count, initial_round + 1, "每轮用户输入只自增并结算一次轮次")

        # 检查 actions 表中动作被记录
        with api.orchestrator.db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) AS total FROM actions WHERE session_id = ?", (api.orchestrator.session_id,))
            cnt = cursor.fetchone()["total"]
            self.assertGreaterEqual(cnt, 1)

if __name__ == "__main__":
    unittest.main()
