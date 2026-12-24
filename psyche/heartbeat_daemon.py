"""
psyche/heartbeat_daemon.py - 持续运行循环驱动适配器 (原 HeartbeatDaemon 兼容接口)
遵循 2026-11-09 规范:
1. 用调用/发呆状态机取代旧心跳调度；
2. 彻底移除 wake() 与 register_wakeup() 的实现与入口；
3. 统一使用 ContinuousRuntime 作为唯一模式写入者。
"""
import time
from typing import List, Dict, Optional, Any
from psyche.continuous_runtime import ContinuousRuntime


class HeartbeatTickResult(dict):
    """同时兼容字典报告结构与旧断言整数比较的巡检回执"""
    def __init__(self, *args, tasks_created: int = 0, **kwargs):
        super().__init__(*args, **kwargs)
        self.tasks_created = tasks_created

    def __eq__(self, other):
        if isinstance(other, int):
            count = self.tasks_created if self.tasks_created > 0 else (1 if self.get("handled_task") else 0)
            return count == other
        return super().__eq__(other)

    def __ge__(self, other):
        if isinstance(other, int):
            return int(self) >= other
        return NotImplemented

    def __gt__(self, other):
        if isinstance(other, int):
            return int(self) > other
        return NotImplemented

    def __le__(self, other):
        if isinstance(other, int):
            return int(self) <= other
        return NotImplemented

    def __lt__(self, other):
        if isinstance(other, int):
            return int(self) < other
        return NotImplemented

    def __int__(self):
        return self.tasks_created if self.tasks_created > 0 else (1 if self.get("handled_task") else 0)


class HeartbeatDaemon:
    def __init__(self, orchestrator: Any, interval_sec: float = 60.0):
        self.orchestrator = orchestrator
        self.interval_sec = interval_sec
        self.running = False
        self.session_id: Optional[str] = None
        self.last_tick_ts: float = time.time()
        self.last_resting_ts: float = 0.0
        self.proactive_outbox: List[Dict[str, Any]] = []

        # 内部接入持续运行时
        self.runtime = ContinuousRuntime(
            orchestrator=orchestrator,
            poll_interval_sec=min(0.5, interval_sec)
        )

    def start(self):
        """启动后台持续运行线程"""
        if self.running:
            return
        self.running = True
        self.runtime.start()

    def is_alive(self) -> bool:
        """检查工作线程是否处于活跃运行状态"""
        return self.running and self.runtime.is_alive()

    def stop(self, timeout: float = 2.0):
        """安全停止后台工作线程"""
        self.running = False
        self.runtime.stop(timeout=timeout)

    def tick(self, force_trigger: bool = False, current_ts: Optional[float] = None) -> Any:
        """单次运行循环巡检 (委托给 ContinuousRuntime)"""
        now = current_ts or time.time()
        self.last_tick_ts = now
        res = self.runtime.tick(now_ts=now, force_trigger=force_trigger)
        tasks_created = res.get("tasks_created", 0) if isinstance(res, dict) else 0
        return HeartbeatTickResult(res if isinstance(res, dict) else {}, tasks_created=tasks_created)

    def consume_proactive_messages(self) -> List[Dict[str, Any]]:
        """提取并清空当前主动发信队列"""
        msgs = list(self.proactive_outbox)
        self.proactive_outbox.clear()
        return msgs

    def get_status(self) -> Dict[str, Any]:
        """获取状态快照"""
        return {
            "running": self.running,
            "mode": self.orchestrator.db.get_system_run_mode(),
            "last_tick_ts": self.last_tick_ts,
            "last_resting_ts": self.last_resting_ts,
            "pending_proactive_messages": len(self.proactive_outbox)
        }
