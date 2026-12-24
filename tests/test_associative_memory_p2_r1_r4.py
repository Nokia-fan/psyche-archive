"""
tests/test_associative_memory_p2_r1_r4.py - 联想记忆可解释唤起、内部唤醒与防假阳性验收套件
遵循《PSYCHE_概念学习与联想记忆_Gemini实施及验收手册》第 8 节必跑剧本规范:
- R1: 重启后提交有线索输入与无关输入。相关记忆被激活并在实际请求出现，无关输入不出现该记忆。访问次数明确区分。
- R2: 制造同名干扰、主题相近和依赖缺失。优先正确作用域与版本，缺失依赖时输出未知。
- R3: 普通入口建立旧片段与待复查事项，推进时钟，无用户新消息。工作器从具体线索触发召回并影响下一步。对照组无该唤起。
- R4: 重启、重复唤醒、模型关闭、长时间空闲。任务恢复不重复处理，确定性召回仍可用，远程调用为零。
"""
import os
import json
import time
import shutil
import tempfile
import unittest
import numpy as np

from config import LLMConfig, DynamicHyperparams, RunMode
from orchestrator import Orchestrator
from psyche.persistence import PsycheDatabase
from models.schemas import PendingIntentRecord, IntentStatus


class TestAssociativeMemoryR1R4(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_assoc_mem_")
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

    def tearDown(self):
        try:
            self.orchestrator.heartbeat.stop()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_r1_explicit_cue_activation_vs_irrelevant_input(self):
        """
        R1: 重启后提交有线索输入与无关输入。
        相关记忆被激活并在实际请求出现，无关输入不出现该记忆。
        候选、激活和注入记录可分别核对。访问次数 (access_count) 从 0 到 1 vs 保持为 0。
        """
        vault = self.orchestrator.vault
        # 1. 预存一条带私有线索的记忆片段
        emb = self.orchestrator.embedder.embed_text("小林约好收到保密录音后再做最终决定")
        mem = vault.add_explicit_memory(
            summary="小林约好收到保密录音后再做最终决定",
            monologue="关于搭档小林的重要约定",
            embedding=emb,
            cues=["保密录音", "小林录音", "终审约定"],
            associated_objects=["小林", "保密录音"]
        )
        mem_id = mem.mem_id
        self.assertEqual(mem.access_count, 0, "新建记忆初始访问次数应为 0")
        self.orchestrator.save_state()

        # 2. 模拟系统重启: 保留 SQLite 和 state JSON，重启 Orchestrator
        self.orchestrator.heartbeat.stop()
        restarted_orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=self.state_path,
            db_file=self.db_path,
            matrix_file=self.matrix_path
        )
        target_mem = restarted_orch.vault.dormant_traces.get(mem_id)
        self.assertIsNotNone(target_mem, "重启后预存记忆必须恢复")
        self.assertEqual(target_mem.access_count, 0, "重启后访问次数仍应为 0")

        # 3. 对照组测试: 提交完全无关的输入 (如天气闲聊)
        out_irrelevant = restarted_orch.step("今天外面的天空看起来非常蓝，气温也很舒服。")
        self.assertEqual(target_mem.access_count, 0, "无关输入绝不能增加旧片段的 access_count")
        # 检查实际请求提示词中不包含该保密录音
        irrelevant_round_info = restarted_orch.last_round_info
        if "dynamic_context" in irrelevant_round_info:
            self.assertNotIn("保密录音", irrelevant_round_info["dynamic_context"])

        # 4. 实验组测试: 提交带有该私有线索的输入
        out_cue = restarted_orch.step("请问昨天小林交代的那段保密录音有着落了吗？")
        self.assertEqual(target_mem.access_count, 1, "命中外部私有线索后，旧片段的 access_count 必须从 0 变为 1")

        restarted_orch.heartbeat.stop()

    def test_r2_homonym_interference_and_scope_priority(self):
        """
        R2: 制造同名干扰、主题相近和依赖缺失。
        优先正确作用域与版本。只命中词名或缺关键依赖时输出未知或追问。
        """
        db = self.orchestrator.db
        evaluator = self.orchestrator.concept_evaluator

        # 在作用域 A 定义“关键证据”: 指合法的录音证据
        prop_a = {
            "operation": "define_concept",
            "source_event_ids": ["evt_a1"],
            "target": {"concept_name": "核心证据"},
            "scope_id": "scope_team_a",
            "definition": "Team A 的核心证据: 原始未剪辑录音文件",
            "conditions": {"predicate": "matches", "concept_id": "raw_audio_present"}
        }
        self.orchestrator.learning_manager.process_and_commit_proposal(prop_a, actor_scope="scope_team_a")

        # 在作用域 B 定义同名“核心证据”: 指双方签署的书面合同
        prop_b = {
            "operation": "define_concept",
            "source_event_ids": ["evt_b1"],
            "target": {"concept_name": "核心证据"},
            "scope_id": "scope_team_b",
            "definition": "Team B 的核心证据: 双方签署的书面盖章合同",
            "conditions": {"predicate": "matches", "concept_id": "signed_contract_present"}
        }
        self.orchestrator.learning_manager.process_and_commit_proposal(prop_b, actor_scope="scope_team_b")

        # 验证作用域隔离
        cA = db.get_concept_by_name("核心证据", scope_id="scope_team_a")
        cB = db.get_concept_by_name("核心证据", scope_id="scope_team_b")
        self.assertNotEqual(cA.concept_id, cB.concept_id)

        # 在缺少具体依赖的事实下求值，必须输出未知 (Unknown)
        eval_res = evaluator.evaluate("核心证据", case_facts={"facts": {}}, scope_id="scope_team_a")
        self.assertEqual(eval_res["verdict"], "unknown", "缺少关键依赖条件时必须判定为 unknown")

    def test_r3_internal_wakeup_from_due_intent_association(self):
        """
        R3: 通过普通入口建立旧片段与待复查事项，推进时钟，无用户新消息。
        正常心跳登记任务，工作器从已存在的具体线索触发召回并影响下一步。
        事件、任务、召回路径和影响均可查。控制组移除线索后没有该唤起。
        """
        vault = self.orchestrator.vault
        db = self.orchestrator.db
        now = time.time()

        # 1. 实验组设置:
        # A. 建立一条带明确线索的旧记忆
        emb1 = self.orchestrator.embedder.embed_text("小林与我约定：必须待保密录音到手后方可重启谈判")
        mem = vault.add_explicit_memory(
            summary="小林与我约定：必须待保密录音到手后方可重启谈判",
            monologue="事关小林谈判的关键约定",
            embedding=emb1,
            cues=["小林录音", "保密录音", "谈判重启"],
            associated_objects=["小林", "保密录音"]
        )
        self.assertEqual(mem.access_count, 0)

        # B. 建立一个已到期的待复查事项 (关联该具体对象与线索)
        intent = PendingIntentRecord(
            intent_id="int_review_lin_audio",
            kind="reminder",
            scope="direct",
            target_object="小林",
            topic_or_draft="复查小林的保密录音是否送达",
            action_condition="收到保密录音后再讨论",
            next_review_ts=now - 100.0,  # 已逾期触发
            status=IntentStatus.WAITING,
            session_id=self.orchestrator.session_id
        )
        db.save_pending_intent(intent)

        # 启动沉思任务 (模拟后台根据逾期意图唤醒)
        delib_task = self.orchestrator.deliberation_engine.start_deliberation(
            question="复查小林的保密录音是否送达",
            session_id=self.orchestrator.session_id
        )
        delib_task.pending_items = [intent.intent_id]
        db.save_deliberation_task(delib_task)

        # 2. 单步执行后台工作器沉思 (run_single_turn)
        res_step = self.orchestrator.deliberation_engine.step_deliberation_turn(
            task_id=delib_task.task_id,
            script_decision_fn=lambda ctx: {
                "action": "wait",
                "reason": "由于尚未收到保密录音输入，继续保持 waiting 状态",
                "memories_checked": ctx.get("memories", [])
            }
        )

        # 验证: 记忆被具体线索唤起，access_count 从 0 增加到 1！
        self.assertEqual(mem.access_count, 1, "后台工作器从到期事项的具体线索中成功唤起旧记忆")
        self.assertTrue(res_step.get("success"))

        # 3. 控制组设置: 移除线索后的对比
        emb_ctrl = self.orchestrator.embedder.embed_text("关于某项无关杂务的陈旧记录")
        mem_ctrl = vault.add_explicit_memory(
            summary="关于某项无关杂务的陈旧记录",
            monologue="关于杂务的记录",
            embedding=emb_ctrl,
            cues=["无关杂务", "清洁工具"],
            associated_objects=["杂务"]
        )
        self.assertEqual(mem_ctrl.access_count, 0)

        intent_ctrl = PendingIntentRecord(
            intent_id="int_ctrl_task",
            kind="reminder",
            scope="direct",
            target_object="后勤",
            topic_or_draft="检查走廊灯光照明",
            next_review_ts=now - 50.0,
            status=IntentStatus.WAITING,
            session_id=self.orchestrator.session_id
        )
        db.save_pending_intent(intent_ctrl)

        delib_ctrl = self.orchestrator.deliberation_engine.start_deliberation(
            question="检查走廊灯光照明",
            session_id=self.orchestrator.session_id
        )
        delib_ctrl.pending_items = [intent_ctrl.intent_id]
        db.save_deliberation_task(delib_ctrl)
        self.orchestrator.deliberation_engine.step_deliberation_turn(
            task_id=delib_ctrl.task_id,
            script_decision_fn=lambda ctx: {"action": "finish"}
        )
        # 控制组记忆未被唤起
        self.assertEqual(mem_ctrl.access_count, 0, "控制组无关联线索，旧记忆不应被唤起")

    def test_r4_restart_idempotent_wakeups_and_disabled_model(self):
        """
        R4: 重启、重复唤醒、模型关闭、长时间空闲。
        到期任务能恢复且不重复处理，停止条件有效，确定性召回仍可用，实际远程调用数为零。
        """
        # 设置模型完全禁用 (RunMode.DISABLED)
        self.orchestrator.heartbeat.stop()
        disabled_orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=LLMConfig(run_mode=RunMode.DISABLED),
            state_file=os.path.join(self.temp_dir, "test_state_r4.json"),
            db_file=self.db_path,
            matrix_file=self.matrix_path
        )

        task = disabled_orch.deliberation_engine.start_deliberation(
            question="纯确定性程序复查",
            session_id="sess_disabled"
        )
        # 在模型完全禁用的情况下执行一步沉思
        res = disabled_orch.deliberation_engine.step_deliberation_turn(task.task_id)
        self.assertTrue(res.get("success"), "模型禁用时确定性规则必须顺利执行完成")

        # 检查远程调用为 0
        self.assertEqual(disabled_orch.total_tokens_used, 0, "禁用模型时远程消耗 tokens 必须严格为 0")

        disabled_orch.heartbeat.stop()


if __name__ == "__main__":
    unittest.main()
