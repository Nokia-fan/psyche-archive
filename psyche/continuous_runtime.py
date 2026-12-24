"""
psyche/continuous_runtime.py - Psyche 全时段持续运行循环
原生内核由独立工作线程持续推进，本循环负责派发已提交的表达。
下列发呆状态机仅用于旧版规划器：
遵循 2026-11-09《PSYCHE 持续执行、主动表达与偏好内核实施规范》:
1. 启动后一直运行，默认处于调用状态 (calling)；
2. 只有 calling 与 resting 两种状态，没有独立的启动信号、定时启动任务或手工切回入口；
3. 发呆是可中断的休息：到期自然切回 calling，有效消息或到期事项立即提前中断转为 calling；
4. 预设发呆区间被打断后，可连续处理事项，不立即反复压回发呆；
5. 所有对外表达走显式工具调用与发件箱异步领取。
"""
import time
import uuid
import threading
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Optional, Dict, Any, List, Tuple
from models.schemas import (
    SystemRunMode,
    RestRecord,
    TaskRecord,
    TaskStepRecord,
    TaskStateEnum,
    TaskBudget,
    ExpressionIntent
)
from devices.contracts import DeviceActionRequest, DeviceActionStatus
from psyche.live_logger import GLOBAL_LIVE_LOGS


