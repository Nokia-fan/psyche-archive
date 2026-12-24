"""
tests/test_b1_tool_learning_comprehensive.py - B1 陌生工具自主学习验收测试集

验收清单 (PSYCHE_下一阶段实施交接_情境行动与工具学习.md §7):
  1. 变体 1 全流程自学习 (status / send / inbox):
     - 在受限终端中实际完成 查帮助 -> 探活 -> 发信 -> 接收端独立核验；
  2. 变体 2 独立全流程自学习 (ping / post / pull, 短参数风格):
     - 证明不是对单一固定命令硬编码成功；
  3. 注入错误参数或误导说明:
     - 记录系统如何从失败尝试中纠正；
  4. 预算保护 (shell=False, 最多 8 步, 5s 超时):
     - 严禁逃逸沙箱或使用任意 shell。
"""
import os
import unittest

from tests.situational_fixtures import TempPsyche
from psyche.tool_learner import ToolLearningEngine, RestrictedToolRunner

SCRIPT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools"))
COMM_V1_PATH = os.path.join(SCRIPT_DIR, "mock_comm_v1.py")
COMM_V2_PATH = os.path.join(SCRIPT_DIR, "mock_comm_v2.py")


class TestB1ToolLearningComprehensive(unittest.TestCase):

    def setUp(self):
        self.env = TempPsyche(self._testMethodName)

    def tearDown(self):
        self.env.cleanup()
        # 清理通讯工具测试留存文件
        for f in [".mock_comm_v1_store.json", ".mock_comm_v2_store.json"]:
            p = os.path.join(SCRIPT_DIR, f)
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

    # 1. 变体 1 全流程学习与双向收发核验
    def test_learn_variant_1(self):
        runner = RestrictedToolRunner(max_steps=8, step_timeout=5.0)
        engine = ToolLearningEngine(self.env.orch.db, runner=runner)

        res = engine.learn_tool(
            script_path=COMM_V1_PATH,
            test_accounts=("user_101", "user_102"),
            tool_name="comm_v1"
        )
        self.assertEqual(res["status"], "learned_and_verified")
        self.assertIsNotNone(res.get("verified_message_id"))
        self.assertLessEqual(res.get("steps_count", 0), 8)
        # 验证已保存持久化技能清单
        skill = engine.skill_store.get_skill(res["skill_id"])
        self.assertIsNotNone(skill)
        self.assertEqual(skill.status, "active")

    # 2. 变体 2 全流程独立学习 (不同子命令与参数)
    def test_learn_variant_2(self):
        runner = RestrictedToolRunner(max_steps=8, step_timeout=5.0)
        engine = ToolLearningEngine(self.env.orch.db, runner=runner)

        res = engine.learn_tool(
            script_path=COMM_V2_PATH,
            test_accounts=("node_alpha", "node_beta"),
            tool_name="comm_v2"
        )
        self.assertEqual(res["status"], "learned_and_verified")
        self.assertIsNotNone(res.get("verified_message_id"))
        skill = engine.skill_store.get_skill(res["skill_id"])
        self.assertIsNotNone(skill)
        self.assertEqual(skill.name, "comm_v2")

    # 3. 注入错误参数纠正
    def test_error_injection_and_recovery(self):
        runner = RestrictedToolRunner(max_steps=8, step_timeout=5.0)
        engine = ToolLearningEngine(self.env.orch.db, runner=runner)

        res = engine.learn_tool(
            script_path=COMM_V1_PATH,
            test_accounts=("user_101", "user_102"),
            tool_name="comm_v1",
            inject_error=True  # 注入一次错误参数
        )
        self.assertEqual(res["status"], "learned_and_verified")
        # 步数应该记录了失败尝试并自愈
        self.assertGreater(len(runner.history), 3)
        self.assertTrue(any(step.exit_code != 0 for step in runner.history), "应包含注入的错误步")


if __name__ == "__main__":
    unittest.main(verbosity=2)
