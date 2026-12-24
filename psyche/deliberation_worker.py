"""
psyche/deliberation_worker.py - 后台沉思工作器 (DeliberationWorker)
遵循 PSYCHE_认知内核大更新_Gemini实施手册.md 工单 1 规范:
1. 从服务入口创建一个受开关控制的工作器。默认使用单工作器；
2. 事务内按稳定顺序领取 (ORDER BY updated_at ASC, task_id ASC)，记录持有者和领取期限；
3. 支持重启后回收过期领取 (SQLite 条件更新持久抢占)；
4. 现有进程内锁仅保护快照和提交，模型或设备 I/O 放在锁外；
5. 每次工作有上限 (单轮让出)，公平让出前台和其他会话；
6. 仅在版本一致时提交；过期提案丢弃重读，重新排队有上限；
7. 失败结果不衍生外部动作；关闭服务时安全停止。
"""
import time
import uuid
import threading
from typing import Optional, Dict, Any


class DeliberationWorker:
    def __init__(
        self,
        orchestrator: Any,
        worker_id: Optional[str] = None,
        poll_interval_sec: float = 0.5,
        lease_sec: float = 120.0,
        enabled: bool = True
    ):
        self.orchestrator = orchestrator
        self.worker_id = worker_id or f"worker_{uuid.uuid4().hex[:6]}"
        self.poll_interval_sec = poll_interval_sec
        self.lease_sec = lease_sec
        self.enabled = enabled
        self.running = False
        self.thread: Optional[threading.Thread] = None

        # 统计计数
        self.turns_executed: int = 0
        self.tasks_completed: int = 0
        self.tasks_aborted: int = 0
        self._next_review_recovery = 0.0
        self.errors_count = 0
        self.last_error = None
        self._turn_lock = threading.Lock()
        self.recovery = None
        if getattr(orchestrator, 'db', None):
            from psyche.deliberation_recovery import DeliberationRecovery
            self.recovery = DeliberationRecovery(orchestrator.db, getattr(orchestrator, 'budget_ledger', None))

    def start(self):
        """启动后台工作线程"""
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(
            target=self._run_loop,
            daemon=True,
            name=f"DeliberationWorker-{self.worker_id}"
        )
        self.thread.start()

    def is_alive(self) -> bool:
        """检查工作线程是否处于活跃运行状态"""
        return self.running and self.thread is not None and self.thread.is_alive()

    def stop(self, timeout: float = 3.0):
        """安全停止后台工作线程，等待当前正在执行的单轮优雅结束"""
        self.running = False
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=timeout)
        if not self.thread or not self.thread.is_alive():
            with self.orchestrator.db._get_connection() as conn:
                conn.execute('''UPDATE deliberation_tasks SET claimed_by=NULL,claim_expires_at=NULL
                    WHERE claimed_by=? AND status!='running' ''',(self.worker_id,))

    def _run_loop(self):
        while self.running:
            if not self.enabled:
                time.sleep(self.poll_interval_sec)
                continue
            try:
                res = self.run_single_turn()
                if not res.get("handled"):
                    # 当前没有待处理任务，正常休眠等待，避免空转热循环
                    time.sleep(self.poll_interval_sec)
                else:
                    # 单轮处理完毕，极短让出 CPU 与会话，确保前台对话及其他工作器公平调度
                    time.sleep(0.01)
            except Exception as e:
                self.errors_count += 1
                self.last_error = {"type": type(e).__name__, "timestamp": time.time()}
                from psyche.live_logger import GLOBAL_LIVE_LOGS
                GLOBAL_LIVE_LOGS.record("system", "后台工作器异常", type(e).__name__,
                                        details=self.last_error, level="error")
                time.sleep(self.poll_interval_sec)

    def run_single_turn(self) -> Dict[str, Any]:
        # Both the worker thread and continuous runtime may request a turn.
        # They must share the same single-flight gate, including model I/O.
        if not self._turn_lock.acquire(blocking=False):
            return {'handled': False, 'reason': 'worker_busy'}
        try:
            return self._run_single_turn()
        finally:
            self._turn_lock.release()

    def _run_single_turn(self) -> Dict[str, Any]:
        """
        执行单个调度单位 (单轮思考):
        1. 回收过期领取；
        2. SQLite 原子抢占领取一个任务；
        3. 调用 step_deliberation_turn；
        4. 结算后更新统计与持久状态。
        """
        db = self.orchestrator.db
        kernel = getattr(self.orchestrator, 'local_kernel', None)
        if kernel is not None:
            return kernel.tick()
        engine = getattr(self.orchestrator, "deliberation_engine", None)
        if not engine:
            return {"handled": False, "reason": "no_engine"}

        # 1. 回收过期领取
        ledger = getattr(self.orchestrator, 'budget_ledger', None)
        if ledger and not ledger.model_call_status()['enabled']:
            return {'handled': False, 'reason': 'model_calls_paused'}
        idle = bool(ledger and ledger.token_idle_status().get('active'))
        if idle:
            cognition = getattr(self.orchestrator, 'cognition', None)
            if not cognition:
                return {'handled': False, 'reason': 'token_idle_cooldown'}
            cognition.schedule()
        if ledger:
            ledger.wake_due_deliberations()
        if self.recovery:
            self.recovery.wake_due()
        db.reclaim_expired_deliberation_claims()
        learner = getattr(self.orchestrator, "autonomous_learner", None)
        if learner and not idle and time.monotonic() >= self._next_review_recovery:
            self._next_review_recovery = time.monotonic() + 5
            learner.recover_unprocessed_clues()

        # 2. 持久抢占下一个可运行任务
        task = db.claim_next_deliberation_task(
            worker_id=self.worker_id,
            lease_sec=self.lease_sec,
            **({'external_only': True} if idle else {})
        )
        if not task:
            return {"handled": False, "reason": "no_claimable_task"}

        # 3. 执行单轮沉思
        # 内部已具备细粒度控制: 锁内取快照 -> 锁外模型/工具I/O -> 锁内原子提交
        turn_res = engine.step_deliberation_turn(
            task_id=task.task_id,
            worker_id=self.worker_id
        )

        self.turns_executed += 1
        status = turn_res.get("status")
        if status == "completed":
            self.tasks_completed += 1
        elif status in ("aborted", "paused_error"):
            self.tasks_aborted += 1

        return {
            "handled": True,
            "worker_id": self.worker_id,
            "task_id": task.task_id,
            "turn_result": turn_res
        }

    def get_status(self) -> Dict[str, Any]:
        """获取工作器状态"""
        return {
            "worker_id": self.worker_id,
            "running": self.running,
            "enabled": self.enabled,
            "turns_executed": self.turns_executed,
            "tasks_completed": self.tasks_completed,
            "tasks_aborted": self.tasks_aborted,
            "errors_count": self.errors_count,
            "last_error": self.last_error
        }
