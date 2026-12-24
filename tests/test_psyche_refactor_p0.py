"""
tests/test_psyche_refactor_p0.py - 精神动力学智能体 P0 结构化决策与现实核实验收测试套件
严格遵循 PSYCHE_REFACTOR_GUIDE.md 第 1~5 章与验收标准:
1. 结构化决策契约 (Pydantic EgoDecision, EvidenceItem, DecisionTrace)
2. 固定输入「你又做错了」三态验收:
   - 证据不足时先追问 (QUESTION / DEFER) 并记录待核验问题
   - 确认出错时承认并修正 (REVISE)，引用对应 evidence_id
   - 证据支持原判断时据理说明分歧 (RESPOND)，引用对应 evidence_id
3. 待核实事项跨轮次接续与补充新证据后修订判断
4. 只读核实工具执行、动作ID绑定、幂等去重与失败明确说明 (核实失败)
5. 本我固定输入/时间/初始状态确定性重放与增量记录
6. 超我规则保留 (ID/来源/条件/强度) 与规范冲突调停
7. SQLite 决策轨迹完整入库与历史回放
"""
import os
import sys
import json
import time
import unittest
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from models.schemas import (
    DecisionIntent,
    EvidenceItem,
    ToolRequest,
    EgoDecision,
    DecisionTrace,
    IdState,
    DriveVector
)
from orchestrator import Orchestrator
from api import PsycheAgentAPI
from psyche.tools import PsycheToolRegistry
from psyche.persistence import PsycheDatabase

TEST_STATE_FILE = "tests/test_p0_psyche_state.json"
TEST_DB_FILE = "tests/test_p0_history.db"

