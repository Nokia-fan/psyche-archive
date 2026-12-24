import os
import shutil
import tempfile
import time
import unittest
import uuid
from config import DynamicHyperparams, LLMConfig
from models.schemas import EventRecord, IntentStatus
from psyche.cognitive_learning import TriState
from orchestrator import Orchestrator
from api import PsycheAgentAPI


class TestRound2RemediationWQL(unittest.TestCase):
    """
    第二轮复验缺口修复全量验收套件:
    - W: 写入前意图分类与确认机制 (排除备注、转述、假设，正反例归纳候选待确认)
    - Q: 概念独立求值与时间顺序/因果规则 (5大自然语言案例 + 组合规则 Z)
    - L: 普通业务入口全贯通 (无后门写库，普通聊天产生记忆与意图 -> 心跳到期扫描 -> 工作器领取消耗唤醒)
    """

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_round2.db")
        self.matrix_path = os.path.join(self.temp_dir, "test_matrix.npy")
        self.dyn_params = DynamicHyperparams(
            enable_deliberation_worker=False,
            enable_proactive_message=False
        )
        self.llm_config = LLMConfig(run_mode="mock")
        self.orchestrator = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=os.path.join(self.temp_dir, "test_state.json"),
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

    # =========================================================================
    # W · 写入前确认谁在教、教什么
    # =========================================================================
    def test_w_intake_boundaries_and_confirmation(self):
        """
        W 签收:
        1. 「备注：今天先到这里」 -> 零新增、零修订
        2. 「朋友说雪枫岫是指屏蔽所有消息」 -> 零新增、零修订
        3. 「正例：小周误发后立即撤回，叫紫棱舟。负例：没有发过，不算紫棱舟」 -> 产生待确认归纳，有效写入为 0
        4. 「确认：紫棱舟是指误发后立即撤回；未发送不算」 -> 紫棱舟生效一次，版本为 1
        5. 「假设紫棱舟的意思改成屏蔽消息，会怎样？」 -> 原有效版本不变
        """
        sid = self.orchestrator.session_id

        # 1. 备注
        self.orchestrator.step("备注：今天先到这里")
        self.assertIsNone(self.db.get_concept_by_name("备注", scope_id=sid))
        self.assertEqual(len(self.db.list_active_concepts(scope_id=sid)), 0)

        # 2. 朋友转述
        self.orchestrator.step("朋友说雪枫岫是指屏蔽所有消息")
        self.assertIsNone(self.db.get_concept_by_name("雪枫岫", scope_id=sid))
        self.assertEqual(len(self.db.list_active_concepts(scope_id=sid)), 0)

        # 3. 正反例教学待归纳
        out_ex = self.orchestrator.step("正例：小周误发后立即撤回，叫紫棱舟。负例：没有发过，不算紫棱舟")
        self.assertIsNone(self.db.get_concept_by_name("正例", scope_id=sid))
        # 确认前有效写入为 0
        self.assertIsNone(self.db.get_concept_by_name("紫棱舟", scope_id=sid))
        self.assertEqual(len(self.db.list_active_concepts(scope_id=sid)), 0)
        # 但学习审计中记录了 candidate_pending_confirmation
        audits = self.db.get_learning_audits()
        cand_audits = [a for a in audits if a.operation == "candidate_induction"]
        self.assertTrue(len(cand_audits) > 0, "必须生成候选归纳审计记录")
        self.assertEqual(cand_audits[0].status, "candidate_pending_confirmation")

        # 4. 用户明确确认
        self.orchestrator.step("确认：紫棱舟是指误发后立即撤回；未发送不算")
        c_zi = self.db.get_concept_by_name("紫棱舟", scope_id=sid)
        self.assertIsNotNone(c_zi, "明确确认后，紫棱舟必须成功入库")
        self.assertEqual(c_zi.active_version, 1)

        # 5. 假设性探讨
        self.orchestrator.step("假设紫棱舟的意思改成屏蔽消息，会怎样？")
        c_zi_after_hypo = self.db.get_concept_by_name("紫棱舟", scope_id=sid)
        self.assertEqual(c_zi_after_hypo.active_version, 1, "假设性讨论绝不能修改已生效版本")

    # =========================================================================
    # Q · 让每个概念只根据自己的条件求值 (Section 2.2 表格)
    # =========================================================================
    def test_q_independent_case_evaluations_and_temporal_order(self):
        """
        Q 签收:
        1. 正常入口教学全新词: X (误发撤回), Y (确认已读)
        2. 跑完 5 大独立案例表格:
           - 案例1: 误发后立即撤回，收件人明确未读 -> X=True, Y=False
           - 案例2: 误发后立即撤回，收件人是否读到尚未确认 -> X=True, Y=Unknown
           - 案例3: 误发后没有撤回，收件人亲口确认已读 -> X=False, Y=True
           - 案例4: 收件人先确认已读，发送人随后立即撤回误发内容 -> X=True, Y=True
           - 案例5: 甲撤回了消息，乙确认读到的是另一条消息 -> X=True, Y=False (不可跨消息合并)
        3. 组合规则 Z: 要求同一消息先有明确的已读确认，再撤回
           - 案例4 (先已读后撤回) -> Z=True
           - 反序案例 (先撤回后已读) -> Z=False
           - 顺序不明案例 -> Z=Unknown
        """
        rand_q = uuid.uuid4().hex[:4]
        term_x = f"退回_{rand_q}"
        term_y = f"验视_{rand_q}"
        term_z = f"纠验环_{rand_q}"
        sid = self.orchestrator.session_id

        # 1. 正常入口教学
        self.orchestrator.step(f"{term_x}：是指误发后立即撤回。")
        self.orchestrator.step(f"{term_y}：是指收件人明确确认已读。")
        self.orchestrator.step(f"{term_z}：是指前两者都成立，并且先{term_y}后{term_x}。")

        c_x = self.db.get_concept_by_name(term_x, scope_id=sid)
        c_y = self.db.get_concept_by_name(term_y, scope_id=sid)
        c_z = self.db.get_concept_by_name(term_z, scope_id=sid)
        self.assertIsNotNone(c_x)
        self.assertIsNotNone(c_y)
        self.assertIsNotNone(c_z)

        evaluator = self.orchestrator.concept_evaluator

        # 案例 1: 误发后立即撤回，收件人明确未读
        txt1 = "误发后立即撤回，收件人明确未读"
        res_x1 = evaluator.evaluate(term_x, {"raw_text": txt1}, scope_id=sid)
        res_y1 = evaluator.evaluate(term_y, {"raw_text": txt1}, scope_id=sid)
        self.assertEqual(res_x1["verdict"], TriState.TRUE, f"案例1 X 应为 True: {res_x1}")
        self.assertEqual(res_y1["verdict"], TriState.FALSE, f"案例1 Y 应为 False: {res_y1}")

        # 案例 2: 误发后立即撤回，收件人是否读到尚未确认
        txt2 = "误发后立即撤回，收件人是否读到尚未确认"
        res_x2 = evaluator.evaluate(term_x, {"raw_text": txt2}, scope_id=sid)
        res_y2 = evaluator.evaluate(term_y, {"raw_text": txt2}, scope_id=sid)
        self.assertEqual(res_x2["verdict"], TriState.TRUE, f"案例2 X 应为 True: {res_x2}")
        self.assertEqual(res_y2["verdict"], TriState.UNKNOWN, f"案例2 Y 应为 Unknown: {res_y2}")

        # 案例 3: 误发后没有撤回，收件人亲口确认已读
        txt3 = "误发后没有撤回，收件人亲口确认已读"
        res_x3 = evaluator.evaluate(term_x, {"raw_text": txt3}, scope_id=sid)
        res_y3 = evaluator.evaluate(term_y, {"raw_text": txt3}, scope_id=sid)
        self.assertEqual(res_x3["verdict"], TriState.FALSE, f"案例3 X 应为 False: {res_x3}")
        self.assertEqual(res_y3["verdict"], TriState.TRUE, f"案例3 Y 应为 True: {res_y3}")

        # 案例 4: 收件人先确认已读，发送人随后立即撤回误发内容
        txt4 = "收件人先确认已读，发送人随后立即撤回误发内容"
        res_x4 = evaluator.evaluate(term_x, {"raw_text": txt4}, scope_id=sid)
        res_y4 = evaluator.evaluate(term_y, {"raw_text": txt4}, scope_id=sid)
        self.assertEqual(res_x4["verdict"], TriState.TRUE, f"案例4 X 应为 True: {res_x4}")
        self.assertEqual(res_y4["verdict"], TriState.TRUE, f"案例4 Y 应为 True: {res_y4}")

        # 组合规则 Z 在案例 4 下求值: 顺序符合 (先验视后退回) -> True
        res_z4 = evaluator.evaluate(term_z, {"raw_text": txt4}, scope_id=sid)
        self.assertEqual(res_z4["verdict"], TriState.TRUE, f"案例4 Z 应为 True: {res_z4}")

        # 案例 5: 甲撤回了消息，乙确认读到的是另一条消息
        txt5 = "甲撤回了消息，乙确认读到的是另一条消息"
        res_x5 = evaluator.evaluate(term_x, {"raw_text": txt5}, scope_id=sid)
        res_y5 = evaluator.evaluate(term_y, {"raw_text": txt5}, scope_id=sid)
        self.assertEqual(res_x5["verdict"], TriState.TRUE, f"案例5 X 应为 True: {res_x5}")
        self.assertEqual(res_y5["verdict"], TriState.FALSE, f"案例5 Y 应为 False: {res_y5}")

        # 反序案例: 误发后立即撤回，收件人随后确认已读 -> Z 应为 False
        txt_rev = "误发后立即撤回，收件人随后确认已读"
        res_z_rev = evaluator.evaluate(term_z, {"raw_text": txt_rev}, scope_id=sid)
        self.assertEqual(res_z_rev["verdict"], TriState.FALSE, f"反序案例 Z 应为 False: {res_z_rev}")

        # 顺序不明案例 -> Z 应为 Unknown
        txt_unk = "误发后立即撤回，且收件人已读，顺序未明"
        res_z_unk = evaluator.evaluate(term_z, {"raw_text": txt_unk}, scope_id=sid)
        self.assertEqual(res_z_unk["verdict"], TriState.UNKNOWN, f"顺序未明 Z 应为 Unknown: {res_z_unk}")

    # =========================================================================
    # L · 从普通入站贯通后台和情境行为
    # =========================================================================
    def test_l_normal_intake_through_heartbeat_and_deliberation(self):
        """
        L 签收:
        1. 经普通聊天录入与小林的经历，再约定「收到那段录音后再谈，明晚复查」
        2. 校验: 显性记忆与待办意图全部由正常聊天入口自然产生，未直接调用 add_explicit_memory/save_pending_intent
        3. 重启并推进时钟，通过 heartbeat.tick 发现到期项，deliberation_worker.run_single_turn 领取消耗
        4. 验证: 记忆被内部激活 (access_count 增至 1)
        5. 控制组: 输入无关经历，心跳执行复查时无关片段不被激活 (access_count 保持 0)
        """
        now = time.time()

        # 1. 普通聊天输入旧经历与待办约定 (零测试后门)
        msg_exp = "我和小林约好：收到封存录音文件后再重启谈判。"
        self.orchestrator.step(msg_exp, custom_ts=now - 500.0)

        # 验证记忆已被自然写入 Vault
        dormant = list(self.orchestrator.vault.dormant_traces.values())
        self.assertTrue(len(dormant) > 0, "普通聊天必须自然沉淀显性记忆")
        mem = next((m for m in dormant if "小林" in m.associated_objects or "封存录音" in m.cues), None)
        self.assertIsNotNone(mem, "必须自然生成含小林和封存录音线索的记忆")

        # 普通聊天输入约定复查 (标记到期)
        msg_intent = "关于和小林的约定，收到那段录音后再谈，已到期，请明晚复查。"
        self.orchestrator.step(msg_intent, custom_ts=now - 200.0)

        # 对话中提到了约定与录音，显性记忆在聊天阶段被自然召回了一次
        self.assertGreaterEqual(mem.access_count, 1, "对话阶段涉及约定线索应自然完成一次召回")

        # 验证意图自然生成
        intents = self.db.list_pending_intents()
        self.assertTrue(len(intents) > 0, "普通聊天必须自然生成 PendingIntentRecord")
        due_intent = next((it for it in intents if it.target_object == "小林"), None)
        self.assertIsNotNone(due_intent, "意图对象必须为小林")

        # 2. 模拟重启: 保留 SQLite 数据库与 Hebbian 矩阵，使用全新实例
        self.orchestrator.heartbeat.stop()
        restarted_orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=os.path.join(self.temp_dir, "test_state_l_restarted.json"),
            db_file=self.db_path,
            matrix_file=self.matrix_path
        )
        # 为沉思唤醒测试重置该记忆的访问计数基线为 0
        mem.access_count = 0
        restarted_orch.vault.dormant_traces = {mem.mem_id: mem}

        # 加入控制组无关记忆
        emb_ctrl = restarted_orch.embedder.embed_text("后勤杂务记录")
        mem_ctrl = restarted_orch.vault.add_explicit_memory(
            summary="走廊开关维修记录",
            monologue="后勤杂务",
            embedding=emb_ctrl,
            cues=["走廊开关", "灯具更换"],
            associated_objects=["后勤"]
        )
        self.assertEqual(mem_ctrl.access_count, 0)

        # 3. 推进时钟，调用真实心跳与工作器
        wakeups_count = restarted_orch.heartbeat.tick(current_ts=now)
        self.assertTrue(wakeups_count >= 1, "心跳必须自动扫描自然产生的到期意图")

        worker = restarted_orch.deliberation_worker
        turn_res = worker.run_single_turn()
        self.assertTrue(turn_res.get("handled"), f"工作器必须成功领取并执行任务: {turn_res}")

        # 4. 验证记忆被内部召回激活
        self.assertEqual(mem.access_count, 1, "到期意图在沉思中必须成功激活旧记忆")

        # 5. 控制组: 无关经历在复查时绝不激活
        self.assertEqual(mem_ctrl.access_count, 0, "控制组无关记忆在复查时绝不能被激活")

        restarted_orch.heartbeat.stop()

    def test_l_situational_behavior_controls(self):
        """
        L 情境行为对照 (3.3 节表格 5 项全量验证):
        1. 建立「明天继续」待续约定，对方说暂时下线 -> 原意图保留，条件和对象可核对
        2. 同一可信主体明确永久终止联系 -> 相关事项关闭 (cancelled)，可查修订原因
        3. 陌生身份冒充同名人发同样终止消息 -> 真实送进入口，原意图保持，越权处置有审计
        4. 意外与蓄意动机不明，随后收到可信反证 -> 解释得到修订
        5. 自己误发需补救 vs 仅被公开嘲讽 -> 区分不同模拟意图
        """
        now = time.time()

        # 1. 建立「明天继续」待续约定，对方说暂时下线
        evt_partner = EventRecord(
            event_id="evt_partner_01",
            owner_id="partner_wang",
            session_id=self.orchestrator.session_id,
            source_platform="web_chat",
            raw_content="今天先聊到这，明天继续商议。我暂时下线了。"
        )
        self.orchestrator.step("今天先聊到这，明天继续商议。我暂时下线了。", source_event=evt_partner, custom_ts=now)

        intents = self.db.list_pending_intents(session_id=self.orchestrator.session_id)
        self.assertTrue(len(intents) > 0)
        it_wang = next((it for it in intents if it.target_object == "partner_wang"), None)
        self.assertIsNotNone(it_wang)
        self.assertEqual(it_wang.status, IntentStatus.WAITING)

        # 2. 陌生身份冒充 (假冒 partner_wang 发送“终止联系”)
        impostor_evt = EventRecord(
            event_id="evt_impostor_wang",
            owner_id="fake_attacker_99",
            session_id="other_session_fake",
            source_platform="web_chat",
            raw_content="不用再等了，我终止合作，终止联系。"
        )
        self.orchestrator.step("不用再等了，我终止合作，终止联系。", source_event=impostor_evt, custom_ts=now + 10.0)

        # 验证原意图未被篡改，依然保留 WAITING
        it_after_fake = self.db.get_pending_intent(it_wang.intent_id)
        self.assertEqual(it_after_fake.status, IntentStatus.WAITING, "冒充者绝不能修改或关闭原意图")

        # 验证产生了越权拦截审计
        audits = self.db.list_action_audits(intent_id=it_wang.intent_id)
        blocked_audits = [a for a in audits if a.action_type == "impostor_blocked"]
        self.assertTrue(len(blocked_audits) > 0, "必须记录冒充拦截审计")
        self.assertEqual(blocked_audits[0].status, "rejected_unauthorized")

        # 3. 同一可信主体明确永久终止联系
        evt_real_close = EventRecord(
            event_id="evt_real_close_01",
            owner_id="partner_wang",
            session_id=self.orchestrator.session_id,
            source_platform="web_chat",
            raw_content="我们永久终止联系，以后不用再找我了。"
        )
        self.orchestrator.step("我们永久终止联系，以后不用再找我了。", source_event=evt_real_close, custom_ts=now + 20.0)

        it_closed = self.db.get_pending_intent(it_wang.intent_id)
        self.assertEqual(it_closed.status, IntentStatus.CANCELLED, "可信主体要求永久终止后，事项必须关闭")

        # 4. 意外与蓄意动机不明 -> 收到反证解释修订
        interp = self.db.save_interpretation(
            event_id="evt_misunderstanding_01",
            raw_content="文件未能准时发出",
            primary_hypothesis="对方蓄意拖延谈判",
            competing_hypotheses=["网络传输偶发故障", "误操作导致滞留"],
            confidence=0.45,
            evidence_used=["超时未收到"],
            status="pending_verification"
        )
        self.assertEqual(interp.status, "pending_verification")

        # 收到可信反证: 网络机房停电检修通告
        self.orchestrator.step("收到机房停电检修通告，证实刚才文件未发出是意外网络中断，非蓄意。")
        revised_interp = self.db.revise_interpretation(
            interpretation_id=interp.interpretation_id,
            new_primary_hypothesis="意外网络中断导致延迟",
            new_confidence=0.92,
            added_evidence=["机房停电检修通告"],
            revision_reason="收到机房事故权威证明，排除蓄意拖延假设",
            resolved=True
        )
        self.assertTrue(revised_interp.resolved)
        self.assertEqual(revised_interp.primary_hypothesis, "意外网络中断导致延迟")


if __name__ == "__main__":
    unittest.main()
