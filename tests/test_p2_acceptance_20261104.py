"""
tests/test_p2_acceptance_20261104.py
严格对应 PSYCHE_DESIGN_IMPLEMENTATION_2026-11-04.md 的 P2 验收标准:
1. 教会模拟 QQ 后，只有 Skill 能力增加；加入与特定对象的共同事件，在规则和冷却满足后自主把 QQ 列入候选；发信按队列、投递、收到反馈分开统计；
2. 注入明确正反馈并重启，同情境下用户没提 QQ 也更优先考虑 QQ，决策能追溯到对应事件；
3. 测试未知反馈、明确负反馈与重复 feedback_id 防重累积；
4. 测试明确规则优先于偏好：静默时段、撤回、冷却间隔、不同联系人隔离；
5. 测试渠道离线/投递失败：不记为被用户拒绝、进入冷却、触发内部自我排解，后台心跳无用户输入时也可独立触发。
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
from models.schemas import ContactRecord, RelationFeedbackEvent
from psyche.channel_adapters import MockQQAdapter

class TestP2Acceptance(unittest.TestCase):

    def setUp(self):
        self.ts = int(time.time() * 1000)
        self.state_file = f"tests/temp_test_p2_state_{self._testMethodName}_{self.ts}.json"
        self.db_file = f"tests/temp_test_p2_db_{self._testMethodName}_{self.ts}.db"

    def tearDown(self):
        for f in [self.state_file, self.state_file + ".tmp", self.db_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    def test_01_skill_vs_relation_candidate_and_stats(self):
        """1. 仅有模拟 QQ 能力时不会盲目发信；加入特定对象与共同事件后，规则和冷却满足时自主把 QQ 列入候选并统计"""
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn = DynamicHyperparams()
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        # 初始状态: 无联系人，即使驱力高也不会发信
        orch.id_engine.state.drives.eros_connection = 0.85
        eval_res1 = api.evaluate_outreach()
        self.assertEqual(eval_res1["action"], "wait")
        self.assertIn("无已绑定联系人", eval_res1.get("reason", ""))

        # 添加特定联系人 Alice，允许 QQ
        api.add_or_update_contact({
            "contact_id": "contact_alice_01",
            "name": "Alice",
            "allowed_channels": ["qq"],
            "quiet_hours": [],  # 无静默限制
            "cooldown_interval": 60.0
        })

        # 添加共同经历事件
        api.add_shared_event("contact_alice_01", "共同完成了复杂网络诊断与心智模型升级")

        # 再次评估: 规则满足，自主把 QQ 列入候选并出队发送
        eval_res2 = api.evaluate_outreach(current_time_str="14:00")
        self.assertEqual(eval_res2["action"], "outreach_delivered")
        self.assertEqual(eval_res2["contact_id"], "contact_alice_01")
        self.assertEqual(eval_res2["channel"], "qq")
        self.assertIsNotNone(eval_res2.get("delivery_id"))
        self.assertTrue(len(eval_res2.get("shared_events", [])) > 0)

        # 统计检查: 队列记录与投递记录可查
        attempts = api.list_outreach_attempts(contact_id="contact_alice_01")
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["status"], "delivered")

    def test_02_positive_feedback_and_preference_evolution_after_restart(self):
        """2. 注入明确正反馈并重启，同情境下更优先考虑 QQ，决策能追溯到对应事件"""
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn = DynamicHyperparams()
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        # 初始联系人 Bob，支持 qq 与 web_chat，初始偏好相同
        api.add_or_update_contact({
            "contact_id": "contact_bob_02",
            "name": "Bob",
            "allowed_channels": ["qq", "web_chat"],
            "channel_affinity": {"qq": 0.5, "web_chat": 0.5},
            "quiet_hours": [],
            "cooldown_interval": 0.0  # 为测试方便设为 0
        })

        # 注入针对 QQ 的明确正反馈
        fb_id = "fb_pos_unique_001"
        fb_res = api.apply_relation_feedback({
            "feedback_id": fb_id,
            "contact_id": "contact_bob_02",
            "channel": "qq",
            "context_tag": "idle_longing",
            "feedback_type": "positive",
            "feedback_text": "在 QQ 上收到你的消息很开心，回复很及时！"
        })
        self.assertEqual(fb_res["status"], "applied")
        self.assertGreater(fb_res["current_context_affinity"]["qq"], 0.70)

        # 模拟重启: 重新初始化实例连接相同数据库
        del api
        del orch
        orch_restarted = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api_restarted = PsycheAgentAPI(orch_restarted)

        # 重启后读取 Bob 的配置，检查偏好持久性
        bob_restarted = api_restarted.get_contact("contact_bob_02")
        self.assertIsNotNone(bob_restarted)
        self.assertGreater(bob_restarted["context_affinity"]["idle_longing"]["qq"], bob_restarted["context_affinity"]["idle_longing"].get("web_chat", 0.5))

        # 再次评估，在不提 QQ 的情况下，自主以更高得分选中 QQ
        orch_restarted.id_engine.state.drives.eros_connection = 0.75
        eval_res = api_restarted.evaluate_outreach(context_tag="idle_longing", current_time_str="15:00")
        self.assertEqual(eval_res["channel"], "qq")
        self.assertEqual(eval_res["action"], "outreach_delivered")

        # 检查反馈记录可回放追溯
        fbs = api_restarted.list_relation_feedbacks(contact_id="contact_bob_02")
        self.assertEqual(len(fbs), 1)
        self.assertEqual(fbs[0]["feedback_id"], fb_id)

    def test_03_negative_and_unknown_feedback_and_deduplication(self):
        """3. 测试未知反馈、明确负反馈与重复 feedback_id 防重累积"""
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn = DynamicHyperparams()
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        api.add_or_update_contact({
            "contact_id": "contact_charlie_03",
            "name": "Charlie",
            "allowed_channels": ["qq", "web_chat"],
            "channel_affinity": {"qq": 0.6, "web_chat": 0.6},
            "quiet_hours": [],
            "cooldown_interval": 0.0
        })

        # 1. 未知反馈: 保持偏好不污染
        fb_unknown = {
            "feedback_id": "fb_unk_001",
            "contact_id": "contact_charlie_03",
            "channel": "qq",
            "context_tag": "idle_longing",
            "feedback_type": "unknown",
            "feedback_text": "未读 / 未回复"
        }
        res_unk = api.apply_relation_feedback(fb_unknown)
        self.assertEqual(res_unk["status"], "applied")
        self.assertEqual(res_unk["current_channel_affinity"]["qq"], 0.6)

        # 2. 负反馈: 下调偏好
        fb_neg = {
            "feedback_id": "fb_neg_001",
            "contact_id": "contact_charlie_03",
            "channel": "qq",
            "context_tag": "idle_longing",
            "feedback_type": "negative",
            "feedback_text": "工作时段请不要在 QQ 打扰我"
        }
        res_neg = api.apply_relation_feedback(fb_neg)
        self.assertEqual(res_neg["status"], "applied")
        self.assertLess(res_neg["current_context_affinity"]["qq"], 0.35)

        # 3. 重复提交同一个 feedback_id: 必须防重拦截，防止偏好被刷
        res_neg_dup = api.apply_relation_feedback(fb_neg)
        self.assertEqual(res_neg_dup["status"], "duplicate_ignored")

    def test_04_rules_precede_preferences(self):
        """4. 测试明确规则优先于偏好：静默时段、撤回、冷却间隔、不同联系人隔离"""
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn = DynamicHyperparams()
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        now = time.time()
        # Contact David: 设定静默时段 23:00-08:00
        api.add_or_update_contact({
            "contact_id": "contact_david_04",
            "name": "David",
            "allowed_channels": ["qq"],
            "channel_affinity": {"qq": 0.99},  # 偏好极高
            "quiet_hours": ["23:00-08:00"],
            "cooldown_interval": 3600.0,
            "last_contacted_at": None,
            "revoked": False
        })

        orch.id_engine.state.drives.eros_connection = 0.90

        # 测试 A: 当前时刻在静默时段 02:30 -> 即使偏好 0.99 也必须严格阻断
        eval_quiet = api.evaluate_outreach(current_time_str="02:30", current_ts=now)
        self.assertTrue(eval_quiet.get("diverted_to_internal"))

        # 测试 B: 撤回状态 -> 即使非静默时段也彻底阻断
        david = api.get_contact("contact_david_04")
        david["revoked"] = True
        api.add_or_update_contact(david)
        eval_revoked = api.evaluate_outreach(current_time_str="14:00", current_ts=now)
        self.assertTrue(eval_revoked.get("diverted_to_internal"))

        # 测试 C: 冷却时间 -> 恢复 revoked=False，但注入最近联系时间
        david["revoked"] = False
        david["last_contacted_at"] = now - 600.0  # 10 分钟前联系过，冷却期 1 小时
        api.add_or_update_contact(david)
        eval_cooldown = api.evaluate_outreach(current_time_str="14:00", current_ts=now)
        self.assertTrue(eval_cooldown.get("diverted_to_internal"))

        # 测试 D: 联系人隔离: David 的冷却与静默不影响新联系人 Eve
        api.add_or_update_contact({
            "contact_id": "contact_eve_05",
            "name": "Eve",
            "allowed_channels": ["qq"],
            "quiet_hours": [],
            "cooldown_interval": 60.0
        })
        eval_eve = api.evaluate_outreach(current_time_str="14:00", current_ts=now)
        self.assertEqual(eval_eve["contact_id"], "contact_eve_05")
        self.assertEqual(eval_eve["action"], "outreach_delivered")

    def test_05_channel_offline_and_delivery_failure_internal_diversion(self):
        """5. 测试渠道离线/投递失败：不记为被拒绝、进入冷却、转内部自我排解，心跳无用户输入也可触发"""
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn = DynamicHyperparams()
        orch = Orchestrator(dyn_params=dyn, llm_config=cfg, state_file=self.state_file, db_file=self.db_file)
        api = PsycheAgentAPI(orch)

        api.add_or_update_contact({
            "contact_id": "contact_frank_06",
            "name": "Frank",
            "allowed_channels": ["qq"],
            "quiet_hours": [],
            "cooldown_interval": 3600.0
        })

        # 模拟 QQ 渠道故障 / 离线
        qq_adapter: MockQQAdapter = orch.relation_engine.get_adapter("qq")
        qq_adapter.is_available = False  # 离线

        orch.id_engine.state.drives.eros_connection = 0.88
        eval_fail = api.evaluate_outreach(current_time_str="16:00")

        # 检查: 转入内部排解，并明确记录原因
        self.assertEqual(eval_fail["action"], "outreach_failed_diverted")
        self.assertTrue(eval_fail.get("diverted_to_internal"))
        self.assertIn("离线", eval_fail.get("failure_reason", ""))

        # 检查: 联系人进入了冷却，避免重发刷屏
        frank = api.get_contact("contact_frank_06")
        self.assertIsNotNone(frank["last_contacted_at"])

        # 检查: 偏好未被惩罚（投递失败不视作被对方拒绝）
        self.assertEqual(frank["channel_affinity"]["qq"], 0.5)

        # 检查: 后台心跳 tick 触发独立事件
        qq_adapter.is_available = True
        qq_adapter.simulate_failure = False
        frank["last_contacted_at"] = None  # 冷却解除
        api.add_or_update_contact(frank)

        # 触发心跳 tick (无需前台用户新消息)
        orch.heartbeat.tick(force_trigger=True)
        # 检查 proactive_outbox 包含 relation_outreach
        self.assertTrue(any(item.get("type") == "relation_outreach" for item in orch.heartbeat.proactive_outbox))

if __name__ == "__main__":
    unittest.main()
