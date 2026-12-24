"""
psyche/runtime_coordinator.py - 全局生命周期、门禁调度与取消协调器
遵循实施手册第 3.1、8.1、8.2 节与接口细则:
1. 统一协调状态: active, resting, paused_user, paused_budget, stopping
2. 统一任务准入门禁: admit(work_kind, actor_scope, task_id)
3. 严格保护用户暂停: 处于 paused_user 时，新消息与心跳严禁自动解除
4. run_epoch 与 lease_epoch 统一维护与审计
"""
import time
import uuid
import threading
from typing import Dict, Any, Optional, List, Tuple
from pydantic import BaseModel, Field


class ExecutionContext(BaseModel):
    actor_scope: Dict[str, Any]
    task_id: Optional[str] = None
    task_version: int = 1
    lease_epoch: int = 1
    run_epoch: int = 1
    stimulus_seq: int = 1
    policy_version: int = 1
    reservation_refs: List[str] = Field(default_factory=list)
    cancellation_id: str = Field(default_factory=lambda: f"cancel_{uuid.uuid4().hex[:8]}")
    created_at: float = Field(default_factory=time.time)


class AdmissionTicket(BaseModel):
    admitted: bool
    context: Optional[ExecutionContext] = None
    rejection_code: Optional[str] = None
    reason: Optional[str] = None
    run_epoch: int = 1
    policy_version: int = 1


class RuntimeCoordinator:
    def __init__(
        self,
        db: Optional[Any] = None,
        clock: Optional[Any] = None,
        policy_version: int = 1
    ):
        self.db = db
        self.clock = clock or time.time
        self.policy_version = policy_version
        self._lock = threading.RLock()
        
        self.state: str = "active"  # active, resting, paused_user, paused_budget, stopping
        self.run_epoch: int = 1
        self.stimulus_seq: int = 1
        self.registered_workers: Dict[str, Any] = {}
        self.pause_reason: Optional[str] = None
        self.resting_until: Optional[float] = None

    def get_state(self) -> str:
        with self._lock:
            return self.state

    def start(self):
        with self._lock:
            if self.state in ("stopping", "paused_user"):
                # 如果用户明确暂停，start 不会盲目清除 paused_user
                if self.state == "paused_user":
                    return
            self.state = "active"

    def pause(self, reason: str = "user_requested"):
        with self._lock:
            if reason == "budget_exhausted":
                self.state = "paused_budget"
            else:
                self.state = "paused_user"
            self.pause_reason = reason

    def resume(self, authority: str = "user") -> bool:
        """
        恢复运行:
        若当前为 paused_user，只有明确的 authority='user' 才能解除；新事件/定时器严禁解除
        """
        with self._lock:
            if self.state == "paused_user":
                if authority != "user":
                    return False
            self.state = "active"
            self.pause_reason = None
            self.resting_until = None
            return True

    def enter_rest(self, duration_sec: float, call_id: str, reason: str = "rest_proposed") -> bool:
        """进入模型提议的 resting 状态"""
        with self._lock:
            if self.state in ("paused_user", "stopping"):
                return False
            self.state = "resting"
            now = self.clock()
            self.resting_until = now + duration_sec
            return True

    def stop(self, timeout: float = 2.0):
        """停止所有自主推进并推进全局 epoch，使在途过期提交失效"""
        with self._lock:
            self.state = "stopping"
            self.run_epoch += 1
            # 等待已注册 worker 退出
            for w_id, w_thread in list(self.registered_workers.items()):
                if hasattr(w_thread, "stop"):
                    try:
                        w_thread.stop(timeout=min(0.5, timeout))
                    except Exception:
                        pass
            self.registered_workers.clear()

    def register_worker(self, worker_id: str, thread_ref: Any = None):
        with self._lock:
            self.registered_workers[worker_id] = thread_ref

    def unregister_worker(self, worker_id: str):
        with self._lock:
            self.registered_workers.pop(worker_id, None)

    def notify_new_stimulus(self, source: str = "user") -> int:
        """登记新外部刺激，递增刺激序号，若处于 resting 则根据策略唤醒"""
        with self._lock:
            self.stimulus_seq += 1
            # 注意: 如果是 paused_user，绝对严禁自动唤醒
            if self.state == "resting":
                # 外部新刺激唤醒发呆
                self.state = "active"
                self.resting_until = None
            return self.stimulus_seq

    def admit(
        self,
        work_kind: str,
        actor_scope: Dict[str, Any],
        task_id: Optional[str] = None,
        task_version: int = 1,
        lease_epoch: int = 1
    ) -> AdmissionTicket:
        """
        统一准入门禁:
        所有 API 单步、worker claim、tick、后台巡检在发起模型/动作前必须先经此门禁
        """
        with self._lock:
            # 1. 检查协调器运行状态
            if self.state == "paused_user":
                return AdmissionTicket(
                    admitted=False,
                    rejection_code="USER_PAUSED",
                    reason="用户已显式暂停所有自主行动，严禁任何后台调用或派发",
                    run_epoch=self.run_epoch,
                    policy_version=self.policy_version
                )
            if self.state == "paused_budget":
                return AdmissionTicket(
                    admitted=False,
                    rejection_code="BUDGET_DENIED",
                    reason="预算已耗尽，已进入 paused_budget 停机保护状态",
                    run_epoch=self.run_epoch,
                    policy_version=self.policy_version
                )
            if self.state == "stopping":
                return AdmissionTicket(
                    admitted=False,
                    rejection_code="STOPPING",
                    reason="运行时正在关闭中 (stopping)，拒绝新任务准入",
                    run_epoch=self.run_epoch,
                    policy_version=self.policy_version
                )
            if self.state == "resting":
                now = self.clock()
                if self.resting_until and now < self.resting_until:
                    # 处于休息静息状态，拒绝自主模型请求
                    return AdmissionTicket(
                        admitted=False,
                        rejection_code="RESTING",
                        reason=f"程序正处于自主休息状态 (resting)，剩余 {round(self.resting_until - now, 1)} 秒",
                        run_epoch=self.run_epoch,
                        policy_version=self.policy_version
                    )
                else:
                    # 休息到期自然唤醒
                    self.state = "active"
                    self.resting_until = None

            # 2. 检查 scope 合法性
            if not actor_scope or not isinstance(actor_scope, dict) or "owner_id" not in actor_scope:
                return AdmissionTicket(
                    admitted=False,
                    rejection_code="SCOPE_DENIED",
                    reason="actor_scope 不完整或缺失 owner_id，拒绝准入",
                    run_epoch=self.run_epoch,
                    policy_version=self.policy_version
                )

            # 3. 签发合法的 ExecutionContext
            ctx = ExecutionContext(
                actor_scope=actor_scope,
                task_id=task_id,
                task_version=task_version,
                lease_epoch=lease_epoch,
                run_epoch=self.run_epoch,
                stimulus_seq=self.stimulus_seq,
                policy_version=self.policy_version,
                created_at=self.clock()
            )
            return AdmissionTicket(
                admitted=True,
                context=ctx,
                run_epoch=self.run_epoch,
                policy_version=self.policy_version
            )
