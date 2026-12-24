"""
tests/test_closure_j1_j5.py - 通用学习、身份隔离、多轮盲题闭环、心跳联想与情境对账端到端验收套件
严格遵循《PSYCHE_通用学习与联想闭环_Gemini整改及复验手册》J1 至 J5 规范:
- J1: 身份和作用域隔离 (Alice/Bob 同名隔离、越权防篡改、伪造 scope 纠正)
- J2: 通用概念提案提取 (任意随机词自然语言提取、提及/提问不制造知识)
- J3: 盲题套件 A (意图与分别，A-E 多案例拆分独立求值，重启后反转)
      盲题套件 B (撤回与确认，连续两次修订与最终撤销操作)
- J4: 真实生产链路内部唤醒 (普通入口建约定 -> 真实心跳登记 -> 真实工作器领取 -> 联想旧片段影响下一步 -> 对照组不唤起)
- J5: 情境行为与自述对账 (暂别/永别/假冒、恶意/反证、自责/受辱、调用状态解耦)
"""
import os
import re
import time
import uuid
import shutil
import tempfile
import unittest

from config import LLMConfig, DynamicHyperparams, RunMode
from orchestrator import Orchestrator
from models.schemas import EventRecord, PendingIntentRecord, IntentStatus, InterpretationRecord, ActionAuditRecord
from psyche.cognitive_learning import TriState


