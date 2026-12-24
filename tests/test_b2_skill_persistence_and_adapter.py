"""
tests/test_b2_skill_persistence_and_adapter.py - B2 技能持久化复用与通用适配器验收

验收清单 (PSYCHE_下一阶段实施交接_情境行动与工具学习.md §8):
  1. 结构化技能清单与游标恢复 (从 SQLite 加载已学技能与最后游标)
  2. 通用适配器驱动测试工具双向交互 (正常收发并更新游标)
  3. 严格通过 A1 联系规则 (勿扰期间阻断主动发送，但允许直接回复)
  4. 重启后复用持久化技能，游标不倒退、消息不重复处理
  5. 技能撤销/禁用后无法继续收发
"""
import os
import unittest

from tests.situational_fixtures import TempPsyche, day_ts
from psyche.tool_learner import ToolLearningEngine, GenericToolAdapter, RestrictedToolRunner, SkillStore
from psyche.contact_policy import ContactRule, KIND_ONCE

SCRIPT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools"))
COMM_V1_PATH = os.path.join(SCRIPT_DIR, "mock_comm_v1.py")


class TestB2SkillPersistenceAndAdapter(unittest.TestCase):

    def setUp(self):
        self.env = TempPsyche(self._testMethodName)
        # 先让系统学出技能并持久化
        runner = RestrictedToolRunner()
        engine = ToolLearningEngine(self.env.orch.db, runner=runner)
        res = engine.learn_tool(COMM_V1_PATH, ("user_101", "user_102"), tool_name="v1_test_adapter")
        self.assertEqual(res["status"], "learned_and_verified")
        self.skill_id = res["skill_id"]

    def tearDown(self):
        self.env.cleanup()
        for f in [".mock_comm_v1_store.json"]:
            p = os.path.join(SCRIPT_DIR, f)
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

    # 1. 通用适配器正常收发并推进游标
    def test_adapter_send_and_pull_advances_cursor(self):
        store = SkillStore(self.env.orch.db)
        manifest = store.get_skill(self.skill_id)
        adapter = GenericToolAdapter(self.env.orch.db, manifest)

        # 发送一条消息
        send_res = adapter.send_message(
            sender="user_101", recipient="user_102", text="你好，这是测试报文1",
            is_proactive=False, now_ts=day_ts(12, 0)
        )
        self.assertTrue(send_res["delivered"])
        mid1 = send_res["message_id"]

        # 从 user_102 处拉取收信 (包含学习阶段验证报文与本次报文)
        inbox = adapter.pull_messages("user_102")
        self.assertGreaterEqual(len(inbox), 1)
        self.assertEqual(inbox[-1]["id"], mid1)

        # 验证游标已前进到 mid1
        cursor = store.get_cursor(self.skill_id, "user_102")
        self.assertEqual(cursor, mid1)

        # 再次拉取：因游标存在，不重复收取
        inbox2 = adapter.pull_messages("user_102")
        self.assertEqual(len(inbox2), 0, "使用游标拉取不应重复收取旧消息")

    # 2. 严格遵循 A1 联系规则 (主动发送遇勿扰拦截，直接回复放行)
    def test_adapter_complies_with_a1_dnd(self):
        store = SkillStore(self.env.orch.db)
        manifest = store.get_skill(self.skill_id)
        adapter = GenericToolAdapter(self.env.orch.db, manifest)

        # 为 recipient=user_102 注入 14:00-16:00 勿扰规则
        rule = ContactRule(
            rule_id="cr_adapter_dnd_1",
            owner_key="v1_test_adapter:user_101:user_102",
            kind=KIND_ONCE,
            timezone="Asia/Ulaanbaatar",
            start_utc=day_ts(14, 0),
            end_utc=day_ts(16, 0),
            status="active"
        )
        from psyche.contact_policy import get_contact_policy
        get_contact_policy(self.env.orch.db).store.insert_rule(rule)

        # 15:00 主动联系 (is_proactive=True) -> 拦截！
        pro_res = adapter.send_message(
            sender="user_101", recipient="user_102", text="主动联络消息",
            is_proactive=True, now_ts=day_ts(15, 0)
        )
        self.assertFalse(pro_res["delivered"], "勿扰期间主动联系必须拦截")
        self.assertEqual(pro_res["status"], "blocked_by_contact_rule")

        # 15:00 直接回复 (is_proactive=False) -> 放行！
        rep_res = adapter.send_message(
            sender="user_101", recipient="user_102", text="直接回复消息",
            is_proactive=False, now_ts=day_ts(15, 0)
        )
        self.assertTrue(rep_res["delivered"], "勿扰期间直接回复允许放行")

    # 3. 进程重启后继续从游标恢复
    def test_survives_restart_and_resumes_cursor(self):
        store = SkillStore(self.env.orch.db)
        manifest = store.get_skill(self.skill_id)
        adapter = GenericToolAdapter(self.env.orch.db, manifest)

        # 先发一条
        adapter.send_message("user_101", "user_102", "消息A", is_proactive=False, now_ts=day_ts(12, 0))
        adapter.pull_messages("user_102")
        c1 = store.get_cursor(self.skill_id, "user_102")
        self.assertIsNotNone(c1)

        # 模拟重启
        self.env.restart()
        store_new = SkillStore(self.env.orch.db)
        manifest_new = store_new.get_skill(self.skill_id)
        self.assertIsNotNone(manifest_new, "重启后持久化技能清单必须完好保留")
        adapter_new = GenericToolAdapter(self.env.orch.db, manifest_new)

        # 重启后读取游标
        c_restored = store_new.get_cursor(self.skill_id, "user_102")
        self.assertEqual(c_restored, c1, "重启后游标应恢复")

        # 再发一条新消息 B
        res_b = adapter_new.send_message("user_101", "user_102", "消息B", is_proactive=False, now_ts=day_ts(12, 10))
        # 此时拉取只收到新消息 B
        inbox = adapter_new.pull_messages("user_102")
        self.assertEqual(len(inbox), 1)
        self.assertEqual(inbox[0]["id"], res_b["message_id"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
