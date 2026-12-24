import os
import shutil
import tempfile
import time
import unittest
import uuid

from config import DynamicHyperparams, LLMConfig
from models.schemas import EventRecord, IntentStatus, PendingIntentRecord
from orchestrator import Orchestrator
from psyche.cognitive_learning import TriState


class TestRound4GapCases(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="psyche_r4_test_")
        self.db_path = os.path.join(self.temp_dir, "test_r4.db")
        self.state_path = os.path.join(self.temp_dir, "test_state_r4.json")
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
        self.sid = self.orchestrator.session_id

    def tearDown(self):
        if hasattr(self.orchestrator, "heartbeat") and self.orchestrator.heartbeat:
            self.orchestrator.heartbeat.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_a1_replay_does_not_cancel_second_intent(self):
        """A1: Alice 同时有「录音」和「预算」两条待续事项。取消录音后用同一个事件 ID、同一句话重放，预算不得被取消。"""
        now = time.time()
        it_record = PendingIntentRecord(
            intent_id="intent_record_01",
            session_id=self.sid,
            kind="action",
            status=IntentStatus.WAITING,
            source_event_id="evt_init_record",
            target_object="Alice",
            topic_or_draft="录音事项",
            created_at=now - 100,
            updated_at=now - 100,
            version=1
        )
        it_budget = PendingIntentRecord(
            intent_id="intent_budget_02",
            session_id=self.sid,
            kind="action",
            status=IntentStatus.WAITING,
            source_event_id="evt_init_budget",
            target_object="Alice",
            topic_or_draft="预算审批",
            created_at=now - 100,
            updated_at=now - 100,
            version=1
        )
        self.db.save_pending_intent(it_record)
        self.db.save_pending_intent(it_budget)

        # 1. 首次明确取消录音事项
        evt_cancel = EventRecord(
            event_id="evt_alice_cancel_record_999",
            owner_id="Alice",
            source_type="chat",
            session_id=self.sid,
            raw_content="终止联系，取消录音事项",
            timestamp=now - 50
        )
        self.orchestrator.step("终止联系，取消录音事项", source_event=evt_cancel)

        # 检查首次取消状态
        it_rec_after = self.db.get_pending_intent("intent_record_01")
        it_bud_after = self.db.get_pending_intent("intent_budget_02")
        self.assertEqual(it_rec_after.status, IntentStatus.CANCELLED, "录音事项必须成功取消")
        self.assertEqual(it_bud_after.status, IntentStatus.WAITING, "预算事项必须保持 WAITING")

        # 2. 用同一个事件 ID 和同一句话进行网络重放
        self.orchestrator.step("终止联系，取消录音事项", source_event=evt_cancel)

        # 检查重放后状态
        it_rec_replay = self.db.get_pending_intent("intent_record_01")
        it_bud_replay = self.db.get_pending_intent("intent_budget_02")
        self.assertEqual(it_rec_replay.status, IntentStatus.CANCELLED, "录音事项保持取消")
        self.assertEqual(it_bud_replay.status, IntentStatus.WAITING, "重放绝不能将预算事项取消！")

        # 3. 再次用新事件 ID 重复取消录音事项
        evt_cancel_repeat = EventRecord(
            event_id="evt_alice_cancel_record_new",
            owner_id="Alice",
            source_type="chat",
            session_id=self.sid,
            raw_content="终止联系，取消录音事项",
            timestamp=now - 10
        )
        self.orchestrator.step("终止联系，取消录音事项", source_event=evt_cancel_repeat)
        it_bud_repeat = self.db.get_pending_intent("intent_budget_02")
        self.assertEqual(it_bud_repeat.status, IntentStatus.WAITING, "指向已取消事项的新请求绝不能漂移到预算事项！")

    def test_a2_denial_and_preservation_does_not_cancel(self):
        """A2: 「我没有要求终止联系，请保留约定」仍必须保留待续事项，不可取消。"""
        now = time.time()
        it_meeting = PendingIntentRecord(
            intent_id="intent_meeting_01",
            session_id=self.sid,
            kind="action",
            status=IntentStatus.WAITING,
            source_event_id="evt_meeting_init",
            target_object="Bob",
            topic_or_draft="合作约定",
            created_at=now - 100,
            updated_at=now - 100,
            version=1
        )
        self.db.save_pending_intent(it_meeting)

        evt_preserve = EventRecord(
            event_id="evt_bob_preserve_01",
            owner_id="Bob",
            source_type="chat",
            session_id=self.sid,
            raw_content="我没有要求终止联系，请保留约定。",
            timestamp=now - 10
        )
        self.orchestrator.step("我没有要求终止联系，请保留约定。", source_event=evt_preserve)

        it_after = self.db.get_pending_intent("intent_meeting_01")
        self.assertEqual(it_after.status, IntentStatus.WAITING, "否认与保留约定指令绝不能取消待续事项")

    def test_w1_hearsay_speaker_not_absorbed_and_not_active(self):
        """W1: 「舅舅说银烛屿是指熄灭指示灯」不得写成有效概念「舅舅说银烛屿」，应零有效写入。"""
        self.orchestrator.step("舅舅说银烛屿是指熄灭指示灯。")
        c_bad = self.db.get_concept_by_name("舅舅说银烛屿", scope_id=self.sid)
        self.assertIsNone(c_bad, "不得将说话人前缀吸入概念名")
        c_raw = self.db.get_concept_by_name("银烛屿", scope_id=self.sid)
        self.assertIsNone(c_raw, "第三方转述（舅舅说）在用户明确确认前不得生效为有效概念")

    def test_q1_later_recalled_evaluates_to_unknown(self):
        """Q1: 定义为「误发后立即撤回」，案例仅说「后来把消息撤回了」，内核应返回 unknown。"""
        term_name = f"瞬撤_{uuid.uuid4().hex[:4]}"
        self.orchestrator.step(f"确认：{term_name}是指误发后立即撤回。")
        c_rec = self.db.get_concept_by_name(term_name, scope_id=self.sid)
        self.assertIsNotNone(c_rec, "概念应成功定义")

        evaluator = self.orchestrator.concept_evaluator
        txt_later = "后来把消息撤回了。"
        res = evaluator.evaluate(term_name, {"raw_text": txt_later}, scope_id=self.sid)
        self.assertEqual(res["verdict"], TriState.UNKNOWN, f"「后来把消息撤回了」时效条件缺证，应返回 unknown，实际: {res}")

    def test_x1_cancellation_containing_commitment_does_not_create_new_intent(self):
        """X1: 取消文本如果含有原事项标题或承诺词汇（如明晚复查），绝不误触发新增待办意图。"""
        now = time.time()
        it_rec = PendingIntentRecord(
            intent_id="intent_record_x1",
            session_id=self.sid,
            kind="action",
            status=IntentStatus.WAITING,
            source_event_id="evt_init_x1",
            target_object="Alice",
            topic_or_draft="录音事项",
            created_at=now - 50,
            updated_at=now - 50,
            version=1
        )
        self.db.save_pending_intent(it_rec)

        evt_cancel = EventRecord(
            event_id="evt_x1_cancel_01",
            owner_id="Alice",
            source_type="chat",
            session_id=self.sid,
            raw_content="明晚复查不用再等了，终止联系，取消录音事项",
            timestamp=now - 10
        )
        self.orchestrator.step("明晚复查不用再等了，终止联系，取消录音事项", source_event=evt_cancel)

        # 验证录音事项已取消
        it_after = self.db.get_pending_intent("intent_record_x1")
        self.assertEqual(it_after.status, IntentStatus.CANCELLED)

        # 验证没有误创建任何新增意图
        all_intents = self.db.list_pending_intents(session_id=self.sid)
        self.assertEqual(len(all_intents), 1, f"取消文本绝不能新增意图，当前列表: {all_intents}")

    def test_x2_hearsay_followed_by_user_explicit_adoption(self):
        """X2: 转述后用户明确采纳并确认生效（如『阿姨说……，确认：……是指……』），应成功采纳。"""
        term_adopt = f"玄机链_{uuid.uuid4().hex[:4]}"
        self.orchestrator.step(f"阿姨说{term_adopt}是指自动分发任务。确认：{term_adopt}是指自动分发任务。")
        c_rec = self.db.get_concept_by_name(term_adopt, scope_id=self.sid)
        self.assertIsNotNone(c_rec, "转述后由用户在当前语境显式确认采纳的概念必须成功生效")
        v_rec = self.db.get_active_version(c_rec.concept_id)
        self.assertIn("自动分发任务", v_rec.definition)

    def test_x3_first_person_speech_not_blocked_as_hearsay(self):
        """X3: 第一人称表达（『我说，确认：……』）不应被误判为第三方转述，应正常学习。"""
        term_fp = f"星芒网_{uuid.uuid4().hex[:4]}"
        self.orchestrator.step(f"我说，确认：{term_fp}是指分布式计算网络。")
        c_rec = self.db.get_concept_by_name(term_fp, scope_id=self.sid)
        self.assertIsNotNone(c_rec, "第一人称（我说，确认：...）不可被误判为转述拦截")

    def test_x4_multi_subject_session_isolation(self):
        """X4: 同一会话多主体场景下，Bob 请求终止联系，绝对不能取消属于 Alice 的待续事项。"""
        now = time.time()
        it_alice = PendingIntentRecord(
            intent_id="intent_alice_x4",
            session_id=self.sid,
            kind="action",
            status=IntentStatus.WAITING,
            source_event_id="evt_init_a",
            target_object="Alice",
            topic_or_draft="Alice的交付事项",
            created_at=now - 50,
            updated_at=now - 50,
            version=1
        )
        it_bob = PendingIntentRecord(
            intent_id="intent_bob_x4",
            session_id=self.sid,
            kind="action",
            status=IntentStatus.WAITING,
            source_event_id="evt_init_b",
            target_object="Bob",
            topic_or_draft="Bob的合作",
            created_at=now - 50,
            updated_at=now - 50,
            version=1
        )
        self.db.save_pending_intent(it_alice)
        self.db.save_pending_intent(it_bob)

        # Bob 发送终止联系
        evt_bob = EventRecord(
            event_id="evt_bob_terminate_x4",
            owner_id="Bob",
            source_type="chat",
            session_id=self.sid,
            raw_content="终止合作，不再联络",
            timestamp=now - 10
        )
        self.orchestrator.step("终止合作，不再联络", source_event=evt_bob)

        # 检查 Alice 事项完好无损
        it_alice_after = self.db.get_pending_intent("intent_alice_x4")
        self.assertEqual(it_alice_after.status, IntentStatus.WAITING, "Bob 的终止指令绝对不可误伤 Alice 的事项")

        # 检查 Bob 自身事项已取消
        it_bob_after = self.db.get_pending_intent("intent_bob_x4")
        self.assertEqual(it_bob_after.status, IntentStatus.CANCELLED, "Bob 的自身事项应被取消")


if __name__ == "__main__":
    unittest.main()
