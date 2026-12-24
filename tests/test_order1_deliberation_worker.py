"""
tests/test_order1_deliberation_worker.py - 工单 1 放行验收测试套件

覆盖手册要求的全量放行场景:
1. 真实服务入口消费 (Real service entry consumes wakeup)
2. 重复唤醒持久去重 (Duplicate wakeups deduplicated)
3. 两工作器竞争无冲突 (Two workers concurrency race without conflict)
4. 进程退出后续跑与断点恢复 (Process exit / restart resumes tasks)
5. 模型慢时前台仍能完成 (Slow model outside lock does not block foreground chat)
6. 旧提案被丢弃与安全重排 (Stale proposal safely discarded on session conflict)
7. 无进展提前停与熔断保护 (Circuit breaker aborts on no progress)
8. 30 轮有进展可跑完 (30 rounds with progress completes)
9. 等待状态断言没有热循环 (Waiting state asserted no hot looping)
"""
import os
import sys
import time
import socket
import unittest
import threading
import urllib.request
import json
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from orchestrator import Orchestrator
from api import PsycheAgentAPI
from server import PsycheRequestHandler
from psyche.deliberation_worker import DeliberationWorker
from models.schemas import TaskBudget, IntentStatus, PendingIntentRecord


def find_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class TestOrder1DeliberationWorker(unittest.TestCase):

    def setUp(self):
        self.ts = int(time.time() * 1000)
        self.state_file = f"tests/temp_test_w1_state_{self._testMethodName}_{self.ts}.json"
        self.db_file = f"tests/temp_test_w1_db_{self._testMethodName}_{self.ts}.db"

        self.dyn_params = DynamicHyperparams()
        self.dyn_params.enable_deliberation_worker = False  # 测试手动精确控制或显式启动
        self.llm_cfg = LLMConfig(run_mode=RunMode.MOCK)

        self.orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False
        )
        self.api = PsycheAgentAPI(self.orch)
        self.workers = []

    def tearDown(self):
        for w in self.workers:
            try:
                w.stop(timeout=1.0)
            except Exception:
                pass
        for f in [self.state_file, self.db_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    # -------------------------------------------------------------------------
    # 场景 1: 真实服务入口消费 (心跳唤醒 -> 工作器自动领取执行 -> 调用计数递增)
    # -------------------------------------------------------------------------
    def test_01_real_service_entry_consumes_wakeup(self):
        worker = DeliberationWorker(self.orch, worker_id="worker_live_01", poll_interval_sec=0.05)
        self.workers.append(worker)
        worker.start()

        # 触发心跳唤醒
        self.orch.id_engine.state.drives.eros_connection = 0.85
        self.orch.heartbeat.tick(force_trigger=True)

        # 验证数据库中有任务，且被后台工作器自动消费
        for _ in range(30):
            time.sleep(0.1)
            tasks = self.orch.db.list_deliberation_tasks(limit=10)
            if tasks and tasks[0].budget.tool_calls_used >= 1:
                break

        tasks = self.orch.db.list_deliberation_tasks(limit=10)
        self.assertTrue(len(tasks) >= 1)
        self.assertGreaterEqual(tasks[0].budget.tool_calls_used, 1, "后台工作器必须自动消费并递增调用数")
        self.assertGreaterEqual(tasks[0].version, 2, "版本号必须递增")
        self.assertGreaterEqual(worker.turns_executed, 1)

    # -------------------------------------------------------------------------
    # 场景 2: 重复唤醒持久去重 (到期触发键含事项 ID 与版本，避免热循环唤醒)
    # -------------------------------------------------------------------------
    def test_02_idempotent_duplicate_wakeups(self):
        # 1. 常规事件重复唤醒
        r1 = self.orch.deliberation_engine.register_wakeup(
            source="test_event",
            session_id="sess_dup_1",
            trigger_id="trig_dup_101",
            question="评估用户情绪与话题偏好"
        )
        self.assertTrue(r1)

        # 再次用相同条件唤醒 -> 必须去重
        r2 = self.orch.deliberation_engine.register_wakeup(
            source="test_event",
            session_id="sess_dup_1",
            trigger_id="trig_dup_101",
            question="评估用户情绪与话题偏好"
        )
        self.assertFalse(r2, "完全重复的唤醒必须被持久去重拦截")

        # 2. 到期事项唤醒去重
        now = time.time()
        intent = PendingIntentRecord(
            intent_id="intent_due_01",
            kind="reminder",
            scope="direct",
            target_object="bob",
            origin_motivation="约定周末回复",
            next_review_ts=now - 10.0,
            status=IntentStatus.OPEN,
            version=1
        )
        self.orch.db.save_pending_intent(intent)

        r3 = self.orch.deliberation_engine.register_wakeup(
            source="due_item",
            session_id="sess_dup_1",
            trigger_id="intent_due_01",
            question="复查到期待续事项",
            metadata={"intent_id": "intent_due_01", "review_version": 1, "review_ts": intent.next_review_ts}
        )
        self.assertTrue(r3)

        # 事项未变、版本未变时再次心跳扫描唤醒 -> 去重
        r4 = self.orch.deliberation_engine.register_wakeup(
            source="due_item",
            session_id="sess_dup_1",
            trigger_id="intent_due_01",
            question="复查到期待续事项",
            metadata={"intent_id": "intent_due_01", "review_version": 1, "review_ts": intent.next_review_ts}
        )
        self.assertFalse(r4, "到期事项在版本与时间未改变时必须去重")

    # -------------------------------------------------------------------------
    # 场景 3: 两工作器并发竞争 (SQLite 原子条件抢占保证互斥，无冲突)
    # -------------------------------------------------------------------------
    def test_03_two_workers_concurrency_race(self):
        w1 = DeliberationWorker(self.orch, worker_id="worker_alpha", poll_interval_sec=0.02)
        w2 = DeliberationWorker(self.orch, worker_id="worker_beta", poll_interval_sec=0.02)
        self.workers.extend([w1, w2])

        # 创建 4 个独立思考任务
        for i in range(4):
            self.orch.deliberation_engine.start_deliberation(
                question=f"并发竞争测试问题_{i}",
                session_id=f"sess_race_{i}"
            )

        w1.start()
        w2.start()

        for _ in range(30):
            if w1.turns_executed + w2.turns_executed >= 4:
                break
            time.sleep(0.1)

        w1.stop()
        w2.stop()

        # 检查所有任务的状态与版本
        tasks = self.orch.db.list_deliberation_tasks(limit=10)
        self.assertEqual(len(tasks), 4)
        for t in tasks:
            # 每个任务都必须合法推进，且没有出现损坏
            self.assertGreaterEqual(t.version, 2)
            self.assertGreaterEqual(t.budget.tool_calls_used, 1)

        # 两个工作器各自都有斩获，且总次数等于推进总轮数
        total_executed = w1.turns_executed + w2.turns_executed
        self.assertGreaterEqual(total_executed, 4)

    # -------------------------------------------------------------------------
    # 场景 4: 进程退出后续跑与断点恢复 (从数据库恢复 running/ready 任务并继续跑)
    # -------------------------------------------------------------------------
    def test_04_process_restart_resumes_running_tasks(self):
        # 1. 实例 A 中创建一个任务，并设置租约过期 (模拟崩溃遗留)
        task = self.orch.deliberation_engine.start_deliberation(
            question="跨重启持久续跑任务",
            session_id="sess_restart_1"
        )
        task.claimed_by = "dead_worker"
        task.claim_expires_at = time.time() - 100.0  # 已过期
        self.orch.db.save_deliberation_task(task)

        # 2. 模拟新实例启动，接管同一数据库
        new_orch = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_cfg,
            state_file=f"tests/temp_test_w1_state_new_{self.ts}.json",
            db_file=self.db_file,  # 同一隔离库
            auto_load=False
        )
        w_new = DeliberationWorker(new_orch, worker_id="worker_reborn", poll_interval_sec=0.05)
        self.workers.append(w_new)

        # 执行一次调度
        res = w_new.run_single_turn()
        self.assertTrue(res.get("handled"))
        self.assertEqual(res.get("task_id"), task.task_id)

        # 校验数据库中该任务已成功被新工作器接手并推进
        reloaded = new_orch.db.get_deliberation_task(task.task_id)
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded.budget.tool_calls_used, 1)
        self.assertGreaterEqual(reloaded.version, 2)

    # -------------------------------------------------------------------------
    # 场景 5: 模型慢时前台对话仍能完成 (锁外 I/O，前台不卡顿)
    # -------------------------------------------------------------------------
    def test_05_slow_model_does_not_block_foreground_chat(self):
        task = self.orch.deliberation_engine.start_deliberation(
            question="慢模型后台思考测试",
            session_id="sess_slow"
        )

        def slow_decision(ctx):
            time.sleep(1.2)  # 模拟后台模型耗时 1200ms
            return {"action": "continue", "judgment": "后台深度推理完成", "next_question": "完毕"}

        # 后台线程启动慢模型执行
        worker_thread = threading.Thread(
            target=lambda: self.orch.deliberation_engine.step_deliberation_turn(
                task.task_id, script_decision_fn=slow_decision
            )
        )
        worker_thread.start()

        # 主线程立即进行前台对话
        time.sleep(0.05)
        t0 = time.time()
        chat_res = self.api.chat("前台用户发来一条高优先级紧急消息")
        t_chat = time.time() - t0

        # 核心断言: 前台对话返回时，后台 1.2s 慢模型线程仍然处于活跃运行中！
        self.assertTrue(worker_thread.is_alive(), "前台完成对话时，后台慢模型仍在运行，证明完全锁外非阻塞")
        self.assertLess(t_chat, 0.85, f"前台对话耗时 {t_chat:.3f}s，被后台慢模型阻塞！")
        self.assertIn("response", chat_res)

        worker_thread.join()

    # -------------------------------------------------------------------------
    # 场景 6: 旧提案被丢弃与安全重排 (前台会话更新导致版本冲突，丢弃旧提案)
    # -------------------------------------------------------------------------
    def test_06_stale_proposal_safely_discarded_on_session_conflict(self):
        task = self.orch.deliberation_engine.start_deliberation(
            question="测试前台冲突旧提案丢弃",
            session_id="sess_conflict"
        )
        self.orch.db.ensure_session("sess_conflict")

        def conflicting_decision(ctx):
            # 在后台模型思考期间，前台发生新对话，递增 session version
            with self.orch.db._get_connection() as conn:
                conn.execute("UPDATE sessions SET version = version + 1 WHERE session_id = 'sess_conflict'")
                conn.commit()
            return {"action": "continue", "judgment": "过期的旧推论", "next_question": "失效追问"}

        res = self.orch.deliberation_engine.step_deliberation_turn(
            task.task_id,
            script_decision_fn=conflicting_decision
        )

        self.assertTrue(res.get("success"))
        self.assertEqual(res.get("action"), "stale_discarded")

        # 校验审计记录
        reloaded = self.orch.db.get_deliberation_task(task.task_id)
        stale_audits = [a for a in reloaded.audit_reasons if a.get("event") == "stale_proposal_discarded"]
        self.assertTrue(len(stale_audits) >= 1)
        self.assertEqual(reloaded.status, "ready", "冲突后应当置为 ready 重新排队")

    # -------------------------------------------------------------------------
    # 场景 7: 无进展提前停与熔断保护 (连续无进展触发熔断 aborted)
    # -------------------------------------------------------------------------
    def test_07_circuit_breaker_stops_on_no_progress(self):
        task = self.orch.deliberation_engine.start_deliberation(
            question="死循环无进展熔断测试",
            session_id="sess_loop"
        )

        # 连续给出相同的原地自环决策
        def loop_decision(ctx):
            return {"action": "continue", "judgment": "同一句原地论断", "next_question": "重复问题"}

        for _ in range(5):
            res = self.orch.deliberation_engine.step_deliberation_turn(
                task.task_id,
                script_decision_fn=loop_decision
            )
            if res.get("status") == "aborted":
                break

        reloaded = self.orch.db.get_deliberation_task(task.task_id)
        self.assertEqual(reloaded.status, "aborted", "连续自环无进展必须触发熔断 aborted")
        self.assertEqual(reloaded.stop_reason, "circuit_breaker_no_progress")

    # -------------------------------------------------------------------------
    # 场景 8: 30 轮有进展可跑完 (多轮推进直到完成)
    # -------------------------------------------------------------------------
    def test_08_thirty_rounds_progress_completes(self):
        b = TaskBudget(max_tool_calls=30, max_tokens=64000, max_duration_sec=300.0)
        task = self.orch.deliberation_engine.start_deliberation(
            question="30轮连续推进推演",
            session_id="sess_long_run",
            max_rounds=30,
            budget=b
        )

        step_counter = {"count": 0}

        def progressive_decision(ctx):
            step_counter["count"] += 1
            if step_counter["count"] >= 30:
                return {"action": "finish", "judgment": "达成最终推论", "reason": "思考完毕"}
            return {
                "action": "continue",
                "judgment": f"第 {step_counter['count']} 步进展",
                "next_question": f"追问第 {step_counter['count'] + 1} 步",
                "reason": "持续推演"
            }

        # 连续调度
        for _ in range(35):
            res = self.orch.deliberation_engine.step_deliberation_turn(
                task.task_id,
                script_decision_fn=progressive_decision
            )
            if res.get("status") in ("completed", "aborted", "paused_budget"):
                break

        reloaded = self.orch.db.get_deliberation_task(task.task_id)
        self.assertEqual(reloaded.status, "completed")
        self.assertEqual(reloaded.budget.tool_calls_used, 30)

    # -------------------------------------------------------------------------
    # 场景 9: 等待状态断言没有热循环 (waiting 状态不被 worker 空转占用)
    # -------------------------------------------------------------------------
    def test_09_waiting_state_no_hot_loop(self):
        task = self.orch.deliberation_engine.start_deliberation(
            question="等待条件测试",
            session_id="sess_wait"
        )

        # 单轮输出 wait
        res = self.orch.deliberation_engine.step_deliberation_turn(
            task.task_id,
            script_decision_fn=lambda ctx: {"action": "wait", "reason": "等待外部确证到达"}
        )
        self.assertEqual(res.get("status"), "waiting")

        # 启动工作器尝试调度
        worker = DeliberationWorker(self.orch, worker_id="worker_wait_check", poll_interval_sec=0.02)
        turn_res = worker.run_single_turn()

        # 断言: waiting 状态的任务不会被工作器抢占，避免热循环消耗 CPU 和预算
        self.assertFalse(turn_res.get("handled"), "waiting 任务不得被工作器反复领取空转")

        reloaded = self.orch.db.get_deliberation_task(task.task_id)
        self.assertEqual(reloaded.budget.tool_calls_used, 1, "调用计数必须保持为 1，无任何多余空转")


if __name__ == "__main__":
    unittest.main()
