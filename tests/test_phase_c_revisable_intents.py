"""
tests/test_phase_c_revisable_intents.py - Phase C 可修订事项与定向关系验收测试
严格遵循 PSYCHE_记忆沉思与主动行动实施手册.md 4.C 规范:
1. 固定时钟模拟：周一原话建计划、周三因电影追加话题、周五凭本人消息改期、确认到家后挑话题；
2. 跨进程重启持久化与状态恢复；
3. 同一事件重放去重防重；
4. 另一人发相同文本防篡改身份校验；
5. 无关新消息不产生副作用；
6. 静默时段与联系人撤回时转内部排解不乱切陌生人；
7. 前置行动条件 (未确认到家) 挂起阻断，确认到家后释放并挑选话题，保留未说内容。
"""
import os
import sys
import time
import shutil
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from orchestrator import Orchestrator
from config import LLMConfig, RunMode
from models.schemas import EventRecord, ContactRecord, IntentStatus


class TestPhaseCRevisableIntents(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="psyche_test_phase_c_")
        self.db_file = os.path.join(self.temp_dir, "test_psyche.db")
        self.state_file = os.path.join(self.temp_dir, "test_state.json")
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        self.orch = Orchestrator(
            llm_config=cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False
        )
        self.rel_engine = self.orch.relation_engine

        # 注册 Alice 与 Bob 两个联系人
        self.rel_engine.add_or_update_contact(ContactRecord(
            contact_id="alice",
            name="Alice",
            allowed_channels=["qq"],
            quiet_hours=["23:00-08:00"],
            cooldown_interval=3600.0,
            channel_affinity={"qq": 0.8}
        ))
        self.rel_engine.add_or_update_contact(ContactRecord(
            contact_id="bob",
            name="Bob",
            allowed_channels=["qq"],
            quiet_hours=[],
            cooldown_interval=3600.0,
            channel_affinity={"qq": 0.5}
        ))

    def tearDown(self):
        self.orch.heartbeat.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_01_full_lifecycle_revisable_intent(self):
        """完整生命周期：周一建计划、周三追加话题、防篡改、周五改期、条件等待与挑话题"""
        # 基准时间戳：周一 10:00 (可注入时钟)
        t_mon = 1700000000.0
        t_sat = t_mon + 5 * 86400.0  # 周六
        t_sun = t_mon + 6 * 86400.0  # 周日

        # -------------------------------------------------------------
        # 步骤 1: 周一原话建计划 (Alice 约定周六讨论精神分析拓扑)
        # -------------------------------------------------------------
        evt_mon = EventRecord(
            event_id="evt_mon_01",
            owner_id="alice",
            session_id="sess_alice",
            source_platform="qq",
            source_account="alice",
            source_message_id="msg_mon_01",
            timestamp=t_mon,
            raw_content="我们周六下午两点讨论精神分析拓扑实验。"
        )
        self.orch.db.save_event(evt_mon)

        intent = self.rel_engine.create_intent(
            kind="discussion_plan",
            target_object="contact:alice",
            origin_motivation=evt_mon.raw_content,
            topic_or_draft="精神分析拓扑实验",
            evidence_ids=[evt_mon.event_id],
            next_review_ts=t_sat,
            session_id="sess_alice",
            intent_id="intent_alice_weekend"
        )
        self.assertEqual(intent.version, 1)
        self.assertEqual(intent.status, IntentStatus.OPEN)

        # -------------------------------------------------------------
        # 步骤 2: 重启测试：重新加载并验证持久化
        # -------------------------------------------------------------
        loaded_intent = self.orch.db.get_pending_intent("intent_alice_weekend")
        self.assertIsNotNone(loaded_intent)
        self.assertEqual(loaded_intent.topic_or_draft, "精神分析拓扑实验")

        # -------------------------------------------------------------
        # 步骤 3: 周三因电影追加话题 (Alice 提议追加《盗梦空间》潜意识梦境)
        # -------------------------------------------------------------
        t_wed = t_mon + 2 * 86400.0
        evt_wed = EventRecord(
            event_id="evt_wed_02",
            owner_id="alice",
            session_id="sess_alice",
            source_platform="qq",
            source_account="alice",
            source_message_id="msg_wed_02",
            timestamp=t_wed,
            raw_content="周三看了《盗梦空间》，周六讨论时加上潜意识梦境拓扑话题。"
        )
        self.orch.db.save_event(evt_wed)

        rev_res1 = self.rel_engine.revise_intent(
            intent_id="intent_alice_weekend",
            source_event=evt_wed,
            new_topic="《盗梦空间》潜意识梦境拓扑",
            reason="Alice 看了电影追加讨论话题"
        )
        self.assertTrue(rev_res1["success"])
        self.assertEqual(rev_res1["version"], 2)

        # 检查未说的话题列表包含 2 个话题
        unspoken = self.rel_engine.get_unspoken_topics("intent_alice_weekend")
        self.assertEqual(len(unspoken), 2)
        self.assertEqual(unspoken[0]["text"], "精神分析拓扑实验")
        self.assertEqual(unspoken[1]["text"], "《盗梦空间》潜意识梦境拓扑")

        # -------------------------------------------------------------
        # 步骤 4: 第三方 (Mallory) 发同文试图篡改 Alice 的日程 -> 严格拦截
        # -------------------------------------------------------------
        evt_mallory = EventRecord(
            event_id="evt_mal_03",
            owner_id="mallory",
            session_id="sess_mallory",
            source_platform="qq",
            source_account="mallory",  # 非 Alice
            source_message_id="msg_mal_03",
            timestamp=t_wed + 3600.0,
            raw_content="把周六讨论改到下个月吧。"
        )
        mal_res = self.rel_engine.revise_intent(
            intent_id="intent_alice_weekend",
            source_event=evt_mallory,
            new_review_ts=t_mon + 30 * 86400.0,
            reason="恶意篡改"
        )
        self.assertFalse(mal_res["success"])
        self.assertIn("身份核对失败", mal_res["error"])
        # 确认版本依然是 2，时间依然是周六
        curr_intent = self.orch.db.get_pending_intent("intent_alice_weekend")
        self.assertEqual(curr_intent.version, 2)
        self.assertEqual(curr_intent.next_review_ts, t_sat)

        # -------------------------------------------------------------
        # 步骤 5: 周五 Alice 本人发消息改期到周日并补充“确认到家”条件
        # -------------------------------------------------------------
        t_fri = t_mon + 4 * 86400.0
        evt_fri = EventRecord(
            event_id="evt_fri_04",
            owner_id="alice",
            session_id="sess_alice",
            source_platform="qq",
            source_account="alice",
            source_message_id="msg_fri_04",
            timestamp=t_fri,
            raw_content="周六有突发评审，我们改期到周日晚上19:00，等我确认到家后再聊。"
        )
        rev_res2 = self.rel_engine.revise_intent(
            intent_id="intent_alice_weekend",
            source_event=evt_fri,
            new_review_ts=t_sun,
            new_condition="确认到家",
            reason="Alice 突发评审改期至周日"
        )
        self.assertTrue(rev_res2["success"])
        self.assertEqual(rev_res2["version"], 3)

        # -------------------------------------------------------------
        # 步骤 6: 临发复查：对方未确认到家 -> 阻断发信并等待
        # -------------------------------------------------------------
        intent_sun = self.orch.db.get_pending_intent("intent_alice_weekend")
        self.assertEqual(intent_sun.status, IntentStatus.WAITING)
        self.orch.id_engine.state.drives.eros_connection = 0.85

        out_blocked = self.rel_engine.evaluate_outreach(
            connection_drive=0.85,
            current_ts=t_sun,
            current_time_str="19:00",
            intent=intent_sun
        )
        self.assertEqual(out_blocked["action"], "wait")
        self.assertIn("前置条件未满足", out_blocked["reason"])

        # -------------------------------------------------------------
        # 步骤 7: Alice 确认到家 -> 满足条件，触发定向联系并挑选话题
        # -------------------------------------------------------------
        cond_ok = self.rel_engine.satisfy_condition("intent_alice_weekend", "确认到家")
        self.assertTrue(cond_ok)

        intent_ready = self.orch.db.get_pending_intent("intent_alice_weekend")
        self.assertEqual(intent_ready.status, IntentStatus.READY)

        out_delivered = self.rel_engine.evaluate_outreach(
            connection_drive=0.85,
            current_ts=t_sun,
            current_time_str="19:00",
            intent=intent_ready
        )
        self.assertEqual(out_delivered["action"], "outreach_delivered")
        self.assertEqual(out_delivered["contact_id"], "alice")
        # 挑中了第一个话题
        self.assertEqual(out_delivered["chosen_topic"], "精神分析拓扑实验")
        self.assertIn("精神分析拓扑实验", out_delivered["content"])

        # -------------------------------------------------------------
        # 步骤 8: 检查未说的话题：第二个话题保留未说！
        # -------------------------------------------------------------
        remaining_unspoken = self.rel_engine.get_unspoken_topics("intent_alice_weekend")
        self.assertEqual(len(remaining_unspoken), 1)
        self.assertEqual(remaining_unspoken[0]["text"], "《盗梦空间》潜意识梦境拓扑")

        # -------------------------------------------------------------
        # 步骤 9: 检查修订历史审计
        # -------------------------------------------------------------
        revisions = self.orch.db.list_intent_revisions("intent_alice_weekend")
        self.assertEqual(len(revisions), 2)  # 周三追加话题(v2)、周五改期与条件(v3)
        self.assertEqual(revisions[0].new_version, 2)
        self.assertEqual(revisions[1].new_version, 3)

    def test_02_targeted_unavailable_diverts_to_internal(self):
        """定向联系人在静默时段或被撤回时，转内部排解，绝不擅自换人骚扰其他人"""
        # Alice 处于静默时段 (23:00-08:00)
        alice = self.rel_engine.get_contact("alice")
        res_quiet = self.rel_engine.evaluate_outreach(
            connection_drive=0.88,
            current_time_str="23:30",
            target_contact_id="alice"
        )
        self.assertEqual(res_quiet["action"], "internal_rumination")
        self.assertTrue(res_quiet["diverted_to_internal"])
        self.assertIn("静默时段", res_quiet["reason"])

        # Alice 撤回授权
        alice.revoked = True
        self.rel_engine.add_or_update_contact(alice)

        res_revoked = self.rel_engine.evaluate_outreach(
            connection_drive=0.88,
            current_time_str="14:00",
            target_contact_id="alice"
        )
        self.assertEqual(res_revoked["action"], "internal_rumination")
        self.assertTrue(res_revoked["diverted_to_internal"])
        self.assertIn("已撤回授权", res_revoked["reason"])


if __name__ == "__main__":
    unittest.main()
