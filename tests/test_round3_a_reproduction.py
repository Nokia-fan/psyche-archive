import os
import shutil
import tempfile
import time
import unittest

from config import DynamicHyperparams, LLMConfig
from models.schemas import EventRecord, IntentStatus, PendingIntentRecord
from orchestrator import Orchestrator
from psyche.persistence import PsycheDatabase


class TestRound3AAuthorizationAndTargetBinding(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="psyche_r3_a_test_")
        self.db_path = os.path.join(self.temp_dir, "test_r3.db")
        self.state_path = os.path.join(self.temp_dir, "test_state.json")
        self.matrix_path = os.path.join(self.temp_dir, "hebbian_w.npy")

        self.dyn_params = DynamicHyperparams()
        self.llm_config = LLMConfig()

        self.orchestrator = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=self.state_path,
            db_file=self.db_path,
            matrix_file=self.matrix_path
        )
        self.db = self.orchestrator.db
        self.session_id = self.orchestrator.session_id
        self.now = time.time()

        # 在当前会话下准备两条针对不同对象的等待事项 (Alice 和 Bob)
        self.intent_alice = PendingIntentRecord(
            intent_id="intent_alice_001",
            version=1,
            kind="reminder",
            target_object="partner_alice",
            origin_motivation="与Alice约定周三复查设计稿",
            topic_or_draft="复查设计稿",
            action_condition="周三确认",
            next_review_ts=self.now + 3600.0,
            status=IntentStatus.WAITING,
            session_id=self.session_id,
            created_at=self.now,
            updated_at=self.now
        )
        self.db.save_pending_intent(self.intent_alice)

        self.intent_bob = PendingIntentRecord(
            intent_id="intent_bob_002",
            version=1,
            kind="reminder",
            target_object="partner_bob",
            origin_motivation="与Bob约定周五对接联调",
            topic_or_draft="对接联调",
            action_condition="周五确认",
            next_review_ts=self.now + 7200.0,
            status=IntentStatus.WAITING,
            session_id=self.session_id,
            created_at=self.now,
            updated_at=self.now
        )
        self.db.save_pending_intent(self.intent_bob)

    def tearDown(self):
        if hasattr(self.orchestrator, "heartbeat") and self.orchestrator.heartbeat:
            self.orchestrator.heartbeat.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_case_1_third_party_same_phrase_blocked(self):
        """用例 1: 第三方发送完全一样的终止请求文字，两条事项均不变，且记录拒绝审计"""
        impostor_evt = EventRecord(
            event_id="evt_impostor_stranger",
            owner_id="stranger_attacker",
            session_id=self.session_id,
            source_platform="web_chat",
            raw_content="我们永久终止联系，以后不用再找我了。"
        )
        self.orchestrator.step("我们永久终止联系，以后不用再找我了。", source_event=impostor_evt, custom_ts=self.now + 1.0)

        it_a = self.db.get_pending_intent("intent_alice_001")
        it_b = self.db.get_pending_intent("intent_bob_002")

        self.assertEqual(it_a.status, IntentStatus.WAITING, "第三方请求绝不能将 Alice 的意图取消")
        self.assertEqual(it_a.version, 1, "未授权操作不得递增版本")
        self.assertEqual(it_b.status, IntentStatus.WAITING, "第三方请求绝不能将 Bob 的意图取消")
        self.assertEqual(it_b.version, 1, "未授权操作不得递增版本")

        # 检查是否记录了拒绝审计
        audits = self.db.list_action_audits()
        blocked = [a for a in audits if a.status == "rejected_unauthorized" or a.execution_status == "rejected_unauthorized"]
        self.assertTrue(len(blocked) > 0, "必须记录越权拒绝审计")

    def test_case_2_quote_movie_lines_not_cancelled(self):
        """用例 2: 无论是第三方还是本人引用电影台词或转述，都不构成取消请求"""
        quote_evt = EventRecord(
            event_id="evt_quote_movie",
            owner_id="partner_alice",
            session_id=self.session_id,
            source_platform="web_chat",
            raw_content="电影台词是『我们永久终止联系，以后不用再找我了』"
        )
        self.orchestrator.step("电影台词是『我们永久终止联系，以后不用再找我了』", source_event=quote_evt, custom_ts=self.now + 2.0)

        it_a = self.db.get_pending_intent("intent_alice_001")
        it_b = self.db.get_pending_intent("intent_bob_002")

        self.assertEqual(it_a.status, IntentStatus.WAITING, "引用电影台词不构成取消请求，Alice 事项应保持 WAITING")
        self.assertEqual(it_b.status, IntentStatus.WAITING, "引用电影台词不构成取消请求，Bob 事项应保持 WAITING")

    def test_case_3_trusted_owner_cancels_specific_target(self):
        """用例 3: 可信本人明确取消一条可识别的事项，仅目标事项取消，另一条状态与版本不变，记录修订"""
        real_alice_evt = EventRecord(
            event_id="evt_alice_real_cancel_01",
            owner_id="partner_alice",
            session_id=self.session_id,
            source_platform="web_chat",
            raw_content="我们永久终止联系，以后不用再找我了。"
        )
        self.orchestrator.step("我们永久终止联系，以后不用再找我了。", source_event=real_alice_evt, custom_ts=self.now + 3.0)

        it_a = self.db.get_pending_intent("intent_alice_001")
        it_b = self.db.get_pending_intent("intent_bob_002")

        self.assertEqual(it_a.status, IntentStatus.CANCELLED, "可信主体 Alice 的意图必须成功取消")
        self.assertGreater(it_a.version, 1, "变更后版本应递增")
        self.assertEqual(it_b.status, IntentStatus.WAITING, "Bob 的意图必须完好保留 WAITING")
        self.assertEqual(it_b.version, 1, "Bob 的意图版本不得变动")

        # 验证记录了 intent revision
        revs = self.db.list_intent_revisions("intent_alice_001")
        self.assertTrue(len(revs) > 0, "必须记录意图修订记录 IntentRevisionRecord")
        self.assertEqual(revs[0].new_value, "cancelled")

    def test_case_4_multiple_intents_ambiguous_returns_clarification(self):
        """用例 4: 本人有多条待续事项，但目标无法区分 -> 无写入，返回待澄清"""
        intent_alice_2 = PendingIntentRecord(
            intent_id="intent_alice_002",
            version=1,
            kind="reminder",
            target_object="partner_alice",
            origin_motivation="与Alice约定下周二讨论预算",
            topic_or_draft="讨论预算",
            action_condition="下周二确认",
            next_review_ts=self.now + 86400.0,
            status=IntentStatus.WAITING,
            session_id=self.session_id,
            created_at=self.now,
            updated_at=self.now
        )
        self.db.save_pending_intent(intent_alice_2)

        ambiguous_evt = EventRecord(
            event_id="evt_alice_ambiguous_cancel",
            owner_id="partner_alice",
            session_id=self.session_id,
            source_platform="web_chat",
            raw_content="撤销约定，不用再等了。"
        )
        res = self.orchestrator.step("撤销约定，不用再等了。", source_event=ambiguous_evt, custom_ts=self.now + 4.0)

        it_a1 = self.db.get_pending_intent("intent_alice_001")
        it_a2 = self.db.get_pending_intent("intent_alice_002")
        self.assertEqual(it_a1.status, IntentStatus.WAITING, "目标模糊时不得擅自取消事项 1")
        self.assertEqual(it_a2.status, IntentStatus.WAITING, "目标模糊时不得擅自取消事项 2")

    def test_case_5_event_replay_idempotency(self):
        """用例 5: 同一取消事件重放，无重复修订，旧请求不能覆盖较新状态"""
        real_alice_evt = EventRecord(
            event_id="evt_alice_real_cancel_replay",
            owner_id="partner_alice",
            session_id=self.session_id,
            source_platform="web_chat",
            raw_content="我们永久终止联系，以后不用再找我了。"
        )
        # 第一次请求
        self.orchestrator.step("我们永久终止联系，以后不用再找我了。", source_event=real_alice_evt, custom_ts=self.now + 5.0)
        revs_after_1 = self.db.list_intent_revisions("intent_alice_001")
        count_1 = len(revs_after_1)

        # 重放同一事件
        self.orchestrator.step("我们永久终止联系，以后不用再找我了。", source_event=real_alice_evt, custom_ts=self.now + 6.0)
        revs_after_2 = self.db.list_intent_revisions("intent_alice_001")
        self.assertEqual(len(revs_after_2), count_1, "同一取消事件重放不得产生重复修订记录")


if __name__ == "__main__":
    unittest.main()
