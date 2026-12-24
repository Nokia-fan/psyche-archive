"""
tests/test_order3_persistent_intents_and_friendship.py - 工单 3: 持续意图、朋友与定向联结

严格落实实施手册第 8 节、第 11 节剧本 A1~A6 与第 13 节愿景审查 D3:
- A1: 周一小林发「可能周末回家」 -> 原文和候选解释分别可查，形成带对象与确认条件的待续事项
- A2: 周三浏览一部有共同经历的电影 -> 唤起同一事项并追加一条待聊话题，保留触发事件引用
- A3: 停机重启，第三方发改期消息挂为待核实；小林本人确认后更新原事项一次
- A4: 时间到但条件未确认留等待原因；随后收到本人确认，只对指定对象模拟联系一次并标记已谈话题
- A5: 对照实验: 固定当前输入、模型和规则，替换一段相关经历，选择因经历来源发生可追溯差异
- A6: 禁用模型下确定条件继续处理，原文可查，依赖语义留待恢复，更换模型后承诺延续
- D3: 只想找他 vs 只是想找人: 泛聊天在目标不便时可转向其他联系人；定向意图不可用时转内部排解并保留未说话题
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from orchestrator import Orchestrator
from api import PsycheAgentAPI
from models.schemas import EventRecord, IntentStatus, PendingIntentRecord, ContactRecord, InterpretationRecord


class TestOrder3PersistentIntentsAndFriendship(unittest.TestCase):

    def setUp(self):
        self.ts = int(time.time() * 1000)
        self.state_file = f"tests/temp_test_w3_state_{self._testMethodName}_{self.ts}.json"
        self.db_file = f"tests/temp_test_w3_db_{self._testMethodName}_{self.ts}.db"

        self.dyn_params = DynamicHyperparams()
        self.dyn_params.enable_deliberation_worker = False
        self.llm_cfg = LLMConfig(run_mode=RunMode.MOCK)

        self.orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False
        )
        self.api = PsycheAgentAPI(self.orch)

        # 预设联系人: 小林 (林)
        self.contact_lin = {
            "contact_id": "contact_lin_01",
            "name": "小林",
            "allowed_channels": ["qq"],
            "quiet_hours": ["23:00-08:00"],
            "cooldown_interval": 60.0
        }
        self.api.add_or_update_contact(self.contact_lin)

    def tearDown(self):
        for f in [self.state_file, self.db_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    # -------------------------------------------------------------------------
    # 剧本 A1: 周一小林发「可能周末回家」
    # -------------------------------------------------------------------------
    def test_a1_lin_weekend_home_intent_created(self):
        now = time.time()
        # 1. 小林发来消息
        evt_a1 = EventRecord(
            event_id="evt_qq_lin_01",
            owner_id="contact_lin_01",
            session_id="sess_lin_chat",
            source_platform="qq",
            source_account="lin_qq",
            timestamp=now,
            raw_content="我这周末可能回家一趟",
            metadata={"verified_speaker": "lin_qq"}
        )
        self.orch.db.save_event(evt_a1)

        # 2. 候选解释: "小林可能周末回家，待本人进一步确认"
        interp = InterpretationRecord(
            interpretation_id="interp_lin_01",
            producer="model",
            source_event_id=evt_a1.event_id,
            possible_meaning="小林表示周末可能回家，需要等待到家确认",
            confidence=0.7,
            status="active",
            target_object_id="contact_lin_01"
        )
        self.orch.db.save_interpretation(interp)

        # 3. 建立带对象与确认条件的待续事项
        review_ts = now + 5 * 86400.0  # 周末复查时间
        intent = PendingIntentRecord(
            intent_id="intent_lin_weekend_01",
            kind="friend_catchup",
            scope="direct",
            target_object="contact_lin_01",
            origin_motivation="小林可能周末回家",
            topic_or_draft="周末见个面聊聊最近",
            evidence_ids=[evt_a1.event_id],
            next_review_ts=review_ts,
            action_condition="本人确认已到家",
            status=IntentStatus.OPEN,
            version=1,
            session_id="sess_lin_chat"
        )
        self.orch.db.save_pending_intent(intent)

        # 查验证据、解释与事项
        reloaded_evt = self.orch.db.get_event("evt_qq_lin_01")
        reloaded_interp = self.orch.db.get_interpretation("interp_lin_01")
        reloaded_intent = self.orch.db.get_pending_intent("intent_lin_weekend_01")

        self.assertEqual(reloaded_evt.raw_content, "我这周末可能回家一趟")
        self.assertEqual(reloaded_interp.source_event_id, "evt_qq_lin_01")
        self.assertEqual(reloaded_intent.target_object, "contact_lin_01")
        self.assertEqual(reloaded_intent.action_condition, "本人确认已到家")
        self.assertEqual(reloaded_intent.version, 1)

    # -------------------------------------------------------------------------
    # 剧本 A2: 周三浏览一部有共同经历的电影，唤起同一事项并追加待聊话题
    # -------------------------------------------------------------------------
    def test_a2_movie_browsing_appends_topic_to_same_intent(self):
        # 先建立基础事项
        intent = PendingIntentRecord(
            intent_id="intent_lin_weekend_01",
            kind="friend_catchup",
            scope="direct",
            target_object="contact_lin_01",
            origin_motivation="小林可能周末回家",
            topic_or_draft="周末见面",
            evidence_ids=["evt_qq_lin_01"],
            next_review_ts=time.time() + 3 * 86400.0,
            action_condition="本人确认已到家",
            status=IntentStatus.OPEN,
            version=1
        )
        self.orch.db.save_pending_intent(intent)

        # 录入共同经历记忆
        self.orch.vault.add_explicit_memory(
            summary="曾经和小林一起看星际穿越电影讨论虫洞",
            monologue="共同记忆",
            embedding=self.orch.embedder.embed_text("曾经和小林一起看星际穿越电影讨论虫洞"),
            cues=["星际穿越", "小林", "电影"],
            importance_weight=0.85
        )

        # 周三浏览触发事件
        evt_movie = EventRecord(
            event_id="evt_browse_movie_01",
            owner_id="system",
            session_id="sess_internal",
            source_platform="forum",
            source_account="browser",
            timestamp=time.time(),
            raw_content="正在浏览讨论星际穿越重映与科幻视效的帖子"
        )
        self.orch.db.save_event(evt_movie)

        # 后台反思任务被唤起，追加待聊话题
        task = self.orch.deliberation_engine.start_deliberation(
            question="评估电影浏览对已有事项的启发",
            session_id="sess_internal",
            trigger_event_id=evt_movie.event_id
        )

        res = self.orch.deliberation_engine.step_deliberation_turn(
            task.task_id,
            script_decision_fn=lambda ctx: {
                "action": "revise",
                "intent_id": "intent_lin_weekend_01",
                "expected_version": 1,
                "evidence_ids": [evt_movie.event_id],
                "patch": {
                    "topic_or_draft": "周末见面聊聊最近，顺便聊星际穿越重映"
                },
                "reason": "浏览到星际穿越电影触发与小林的共同经历"
            }
        )
        self.assertTrue(res.get("success"))

        # 验证事项被更新，版本递增为 2，话题包含电影，并保留事件引用
        reloaded = self.orch.db.get_pending_intent("intent_lin_weekend_01")
        self.assertEqual(reloaded.version, 2)
        self.assertIn("星际穿越重映", reloaded.topic_or_draft)
        self.assertEqual(reloaded.target_object, "contact_lin_01")

        # 查验修订审计记录
        revs = self.orch.db.list_intent_revisions("intent_lin_weekend_01")
        self.assertEqual(len(revs), 1)
        self.assertEqual(revs[0].event_id, evt_movie.event_id)

    # -------------------------------------------------------------------------
    # 剧本 A3: 停机重启，另一个人发改期消息挂为待核实；小林后来发同文更新原计划一次
    # -------------------------------------------------------------------------
    def test_a3_restart_third_party_vs_lin_confirmation(self):
        now = time.time()
        intent = PendingIntentRecord(
            intent_id="intent_lin_weekend_01",
            kind="friend_catchup",
            scope="direct",
            target_object="contact_lin_01",
            origin_motivation="小林可能周末回家",
            topic_or_draft="聊星际穿越",
            next_review_ts=now + 2 * 86400.0,
            status=IntentStatus.OPEN,
            version=2
        )
        self.orch.db.save_pending_intent(intent)

        # 1. 模拟停机重启加载同一数据库
        reborn_orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_cfg,
            state_file=f"tests/temp_test_w3_reborn_{self.ts}.json",
            db_file=self.db_file,
            auto_load=False
        )

        # 2. 第三方 (张三) 发消息说: "小林这周末不回家了，改下周了"
        evt_third_party = EventRecord(
            event_id="evt_qq_third_party_01",
            owner_id="contact_other_02",
            session_id="sess_group",
            source_platform="qq",
            source_account="zhangsan_qq",
            timestamp=now + 100.0,
            raw_content="小林这周末不回家了，改到下周日了"
        )
        reborn_orch.db.save_event(evt_third_party)

        # 第三方的说法触发审视 -> 内核标记为 needs_evidence，挂为待核实，事项版本与时间不改
        task_tp = reborn_orch.deliberation_engine.start_deliberation(
            question="评估第三方改期说法",
            session_id="sess_group",
            trigger_event_id=evt_third_party.event_id
        )
        res_tp = reborn_orch.deliberation_engine.step_deliberation_turn(
            task_tp.task_id,
            script_decision_fn=lambda ctx: {
                "action": "revise",
                "intent_id": "intent_lin_weekend_01",
                "expected_version": 2,
                "needs_evidence": True,
                "reason": "第三方说法，非本人确认，挂起为待核实"
            }
        )
        self.assertTrue(res_tp.get("success"))
        # 事项时间未改，版本未改
        intent_after_tp = reborn_orch.db.get_pending_intent("intent_lin_weekend_01")
        self.assertEqual(intent_after_tp.version, 2)
        self.assertEqual(intent_after_tp.next_review_ts, intent.next_review_ts)

        # 3. 小林本人后来发同文消息: "改到下周日了"
        evt_lin_confirm = EventRecord(
            event_id="evt_qq_lin_postpone",
            owner_id="contact_lin_01",
            session_id="sess_lin_chat",
            source_platform="qq",
            source_account="lin_qq",
            timestamp=now + 200.0,
            raw_content="我这周末有事回不去了，改到下周日了",
            metadata={"verified_speaker": "lin_qq"}
        )
        reborn_orch.db.save_event(evt_lin_confirm)

        new_review_ts = now + 9 * 86400.0
        task_lin = reborn_orch.deliberation_engine.start_deliberation(
            question="小林本人确认改期",
            session_id="sess_lin_chat",
            trigger_event_id=evt_lin_confirm.event_id
        )
        res_lin = reborn_orch.deliberation_engine.step_deliberation_turn(
            task_lin.task_id,
            script_decision_fn=lambda ctx: {
                "action": "revise",
                "intent_id": "intent_lin_weekend_01",
                "expected_version": 2,
                "evidence_ids": [evt_lin_confirm.event_id],
                "patch": {"next_review_ts": new_review_ts},
                "reason": "原定回家的小林本人已确认改期"
            }
        )
        self.assertTrue(res_lin.get("success"))

        # 验证事项由本人确认更新了一次，版本变为 3，时间更新为下周
        final_intent = reborn_orch.db.get_pending_intent("intent_lin_weekend_01")
        self.assertEqual(final_intent.version, 3)
        self.assertEqual(final_intent.next_review_ts, new_review_ts)

    # -------------------------------------------------------------------------
    # 剧本 A4: 时间到但没确认留等待原因；随后收到本人到家消息，模拟联系只对指定对象发一次
    # -------------------------------------------------------------------------
    def test_a4_condition_wait_and_single_outreach_on_arrival(self):
        now = time.time()
        intent = PendingIntentRecord(
            intent_id="intent_lin_weekend_01",
            kind="friend_catchup",
            scope="direct",
            target_object="contact_lin_01",
            origin_motivation="小林回家聚聚",
            topic_or_draft="聊星际穿越",
            next_review_ts=now - 10.0,  # 时间已到
            action_condition="本人确认已到家",
            status=IntentStatus.OPEN,
            version=3
        )
        self.orch.db.save_pending_intent(intent)

        # 1. 时间已到但未收到到家确认 -> 评估外发返回 wait，保留明确等待原因
        eval_wait = self.orch.relation_engine.evaluate_outreach(
            connection_drive=0.85,
            intent=intent,
            current_time_str="14:00",
            current_ts=now
        )
        self.assertEqual(eval_wait.get("action"), "wait")
        self.assertIn("前置条件未满足", eval_wait.get("reason", ""))

        # 2. 随后收到小林本人到家消息
        evt_arrived = EventRecord(
            event_id="evt_qq_lin_arrived",
            owner_id="contact_lin_01",
            session_id="sess_lin_chat",
            source_platform="qq",
            source_account="lin_qq",
            timestamp=now + 60.0,
            raw_content="我刚到家坐下，收拾好屋子了"
        )
        self.orch.db.save_event(evt_arrived)

        # 满足前置条件
        intent.metadata["condition_met"] = True
        self.orch.db.save_pending_intent(intent)

        # 再次评估联系 -> 满足条件，生成针对小林的外发执行
        eval_send = self.orch.relation_engine.evaluate_outreach(
            connection_drive=0.85,
            intent=intent,
            current_time_str="14:30",
            current_ts=now + 60.0
        )
        self.assertEqual(eval_send.get("action"), "outreach_delivered")
        self.assertEqual(eval_send.get("contact_id"), "contact_lin_01")
        self.assertEqual(eval_send.get("channel"), "qq")

        # 标记事项完成
        intent.status = IntentStatus.DONE
        self.orch.db.save_pending_intent(intent)

        # 验证仅发送了一次，不会重复误发
        eval_repeat = self.orch.relation_engine.evaluate_outreach(
            connection_drive=0.85,
            intent=intent,
            current_time_str="14:31",
            current_ts=now + 70.0
        )
        # 冷却期拦截，避免重复打扰
        self.assertTrue(eval_repeat.get("diverted_to_internal", False))

    # -------------------------------------------------------------------------
    # 剧本 A5: 对照实验: 固定输入，替换一段相关经历，选择因经历来源发生可追溯差异
    # -------------------------------------------------------------------------
    def test_a5_contrast_experiment_experience_shapes_choice(self):
        # 对照组 1: 记忆是「喜欢安静的读书分享」
        self.orch.vault.add_explicit_memory(
            summary="小林喜欢在安静的咖啡馆聊哲学与书籍",
            monologue="安静交流",
            embedding=self.orch.embedder.embed_text("小林喜欢在安静的咖啡馆聊哲学与书籍"),
            cues=["小林", "咖啡馆", "书籍"],
            importance_weight=0.9
        )
        recalled_1 = self.orch.vault.active_recall("为小林挑选聚会地点与话题", top_k=1)
        self.assertIn("咖啡馆", recalled_1[0]["summary"])

        # 对照组 2: 在隔离库中替换经历为「喜欢热烈刺激的户外攀岩」
        contrast_orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_cfg,
            state_file=f"tests/temp_test_w3_contrast_{self.ts}.json",
            db_file=f"tests/temp_test_w3_contrast_db_{self.ts}.db",
            auto_load=False
        )
        contrast_orch.vault.add_explicit_memory(
            summary="小林极度热衷于户外攀岩和探险运动",
            monologue="活力与冒险",
            embedding=contrast_orch.embedder.embed_text("小林极度热衷于户外攀岩和探险运动"),
            cues=["小林", "攀岩", "户外"],
            importance_weight=0.9
        )
        recalled_2 = contrast_orch.vault.active_recall("为小林挑选聚会地点与话题", top_k=1)
        self.assertIn("攀岩", recalled_2[0]["summary"])

        # 显式证明: 输入问题相同，由于经历来源不同，注意选择结果发生明确对照差异
        self.assertNotEqual(recalled_1[0]["summary"], recalled_2[0]["summary"])

    # -------------------------------------------------------------------------
    # 剧本 A6: 禁用模型下确定条件继续处理，原文可查，更换模型后承诺延续
    # -------------------------------------------------------------------------
    def test_a6_disabled_mode_preserves_intents_and_commitments_across_model_switch(self):
        # 1. 禁用模型模式
        self.orch.ego.config.run_mode = RunMode.DISABLED

        # 录入一条原始消息
        raw_msg = self.orch.db.add_message(
            session_id="sess_disabled_promise",
            role="user",
            content="记得周五提醒我看汇报材料",
            message_id="msg_promise_001"
        )
        self.assertEqual(raw_msg["content"], "记得周五提醒我看汇报材料")

        # 确定性条件事项录入
        intent = PendingIntentRecord(
            intent_id="intent_promise_friday",
            kind="reminder",
            scope="direct",
            topic_or_draft="汇报材料提醒",
            next_review_ts=time.time() + 100.0,
            status=IntentStatus.OPEN,
            version=1
        )
        self.orch.db.save_pending_intent(intent)

        # 2. 在禁用模式下执行确定性思考调度
        task = self.orch.deliberation_engine.start_deliberation(
            question="确定性时钟核验",
            session_id="sess_disabled_promise"
        )
        res_dis = self.orch.deliberation_engine.step_deliberation_turn(task.task_id)
        self.assertTrue(res_dis.get("success"))
        # 验证零网络 Token 远程调用
        self.assertEqual(task.budget.tokens_used, 0)

        # 3. 切换为实际模型 (或 Mock 模型恢复)
        switch_orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=LLMConfig(run_mode=RunMode.MOCK),
            state_file=f"tests/temp_test_w3_switched_{self.ts}.json",
            db_file=self.db_file,
            auto_load=False
        )

        # 查验原始承诺与事项完美延续
        continued_intent = switch_orch.db.get_pending_intent("intent_promise_friday")
        self.assertIsNotNone(continued_intent)
        self.assertEqual(continued_intent.topic_or_draft, "汇报材料提醒")
        self.assertEqual(continued_intent.status, IntentStatus.OPEN)

        # 原文完整可回读
        recalled_msg = switch_orch.db.get_message("msg_promise_001")
        self.assertEqual(recalled_msg["content"], "记得周五提醒我看汇报材料")

    # -------------------------------------------------------------------------
    # 场景 D3: 只想找他，和只是想找人 (泛聊天 vs 定向意图)
    # -------------------------------------------------------------------------
    def test_d3_target_specific_vs_general_connection_longing(self):
        now = time.time()
        # 配置两个联系人:
        # 联系人 1: 小林 (处于静默时段不可用)
        self.api.add_or_update_contact({
            "contact_id": "contact_lin_01",
            "name": "小林",
            "allowed_channels": ["qq"],
            "quiet_hours": ["00:00-24:00"],  # 全天静默，不可打扰
            "cooldown_interval": 3600.0
        })

        # 联系人 2: 王同学 (空闲可用)
        self.api.add_or_update_contact({
            "contact_id": "contact_wang",
            "name": "王同学",
            "allowed_channels": ["qq"],
            "quiet_hours": [],  # 无静默
            "cooldown_interval": 60.0
        })

        # ---------------------------------------------------------------------
        # 支线 1: 「只是想找人」 (泛聊天线索: 一般联结驱力高涨，无绑定特定对象)
        # ---------------------------------------------------------------------
        eval_general = self.orch.relation_engine.evaluate_outreach(
            connection_drive=0.85,
            context_tag="idle_longing",
            current_time_str="15:00",
            current_ts=now,
            target_contact_id=None,  # 泛聊天
            intent=None
        )
        # 应当自动评估并联系合规可用的其他朋友 (王同学)
        self.assertEqual(eval_general.get("action"), "outreach_delivered")
        self.assertEqual(eval_general.get("contact_id"), "contact_wang", "泛聊天应选择合规可用的候选朋友")

        # ---------------------------------------------------------------------
        # 支线 2: 「只想找他」 (定向意图: 由与小林的电影经历唤起，绑定小林)
        # ---------------------------------------------------------------------
        specific_intent = PendingIntentRecord(
            intent_id="intent_lin_exclusive",
            kind="friend_catchup",
            scope="direct",
            target_object="contact_lin_01",  # 严格绑定小林
            topic_or_draft="聊星际穿越",
            status=IntentStatus.OPEN,
            version=1
        )
        self.orch.db.save_pending_intent(specific_intent)

        eval_specific = self.orch.relation_engine.evaluate_outreach(
            connection_drive=0.85,
            context_tag="idle_longing",
            current_time_str="15:00",
            current_ts=now,
            target_contact_id="contact_lin_01",
            intent=specific_intent
        )
        # 核心断言: 小林不便时，定向意图绝不能乱切发给王同学，必须保留未说话题转入内部排解！
        self.assertEqual(eval_specific.get("action"), "internal_rumination")
        self.assertTrue(eval_specific.get("diverted_to_internal"))
        self.assertNotEqual(eval_specific.get("contact_id"), "contact_wang", "定向意图不可用时严禁误发给其他人")

        # 检查未说话题完好保留在 intent 中，等待小林可用
        reloaded_intent = self.orch.db.get_pending_intent("intent_lin_exclusive")
        self.assertEqual(reloaded_intent.topic_or_draft, "聊星际穿越")
        self.assertEqual(reloaded_intent.status, IntentStatus.OPEN)


if __name__ == "__main__":
    unittest.main()