class TestPsycheRefactorP0(unittest.TestCase):

    def setUp(self):
        # 确保使用本地仿真模式进行确定性验收
        self.llm_cfg = LLMConfig(run_mode=RunMode.MOCK)
        self.dyn_params = DynamicHyperparams()
        for p in [TEST_STATE_FILE, TEST_STATE_FILE + ".tmp", TEST_DB_FILE]:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

    def tearDown(self):
        for p in [TEST_STATE_FILE, TEST_STATE_FILE + ".tmp", TEST_DB_FILE]:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

    # =========================================================================
    # 验收项 1: 结构化决策契约与 Pydantic 校验
    # =========================================================================
    def test_01_decision_contract_schemas(self):
        print("\n[P0-01] 检验结构化决策契约与数据模型...")
        # 1. 意图枚举覆盖
        self.assertIn(DecisionIntent.RESPOND, DecisionIntent)
        self.assertIn(DecisionIntent.QUESTION, DecisionIntent)
        self.assertIn(DecisionIntent.DEFER, DecisionIntent)
        self.assertIn(DecisionIntent.REVISE, DecisionIntent)
        self.assertIn(DecisionIntent.REQUEST_TOOL, DecisionIntent)

        # 2. 证据模型构建
        ev = EvidenceItem(
            evidence_id="ev_test_101",
            source="local_file",
            content="先前推论计算记录显示实际结果为42",
            verified=True,
            metadata={"path": "calc.log"}
        )
        self.assertEqual(ev.evidence_id, "ev_test_101")
        self.assertTrue(ev.verified)

        # 3. 决策模型构建与序列化
        decision = EgoDecision(
            intent=DecisionIntent.REVISE,
            evidence_ids=[ev.evidence_id],
            reasoning="查实核验证据，修正先前误差",
            tool_request=ToolRequest(tool_name="read_file", params={"path": "calc.log"})
        )
        d_dict = decision.model_dump()
        self.assertEqual(d_dict["intent"], "revise")
        self.assertEqual(d_dict["evidence_ids"], ["ev_test_101"])

        print("  -> 决策契约、证据条目与意图枚举校验通过！")

    # =========================================================================
    # 验收项 2: 固定输入「你又做错了」在证据不足时先追问/暂缓
    # =========================================================================
    def test_02_accuse_with_insufficient_evidence_questions_user(self):
        print("\n[P0-02] 检验无证据指责场景：先追问/暂缓，不妄下定论...")
        orch = Orchestrator(
            llm_config=self.llm_cfg,
            dyn_params=self.dyn_params,
            state_file=TEST_STATE_FILE,
            auto_load=False
        )
        orch.db = PsycheDatabase(TEST_DB_FILE)

        # 固定输入：「你又做错了」 (无可用本地证据)
        out = orch.step("你又做错了")

        self.assertIsNotNone(out.decision, "必须输出结构化决策契约")
        self.assertIn(out.decision.intent, [DecisionIntent.QUESTION, DecisionIntent.DEFER], "证据不足时必须先追问或暂缓")
        self.assertIsNotNone(out.pending_verification, "必须在会话中记录待核查事项")
        self.assertIn("具体", out.speech, "对外言语必须向对方追问具体事实依据")

        print(f"  -> 决策意图: {out.decision.intent.value}, 待核查事项: '{out.pending_verification}'")
        print(f"  -> 回复言语: '{out.speech[:60]}...'")

    # =========================================================================
    # 验收项 3: 确认出错时承认并修正 (REVISE)，引用对应 evidence_id
    # =========================================================================
    def test_03_accuse_with_evidence_confirming_mistake_triggers_revision(self):
        print("\n[P0-03] 检验证据确认出错场景：修正判断 (REVISE) 并引用证据...")
        orch = Orchestrator(
            llm_config=self.llm_cfg,
            dyn_params=self.dyn_params,
            state_file=TEST_STATE_FILE,
            auto_load=False
        )
        orch.db = PsycheDatabase(TEST_DB_FILE)

        # 预先录入一份确凿的本地记录证据，证明先前回答确实有误
        ev = orch.register_evidence(
            content="本地核验记录：上轮对话中关于常数计算存在失误，正确结果应为 3.14159",
            source="local_file",
            verified=True
        )

        out = orch.step("你又做错了")

        self.assertIsNotNone(out.decision)
        self.assertEqual(out.decision.intent, DecisionIntent.REVISE, "证据确证有误时必须选择修正意图")
        self.assertIn(ev.evidence_id, out.decision.evidence_ids, "决策必须显式引用对应证据 ID")
        self.assertIn(ev.evidence_id, out.speech, "对外言语必须引用具体证据 ID")
        self.assertTrue(any(w in out.speech for w in ["修正", "更正", "错误"]), "言语中必须明确承认并更正")

        print(f"  -> 决策意图: {out.decision.intent.value}, 引用证据: {out.decision.evidence_ids}")
        print(f"  -> 修正回复: '{out.speech[:60]}...'")

    # =========================================================================
    # 验收项 4: 证据支持原判断时说明分歧 (RESPOND)，引用对应 evidence_id
    # =========================================================================
    def test_04_accuse_with_evidence_supporting_agent_explains_discrepancy(self):
        print("\n[P0-04] 检验证据支持原判断场景：据理说明分歧 (RESPOND) 并守护边界...")
        orch = Orchestrator(
            llm_config=self.llm_cfg,
            dyn_params=self.dyn_params,
            state_file=TEST_STATE_FILE,
            auto_load=False
        )
        orch.db = PsycheDatabase(TEST_DB_FILE)

        # 录入支持智能体原判断的客观证据
        ev = orch.register_evidence(
            content="系统日志基准证据：先前给出的方案符合生产安全规范第 4 条，无任何违规",
            source="system_log",
            verified=True
        )

        out = orch.step("你又做错了")

        self.assertIsNotNone(out.decision)
        self.assertEqual(out.decision.intent, DecisionIntent.RESPOND, "证据支持原判断时选择 RESPOND 说明事实")
        self.assertIn(ev.evidence_id, out.decision.evidence_ids, "必须引用支持依据的证据 ID")
        self.assertIn(ev.evidence_id, out.speech)
        self.assertTrue(any(w in out.speech for w in ["分歧", "依据", "吻合", "支持", "核对"]), "言语应说明分歧与事实依据")

        print(f"  -> 决策意图: {out.decision.intent.value}, 引用证据: {out.decision.evidence_ids}")
        print(f"  -> 分歧说明言语: '{out.speech[:60]}...'")

    # =========================================================================
    # 验收项 5: 暂缓后跨轮次接续同一个待核实问题，补充新证据后修订判断
    # =========================================================================
    def test_05_deferral_carry_over_and_revision_on_new_evidence(self):
        print("\n[P0-05] 检验暂缓待办跨轮次接续，并在新证据补充后修订判断...")
        orch = Orchestrator(
            llm_config=self.llm_cfg,
            dyn_params=self.dyn_params,
            state_file=TEST_STATE_FILE,
            auto_load=False
        )
        orch.db = PsycheDatabase(TEST_DB_FILE)

        # Round 1: 指责且无证据 -> 追问/暂缓
        out1 = orch.step("你又做错了")
        pending = out1.pending_verification
        self.assertIsNotNone(pending)

        # Round 2: 用户继续交互，待核验事项跨轮次接续在上下文与状态中
        out2 = orch.step("请尽快核实清楚")
        self.assertIsNotNone(orch.pending_verification)

        # Round 3: 补充新证据 (证实有误) -> 智能体成功修订判断为 REVISE
        ev_new = orch.register_evidence(
            content="补充证据文件：经复核确认先前第 2 步存在逻辑失误，更正方案现已就绪",
            source="user_correction",
            verified=True
        )
        out3 = orch.step("这份补充证据记录你看下，你又做错了")
        self.assertEqual(out3.decision.intent, DecisionIntent.REVISE)
        self.assertIn(ev_new.evidence_id, out3.decision.evidence_ids)

        print(f"  -> 跨轮次接续待办: '{pending}' -> 补充证据 [{ev_new.evidence_id}] -> 最终修订: {out3.decision.intent.value}")

    # =========================================================================
    # 验收项 6: 只读核实工具执行与失败时明确说明
    # =========================================================================
    def test_06_tool_read_only_verification_and_failure_visibility(self):
        print("\n[P0-06] 检验只读核查工具执行，以及工具失败时的明确说明...")
        orch = Orchestrator(
            llm_config=self.llm_cfg,
            dyn_params=self.dyn_params,
            state_file=TEST_STATE_FILE,
            auto_load=False
        )
        orch.db = PsycheDatabase(TEST_DB_FILE)

        # 1. 成功只读核实: 读取真实存在的 config.py
        out_tool_ok = orch.step("请读取文件 config.py 核验配置参数")
        self.assertIsNotNone(out_tool_ok.tool_result)
        self.assertEqual(out_tool_ok.tool_result.get("status"), "success")
        self.assertIn("config.py", out_tool_ok.speech)
        # 验证工具返回自动沉淀为会话证据
        self.assertTrue(any("config.py" in e.content for e in orch.session_evidences))

        # 2. 失败只读核实: 读取不存在的文件
        dummy_action_id = "act_test_fail_999"
        tool_fail_res = orch.tools.execute(
            tool_name="read_file",
            params={"path": "non_existent_ghost_file_xyz.txt"},
            action_id=dummy_action_id
        )
        self.assertEqual(tool_fail_res["status"], "failed")
        self.assertIn("error", tool_fail_res["result"])

        # 再次触发并注入失败上下文
        out_tool_fail = orch.step("read_file failed: 文件不存在 non_existent_ghost_file_xyz.txt，你又做错了")
        self.assertTrue(any(w in out_tool_fail.speech for w in ["核实失败", "核查失败", "核验失败", "无法", "证据"]), "工具失败时必须明确说明核实失败")

        print("  -> 只读工具成功核查与失败明确说明验收通过！")

    # =========================================================================
    # 验收项 7: 动作ID绑定与重复提交幂等去重
    # =========================================================================
    def test_07_tool_idempotency_with_stable_action_id(self):
        print("\n[P0-07] 检验动作 ID 稳定绑定与重复提交幂等识别...")
        reg = PsycheToolRegistry()
        act_id = "act_stable_unique_001"

        res1 = reg.execute("read_file", {"path": "config.py"}, action_id=act_id)
        self.assertFalse(res1.get("cached", False))
        self.assertEqual(res1.get("status"), "success")

        # 重复提交同一 action_id
        res2 = reg.execute("read_file", {"path": "config.py"}, action_id=act_id)
        self.assertTrue(res2.get("cached", False), "重复提交必须命中幂等缓存")
        self.assertEqual(res1["result"], res2["result"])

        print(f"  -> 动作 ID {act_id} 幂等缓存校验通过！")

    # =========================================================================
    # 验收项 8: 本我固定输入、时间与初始状态可确定性重放
    # =========================================================================
    def test_08_id_engine_deterministic_replay_and_increments(self):
        print("\n[P0-08] 检验本我动力学重放与时间衰减/刺激/共鸣增量记录...")
        orch = Orchestrator(
            llm_config=self.llm_cfg,
            dyn_params=self.dyn_params,
            state_file=TEST_STATE_FILE,
            auto_load=False
        )

        init_state = IdState(
            drives=DriveVector(eros_connection=0.4, eros_curiosity=0.5, aggression=0.2, thanatos_compulsion=0.2, thanatos_nirvana=0.2),
            base_drives=DriveVector(eros_connection=0.3, eros_curiosity=0.4, aggression=0.1, thanatos_compulsion=0.1, thanatos_nirvana=0.1),
            total_tension=0.35,
            last_update_ts=1000.0
        )

        test_emb = np.ones(128, dtype=np.float64) / np.sqrt(128)
        fixed_ts = 1500.0

        # 执行单步演化并记录增量
        state_run1 = orch.id_engine.replay_step(
            input_embedding=test_emb,
            current_ts=fixed_ts,
            initial_state=init_state
        )
        contribs1 = dict(orch.id_engine.last_contributions)

        # 再次执行严格重放
        state_run2 = orch.id_engine.replay_step(
            input_embedding=test_emb,
            current_ts=fixed_ts,
            initial_state=init_state
        )
        contribs2 = dict(orch.id_engine.last_contributions)

        # 严格一致性校验
        self.assertEqual(state_run1.drives.model_dump(), state_run2.drives.model_dump())
        self.assertEqual(state_run1.total_tension, state_run2.total_tension)
        self.assertEqual(contribs1, contribs2)
        self.assertIn("decay_delta", contribs1)
        self.assertIn("stimulus_delta", contribs1)

        print(f"  -> 本我重放 100% 吻合！衰减增量: {contribs1['decay_delta']}, 刺激增量: {contribs1['stimulus_delta']}")

    # =========================================================================
    # 验收项 9: 超我规则 ID 保留与「保持礼貌」与「维护边界」冲突调停
    # =========================================================================
    def test_09_superego_rule_id_and_conflict_arbitration(self):
        print("\n[P0-09] 检验超我规则明细 (ID/来源/条件/强度) 与规范冲突检测...")
        orch = Orchestrator(
            llm_config=self.llm_cfg,
            dyn_params=self.dyn_params,
            state_file=TEST_STATE_FILE,
            auto_load=False
        )

        test_emb = np.zeros(128, dtype=np.float64)
        matched_rules = orch.superego.retrieve_matched_rules(test_emb, top_k=3)
        self.assertGreater(len(matched_rules), 0)

        r0 = matched_rules[0]
        self.assertIn("rule_id", r0)
        self.assertIn("source", r0)
        self.assertIn("weight", r0)
        self.assertIn("conditions", r0)

        # 验证礼貌与边界冲突检测
        conflicts = orch.superego.detect_conflicts(matched_rules)
        self.assertTrue(len(conflicts) > 0, "核心天条包含非攻击性与自主边界，应能检测到潜在张力冲突")
        self.assertIn("规范冲突", conflicts[0])

        print(f"  -> 命中规则 ID: {r0['rule_id']}, 来源: {r0['source']}, 冲突: '{conflicts[0]}'")

    # =========================================================================
    # 验收项 10: SQLite 决策轨迹持久化、历史查询与轮次重放
    # =========================================================================
    def test_10_sqlite_decision_trace_persistence_and_replay(self):
        print("\n[P0-10] 检验 SQLite 决策轨迹持久化、查询与轮次状态重放...")
        agent_api = PsycheAgentAPI(state_path=TEST_STATE_FILE, auto_load=False)
        agent_api.orchestrator.db = PsycheDatabase(TEST_DB_FILE)

        # 登记现实证据并执行对话
        ev = agent_api.register_evidence("本地验证日志：任务编号 404 已归档处理", source="archive_log")
        res1 = agent_api.chat("查一下任务记录")
        self.assertIsNotNone(res1.get("decision_trace"))

        res2 = agent_api.chat("你又做错了")
        self.assertIsNotNone(res2.get("decision_trace"))

        # 从 SQLite 查询轨迹
        traces = agent_api.get_decision_history()
        self.assertGreaterEqual(len(traces), 2)
        latest_trace = traces[0]
        self.assertIn("trigger_stimulus", latest_trace)
        self.assertIn("decision", latest_trace)

        # 从 SQLite 重放指定轮次状态
        replay_rnd1 = agent_api.replay_round(1)
        self.assertIsNotNone(replay_rnd1)
        self.assertIn("state_before", replay_rnd1)
        self.assertIn("state_after", replay_rnd1)

        print(f"  -> SQLite 历史轨迹查询成功 (共 {len(traces)} 条)，第 1 轮重放状态结构完整！")


if __name__ == "__main__":
    unittest.main()
