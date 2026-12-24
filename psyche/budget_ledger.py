"""
psyche/budget_ledger.py - 统一分类预算预留、结算与配额防线
遵循实施手册第 4.2 与 8.4 节:
1. 区分 input_tokens / output_tokens / tool_calls 类别，严禁混杂相加
2. 原子预留 (reserve) 与结算 (settle)，唯一约束固定为 (call_or_action_id, category)
3. 共享每日后台 Token 上限与每小时调用上限，预算竞争只允许一个成功
4. 进程重启后保留已预留账目，严禁重启重置配额
"""
import time
import json
import uuid
import threading
from typing import Dict, Any, Optional, List, Tuple
from pydantic import BaseModel, Field


class BudgetReservation(BaseModel):
    reservation_id: str = Field(default_factory=lambda: f"res_{uuid.uuid4().hex[:12]}")
    actor_scope: Dict[str, Any]
    task_id: Optional[str] = None
    call_or_action_id: str
    category: str  # input_tokens, output_tokens, tool_calls
    window_key: str
    reserved_units: int
    actual_units: Optional[int] = None
    status: str = "reserved"  # reserved, settled, cancelled
    policy_version: int = 1
    created_at: float = Field(default_factory=time.time)
    settled_at: Optional[float] = None


class BudgetReservationResult(BaseModel):
    success: bool
    reservations: List[BudgetReservation] = Field(default_factory=list)
    rejection_code: Optional[str] = None
    reason: Optional[str] = None


