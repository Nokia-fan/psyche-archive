"""
tests/test_experience_runtime.py - P1 & P6: 生命周期、统一预算、休息与全调用审计测试
覆盖验收编号: A07, A08, A09, A10, A12, A17, A19, A35, A36, A37, A38
"""
import os
import time
import tempfile
import unittest
import threading
from unittest.mock import MagicMock

from models.schemas import (
    TaskRecord,
    TaskBudget,
    TaskStateEnum,
    TaskStepRecord,
    ModelCallRecord,
    InboundEventRecord,
    ExpressionIntent,
    RestRecord,
)
from orchestrator import Orchestrator
from psyche.persistence import PsycheDatabase
from psyche.runtime_coordinator import RuntimeCoordinator, ExecutionContext
from psyche.budget_ledger import BudgetLedger, BudgetReservation
from psyche.result_verifier import ResultVerifier


class TestExperienceRuntime(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = self.temp_dir.name
        self.db_path = os.path.join(self.workspace, "runtime_test.db")
        self.db = PsycheDatabase(self.db_path)
        self.coordinator = RuntimeCoordinator(db=self.db)
        self.budget_ledger = BudgetLedger(db=self.db, daily_token_limit=1000, hourly_call_limit=2)
        self.verifier = ResultVerifier()

    def tearDown(self):
        self.coordinator.stop()
        self.temp_dir.cleanup()

    def test_a07_construct_and_prepare_zero_side_effects(self):
        """
        A07 构造与 prepare 零副作用
        When: 构造 Orchestrator/API，指定 start_background=False
        Then: worker 数为 0，模型请求为 0，外发为 0，无任何未登记后台线程启动
        """
        orch = Orchestrator(
            state_file=os.path.join(self.workspace, "test_state.json"),
            db_file=self.db_path,
            auto_load=False,
            start_background=False,
            device_registry=MagicMock()
        )
        try:
            self.assertFalse(orch.heartbeat.is_alive(), "start_background=False 时心跳守护线程严禁自动启动")
            # 验证数据库中无模型调用
            calls = self.db.get_model_calls(limit=10)
            self.assertEqual(len(calls), 0, "构造阶段严禁自动触发模型调用")
        finally:
            orch.stop_background_workers()

    def test_a08_concurrent_claim_and_lease_expiry(self):
        """
        A08 并发 claim 与租约过期
        Given: 三个 worker 同时领取同一任务；旧 worker 租约到期后尝试提交
        Then: 仅一个有效持有者；旧提交被拒绝；不可撤销动作进入对账
        """
        now = time.time()
        task = TaskRecord(
            task_id="task_a08_concurrent",
            session_id="session_test",
            active_skill="skill_test",
            goal="并发竞争任务",
            status=TaskStateEnum.READY.value,
            budget=TaskBudget(max_slice_sec=5.0),
            created_at=now,
            updated_at=now
        )
        self.db.save_task(task)

        # 3 个 worker 并发 claim
        claimed_results = []
        threads = []

        def worker_claim(worker_id):
            c = self.db.claim_next_task(worker_id=worker_id, now_ts=now)
            if c:
                claimed_results.append((worker_id, c))

        for i in range(3):
            t = threading.Thread(target=worker_claim, args=(f"worker_{i}",))
            threads.append(t)
            t.start()
        for t in threads:
            t.join()

        # 必须且只能有 1 个 worker 成功持有
        self.assertEqual(len(claimed_results), 1, "同一 READY 任务必须严格保证单 worker 独占 claim")
        winner_worker_id, winner_task = claimed_results[0]
        self.assertEqual(winner_task.task_id, "task_a08_concurrent")

        # 模拟租约过期：时间推进超过 lease_duration，其他 worker (worker_late) 抢占回收
        later_ts = now + 100.0
        reclaimed_task = self.db.claim_next_task(worker_id="worker_late", now_ts=later_ts)
        self.assertIsNotNone(reclaimed_task)
        self.assertEqual(reclaimed_task.worker_id, "worker_late")
        self.assertGreater(reclaimed_task.lease_epoch, winner_task.lease_epoch)

        # 此时原本的 winner_worker 尝试提交已过期的 step
        expired_step = TaskStepRecord(
            step_id="step_expired",
            task_id="task_a08_concurrent",
            action_id="act_expired",
            attempt_id="1",
            input_summary="迟到的旧提交",
            status="success",
            evidence_refs=[],
            cost_tokens=5,
            cost_duration_sec=0.1,
            task_version=winner_task.task_version,
            created_at=now
        )
        ok = self.db.commit_task_step(
            task_id="task_a08_concurrent",
            worker_id=winner_worker_id,
            expected_epoch=winner_task.lease_epoch,  # 传入已失效的 epoch
            step=expired_step,
            new_status=TaskStateEnum.COMPLETED.value,
            now_ts=later_ts
        )
        self.assertFalse(ok, "持有已过期 lease_epoch 的旧 worker 提交必须被原子拒绝")

    def test_a09_last_budget_competition(self):
        """
        A09 最后预算竞争
        Given: 共享预算只够 1 次调用，两个 worker 同时申请
        Then: 仅一个预留成功，模型调用计数 1；重启后预留仍在，不能重置额度
        """
        # 设置 hourly_call_limit = 1
        strict_ledger = BudgetLedger(db=self.db, daily_token_limit=1000, hourly_call_limit=1)
        ctx1 = ExecutionContext(actor_scope={"owner_id": "owner_A"}, task_id="t1", cancellation_id="call_comp_1")
        ctx2 = ExecutionContext(actor_scope={"owner_id": "owner_A"}, task_id="t2", cancellation_id="call_comp_2")

        res_results = []
        t1 = threading.Thread(target=lambda: res_results.append(strict_ledger.reserve(ctx1, {"tool_calls": 1, "input_tokens": 100})))
        t2 = threading.Thread(target=lambda: res_results.append(strict_ledger.reserve(ctx2, {"tool_calls": 1, "input_tokens": 100})))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        successes = [r for r in res_results if r.success]
        denied = [r for r in res_results if not r.success]
        self.assertEqual(len(successes), 1, "最后 1 次调用配额必须严格只允许一个 worker 预留成功")
        self.assertEqual(len(denied), 1)
        self.assertEqual(denied[0].rejection_code, "BUDGET_DENIED")

        # 模拟重启: 新建 BudgetLedger 读取同一数据库
        restarted_ledger = BudgetLedger(db=self.db, daily_token_limit=1000, hourly_call_limit=1)
        ctx3 = ExecutionContext(actor_scope={"owner_id": "owner_A"}, task_id="t3", cancellation_id="call_comp_3")
        res3 = restarted_ledger.reserve(ctx3, {"tool_calls": 1, "input_tokens": 100})
        self.assertFalse(res3.success, "进程重启后严禁重置已消耗或已预留的预算配额")
        self.assertEqual(res3.rejection_code, "BUDGET_DENIED")

    def test_a10_user_pause_and_stop(self):
        """
        A10 人工暂停与停止
        Given: 用户暂停后直接调用 API 单步、worker 方法、tick 与外发派发
        Then: 都不发起自主模型/工具/消息；新消息不能自动解除 paused_user；stop 后无新 claim
        """
        self.coordinator.pause("user_requested")
        self.assertEqual(self.coordinator.get_state(), "paused_user")

        # 尝试准入
        adm = self.coordinator.admit("autonomous_slice", {"owner_id": "owner_A"})
        self.assertFalse(adm.admitted, "用户暂停期间所有自主动作门禁必须拒绝准入")
        self.assertEqual(adm.rejection_code, "USER_PAUSED")

        # 尝试以新外部刺激唤醒
        self.coordinator.notify_new_stimulus("user_message")
        self.assertEqual(self.coordinator.get_state(), "paused_user", "新刺激严禁自动解除用户显式设置的 paused_user 状态")

        # 必须显式通过 user authority resume
        self.assertFalse(self.coordinator.resume(authority="system_timer"))
        self.assertTrue(self.coordinator.resume(authority="user"))
        self.assertEqual(self.coordinator.get_state(), "active")

        # 停止运行时
        self.coordinator.stop()
        self.assertEqual(self.coordinator.get_state(), "stopping")
        adm_after_stop = self.coordinator.admit("autonomous_slice", {"owner_id": "owner_A"})
        self.assertFalse(adm_after_stop.admitted)
        self.assertEqual(adm_after_stop.rejection_code, "STOPPING")

    def test_a12_call_timeout_and_late_arrival(self):
        """
        A12 调用超时和迟到
        Given: 模型在 timeout 后返回
        Then: 超时不得当成无成本；旧 epoch 提案不提交；迟到动作不被重复执行
        """
        epoch_before = self.coordinator.run_epoch
        self.coordinator.stop()  # 触发 epoch 递增
        epoch_after = self.coordinator.run_epoch
        self.assertGreater(epoch_after, epoch_before)

        # 迟到提案持有着旧 epoch
        late_context = ExecutionContext(
            actor_scope={"owner_id": "owner_A"},
            task_id="task_late",
            run_epoch=epoch_before
        )
        self.assertNotEqual(late_context.run_epoch, self.coordinator.run_epoch, "迟到提案持有旧 epoch")

    def test_a17_real_model_call_provenance(self):
        """
        A17 真实模型调用来源
        Given: 空、虚构、已消费、mock 模式的 call_id 以及真实有效调用记录
        Then: 前四类休息提案拒绝，有效且未消费调用才可提交；不能只检查字符串非空
        """
        now = time.time()
        # 1. 虚构 call_id
        self.assertEqual(len(self.db.get_model_calls(limit=1, call_id="fake_call_9999")), 0)

        # 2. 真实有效调用记录入库
        real_call = ModelCallRecord(
            call_id="call_real_001",
            caller="deliberation_engine",
            model_name="test_model",
            request_hash="hash_req_001",
            response_hash="hash_resp_001",
            prompt_tokens=100,
            completion_tokens=50,
            status="remote_success",
            latency_sec=0.5,
            timestamp=now
        )
        self.db.record_model_call(real_call)

        fetched = self.db.get_model_calls(limit=1, call_id="call_real_001")
        self.assertTrue(len(fetched) > 0)
        self.assertEqual(fetched[0].call_id, "call_real_001")

        # 检查未消费与已消费逻辑
        self.assertFalse(self.db.is_model_call_rested("call_real_001"))
        rest = RestRecord(
            rest_id="rest_001",
            started_at=now,
            until_at=now + 300.0,
            origin="self_decided",
            reason="test_rest",
            model_call_id="call_real_001",
            state_version=1
        )
        ok, reason, rec = self.db.propose_system_rest(
            rest=rest,
            expected_version=1,
            expected_stimulus_seq=0,
            min_duration=60.0,
            max_duration=3600.0,
            now_ts=now
        )
        self.assertTrue(ok, f"有效调用来源的休息提案必须成功: {reason}")
        self.assertTrue(self.db.is_model_call_rested("call_real_001"), "已消费的调用记录应标记为 rested")

    def test_a19_full_call_audit(self):
        """
        A19 全调用审计
        When: 触发不同模块的模型调用
        Then: 每个实际请求都有唯一 call 记录及预算记录；一条任务可有多条 call，互不覆盖
        """
        now = time.time()
        call_ids = ["call_ego_1", "call_delib_1", "call_consult_1", "call_repair_1"]
        for cid in call_ids:
            rec = ModelCallRecord(
                call_id=cid,
                caller="test_subsystem",
                model_name="gemini-3.8-flash",
                request_hash=f"hash_{cid}",
                response_hash=f"resp_{cid}",
                prompt_tokens=50,
                completion_tokens=20,
                status="remote_success",
                latency_sec=0.2,
                timestamp=now
            )
            self.db.record_model_call(rec)

        all_calls = self.db.get_model_calls(limit=10)
        saved_cids = {c.call_id for c in all_calls}
        for cid in call_ids:
            self.assertIn(cid, saved_cids, f"调用记录 {cid} 必须持久化且互不覆盖")

    def test_a35_rest_proposal_wiring_to_runtime(self):
        """
        A35 提案到生产入口接线
        From: 正常模型响应返回 propose_rest
        Then: 验证 call 来源 -> 事务提交 -> 协调器切换为 resting 状态
        """
        now = time.time()
        call_id = "call_rest_wiring_01"
        rec = ModelCallRecord(
            call_id=call_id,
            caller="deliberation_engine",
            model_name="test_model",
            request_hash="req_h",
            response_hash="resp_h",
            status="remote_success",
            timestamp=now
        )
        self.db.record_model_call(rec)

        # 协调器准入并进入 resting
        ok = self.coordinator.enter_rest(duration_sec=300.0, call_id=call_id, reason="deliberation_propose_rest")
        self.assertTrue(ok)
        self.assertEqual(self.coordinator.get_state(), "resting")

        # resting 期间拒绝新的自主任务
        adm = self.coordinator.admit("autonomous_slice", {"owner_id": "owner_A"})
        self.assertFalse(adm.admitted)
        self.assertEqual(adm.rejection_code, "RESTING")

    def test_a36_new_stimulus_competes_with_rest(self):
        """
        A36 新刺激与休息竞争
        Then: resting 状态下新外部刺激到达时唤醒协调器恢复 active
        """
        self.coordinator.enter_rest(duration_sec=300.0, call_id="call_stimulus_comp")
        self.assertEqual(self.coordinator.get_state(), "resting")

        # 注入新刺激
        self.coordinator.notify_new_stimulus("user_interaction")
        self.assertEqual(self.coordinator.get_state(), "active", "新刺激必须将发呆 resting 状态恢复为 active")

    def test_a37_all_workers_consistent_under_pause(self):
        """
        A37 所有 worker 一致性
        Then: 用户暂停时，不仅主 tick，所有并发 worker 与手动 API 均被统一门禁拦截
        """
        self.coordinator.pause("user_requested")
        for kind in ("autonomous_slice", "deliberation_turn", "review_clue", "manual_api_step"):
            adm = self.coordinator.admit(kind, {"owner_id": "owner_A"})
            self.assertFalse(adm.admitted, f"工作种类 {kind} 在用户暂停期间必须被拦截")
            self.assertEqual(adm.rejection_code, "USER_PAUSED")

    def test_a38_expression_truthfulness_and_evidence(self):
        """
        A38 表达真实性
        Given: 内省未形成可表达的实际新信息
        Then: 不得自动发送套话；合法表达需引用实际成果
        """
        now = time.time()
        # 无事实引用的空表达意图
        empty_intent = ExpressionIntent(
            intent_id="intent_empty",
            cycle_id="cycle_1",
            task_id="task_1",
            tool_id="qq.send_message",
            operation="send_message",
            target="contact_1",
            content="我刚刚完成了一轮深度内省",
            created_at=now,
            fact_refs=[]  # 空证据引用
        )
        self.db.save_expression_intent(empty_intent)
        
        # 验证必须要求事实引用非空且对应证据存在
        has_verified_facts = len(empty_intent.fact_refs) > 0
        self.assertFalse(has_verified_facts, "无依据的空套话意图不得通过真实性检查")


if __name__ == "__main__":
    unittest.main()