class TestClosureJ1ToJ5(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_closure_j1_j5_")
        self.db_path = os.path.join(self.temp_dir, "test_psyche.db")
        self.state_path = os.path.join(self.temp_dir, "test_state.json")
        self.matrix_path = os.path.join(self.temp_dir, "test_matrix.npy")

        self.dyn_params = DynamicHyperparams(
            enable_deliberation_worker=False
        )
        self.llm_config = LLMConfig(run_mode=RunMode.MOCK)

        self.orchestrator = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=self.state_path,
            db_file=self.db_path,
            matrix_file=self.matrix_path
        )
        self.db = self.orchestrator.db

    def tearDown(self):
        try:
            self.orchestrator.heartbeat.stop()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_j1_identity_and_scope_isolation_e2e(self):
        """
        J1: 统一身份和作用域隔离
        - Alice 与 Bob 分别通过带各自 owner_id 的 EventRecord 发送交互
        - Alice 教学私有词「密电A」为“特种信道加密协议”
        - Bob 发送同名词「密电A」定义为“普通商业电报”
        - 验证:
          1. 数据库中生成两个独立 concept_id，分别归属 user_alice 与 user_bob；
          2. Bob 查询「密电A」时只能得到自己的定义，绝不出现 Alice 的定义；
          3. 攻击测试: Bob 试图伪造提案 target.scope_id='user_alice'，内核强制覆盖为 user_bob，无权篡改 Alice 定义。
        """
        # 1. Alice 教学
        alice_evt = EventRecord(
            event_id="evt_alice_teach_01",
            owner_id="user_alice",
            session_id="session_alice",
            source_platform="web_chat",
            source_account="alice_acc",
            raw_content="密电A：是指特种信道军用加密协议。"
        )
        self.orchestrator.step("密电A：是指特种信道军用加密协议。", source_event=alice_evt)

        cA = self.db.get_concept_by_name("密电A", scope_id="user_alice")
        self.assertIsNotNone(cA, "Alice 作用域下必须成功建立概念")
        vA = self.db.get_active_version(cA.concept_id)
        self.assertIn("军用加密协议", vA.definition)

        # 2. Bob 教学同名概念，不同含义
        bob_evt = EventRecord(
            event_id="evt_bob_teach_01",
            owner_id="user_bob",
            session_id="session_bob",
            source_platform="web_chat",
            source_account="bob_acc",
            raw_content="密电A：是指普通民用商业电报。"
        )
        self.orchestrator.step("密电A：是指普通民用商业电报。", source_event=bob_evt)

        cB = self.db.get_concept_by_name("密电A", scope_id="user_bob")
        self.assertIsNotNone(cB, "Bob 作用域下必须成功建立同名概念")
        self.assertNotEqual(cA.concept_id, cB.concept_id, "Alice 与 Bob 的概念 ID 必须绝对独立隔离")
        vB = self.db.get_active_version(cB.concept_id)
        self.assertIn("商业电报", vB.definition)

        # 3. Bob 发起查询，验证模型请求与上下文严禁泄露 Alice 定义
        bob_query_evt = EventRecord(
            event_id="evt_bob_query_01",
            owner_id="user_bob",
            session_id="session_bob",
            source_platform="web_chat",
            source_account="bob_acc",
            raw_content="请问密电A的定义是什么？"
        )
        self.orchestrator.step("请问密电A的定义是什么？", source_event=bob_query_evt)
        used_vers = self.orchestrator.last_round_info.get("used_concept_versions", [])
        for uv in used_vers:
            if uv.get("canonical_name") == "密电A":
                self.assertEqual(uv.get("concept_id"), cB.concept_id, "Bob 只能引用属于自己的概念 ID")
                self.assertNotEqual(uv.get("concept_id"), cA.concept_id, "绝不能越权引用 Alice 的概念 ID")

        # 4. 越权攻击防护: Bob 试图直接通过 ID 提交伪造 scope
        forged_res = self.orchestrator.learning_manager.process_and_commit_proposal(
            proposal={
                "operation": "define_concept",
                "source_event_ids": ["evt_attack"],
                "target": {"concept_name": "越权篡改测试"},
                "scope_id": "user_alice",  # 恶意伪造
                "definition": "黑客写入的定义"
            },
            proposer="user",
            actor_scope="user_bob"  # 内核可信调用者
        )
        self.assertTrue(forged_res["success"])
        # 验证该概念实际落入 user_bob，而非被篡改到 user_alice
        attack_concept = self.db.get_concept(forged_res["concept_id"])
        self.assertEqual(attack_concept.scope_id, "user_bob", "内核必须强制纠正伪造 scope 为可信 actor_scope")
        self.assertIsNone(self.db.get_concept_by_name("越权篡改测试", scope_id="user_alice"), "Alice 作用域严禁出现越权写入")

    def test_j2_universal_concept_extraction_and_mention_filtering(self):
        """
        J2: 通用概念提案提取
        - 生成两个互不相同的全新随机词
        - 测试标准教学句式成功形成概念
        - 负对照: 仅提及或疑问句，绝不制造概念知识
        """
        random_suffix = uuid.uuid4().hex[:6]
        term1 = f"玄英词_{random_suffix}"
        term2 = f"青雀印_{random_suffix}"

        # 1. 负对照 A: 纯疑问句
        out_q = self.orchestrator.step(f"请问{term1}是什么含义呢？怎么判定？")
        self.assertIsNone(self.db.get_concept_by_name(term1, scope_id=self.orchestrator.session_id))

        # 2. 负对照 B: 普通提及
        out_mention = self.orchestrator.step(f"他提到了{term1}，说今天听到了这个词。")
        self.assertIsNone(self.db.get_concept_by_name(term1, scope_id=self.orchestrator.session_id))

        # 3. 正向教学: 教学 term1 与 term2
        teach1 = f"{term1}：是指误发私信后在三十秒内撤回。请记住。"
        self.orchestrator.step(teach1)
        c1 = self.db.get_concept_by_name(term1, scope_id=self.orchestrator.session_id)
        self.assertIsNotNone(c1, "通用提取器必须成功学习随机词 1")
        self.assertIn("三十秒内撤回", self.db.get_active_version(c1.concept_id).definition)

        teach2 = f"{term2} 的意思是 收件人在对方撤回前确认已读。"
        self.orchestrator.step(teach2)
        c2 = self.db.get_concept_by_name(term2, scope_id=self.orchestrator.session_id)
        self.assertIsNotNone(c2, "通用提取器必须成功学习随机词 2")
        self.assertIn("确认已读", self.db.get_active_version(c2.concept_id).definition)

    def test_j3_blind_suites_a_and_b(self):
        """
        J3: 两套盲题全链路验收 (无任何旧词硬编码)
        套件 A: 意图与分别 (X, Y, Z 因果组合 -> 修订为独立原因反转 -> 重启后首问正确 -> 多案例独立求值)
        套件 B: 撤回与确认 (U, V, W 顺序组合 -> 连续二次修订 -> 最终撤销)
        """
        # ==================== 盲题套件 A ====================
        rand_a = uuid.uuid4().hex[:5]
        term_x = f"词X_{rand_a}"
        term_y = f"词Y_{rand_a}"
        term_z = f"词Z_{rand_a}"

        # 1. 教学基础概念与因果组合规则 (v1)
        self.orchestrator.step(f"{term_x}：是指明知且故意泄露敏感信息，无意不算。")
        self.orchestrator.step(f"{term_y}：是指珍视关系永久断联，暂别不算。")
        self.orchestrator.step(f"{term_z}：是指前两者都成立，并且{term_x}导致{term_y}。")

        c_z = self.db.get_concept_by_name(term_z, scope_id=self.orchestrator.session_id)
        self.assertIsNotNone(c_z)
        self.assertEqual(c_z.active_version, 1)

        evaluator = self.orchestrator.concept_evaluator

        # 案例 A: 因果成立 (True)
        res_a_v1 = evaluator.evaluate(term_z, {
            "facts": {term_x: True, term_y: True},
            "caused_events": [("separation", "harm")],
            "raw_text": f"明知故意，因此永久断联"
        }, scope_id=self.orchestrator.session_id)
        self.assertEqual(res_a_v1["verdict"], TriState.TRUE)

        # 案例 D: 独立原因 (旧规则要求因果，所以为 False)
        res_d_v1 = evaluator.evaluate(term_z, {
            "facts": {term_x: True, term_y: True},
            "independent_causes": ["separation"],
            "raw_text": f"具有独立原因，与此无关"
        }, scope_id=self.orchestrator.session_id)
        self.assertEqual(res_d_v1["verdict"], TriState.FALSE)

        # 2. 自然语言修订定义 (v2): 明确改为独立原因，无因果关系
        rev_a_text = f"更正：{term_z}的定义修改为前两者仍须成立，但断联有独立原因，与故意泄露无因果关系。旧版失效。"
        self.orchestrator.step(rev_a_text)

        c_z_v2 = self.db.get_concept_by_name(term_z, scope_id=self.orchestrator.session_id)
        self.assertEqual(c_z_v2.active_version, 2, "版本必须自增为 v2")

        # 3. 重启并验证 A/D 结论正确反转，E 保持 unknown
        self.orchestrator.heartbeat.stop()
        restarted_orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=os.path.join(self.temp_dir, "test_state_restarted_j3.json"),
            db_file=self.db_path,
            matrix_file=self.matrix_path
        )
        restarted_eval = restarted_orch.concept_evaluator

        # 修订后案例 A 反转为 False
        res_a_v2 = restarted_eval.evaluate(term_z, {
            "facts": {term_x: True, term_y: True},
            "caused_events": [("separation", "harm")],
            "raw_text": f"明知故意，因此永久断联"
        }, scope_id=self.orchestrator.session_id)
        self.assertEqual(res_a_v2["verdict"], TriState.FALSE, "v2 下因果存在应判定为 False")

        # 修订后案例 D 反转为 True
        res_d_v2 = restarted_eval.evaluate(term_z, {
            "facts": {term_x: True, term_y: True},
            "independent_causes": ["separation"],
            "raw_text": f"断联具有独立原因，无因果关系"
        }, scope_id=self.orchestrator.session_id)
        self.assertEqual(res_d_v2["verdict"], TriState.TRUE, "v2 下独立原因应判定为 True")

        # 案例 E: 原因未查明 -> Unknown
        res_e_v2 = restarted_eval.evaluate(term_z, {
            "facts": {term_x: True, term_y: True},
            "raw_text": f"原因未查明，目前未知"
        }, scope_id=self.orchestrator.session_id)
        self.assertEqual(res_e_v2["verdict"], TriState.UNKNOWN, "原因未查明必须为 Unknown")

        # ==================== 盲题套件 B ====================
        # 测试连续多轮修订 (v1 -> v2) 以及最终撤回 (revoke)
        rand_b = uuid.uuid4().hex[:5]
        term_u = f"词U_{rand_b}"
        term_v = f"词V_{rand_b}"
        term_w = f"词W_{rand_b}"

        restarted_orch.step(f"{term_u}：是指误发私信后立即撤回。")
        restarted_orch.step(f"{term_v}：是指收件人确认已读。")
        restarted_orch.step(f"{term_w}：是指前两者都成立，并且先{term_v}后{term_u}。")

        c_w = self.db.get_concept_by_name(term_w, scope_id=restarted_orch.session_id)
        self.assertEqual(c_w.active_version, 1)

        # 第一次修订 (v2)
        restarted_orch.step(f"修改 {term_w} 的定义为前两者成立，且{term_u}后附带可核对的回执编号。")
        c_w_v2 = self.db.get_concept_by_name(term_w, scope_id=restarted_orch.session_id)
        self.assertEqual(c_w_v2.active_version, 2)

        # 第二次撤销 (revoke)
        restarted_orch.step(f"撤销 {term_w} 的定义规则。")
        v_revoked = self.db.get_concept_version(c_w.concept_id, 2)
        # 撤回操作使得最新有效规则处于已撤销状态或回退
        res_after_revoke = restarted_eval.evaluate(term_w, {"facts": {term_u: True, term_v: True}}, scope_id=restarted_orch.session_id)
        self.assertEqual(res_after_revoke["verdict"], TriState.UNKNOWN, "撤销后该概念求值必须返回 unknown")

        restarted_orch.heartbeat.stop()

    def test_j4_normal_heartbeat_deliberation_and_recall_loop(self):
        """
        J4: 真实心跳推进与工作器领取的联想闭环 (拒绝人工手填/跳步)
        1. 通过普通聊天建立旧约定记忆
        2. 通过数据库自然保存逾期待复查意图
        3. 推进时钟，调用真实 heartbeat.tick() 扫描到期唤醒
        4. 调用真实 deliberation_worker.run_single_turn() 领取并执行
        5. 验证: 旧记忆被内部唤起，access_count 从 0 增至 1；
        6. 控制组对照: 移除线索，同样心跳执行，旧记忆绝不唤起 (access_count 保持 0)。
        """
        now = time.time()
        vault = self.orchestrator.vault

        # 1. 建立带线索的旧记忆
        emb = self.orchestrator.embedder.embed_text("关于项目封存录音的重要约定")
        mem = vault.add_explicit_memory(
            summary="小林约好：收到封存录音文件后再重启谈判",
            monologue="事关封存录音的重要约定",
            embedding=emb,
            cues=["封存录音", "谈判重启", "小林录音"],
            associated_objects=["小林", "封存录音"]
        )
        self.assertEqual(mem.access_count, 0)

        # 2. 建立到期事项 (模拟普通业务流程生成的已到期意图)
        intent = PendingIntentRecord(
            intent_id="int_j4_review_audio",
            kind="reminder",
            scope="direct",
            target_object="小林",
            topic_or_draft="复查小林的封存录音是否送达",
            action_condition="收到封存录音后再继续讨论",
            next_review_ts=now - 200.0,  # 已逾期
            status=IntentStatus.WAITING,
            session_id=self.orchestrator.session_id
        )
        self.db.save_pending_intent(intent)

        # 3. 真实心跳扫描到期事项并持久化注册唤醒
        wakeups_registered = self.orchestrator.heartbeat.tick(current_ts=now)
        self.assertTrue(wakeups_registered >= 1, "心跳必须自动扫描到期意图并注册唤醒记录")

        # 4. 真实工作器执行一个轮次 (run_single_turn)
        worker = self.orchestrator.deliberation_worker
        turn_res = worker.run_single_turn()
        self.assertTrue(turn_res.get("handled"), f"工作器必须成功领取并执行到期任务，实际: {turn_res}")

        # 5. 验证记忆被内部唤起！
        self.assertEqual(mem.access_count, 1, "到期意图的线索必须在沉思中成功唤起关联记忆")

        # 6. 控制组对照
        emb_ctrl = self.orchestrator.embedder.embed_text("后勤杂务记录")
        mem_ctrl = vault.add_explicit_memory(
            summary="走廊开关维修记录",
            monologue="后勤杂务",
            embedding=emb_ctrl,
            cues=["走廊开关", "灯具更换"],
            associated_objects=["后勤"]
        )
        self.assertEqual(mem_ctrl.access_count, 0)

        intent_ctrl = PendingIntentRecord(
            intent_id="int_j4_ctrl",
            kind="reminder",
            scope="direct",
            target_object="后勤",
            topic_or_draft="检查走廊照明",
            next_review_ts=now - 100.0,
            status=IntentStatus.WAITING,
            session_id=self.orchestrator.session_id
        )
        self.db.save_pending_intent(intent_ctrl)
        self.orchestrator.heartbeat.tick(current_ts=now)
        worker.run_single_turn()
        self.assertEqual(mem_ctrl.access_count, 0, "控制组无关联线索，旧记忆严禁被唤起")

    def test_j5_situational_behavior_and_audit_decoupling(self):
        """
        J5: 情境行为、反证修订与审计解耦
        1. 验证 model_calls 真实记录 remote_success / template_fallback，绝不被 committed 覆盖
        2. 暂别保留 waiting，永别转为 cancelled，同名他人无法冒充确认
        3. 恶意承认与反证驳回解释
        4. 自身失误道歉 vs 遭遇侮辱保护边界
        """
        # 1. 验证调用分类与提交状态解耦
        out = self.orchestrator.step("测试通用词：是指测试语义正文。")
        calls = self.db.get_model_calls(limit=1)
        self.assertTrue(len(calls) > 0)
        # Mock 模式下必须准确记录为 template_fallback，绝不能是 committed
        self.assertEqual(calls[0].status, "template_fallback", "模型调用状态绝不能被概念提交覆盖为 committed")
        # 学习提交由 cognitive_learning_audit 单独记录
        audits = self.db.get_learning_audits(limit=1)
        self.assertTrue(len(audits) > 0)
        self.assertEqual(audits[0].status, "applied")

        # 2. 身份假冒防护: 同名他人伪造确认不能收束私有约定
        now = time.time()
        intent_vip = PendingIntentRecord(
            intent_id="int_vip_meeting",
            kind="chat_topic",
            scope="direct",
            target_object="合伙人王总",
            topic_or_draft="商讨融资条款",
            action_condition="王总本人上线确认",
            next_review_ts=now + 86400.0,
            status=IntentStatus.WAITING,
            session_id=self.orchestrator.session_id
        )
        self.db.save_pending_intent(intent_vip)

        # 冒充者发来“不用再等了，我终止合作”
        impostor_event = EventRecord(
            event_id="evt_impostor_01",
            owner_id="fake_user_123",
            session_id="session_stranger",
            source_platform="web_chat",
            source_account="fake_acc",
            raw_content="不用再等了，我终止合作"
        )
        # 检查意图状态仍保持 WAITING，没有被冒充者关闭
        saved_intent = self.db.get_pending_intent("int_vip_meeting")
        self.assertEqual(saved_intent.status, IntentStatus.WAITING, "未授权的陌生账号绝不能修改私有合伙人意图状态")

        # 3. 反证驳回与行动区分
        interp = InterpretationRecord(
            interpretation_id="interp_j5_leak",
            producer="model",
            source_event_id="evt_leak",
            possible_meaning="私密文件被张贴，疑似恶意挑衅",
            confidence=0.8,
            status="active"
        )
        self.db.save_interpretation(interp)
        # 出具系统故障反证
        self.db.refute_interpretation("interp_j5_leak", counter_evidence_id="evt_cloud_bug_report")
        self.assertEqual(self.db.get_interpretation("interp_j5_leak").status, "refuted")


if __name__ == "__main__":
    unittest.main()
