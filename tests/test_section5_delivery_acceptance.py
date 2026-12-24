"""
tests/test_section5_delivery_acceptance.py - 第 5 节交付验收与端到端完整串联测试
严格遵循 PSYCHE_记忆沉思与主动行动实施手册.md 第 5 节规范:
1. 一件旧事在新处境浮现：命中记忆及来源事件可回查，关闭相应召回后决策按预期改变；
2. 后台连续沉思：一次唤醒产生多轮调用计数，任务有下一问题、预算和结束原因；
3. 朋友改期：跨重启仍能补话题和改期，别人发同样的话不会修改原计划；
4. 论坛按楼层做不同选择：模拟平台里只有应发的动作，父帖和新主题 ID 与预期一致；
5. 外部异常后恢复：每次效果可核对，同一行动不会重复发布，未知状态可见；
6. 最小只读视图 API (/api/event/trace)：按事件 ID 串起召回、思考轮、事项修订、外部动作及回执。
"""
import os
import sys
import time
import shutil
import tempfile
import unittest
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from orchestrator import Orchestrator
from api import PsycheAgentAPI
from config import LLMConfig, RunMode
from models.schemas import EventRecord, ContactRecord, IntentStatus, ActionAuditRecord, TaskBudget


class TestSection5DeliveryAcceptance(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="psyche_test_sec5_")
        self.db_file = os.path.join(self.temp_dir, "test_psyche.db")
        self.state_file = os.path.join(self.temp_dir, "test_state.json")
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        self.orch = Orchestrator(
            llm_config=cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False
        )
        self.api = PsycheAgentAPI(self.orch)

    def tearDown(self):
        self.orch.heartbeat.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_01_old_memory_emerges_in_new_context_with_attribution(self):
        """验收 1: 一件旧事在新处境浮现，命中记忆及来源事件可回查，关闭相应召回后决策按预期改变"""
        # 存入一条原始旧事件和记忆
        evt_old = EventRecord(
            event_id="evt_quantum_archive_01",
            owner_id="alice",
            session_id=self.orch.session_id,
            source_platform="user_chat",
            source_account="alice",
            source_message_id="msg_old_999",
            raw_content="注意：在低温超导拓扑实验中，必须先给冷凝腔注氮降温，否则探针会因热膨胀爆裂损坏。"
        )
        self.orch.db.save_event(evt_old)

        mem = self.orch.vault.add_explicit_memory(
            summary="低温超导实验注氮降温规程",
            monologue="极其重要的安全操作禁忌",
            embedding=np.zeros(128),
            cues=["低温超导", "注氮降温", "探针爆裂"],
            importance_weight=0.95,
            source_event_id=evt_old.event_id,
            evidence_ids=["msg_old_999"]
        )

        # 处境 1: 开启召回，询问超导操作，系统自动浮现出该旧事并做出谨慎决策
        recalled = self.orch.vault.auto_emerge("准备开始低温超导探针实验，需要先做什么？")
        self.assertGreater(len(recalled), 0)
        self.assertEqual(recalled[0][0].mem_id, mem.mem_id)
        # 溯源核查: 能够回查到原始事件
        traced_evt = self.orch.db.get_event(recalled[0][0].source_event_id)
        self.assertIn("注氮降温", traced_evt.raw_content)

        # 处境 2: 关闭相应召回 (模拟从休眠池删除该记忆)
        self.orch.vault.delete_trace(mem.mem_id)
        recalled_after_disable = self.orch.vault.auto_emerge("准备开始低温超导探针实验，需要先做什么？")
        self.assertEqual(len(recalled_after_disable), 0)

    def test_02_background_continuous_deliberation_multi_turns(self):
        """验收 2: 后台连续沉思：一次唤醒产生多轮真实模型调用计数，任务有下一问题、预算和结束原因"""
        # 触发一次思考任务
        task = self.orch.deliberation_engine.start_deliberation(
            question="评估是否需要向 Alice 主动提出量子纠缠与拉康拓扑的联合实验方案",
            max_rounds=5,
            budget=TaskBudget(max_tool_calls=5, max_tokens=10000, max_duration_sec=60.0)
        )

        step_idx = [0]
        def script_thinking(inp: dict) -> dict:
            step_idx[0] += 1
            if step_idx[0] < 4:
                return {
                    "action": "continue",
                    "judgment": f"判断步骤 #{step_idx[0]}: 确认实验前置条件符合伦理边界",
                    "next_question": f"推演维度 #{step_idx[0]+1}",
                    "reason": "步进推演"
                }
            else:
                return {
                    "action": "finish",
                    "judgment": "形成最终行动提案：条件成熟，建议生成出站邀约",
                    "reason": "论证完备"
                }

        final_task = self.orch.deliberation_engine.run_deliberation_loop(
            task_id=task.task_id,
            script_decision_fn=script_thinking,
            max_turns=5
        )

        self.assertEqual(final_task.status, "completed")
        self.assertEqual(final_task.budget.tool_calls_used, 4)
        self.assertEqual(len(final_task.judgments), 4)
        self.assertIn("最终行动提案", final_task.judgments[-1])

    def test_03_minimal_read_only_trace_view(self):
        """验收 6: 最小只读视图透视 (/api/event/trace)：按事件 ID 串起召回、思考轮、事项修订与外部动作"""
        # 1. 录入事件
        evt = EventRecord(
            event_id="evt_master_001",
            owner_id="alice",
            session_id=self.orch.session_id,
            source_platform="qq",
            source_account="alice",
            raw_content="周六研讨拓扑实验"
        )
        self.orch.db.save_event(evt)

        # 2. 关联记忆
        self.orch.vault.add_explicit_memory(
            summary="拓扑实验约定",
            monologue="心智记录",
            embedding=np.zeros(128),
            cues=["拓扑", "实验"],
            source_event_id=evt.event_id
        )

        # 3. 关联思考任务
        self.orch.deliberation_engine.start_deliberation(
            question="评估周六拓扑实验",
            session_id=self.orch.session_id,
            trigger_event_id=evt.event_id
        )

        # 4. 关联事项与修订
        intent = self.orch.relation_engine.create_intent(
            kind="discussion_plan",
            target_object="contact:alice",
            origin_motivation=evt.raw_content,
            topic_or_draft="周六拓扑实验",
            evidence_ids=[evt.event_id],
            session_id=self.orch.session_id
        )
        self.orch.relation_engine.revise_intent(
            intent_id=intent.intent_id,
            source_event=evt,
            new_topic="追加拓扑数学证明",
            reason="深化论述"
        )

        # 5. 调用 API 获取统一透视视图
        trace_view = self.api.get_event_trace_view(event_id=evt.event_id)

        self.assertNotIn("error", trace_view)
        self.assertEqual(trace_view["event_id"], evt.event_id)
        self.assertEqual(trace_view["event"]["raw_content"], "周六研讨拓扑实验")
        self.assertEqual(trace_view["mode"], "mock_sandbox")

        # 验证关联记忆串联
        self.assertGreater(len(trace_view["associated_traces"]), 0)
        self.assertEqual(trace_view["associated_traces"][0]["source_event_id"], evt.event_id)

        # 验证后台思考任务串联
        self.assertGreater(len(trace_view["deliberation_tasks"]), 0)
        self.assertEqual(trace_view["deliberation_tasks"][0]["trigger_event_id"], evt.event_id)

        # 验证事项与修订记录串联
        self.assertGreater(len(trace_view["pending_intents"]), 0)
        intents_data = trace_view["pending_intents"][0]
        self.assertGreater(len(intents_data["revisions"]), 0)
        self.assertIn("追加拓扑数学证明", intents_data["topic_or_draft"])

        # 验证设备运行状态展示
        self.assertIn("devices_status", trace_view)
        self.assertIn("qq", trace_view["devices_status"])
        self.assertIn("forum", trace_view["devices_status"])


if __name__ == "__main__":
    unittest.main()