class ContinuousRuntime:
    def __init__(
        self,
        orchestrator: Any,
        worker_id: Optional[str] = None,
        poll_interval_sec: float = 0.5,
        default_rest_duration_sec: float = 3600.0,
        timezone_str: str = "Asia/Shanghai"
    ):
        self.orchestrator = orchestrator
        self.worker_id = worker_id or f"runtime_{uuid.uuid4().hex[:6]}"
        self.poll_interval_sec = poll_interval_sec
        self.default_rest_duration_sec = default_rest_duration_sec
        self.timezone_str = timezone_str

        self.running = False
        self.thread: Optional[threading.Thread] = None
        self._last_scheduled_rest_date_key: Optional[str] = None
        self._last_autonomous_work_ts: float = 0.0
        self._last_activity_ts: float = time.time()

    @property
    def db(self):
        return getattr(self.orchestrator, "db", None)

    def start(self):
        """启动全时段主驱动线程"""
        if self.running or not self.db:
            return
        self.running = True
        # 确保启动时处于 calling 模式
        current_mode = self.db.get_system_run_mode()
        active_rest = self.db.get_active_system_rest()
        if getattr(self.orchestrator, 'local_kernel', None) is not None and (active_rest or current_mode == 'resting'):
            self.db.interrupt_system_rest(interrupted_by='native_kernel')
        elif not active_rest and current_mode != "calling":
            self.db.set_system_run_mode("calling")

        self.thread = threading.Thread(
            target=self._run_loop,
            daemon=True,
            name=f"ContinuousRuntime-{self.worker_id}"
        )
        self.thread.start()

    def is_alive(self) -> bool:
        return self.running and self.thread is not None and self.thread.is_alive()

    def stop(self, timeout: float = 3.0):
        self.running = False
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=timeout)

    def notify_stimulus(self, source: str = "inbound_event", stimulus_id: Optional[str] = None, now_ts: Optional[float] = None) -> bool:
        """当外部入站事件到达时调用，若处于 resting 则原子中断并切回 calling，同时递增 stimulus_seq"""
        if not self.db:
            return False
        had_active = (self.db.get_active_system_rest() is not None)
        if hasattr(self.db, "record_stimulus"):
            self.db.record_stimulus(source=source, stimulus_id=stimulus_id, now_ts=now_ts)
        else:
            current_mode = self.db.get_system_run_mode()
            if current_mode == "resting":
                self.db.interrupt_system_rest(interrupted_by=stimulus_id or source, now_ts=now_ts)
        return True

    def propose_model_rest(
        self,
        model_call_id: str,
        duration_sec: float,
        reason: str,
        snapshot_version: Optional[int] = None,
        snapshot_stimulus_seq: Optional[int] = None,
        checkpoint: Optional[Dict[str, Any]] = None,
        now_ts: Optional[float] = None
    ) -> Tuple[bool, str, Optional[RestRecord]]:
        """
        结构化模型休息提案提交通道 (遵循 2026-11-10 自主休息决策合同):
        1. 必须来自有效模型调用 (model_call_id)；
        2. 校验时长区间 [min_rest_duration_sec, max_rest_duration_sec]；
        3. 核查已有到期定时承诺与主动任务，提议跨过承诺时间则拒绝并保持 calling；
        4. 核查版本与刺激序号快照，避免过期决策竞争覆盖；
        5. 成功后原子切入 resting 并在当前切片提交后生效。
        """
        if not self.db:
            return False, "no_database", None
        if getattr(self.orchestrator, 'local_kernel', None) is not None:
            return False, 'rest_disabled_for_native_kernel', None
        now = now_ts or time.time()

        if snapshot_version is None or snapshot_stimulus_seq is None:
            snap = self.db.get_runtime_state_snapshot()
            if snapshot_version is None:
                snapshot_version = snap["version"]
            if snapshot_stimulus_seq is None:
                snapshot_stimulus_seq = snap["stimulus_seq"]

        # 查找当前最早的定时承诺或待办到期时间
        earliest_due_ts = None
        due_tasks = self.db.list_due_proactive_tasks(now_ts=now + 86400.0 * 7, limit=5)
        if due_tasks:
            earliest_due_ts = min((getattr(t, "due_time", None) or getattr(t, "scheduled_time", 0.0)) for t in due_tasks)

        config = getattr(self.orchestrator, "dyn_params", None)
        min_sec = float(getattr(config, "min_rest_duration_sec", 60.0)) if config else 60.0
        max_sec = float(getattr(config, "max_rest_duration_sec", 86400.0)) if config else 86400.0

        rest = RestRecord(
            rest_id=f"rest_{int(now*1000)}_{uuid.uuid4().hex[:4]}",
            started_at=now,
            until_at=now + duration_sec,
            origin="self_decided",
            reason=reason or "model_decided_rest",
            model_call_id=model_call_id,
            checkpoint=checkpoint or {},
            state_version=snapshot_version,
            status="active"
        )

        ok, msg, committed = self.db.propose_system_rest(
            rest=rest,
            expected_version=snapshot_version,
            expected_stimulus_seq=snapshot_stimulus_seq,
            earliest_commitment_ts=earliest_due_ts,
            min_duration=min_sec,
            max_duration=max_sec,
            now_ts=now
        )
        if ok and committed:
            GLOBAL_LIVE_LOGS.record(
                "rest",
                "模型有效决策请求进入静息发呆 (Resting)",
                f"原因: {reason}, 时长: {duration_sec}s, 截止: {time.strftime('%H:%M:%S', time.localtime(committed.until_at))}",
                details={"rest_id": committed.rest_id, "model_call_id": model_call_id, "duration": duration_sec}
            )
        else:
            GLOBAL_LIVE_LOGS.record(
                "rest",
                f"拒绝模型休息请求: {msg}",
                f"原因: {reason}, 请求时长: {duration_sec}s",
                details={"model_call_id": model_call_id, "rejection_reason": msg}
            )
        return ok, msg, committed

    def enter_rest(
        self,
        until_ts: float,
        reason: str = "work_segment_completed",
        origin: str = "self_decided",
        checkpoint: Optional[Dict[str, Any]] = None,
        now_ts: Optional[float] = None,
        model_call_id: Optional[str] = None
    ) -> Optional[RestRecord]:
        """内部直接进入发呆休息 (用于系统初始化、迁移或经过校验的模型决定)"""
        if not self.db:
            return None
        if getattr(self.orchestrator, 'local_kernel', None) is not None:
            return None
        now = now_ts or time.time()
        rest = RestRecord(
            rest_id=f"rest_{int(now*1000)}_{uuid.uuid4().hex[:4]}",
            started_at=now,
            until_at=max(now + 1.0, until_ts),
            origin=origin if origin in ("self_decided", "scheduled_quiet") else "self_decided",
            reason=reason,
            model_call_id=model_call_id,
            checkpoint=checkpoint or {},
            state_version=1,
            status="active"
        )
        self.db.enter_system_rest(rest)
        GLOBAL_LIVE_LOGS.record(
            "rest",
            "内核自主进入静息发呆 (Resting)",
            f"原因: {reason}, 预计持续至: {time.strftime('%H:%M:%S', time.localtime(rest.until_at))}",
            details={"rest_id": rest.rest_id, "origin": rest.origin, "reason": reason, "until_at": rest.until_at}
        )
        return rest

    def _is_in_scheduled_rest_window(self, now_ts: float) -> Optional[float]:
        """检查当前时刻是否在配置的发呆时段内，若是则返回本次时段的截止时间戳"""
        config = getattr(self.orchestrator, "dyn_params", None)
        intervals = getattr(config, "scheduled_rest_intervals", ["23:30-07:00"]) if config else ["23:30-07:00"]
        if not intervals:
            return None

        try:
            tz = ZoneInfo(self.timezone_str)
        except Exception:
            tz = ZoneInfo("Asia/Shanghai")

        dt = datetime.fromtimestamp(now_ts, tz=tz)
        current_minutes = dt.hour * 60 + dt.minute

        for interval in intervals:
            if not interval or "-" not in interval:
                continue
            parts = interval.split("-")
            if len(parts) != 2:
                continue
            s_parts = parts[0].strip().split(":")
            e_parts = parts[1].strip().split(":")
            if len(s_parts) != 2 or len(e_parts) != 2:
                continue
            start_min = int(s_parts[0]) * 60 + int(s_parts[1])
            end_min = int(e_parts[0]) * 60 + int(e_parts[1])

            in_window = False
            until_dt = None
            if start_min <= end_min:
                # 当天区间，如 01:00-07:00
                if start_min <= current_minutes < end_min:
                    in_window = True
                    until_dt = dt.replace(hour=int(e_parts[0]), minute=int(e_parts[1]), second=0, microsecond=0)
            else:
                # 跨午夜区间，如 23:30-07:00
                if current_minutes >= start_min or current_minutes < end_min:
                    in_window = True
                    if current_minutes >= start_min:
                        # 截止时间是次日 end_min
                        from datetime import timedelta
                        next_day = dt + timedelta(days=1)
                        until_dt = next_day.replace(hour=int(e_parts[0]), minute=int(e_parts[1]), second=0, microsecond=0)
                    else:
                        until_dt = dt.replace(hour=int(e_parts[0]), minute=int(e_parts[1]), second=0, microsecond=0)

            if in_window and until_dt:
                return until_dt.timestamp()

        return None

    def _run_loop(self):
        while self.running:
            try:
                self.tick()
            except Exception as e:
                # 循环容错
                if "no such table" not in str(e):
                    print(f"[ContinuousRuntime Error] {e}", flush=True)
            time.sleep(self.poll_interval_sec)

    def tick(self, now_ts: Optional[float] = None, force_trigger: bool = False) -> Dict[str, Any]:
        """
        单次核心运行循环判定:
        1. 检查发呆是否到期；
        2. 根据当前模式 (calling / resting) 进行流转；
        3. 处理到期事项与刺激；
        4. 执行可续跑任务切片；
        5. 派发已提交的表达意图。
        """
        now = now_ts or time.time()
        report = {
            "mode": "calling",
            "handled_task": False,
            "dispatched_expressions": 0,
            "proactive_reports": 0
        }
        if not self.db:
            return report

        gateway = getattr(self.orchestrator, 'external_gateway', None)
        if gateway and hasattr(gateway, 'reconcile_pending_outbounds'):
            report['outbound_reconciliation'] = gateway.reconcile_pending_outbounds(now_ts=now)

        if getattr(self.orchestrator, 'local_kernel', None) is not None:
            if self.db.get_system_run_mode() == 'resting':
                self.db.interrupt_system_rest(interrupted_by='native_kernel', now_ts=now)
            report['dispatched_expressions'] = self._dispatch_pending_expression_intents(now_ts=now)
            report['ongoing_cognition'] = True
            return report

        # 1. 检查并结算到期发呆
        self.db.check_system_rest_expired(now_ts=now)
        ledger = getattr(self.orchestrator, 'budget_ledger', None)
        idle = ledger.token_idle_status() if ledger else {}
        if idle.get('active'):
            report.update(mode='resting', token_idle=idle)
            # External expressions have already been explicitly requested by the core.
            report['dispatched_expressions'] = self._dispatch_pending_expression_intents(now_ts=now)
            cognition = getattr(self.orchestrator, 'cognition', None)
            if cognition and cognition.enabled:
                cognition.schedule()
            return report
        mode = self.db.get_system_run_mode()
        report["mode"] = mode

        # 2. 发呆状态处理
        if mode == "resting":
            # 检查是否有未送达的合格刺激 (例如新入库的私聊消息或到期提醒)
            # a. 到期主动提醒任务 -> 合格刺激中断发呆
            due_proactive = self.db.list_due_proactive_tasks(now_ts=now, limit=1)
            if due_proactive:
                self.db.interrupt_system_rest(interrupted_by=f"due_task_{due_proactive[0].trigger_id}", now_ts=now)
                mode = "calling"
                report["mode"] = "calling"
            else:
                # 保持静息，不占用模型与外部命令
                return report

        # 3. Calling 状态处理
        # a. 派发表达意图 (Outbound Intents)
        dispatched_count = self._dispatch_pending_expression_intents(now_ts=now)
        report["dispatched_expressions"] = dispatched_count

        # b. 推进主动任务心跳 (Reminders, Follow-ups)
        gw = getattr(self.orchestrator, "external_gateway", None)
        if gw:
            try:
                proactive_reports = gw.tick_proactive_tasks(now_ts=now)
                report["proactive_reports"] = len(proactive_reports) if proactive_reports else 0
            except Exception as e:
                print(f"[ContinuousRuntime ProactiveTasks Error] {e}", flush=True)

        # c. 回收过期任务租约
        self.db.reclaim_expired_task_leases(now_ts=now)

        # d. 抢占并执行下一个任务的一个切片
        task = self.db.claim_next_task(worker_id=self.worker_id, lease_sec=30.0, now_ts=now)
        if task:
            self._execute_task_slice(task, now_ts=now)
            self._last_activity_ts = now
            report["handled_task"] = True
            return report

        cognition = getattr(self.orchestrator, 'cognition', None)
        if cognition and cognition.enabled:
            # The independent worker advances ongoing activity. Do not block
            # expression delivery behind another model request in this thread.
            cognition.schedule()
            report['ongoing_cognition'] = True
            return report

        # e.0 检查对象 a 欲望能指与好奇求知发酵，联结驱力高涨，以及强制触发心跳沉思
        tasks_created = 0
        try:
            orch = self.orchestrator
            objet_a = getattr(orch, "objet_a", None)
            id_engine = getattr(orch, "id_engine", None)
            drives = getattr(getattr(id_engine, "state", None), "drives", None) if id_engine and hasattr(id_engine, "state") else None
            curiosity = float(getattr(drives, "eros_curiosity", 0.5)) if drives else 0.5
            eros_conn = float(getattr(drives, "eros_connection", 0.5)) if drives else 0.5
            last_chat_ts = getattr(id_engine.state, "last_update_ts", now) if id_engine and hasattr(id_engine, "state") else now
            if last_chat_ts > now:
                if getattr(self, "_time_travel_anchor", None) is None or now < self._time_travel_anchor:
                    self._time_travel_anchor = now
                delta_idle = max(0.0, now - self._time_travel_anchor)
            else:
                delta_idle = max(0.0, now - last_chat_ts)

            engine = getattr(orch, "deliberation_engine", None)

            # 1. 检查联结驱力高涨 (>=0.70)
            if eros_conn >= 0.70 and engine:
                sess_id = getattr(engine, "host_session_id", None) or getattr(orch, "session_id", "default_session")
                if engine.register_wakeup(
                    source="drive_shift",
                    session_id=sess_id,
                    trigger_id=f"eros_{int(now // 600)}",
                    question="联结驱力高涨：评估主动联系或探讨未完话题"
                ):
                    tasks_created += 1

            # 2. 检查强求知兴趣或静默发酵
            if objet_a and hasattr(objet_a, "target_signifier") and objet_a.target_signifier:
                sig = objet_a.target_signifier
                # 强兴趣(>=0.85)立即行动，普通兴趣(>=0.45)在静默闲暇(>=600s)发酵
                if curiosity >= 0.85 or (curiosity >= 0.45 and delta_idle >= 600.0):
                    existing = [t for t in self.db.list_deliberation_tasks() if sig in t.question]
                    if not existing and engine:
                        sess_id = getattr(engine, "host_session_id", None) or getattr(orch, "session_id", "default_session")
                        engine.start_deliberation(
                            question=f"求知与探索欲望能指: {sig}",
                            session_id=sess_id,
                            trigger_event_id=f"interest_{sig}",
                            stable_id=f"delib_{sig}",
                            dedup_key=f"curiosity:{sig}"
                        )
                        tasks_created += 1

            # 3. 强制触发或静息反刍
            if force_trigger and engine:
                sess_id = getattr(engine, "host_session_id", None) or getattr(orch, "session_id", "default_session")
                if engine.register_wakeup(
                    source="resting",
                    session_id=sess_id,
                    trigger_id=f"resting_{int(now // 1800)}_{int(now * 1000) % 1000}",
                    question="心跳静息反刍：评估潜意识张力与自传一致性"
                ):
                    tasks_created += 1
        except Exception:
            pass

        if tasks_created > 0:
            report["tasks_created"] = tasks_created
            report["handled_task"] = True
            return report

        # e. 如果没有常规任务且没有新生成沉思任务，推进既有沉思任务 (Deliberation Task)
        delib_worker = getattr(self.orchestrator, "deliberation_worker", None)
        if delib_worker and getattr(delib_worker, "enabled", True) and getattr(delib_worker, "running", False):
            try:
                delib_res = delib_worker.run_single_turn()
                if delib_res.get("handled"):
                    self._last_activity_ts = now
                    report["handled_task"] = True
                    return report
            except Exception as e:
                pass

        # e. 空闲时自主选择与推进内部心智事项 (无外部入站时自主选择与推进)
        journal = getattr(self.orchestrator, 'experience_journal', None)
        if journal:
            report['experience_candidate'] = journal.schedule_one()
        try:
            autonomous_task = self._evaluate_and_create_autonomous_work(now_ts=now)
            if autonomous_task:
                self._execute_task_slice(autonomous_task, now_ts=now)
                self._last_activity_ts = now
                report["handled_task"] = True
                return report
        except Exception as e:
            pass

        # e.5 内在联结驱力与主动关心评估 (无内部待办且空闲时，若联结驱力高则评估主动发信)
        try:
            self._evaluate_autonomous_outreach(now_ts=now)
        except Exception as e:
            pass

        # f. 遵循 2026-11-10 实施规格 §3 与 S01:
        # 空闲、时间窗口、网络失败、模型禁用或预算耗尽时一律保持 calling 正常状态。
        # 预设休息时段与空闲超时不再单独触发静息，处于空闲时保持 calling，仅由有效模型决策发起 rest。
        return report

    def _execute_task_slice(self, task: TaskRecord, now_ts: float):
        """
        执行任务的一个切片 (不超过 30 秒或 3 次工具调用)
        并在锁外执行 I/O，锁内原子提交
        """
        mode = getattr(getattr(getattr(self.orchestrator, 'llm_config', None), 'run_mode', None), 'value', None)
        if mode in ('openai', 'gemini') and task.active_skill == 'autonomous_introspection':
            task.status = TaskStateEnum.BLOCKED
            task.stop_reason = 'legacy_activity_requires_model_review'
            task.worker_id = None
            task.lease_until = None
            self.db.save_task(task)
            return
        step_id = f"step_{task.task_id}_{task.step_count + 1}_{int(now_ts*1000)}"
        action_id = f"act_{task.task_id}_{task.step_count + 1}"
        attempt_id = str(task.retry_count + 1)
        slice_start_time = time.time()

        tool_registry = getattr(self.orchestrator, "tools", None)
        terminal = getattr(self.orchestrator, "terminal_workspace", None)

        # 检查单次任务与切片限额
        budget = task.budget
        if budget.is_exhausted() or task.call_sequence >= budget.max_total_tool_calls:
            step_rec = TaskStepRecord(
                step_id=step_id,
                task_id=task.task_id,
                action_id=action_id,
                attempt_id=attempt_id,
                input_summary="任务达到总预算或最大工具调用限额",
                status="blocked",
                evidence_refs=task.evidence_ids,
                cost_tokens=0,
                cost_duration_sec=0.0,
                task_version=task.task_version,
                created_at=now_ts
            )
            self.db.commit_task_step(
                task_id=task.task_id,
                worker_id=self.worker_id,
                expected_epoch=task.lease_epoch,
                step=step_rec,
                new_status=TaskStateEnum.BLOCKED.value,
                blocked_reason="达到整项任务预算或最大调用上限",
                now_ts=now_ts
            )
            return

        # 如果任务已有 next_step，按窄工具或命令推进
        # 首选窄只读工具
        executed_action = None
        action_status = "success"
        cost_tokens = 0
        evidence_found = []

        if task.next_step and "inspect_psychic_tension" in task.next_step:
            res = tool_registry.execute("process.inspect", {}) if tool_registry else {}
            action_status = res.get("status", "success")
            id_engine = getattr(self.orchestrator, "id_engine", None)
            tension = float(getattr(id_engine.state, "total_tension", 0.2)) if id_engine and hasattr(id_engine, "state") else 0.2
            curiosity = float(getattr(getattr(id_engine, "state", None), "drives", None).eros_curiosity) if id_engine and hasattr(id_engine.state, "drives") else 0.5
            
            # 读取目标记忆痕迹
            vault = getattr(self.orchestrator, "vault", None)
            mem_id = None
            speaker = None
            for ev in getattr(task, "evidence_ids", []):
                if ev.startswith("target_memory_id:"):
                    mem_id = ev.split(":", 1)[1]
                elif ev.startswith("speaker:"):
                    speaker = ev.split(":", 1)[1]

            mem = None
            if vault:
                if mem_id and hasattr(vault, "get_trace"):
                    mem = vault.get_trace(mem_id)
                if not mem and hasattr(vault, "repressed_memories") and vault.repressed_memories:
                    mem = max(vault.repressed_memories, key=lambda m: getattr(m, "repressed_charge", 0.0))
                if not mem and hasattr(vault, "dormant_traces") and vault.dormant_traces:
                    traces = list(vault.dormant_traces.values())
                    mem = max(traces, key=lambda m: getattr(m, "repressed_charge", 0.0))
                if not mem and hasattr(vault, "get_all_traces"):
                    traces = vault.get_all_traces()
                    if traces:
                        mem = traces[-1]
                if not mem and hasattr(vault, "add_explicit_memory"):
                    try:
                        mem = vault.add_explicit_memory(
                            summary="心智内省与状态巩固",
                            monologue="内省反刍中自发激活并建档",
                            mem_id=mem_id or f"mem_{task.task_id}"
                        )
                    except Exception:
                        pass

            target_mem_id = getattr(mem, "mem_id", None) or mem_id or f"mem_{task.task_id}"
            mem_summary = getattr(mem, "summary", "心智内省与记忆再巩固")
            mem_charge = float(getattr(mem, "repressed_charge", tension))
            speaker = speaker or getattr(mem, "speaker", None)

            evidence_found.append(f"tension_level:{round(tension, 2)}")
            evidence_found.append(f"curiosity_drive:{round(curiosity, 2)}")
            evidence_found.append(f"target_memory_id:{target_mem_id}")
            evidence_found.append(f"inspected_memory_id:{target_mem_id}")
            evidence_found.append(f"memory_charge:{round(mem_charge, 2)}")
            if speaker:
                evidence_found.append(f"speaker:{speaker}")

            executed_action = {
                "tool": "process.inspect",
                "action": "inspect_psychic_tension",
                "tension": tension,
                "curiosity": curiosity,
                "target_memory_id": target_mem_id,
                "memory_summary": mem_summary,
                "speaker": speaker
            }

            # 根据记忆状态与张力自主决定下一步
            next_action = "consolidate_repressed_memory"
            new_status = TaskStateEnum.READY.value

        elif task.next_step and "consolidate_repressed_memory" in task.next_step:
            id_engine = getattr(self.orchestrator, "id_engine", None)
            vault = getattr(self.orchestrator, "vault", None)
            mem_id = None
            speaker = None
            for ev in getattr(task, "evidence_ids", []):
                if ev.startswith("target_memory_id:"):
                    mem_id = ev.split(":", 1)[1]
                elif ev.startswith("inspected_memory_id:"):
                    mem_id = ev.split(":", 1)[1]
                elif ev.startswith("speaker:"):
                    speaker = ev.split(":", 1)[1]
            if not mem_id:
                mem_id = f"mem_{task.task_id}"
            
            # 真实读取具体记忆
            mem = None
            if vault:
                if hasattr(vault, "get_trace"):
                    mem = vault.get_trace(mem_id)
                if not mem and hasattr(vault, "repressed_memories"):
                    mem = next((m for m in getattr(vault, "repressed_memories", []) if getattr(m, "mem_id", None) == mem_id), None)
                if not mem and hasattr(vault, "dormant_traces"):
                    mem = getattr(vault, "dormant_traces", {}).get(mem_id)
                if not mem and hasattr(vault, "add_explicit_memory"):
                    try:
                        mem = vault.add_explicit_memory(
                            summary="心智内省与状态巩固",
                            monologue="内省反刍中重新激活",
                            mem_id=mem_id
                        )
                    except Exception:
                        pass

            old_charge = float(getattr(mem, "repressed_charge", 0.25)) if mem else 0.25
            new_charge = max(0.0, old_charge - 0.25)

            # 真实更新记忆属性并写回
            if mem:
                mem.repressed_charge = new_charge
                mem.reconsolidation_count = getattr(mem, "reconsolidation_count", 0) + 1
                mem.last_accessed_ts = now_ts
                mem.plasticity_until_ts = now_ts + 180.0
                if hasattr(mem, "affect_valence"):
                    mem.affect_valence = min(1.0, getattr(mem, "affect_valence", 0.0) + 0.2)
                if hasattr(mem, "cues") and "reconsolidated" not in mem.cues:
                    mem.cues.append("reconsolidated")
                if getattr(mem, "is_repressed", False) and new_charge <= 0.05:
                    mem.is_repressed = False
                    if hasattr(vault, "repressed_memories") and mem in getattr(vault, "repressed_memories", []):
                        vault.repressed_memories.remove(mem)
                    if hasattr(vault, "dormant_traces"):
                        vault.dormant_traces[mem.mem_id] = mem
                if hasattr(vault, "update_trace"):
                    try:
                        vault.update_trace(mem)
                    except Exception:
                        pass

            # 张力结算与状态持久化
            if id_engine and hasattr(id_engine, "settle_catharsis"):
                try:
                    id_engine.settle_catharsis(0.25)
                except Exception:
                    pass
            if hasattr(self.orchestrator, "save_state"):
                try:
                    self.orchestrator.save_state()
                except Exception:
                    pass

            evidence_found.append(f"reconsolidated_memory_id:{mem_id}")
            evidence_found.append(f"charge_reduction:{round(old_charge, 2)}->{round(new_charge, 2)}")
            evidence_found.append(f"reconsolidation_count:{getattr(mem, 'reconsolidation_count', 1)}")
            evidence_found.append(f"settled_tension_sample:{int(now_ts*1000)}")
            if speaker:
                evidence_found.append(f"speaker:{speaker}")

            executed_action = {
                "action": "consolidate_repressed_memory",
                "target_memory_id": mem_id,
                "old_charge": old_charge,
                "new_charge": new_charge,
                "reconsolidation_count": getattr(mem, "reconsolidation_count", 1),
                "status": "reconsolidated"
            }

            # 核心：根据记忆的属性与关联对象自主决定下一步
            speaker = speaker or getattr(mem, "speaker", None)
            contacts = self.db.list_contacts() if self.db else []
            has_available_contact = bool(speaker or contacts)

            conn_drive = float(getattr(getattr(id_engine, "state", None), "drives", None).eros_connection) if id_engine and hasattr(id_engine.state, "drives") else 0.5
            
            # 如果记忆关联了联系人，或者内心有联结驱力且有联系人存在，自主选择表达
            if has_available_contact and (speaker or conn_drive >= 0.40):
                next_action = "evaluate_autonomous_expression"
                new_status = TaskStateEnum.READY.value
            else:
                next_action = None
                new_status = TaskStateEnum.COMPLETED.value

        elif task.next_step and "evaluate_autonomous_expression" in task.next_step:
            mode = getattr(getattr(getattr(self.orchestrator, "ego", None), "config", None), "run_mode", "mock")
            model_decision_required = getattr(mode, "value", mode) in ("openai", "gemini")
            contacts = self.db.list_contacts() if self.db and not model_decision_required else []
            speaker = None
            mem_id = None
            for ev in getattr(task, "evidence_ids", []):
                if ev.startswith("speaker:"):
                    speaker = ev.split(":", 1)[1]
                elif ev.startswith("target_memory_id:") or ev.startswith("reconsolidated_memory_id:"):
                    mem_id = ev.split(":", 1)[1]
            best_c = None
            if speaker and self.db and not model_decision_required:
                best_c = self.db.get_contact(speaker)
            if not best_c and contacts:
                best_c = contacts[0]

            if best_c:
                ch = best_c.allowed_channels[0] if best_c.allowed_channels else "qq"
                intent_id = f"intent_introspection_{int(now_ts*1000)}_{uuid.uuid4().hex[:4]}"
                expr_text = f"刚刚做完一轮心智内省与状态巩固，理顺了关于心智内省与记忆再巩固的思绪，特地来和你说一声。"
                intent = ExpressionIntent(
                    intent_id=intent_id,
                    cycle_id=task.task_id,
                    task_id=task.task_id,
                    tool_id=f"{ch}.send_message",
                    operation="send_message",
                    target=best_c.contact_id,
                    content=expr_text,
                    created_at=now_ts,
                    fact_refs=[f"memory:{mem_id or task.task_id}"]
                )
                self.db.save_expression_intent(intent)
                evidence_found.append(f"committed_expression_intent:{intent_id}")
                evidence_found.append(f"expression_target:{best_c.contact_id}")
                executed_action = {"action": "evaluate_autonomous_expression", "intent_id": intent_id, "target": best_c.contact_id}
            else:
                executed_action = {"action": "evaluate_autonomous_expression", "decision": "keep_silent"}
            next_action = None
            new_status = TaskStateEnum.COMPLETED.value

        elif task.next_step and "review_experience_clues" in task.next_step:
            learner = getattr(self.orchestrator, "autonomous_learner", None)
            clues = learner.recover_unprocessed_clues() if learner and hasattr(learner, "recover_unprocessed_clues") else []
            evidence_found.append(f"clues_count:{len(clues)}")
            executed_action = {"action": "review_experience_clues", "count": len(clues)}
            next_action = None
            new_status = TaskStateEnum.COMPLETED.value

        elif task.next_step and "project.locate" in task.next_step:
            res = tool_registry.execute("project.locate", {}) if tool_registry else {}
            action_status = res.get("status", "success")
            executed_action = {"tool": "project.locate", "result": res.get("result", {}), "status": action_status}
            if res.get("status") == "success":
                evidence_found.append(f"project_path:{res.get('result', {}).get('workdir')}")
            next_action = "file.search"
            new_status = TaskStateEnum.READY.value
        elif task.next_step and "file.search" in task.next_step:
            res = tool_registry.execute("file.search", {"pattern": "server.py"}) if tool_registry else {}
            action_status = res.get("status", "success")
            executed_action = {"tool": "file.search", "result": res.get("result", {}), "status": action_status}
            next_action = "file.read_range"
            new_status = TaskStateEnum.READY.value
        elif task.next_step and "file.read_range" in task.next_step:
            # 动态提取目标文件路径：优先从 next_step:path 或 evidence_ids 中的 target_file:path 提取
            target_path = "server.py"
            if ":" in task.next_step:
                target_path = task.next_step.split(":", 1)[1].strip()
            else:
                for ev in getattr(task, "evidence_ids", []):
                    if ev.startswith("target_file:"):
                        target_path = ev.split(":", 1)[1].strip()
                        break

            res = tool_registry.execute("file.read_range", {"path": target_path, "start_line": 1, "end_line": 50}) if tool_registry else {}
            st = res.get("status")
            if st in ("success", "verified") and "error" not in res:
                action_status = "success"
                executed_action = {"tool": "file.read_range", "result": res.get("result", {}), "status": action_status}
                content_sample = res.get("result", {}).get("content", "") or res.get("content", "")
                if content_sample:
                    evidence_found.append(f"file_content_sample:{content_sample[:100]}")
                next_action = None
                new_status = TaskStateEnum.COMPLETED.value
            else:
                action_status = res.get("status", "failed")
                executed_action = {"tool": "file.read_range", "result": res.get("result", {}), "status": action_status, "error": res.get("error")}
                evidence_found.append(f"read_error:{res.get('error', 'unknown_read_failure')}")
                next_action = None
                new_status = TaskStateEnum.FAILED.value
        elif not task.next_step:
            # 任务无指定 next_step 时正常完成切片
            next_action = None
            new_status = TaskStateEnum.COMPLETED.value
        else:
            # 未注册或不支持的未知动作: 严禁自动进入 COMPLETED，必须标记为 blocked/failed
            step_rec = TaskStepRecord(
                step_id=step_id,
                task_id=task.task_id,
                action_id=action_id,
                attempt_id=attempt_id,
                input_summary=f"未知动作拒绝执行: {task.next_step}",
                status="blocked",
                evidence_refs=[],
                next_step=None,
                cost_tokens=0,
                cost_duration_sec=0.0,
                task_version=task.task_version,
                created_at=now_ts
            )
            self.db.commit_task_step(
                task_id=task.task_id,
                worker_id=self.worker_id,
                expected_epoch=task.lease_epoch,
                step=step_rec,
                new_status=TaskStateEnum.BLOCKED.value,
                blocked_reason=f"unsupported_or_unregistered_action: {task.next_step}",
                now_ts=now_ts
            )
            return

        slice_dur = round(time.time() - slice_start_time, 2)
        step_rec = TaskStepRecord(
            step_id=step_id,
            task_id=task.task_id,
            action_id=action_id,
            attempt_id=attempt_id,
            input_summary=f"切片执行: {task.goal[:50]}",
            status=action_status,
            evidence_refs=evidence_found or task.evidence_ids,
            next_step=next_action,
            cost_tokens=cost_tokens,
            cost_duration_sec=slice_dur,
            task_version=task.task_version,
            created_at=now_ts
        )

        self.db.commit_task_step(
            task_id=task.task_id,
            worker_id=self.worker_id,
            expected_epoch=task.lease_epoch,
            step=step_rec,
            new_status=new_status,
            next_step=next_action,
            next_run_at=now_ts if new_status == TaskStateEnum.READY.value else None,
            new_evidence_ids=evidence_found,
            cost_tokens=cost_tokens,
            cost_duration_sec=slice_dur,
            attempted_action=executed_action,
            resolution="完成切片核实" if new_status == TaskStateEnum.COMPLETED.value else None,
            now_ts=now_ts
        )
        GLOBAL_LIVE_LOGS.record(
            "task",
            f"持续任务切片: {step_rec.input_summary}",
            f"状态: {new_status}, 下一步: {next_action or '完成'}, 证据数: {len(evidence_found)}",
            details={"task_id": task.task_id, "step_id": step_id, "status": new_status, "evidence": evidence_found, "cost_tokens": cost_tokens}
        )

    def _evaluate_and_create_autonomous_work(self, now_ts: float) -> Optional[TaskRecord]:
        """
        空闲时评估内核认知动机，自主产生内部工作事项：
        1. 检查 autonomous_learner 未消化经验线索与客观差异；
        2. 检查 IdEngine 驱力张力与 vault 潜意识创伤痕迹；
        3. 自主生成 TaskRecord 并入库抢占推进。
        """
        if not self.db:
            return None
        mode = getattr(getattr(getattr(self.orchestrator, 'llm_config', None), 'run_mode', None), 'value', None)
        if mode in ('openai', 'gemini'):
            # Live work starts from persisted concrete candidates and real
            # model deliberation. Scripted charge reduction is fixture-only.
            return None

        # 冷却控制：避免极短时间内无意义重复刷建任务
        if now_ts - self._last_autonomous_work_ts < 30.0:
            return None

        orch = self.orchestrator

        # 1. 检查是否存在未消化的经验线索
        learner = getattr(orch, "autonomous_learner", None)
        if learner and hasattr(learner, "recover_unprocessed_clues"):
            try:
                clues = learner.recover_unprocessed_clues()
                if clues:
                    self._last_autonomous_work_ts = now_ts
                    task_id = f"task_clue_{int(now_ts*1000)}"
                    task = TaskRecord(
                        task_id=task_id,
                        session_id="system_internal",
                        active_skill="autonomous_learning",
                        goal="复核与巩固未消化的经验线索与客观差异",
                        status=TaskStateEnum.READY.value,
                        next_step="review_experience_clues",
                        budget=TaskBudget(max_slice_sec=30.0, max_slice_tool_calls=3),
                        created_at=now_ts,
                        updated_at=now_ts
                    )
                    self.db.save_task(task)
                    return self.db.claim_next_task(worker_id=self.worker_id, lease_sec=30.0, now_ts=now_ts)
            except Exception:
                pass

        # 2. 检查潜意识张力与内在好奇驱力
        id_engine = getattr(orch, "id_engine", None)
        vault = getattr(orch, "vault", None)
        if id_engine:
            tension = float(getattr(id_engine.state, "total_tension", 0.0))
            curiosity = float(getattr(id_engine.state.drives, "eros_curiosity", 0.0))
            func = getattr(vault, "get_total_repressed_charge", None)
            repressed_charge = 0.0
            if callable(func):
                try:
                    repressed_charge = float(func())
                except TypeError:
                    repressed_charge = float(func(vault))

            if tension >= 0.45 or curiosity >= 0.50 or repressed_charge >= 0.50:
                self._last_autonomous_work_ts = now_ts
                task_id = f"task_introspection_{int(now_ts*1000)}"
                goal = f"内部心智反刍与记忆再巩固: 处理潜意识张力({round(tension, 2)})与好奇驱力"
                task = TaskRecord(
                    task_id=task_id,
                    session_id="system_internal",
                    active_skill="autonomous_introspection",
                    goal=goal,
                    status=TaskStateEnum.READY.value,
                    next_step="inspect_psychic_tension",
                    budget=TaskBudget(max_slice_sec=30.0, max_slice_tool_calls=3),
                    created_at=now_ts,
                    updated_at=now_ts
                )
                self.db.save_task(task)
                return self.db.claim_next_task(worker_id=self.worker_id, lease_sec=30.0, now_ts=now_ts)

        return None

    def _dispatch_pending_expression_intents(self, now_ts: float) -> int:
        """领取待执行的显式表达意图并通过真实设备或适配器发送"""
        intents = self.db.list_pending_expression_intents(limit=10, now_ts=now_ts)
        if not intents:
            return 0

        dispatched = 0
        gw = getattr(self.orchestrator, "external_gateway", None)
        dev_registry = getattr(self.orchestrator, "device_registry", None)
        rel_engine = getattr(self.orchestrator, "relation_engine", None)

        for intent in intents:
            stable_action_id = f"act_{intent.intent_id}"

            # 严格原子 CAS 抢占: 只有抢占成功的唯一工作者才能实际派发
            kernel=getattr(self.orchestrator,'local_kernel',None)
            metadata=intent.metadata or {}
            kernel_expression=kernel is not None and metadata.get('expression_origin','').startswith('kernel_')
            claim=kernel.claim_expression if kernel_expression else self.db.claim_expression_intent
            claim_args={'intent':intent} if kernel_expression else {'intent_id':intent.intent_id}
            claimed = claim(
                **claim_args,
                owner_id=f"continuous_runtime_{self.worker_id}",
                stable_action_id=stable_action_id,
                now_ts=now_ts
            )
            if not claimed:
                # 已被前台网关或其他并发工作者抢先领取或已非 pending 状态，跳过以彻底杜绝重复投递
                continue

            receipt = None
            success = False
            channel = intent.tool_id.split(".")[0] if "." in intent.tool_id else "unknown"

            try:
                if channel == "qq":
                    if gw and hasattr(gw, "send_direct_message"):
                        # 通过 QQ 适配器发送
                        dev_receipt = gw.send_direct_message(
                            channel="qq",
                            target_account=intent.target,
                            content=intent.content,
                            source_event_id=intent.source_event_id or intent.intent_id,
                            action_id=stable_action_id,
                            intent_id=intent.intent_id
                        )
                        receipt = dev_receipt.model_dump() if hasattr(dev_receipt, "model_dump") else dict(dev_receipt)
                        success = receipt.get("status") in ("delivered", "accepted", "succeeded")
                    elif dev_registry and dev_registry.get_device("qq"):
                        dev = dev_registry.get_device("qq")
                        req = DeviceActionRequest(
                            action_id=stable_action_id,
                            action_type="proactive_send",
                            target=intent.target,
                            params={"content": intent.content, "message": intent.content, "user_id": intent.target}
                        )
                        receipt_obj = dev.execute_action(req)
                        receipt = receipt_obj.model_dump() if hasattr(receipt_obj, "model_dump") else dict(receipt_obj)
                        success = receipt.get("status") in (DeviceActionStatus.DELIVERED, DeviceActionStatus.SUCCEEDED, "delivered", "succeeded", "accepted")
                    else:
                        receipt = {"status": "failed", "error": "qq_device_not_found", "timestamp": now_ts}
                        success = False
                else:
                    dev = dev_registry.get_device(channel) if dev_registry else None
                    if dev:
                        req = DeviceActionRequest(
                            action_id=stable_action_id,
                            action_type="send_message",
                            target=intent.target,
                            params={"content": intent.content, "message": intent.content, "user_id": intent.target}
                        )
                        receipt_obj = dev.execute_action(req)
                        receipt = receipt_obj.model_dump() if hasattr(receipt_obj, "model_dump") else dict(receipt_obj)
                        success = receipt.get("status") in (DeviceActionStatus.DELIVERED, DeviceActionStatus.SUCCEEDED, "delivered", "succeeded", "accepted")
                    else:
                        adapter = rel_engine.get_adapter(channel) if rel_engine else None
                        if adapter and adapter.is_online() and not getattr(adapter, "simulate_failure", False):
                            res = adapter.send_message(recipient_id=intent.target, content=intent.content)
                            success = res.get("success", False)
                            receipt = res
                        else:
                            # 规范 1.1 / B3: 未调用实际设备或适配器不得算作真实送达，严格标记失败并对账
                            success = False
                            receipt = {
                                "status": "failed",
                                "error": f"device_not_found_for_channel_{channel}",
                                "tool_id": intent.tool_id,
                                "timestamp": now_ts
                            }
            except Exception as e:
                receipt = {"status": "failed", "error": str(e), "timestamp": now_ts}
                success = False

            if receipt and receipt.get("data", {}).get("is_mock") is True:
                new_status = "simulated"
            elif receipt and receipt.get("status") in ("accepted", "unknown"):
                new_status = receipt["status"]
            else:
                new_status = "delivered" if success else "failed"
            self.db.update_expression_intent_status(
                intent_id=intent.intent_id,
                status=new_status,
                receipt=receipt,
                expected_version=intent.version + 1,
                now_ts=now_ts
            )
            GLOBAL_LIVE_LOGS.record(
                "speech",
                f"异步表达意图派发 ({new_status})",
                f"通道: {intent.tool_id}, 目标: {intent.target}, 内容: {intent.content[:50]}...",
                level="success" if success else "warn",
                details={"intent_id": intent.intent_id, "status": new_status, "receipt": receipt}
            )

            # 同步更新主动联系账本与联系人冷却时间 (若关联 attempt_id)
            attempt_id = (getattr(intent, "metadata", None) or {}).get("attempt_id") if isinstance(getattr(intent, "metadata", None), dict) else None
            if attempt_id:
                err_text = None if success else (receipt.get("error") or receipt.get("failure_reason") or "投递未完成")
                self.db.update_outreach_attempt(
                    attempt_id=attempt_id,
                    status=new_status,
                    failure_reason=err_text
                )
                if success:
                    contact = self.db.get_contact(intent.target)
                    if contact:
                        contact.last_contacted_at = now_ts
                        self.db.save_contact(contact)

            dispatched += 1

        return dispatched

    def _evaluate_autonomous_outreach(self, now_ts: float):
        """
        基于动力学联结驱力评估是否主动向联系人发信 (破除被动响应式)
        """
        orch = self.orchestrator
        mode = getattr(getattr(getattr(orch, "ego", None), "config", None), "run_mode", "mock")
        if getattr(mode, "value", mode) in ("openai", "gemini"):
            # Drive changes wake deliberation above. They cannot directly send
            # a canned greeting as if the model had chosen to express itself.
            return
        rel_engine = getattr(orch, "relation_engine", None)
        id_engine = getattr(orch, "id_engine", None)
        if not rel_engine or not id_engine:
            return

        conn_drive = getattr(id_engine.state.drives, "eros_connection", 0.3)
        if conn_drive < 0.45:
            return

        # 规范 B3: 联系引擎仅决定与落盘 ExpressionIntent，不提前私自调用设备
        rel_engine.evaluate_outreach(
            connection_drive=conn_drive,
            context_tag="idle_longing",
            current_ts=now_ts,
            send_immediately=False
        )