class BudgetLedger:
    def __init__(
        self,
        db: Optional[Any] = None,
        daily_token_limit: int = 12000,
        hourly_call_limit: int = 6,
        clock: Optional[Any] = None,
        policy_version: int = 1
    ):
        self.db = db
        self.daily_token_limit = daily_token_limit
        self.hourly_call_limit = hourly_call_limit
        self.clock = clock or time.time
        self.policy_version = policy_version
        self._lock = threading.RLock()
        
        # 内存账目 (当未绑定持久化 db 时使用)
        self._reservations: Dict[str, BudgetReservation] = {}
        
        # 若有 DB，确保表存在并加载未结算预留
        if self.db:
            self._ensure_table()

    def _ensure_table(self):
        try:
            with self.db._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                CREATE TABLE IF NOT EXISTS budget_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    actor_scope_json TEXT,
                    task_id TEXT,
                    call_or_action_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    window_key TEXT NOT NULL,
                    reserved_units INTEGER NOT NULL,
                    actual_units INTEGER,
                    status TEXT NOT NULL,
                    policy_version INTEGER DEFAULT 1,
                    created_at REAL NOT NULL,
                    settled_at REAL,
                    UNIQUE(call_or_action_id, category)
                )
                """)
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_budget_window ON budget_reservations(window_key, status)")
                columns = {row[1] for row in cursor.execute('PRAGMA table_info(budget_reservations)')}
                if 'usage_known' not in columns:
                    cursor.execute('ALTER TABLE budget_reservations ADD COLUMN usage_known INTEGER NOT NULL DEFAULT 0')
                cursor.execute('''CREATE TABLE IF NOT EXISTS deliberation_budget_waits (
                    task_id TEXT PRIMARY KEY, retry_after REAL, reason TEXT NOT NULL)''')
        except Exception:
            raise

    def token_idle_status(self):
        guard = getattr(self, 'token_idle_guard', None)
        return guard.status() if guard else {'enabled': False, 'active': False}

    def model_call_status(self):
        control = getattr(self, 'model_call_control', None)
        return control.status() if control else {'enabled': True, 'reason': None}

    def has_external_stimulus(self, task_id):
        if not self.db or not task_id:
            return False
        with self.db._get_connection() as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cognitive_stimuli'").fetchone():
                return False
            return conn.execute("SELECT 1 FROM cognitive_stimuli WHERE task_id=? AND status='pending' LIMIT 1",
                                (task_id,)).fetchone() is not None

    def defer_deliberation(self, task_id, reason, blocked_at=None):
        """Persist a resource-window wakeup without resetting any usage."""
        if not self.db:
            return
        now = self.clock() if blocked_at is None else blocked_at
        retry_after = (now - now % 86400 + 86400 if 'background_daily_token_limit' in reason else
                       now - now % 3600 + 3600 if 'background_hourly_call_limit' in reason else None)
        if 'token_idle_cooldown' in reason:
            idle = self.token_idle_status()
            retry_after = idle.get('until_at') or now
        with self.db._get_connection() as conn:
            conn.execute('INSERT OR REPLACE INTO deliberation_budget_waits VALUES (?,?,?)',
                         (task_id, retry_after, reason))

    def wake_due_deliberations(self):
        if not self.db:
            return 0
        now = self.clock()
        # Repair a crash between committing paused_budget and its wakeup row.
        # Use the saved pause time so a restart after midnight can wake now.
        with self.db._get_connection() as conn:
            missing = conn.execute('''SELECT t.task_id,t.stop_reason,t.updated_at
                FROM deliberation_tasks t LEFT JOIN deliberation_budget_waits w ON t.task_id=w.task_id
                WHERE t.status='paused_budget' AND w.task_id IS NULL
                AND t.stop_reason LIKE '%budget_denied:%' LIMIT 100''').fetchall()
        for row in missing:
            self.defer_deliberation(row['task_id'], row['stop_reason'], row['updated_at'])
        with self.db._get_connection() as conn:
            rows = conn.execute('SELECT task_id FROM deliberation_budget_waits WHERE retry_after<=?', (now,)).fetchall()
            if not rows:
                return 0
            conn.execute('BEGIN IMMEDIATE')
            count = 0
            for row in rows:
                count += conn.execute("UPDATE deliberation_tasks SET status='ready',stop_reason=NULL,version=version+1,updated_at=? WHERE task_id=? AND status='paused_budget'", (now, row['task_id'])).rowcount
                conn.execute('DELETE FROM deliberation_budget_waits WHERE task_id=? AND retry_after<=?', (row['task_id'], now))
            return count

    def _reserve_persistent(self, context, requirements, action_id):
        now = self.clock()
        day, hour = self._get_window_keys(now)
        scope = getattr(context, 'actor_scope', {})
        task_id = getattr(context, 'task_id', None)
        allowed = {'input_tokens', 'output_tokens', 'tool_calls', 'model_calls'}
        if not requirements or any(key not in allowed or type(value) is not int or value < 0 for key, value in requirements.items()):
            return BudgetReservationResult(success=False, rejection_code='BUDGET_DENIED', reason='invalid_budget_requirements')
        try:
            with self.db._get_connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                def consumed(window, categories, *, task=None, background=False):
                    marks = ','.join('?' for _ in categories)
                    sql = f'''SELECT COALESCE(SUM(COALESCE(actual_units,reserved_units)),0)
                        FROM budget_reservations WHERE status IN ('reserved','settled') AND category IN ({marks})'''
                    params = list(categories)
                    if window:
                        sql += ' AND window_key=?'
                        params.append(window)
                    if task:
                        sql += ' AND task_id=?'
                        params.append(task)
                    if background:
                        sql += " AND COALESCE(json_extract(actor_scope_json,'$.work_kind'),'background') != 'foreground'"
                    return conn.execute(sql, params).fetchone()[0]
                requested_tokens = requirements.get('input_tokens', 0) + requirements.get('output_tokens', 0)
                requested_calls = requirements.get('tool_calls', 0) + requirements.get('model_calls', 0)
                # Carry an external interaction's existing segment allowance
                # across task rollovers during internal idle. The interaction
                # may still take multiple turns and express multiple times.
                stimulus_ids = scope.get('external_stimulus_ids', [])
                idle_epoch = scope.get('token_idle_started_at')
                if stimulus_ids and idle_epoch and scope.get('external_token_limit') is not None:
                    marks = ','.join('?' for _ in stimulus_ids)
                    used = conn.execute(f'''SELECT COALESCE(SUM(COALESCE(actual_units,reserved_units)),0)
                        FROM budget_reservations b WHERE b.status IN ('reserved','settled')
                        AND b.category IN ('input_tokens','output_tokens')
                        AND json_extract(b.actor_scope_json,'$.token_idle_started_at')=?
                        AND EXISTS (SELECT 1 FROM json_each(b.actor_scope_json,'$.external_stimulus_ids')
                                    WHERE value IN ({marks}))''', (idle_epoch,*stimulus_ids)).fetchone()[0]
                    if used + requested_tokens > scope['external_token_limit']:
                        raise ValueError('token_idle_cooldown:external_stimulus_segment_limit:' + str(stimulus_ids[-1]))
                if scope.get('work_kind') != 'foreground':
                    if self.daily_token_limit > 0 and consumed(day, ['input_tokens', 'output_tokens'], background=True) + requested_tokens > self.daily_token_limit:
                        raise ValueError('background_daily_token_limit')
                    if self.hourly_call_limit > 0 and consumed(hour, ['tool_calls', 'model_calls'], background=True) + requested_calls > self.hourly_call_limit:
                        raise ValueError('background_hourly_call_limit')
                if task_id and scope.get('task_token_limit') is not None:
                    if consumed(None, ['input_tokens', 'output_tokens'], task=task_id) + requested_tokens > scope['task_token_limit']:
                        raise ValueError('task_phase_token_limit')
                if task_id and scope.get('task_tool_limit') is not None:
                    if consumed(None, ['tool_calls'], task=task_id) + requirements.get('tool_calls', 0) > scope['task_tool_limit']:
                        raise ValueError('task_tool_limit')
                if task_id and scope.get('task_model_limit') is not None:
                    if consumed(None, ['model_calls'], task=task_id) + requirements.get('model_calls', 0) > scope['task_model_limit']:
                        raise ValueError('task_model_call_limit')
                reservations = []
                for category, units in requirements.items():
                    if not units:
                        continue
                    window = hour if category in ('model_calls', 'tool_calls') else day
                    item = BudgetReservation(actor_scope=scope, task_id=task_id,
                        call_or_action_id=action_id, category=category, window_key=window,
                        reserved_units=units, created_at=now)
                    conn.execute('''INSERT INTO budget_reservations
                        (reservation_id,actor_scope_json,task_id,call_or_action_id,category,window_key,
                         reserved_units,status,policy_version,created_at) VALUES (?,?,?,?,?,?,?,'reserved',?,?)''',
                        (item.reservation_id, json.dumps(scope), task_id, action_id, category,
                         window, units, self.policy_version, now))
                    reservations.append(item)
            return BudgetReservationResult(success=True, reservations=reservations)
        except Exception as exc:
            return BudgetReservationResult(success=False, rejection_code='BUDGET_DENIED',
                reason=str(exc) if isinstance(exc, ValueError) else 'budget_transaction_rejected:' + type(exc).__name__)

    def task_usage(self, task_id):
        if not self.db:
            rows = [(item.category, item.actual_units if item.actual_units is not None else item.reserved_units,
                     item.actual_units is None) for item in self._reservations.values() if item.task_id == task_id]
        else:
            with self.db._get_connection() as conn:
                rows = conn.execute('''SELECT category, COALESCE(actual_units,reserved_units), usage_known=0
                    FROM budget_reservations WHERE task_id=? AND status IN ('reserved','settled')''', (task_id,)).fetchall()
        return {'accounted_tokens': sum(row[1] for row in rows if row[0] in ('input_tokens','output_tokens')),
                'model_calls': sum(row[1] for row in rows if row[0] == 'model_calls'),
                'tool_calls': sum(row[1] for row in rows if row[0] == 'tool_calls'),
                'token_usage_unknown': any(row[2] for row in rows if row[0] in ('input_tokens','output_tokens'))}

    def _get_window_keys(self, now: float) -> Tuple[str, str]:
        # 产生 day_key (YYYY-MM-DD) 与 hour_key (YYYY-MM-DD-HH)
        t_struct = time.gmtime(now)
        day_key = f"{t_struct.tm_year}-{t_struct.tm_mon:02d}-{t_struct.tm_mday:02d}"
        hour_key = f"{day_key}-{t_struct.tm_hour:02d}"
        return day_key, hour_key

    def get_consumed_in_window(self, window_key: str, category: str) -> int:
        """获取指定时间窗口中已预留+已消耗的总单元数"""
        total = 0
        if self.db:
            try:
                with self.db._get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                    SELECT COALESCE(SUM(CASE WHEN actual_units IS NOT NULL THEN actual_units ELSE reserved_units END), 0) as total
                    FROM budget_reservations
                    WHERE window_key = ? AND category = ? AND status IN ('reserved', 'settled')
                    """, (window_key, category))
                    row = cursor.fetchone()
                    if row:
                        total = int(row[0])
            except Exception:
                pass
        else:
            for r in self._reservations.values():
                if r.window_key == window_key and r.category == category and r.status in ("reserved", "settled"):
                    units = r.actual_units if r.actual_units is not None else r.reserved_units
                    total += units
        return total

    def reserve(
        self,
        context: Any,
        requirements: Dict[str, int],
        idempotency_key: Optional[str] = None
    ) -> BudgetReservationResult:
        """
        原子预留配额:
        requirements: {"input_tokens": 500, "output_tokens": 1000, "tool_calls": 1}
        必须在事务中全部成功；部分失败则全部回滚
        """
        scope = getattr(context, 'actor_scope', {})
        if requirements.get('model_calls', 0):
            availability = self.model_call_status()
            if not availability['enabled']:
                return BudgetReservationResult(success=False, rejection_code='BUDGET_DENIED',
                    reason='model_calls_paused:' + availability['reason'])
        if requirements.get('model_calls', 0) and scope.get('work_kind') != 'foreground':
            idle = self.token_idle_status()
            if idle.get('active') and not self.has_external_stimulus(getattr(context, 'task_id', None)):
                return BudgetReservationResult(success=False, rejection_code='BUDGET_DENIED',
                                               reason='token_idle_cooldown')
        if self.db:
            return self._reserve_persistent(context, requirements,
                idempotency_key or getattr(context, 'cancellation_id', None) or 'call_' + uuid.uuid4().hex)
        with self._lock:
            now = self.clock()
            day_key, hour_key = self._get_window_keys(now)
            action_id = idempotency_key or getattr(context, "cancellation_id", f"call_{uuid.uuid4().hex[:8]}")
            scope = getattr(context, "actor_scope", {})
            task_id = getattr(context, "task_id", None)

            # 1. 检查调用频率与每日 token 限额
            req_calls = requirements.get("tool_calls", 0) or requirements.get("model_calls", 1)
            used_calls = self.get_consumed_in_window(hour_key, "tool_calls")
            if self.hourly_call_limit > 0 and used_calls + req_calls > self.hourly_call_limit:
                return BudgetReservationResult(
                    success=False,
                    rejection_code="BUDGET_DENIED",
                    reason=f"后台每小时调用限额超限: 当前已使用 {used_calls}, 请求 {req_calls}, 上限 {self.hourly_call_limit}"
                )

            req_tokens = requirements.get("input_tokens", 0) + requirements.get("output_tokens", 0)
            used_tokens = self.get_consumed_in_window(day_key, "input_tokens") + self.get_consumed_in_window(day_key, "output_tokens")
            if self.daily_token_limit > 0 and used_tokens + req_tokens > self.daily_token_limit:
                return BudgetReservationResult(
                    success=False,
                    rejection_code="BUDGET_DENIED",
                    reason=f"后台每日 Token 限额超限: 当前已消耗 {used_tokens}, 请求 {req_tokens}, 上限 {self.daily_token_limit}"
                )

            # 2. 执行预留
            created_reservations = []
            for cat, units in requirements.items():
                if units <= 0:
                    continue
                w_key = hour_key if cat == "tool_calls" else day_key
                res = BudgetReservation(
                    actor_scope=scope,
                    task_id=task_id,
                    call_or_action_id=action_id,
                    category=cat,
                    window_key=w_key,
                    reserved_units=units,
                    status="reserved",
                    policy_version=self.policy_version,
                    created_at=now
                )

                if self.db:
                    try:
                        with self.db._get_connection() as conn:
                            cursor = conn.cursor()
                            cursor.execute("""
                            INSERT INTO budget_reservations (
                                reservation_id, actor_scope_json, task_id, call_or_action_id,
                                category, window_key, reserved_units, status, policy_version, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """, (
                                res.reservation_id, json.dumps(scope, ensure_ascii=False),
                                task_id, action_id, cat, w_key, units, "reserved", self.policy_version, now
                            ))
                    except Exception as e:
                        # 唯一约束或写失败回滚
                        return BudgetReservationResult(
                            success=False,
                            rejection_code="BUDGET_DENIED",
                            reason=f"预算预留写入冲突或并发拒绝: {e}"
                        )
                else:
                    k = f"{action_id}:{cat}"
                    if k in self._reservations:
                        return BudgetReservationResult(
                            success=False,
                            rejection_code="BUDGET_DENIED",
                            reason=f"预留项冲突: {k}"
                        )
                    self._reservations[k] = res

                created_reservations.append(res)

            return BudgetReservationResult(
                success=True,
                reservations=created_reservations
            )

    def settle(
        self,
        reservation_id: str,
        actual_units: Optional[int] = None,
        receipt_ref: Optional[str] = None
    ) -> bool:
        """结算预留: 实际用量未知时保守保留预留，避免成本归零"""
        if actual_units is not None and (type(actual_units) is not int or actual_units < 0):
            return False
        with self._lock:
            now = self.clock()
            if self.db:
                try:
                    with self.db._get_connection() as conn:
                        cursor = conn.cursor()
                        cursor.execute("""
                        UPDATE budget_reservations
                        SET actual_units = ?, usage_known = ?,
                            status = 'settled',
                            settled_at = ?
                        WHERE reservation_id = ? AND status = 'reserved'
                        """, (actual_units, int(actual_units is not None), now, reservation_id))
                        return cursor.rowcount > 0
                except Exception:
                    return False
            else:
                for k, r in self._reservations.items():
                    if r.reservation_id == reservation_id:
                        r.status = "settled"
                        r.actual_units = actual_units if actual_units is not None else r.reserved_units
                        r.settled_at = now
                        return True
            return False
