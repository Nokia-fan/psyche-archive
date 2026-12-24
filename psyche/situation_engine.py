"""
psyche/situation_engine.py - 情境快照、三维情绪状态与确定性行为选择器

交接文档 §5 (A2)：
1. 观察与状态：
   - 「碰到用户」只由真实入站、工作台激活或约定到期触发；不靠轮询伪造。
   - 当天氛围：只依据用户明说状态（忙/方便/未知），不无端猜想。
   - SituationSnapshot：时间戳、时区、触发源、已验证身份、可用状态、未完事项、联系规则、证据 ID。
2. 三维情绪状态 AffectState：
   - valence (-1.0 ~ 1.0, 愉悦/不悦)
   - arousal (0.0 ~ 1.0, 激动)
   - social_caution (0.0 ~ 1.0, 社交谨慎)
   - 基线：(0.0, 0.2, 0.2)，半衰期 60 分钟向基线回落。
   - 突变规则：明确鼓励 (+0.25, +0.15, -0.05)，明确挫折 (-0.25, +0.30, +0.15)。
   - 「我现在忙」「别打扰我」只更新情境与联系规则，不计为挫折。
   - 事件重放幂等；纠正历史时标记 replaced 并用账本重算。
3. 确定性行为选择器：
   - 选项：reply_brief / reply_normal / ask_once / wait / review_internally / prepare_action
   - 「在吗？」：对方明确说忙 -> reply_brief；对方明确方便且有未完事项 -> reply_normal；未知 -> reply_normal
   - 后台/无新来信：未完事项且时机不明 -> review_internally / wait；约定有效且条件满足 -> prepare_action
   - 挫折谨慎分支：social_caution >= 0.32 且存在待核实事实 -> review_internally；对照组无挫折 -> prepare_action
"""
from __future__ import annotations

import json
import math
import re
import time
import uuid
import numpy as np
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple
from psyche.relational_affect import affect_age
from psyche.subject_cycle import current_cycle

BASELINE_VALENCE = 0.0
BASELINE_AROUSAL = 0.2
BASELINE_CAUTION = 0.2
HALF_LIFE_SEC = 3600.0  # 60 分钟半衰期

CHOICE_REPLY_BRIEF = "reply_brief"
CHOICE_REPLY_NORMAL = "reply_normal"
CHOICE_ASK_ONCE = "ask_once"
CHOICE_WAIT = "wait"
CHOICE_REVIEW_INTERNALLY = "review_internally"
CHOICE_PREPARE_ACTION = "prepare_action"
ALLOWED_CHOICES = {
    CHOICE_REPLY_BRIEF,
    CHOICE_REPLY_NORMAL,
    CHOICE_ASK_ONCE,
    CHOICE_WAIT,
    CHOICE_REVIEW_INTERNALLY,
    CHOICE_PREPARE_ACTION,
}

# 文本模式
_FREE_RE = re.compile(r"(?:我)?(?:现在|这会儿|刚)?\s*(?:方便|有空|闲了|忙完了|忙好了|忙完|忙好|随时可以)")
_BUSY_RE = re.compile(r"(?:我)?(?:现在|这会儿|正在|正)?\s*(?:很忙|开会|在忙|正忙|有事|忙着呢|忙着|没空|走不开)(?!完|好)")
_ENCOURAGE_RE = re.compile(r"(?:做得好|太棒了|真棒|真聪明|很厉害|赞|非常感谢|谢谢你|今天很顺利|你帮了大忙|表现很好)")
_SETBACK_RE = re.compile(r"(?:搞砸了|做错了|真笨|真糟糕|很失望|你错了|不对|太差了|糟糕透了|被批评了|受挫)")
_CORRECTION_RE = re.compile(r"(?:刚才我说错了|我弄错了|纠正一下|其实你没做错|误会你了|收回刚才的话|其实你做得对)")
_GREETING_RE = re.compile(r"^(?:在吗|在不在|哈喽|hello|hi|你好|在么|你在吗)[？?！!~～]*$", re.IGNORECASE)


@dataclass
class AffectState:
    valence: float = BASELINE_VALENCE
    arousal: float = BASELINE_AROUSAL
    social_caution: float = BASELINE_CAUTION
    last_updated_at: float = 0.0
    last_updated_cycle: Optional[int] = None

    def clamped(self) -> AffectState:
        return AffectState(
            valence=max(-1.0, min(1.0, self.valence)),
            arousal=max(0.0, min(1.0, self.arousal)),
            social_caution=max(0.0, min(1.0, self.social_caution)),
            last_updated_at=self.last_updated_at,
            last_updated_cycle=self.last_updated_cycle,
        )

    def decayed(self, now_ts: float, *, cycle: Optional[int] = None) -> AffectState:
        """按经过时间向基线回落，轮号用于定位记录。"""
        anchor = max(now_ts, self.last_updated_at)
        dt = affect_age(anchor, self.last_updated_at) if self.last_updated_at > 0. else 0.
        factor = math.pow(0.5, dt / HALF_LIFE_SEC)
        v = BASELINE_VALENCE + (self.valence - BASELINE_VALENCE) * factor
        a = BASELINE_AROUSAL + (self.arousal - BASELINE_AROUSAL) * factor
        c = BASELINE_CAUTION + (self.social_caution - BASELINE_CAUTION) * factor
        return AffectState(valence=v, arousal=a, social_caution=c, last_updated_at=anchor,
                           last_updated_cycle=cycle).clamped()

    def to_dict(self) -> Dict[str, Any]:
        result = asdict(self)
        if self.last_updated_cycle is None:
            result.pop('last_updated_cycle')
        return result

    def operational_mood(self) -> str:
        """Summarize the same values used for situational self-observation."""
        if self.valence >= .10:
            tone = '偏愉快'
        elif self.valence <= -.10:
            tone = '偏不快'
        else:
            tone = '愉快或不快的方向不明显'
        activation = '唤醒偏高' if self.arousal >= .30 else '唤醒较低'
        return f'{tone}，{activation}'

    def self_report(self) -> str:
        if self.valence >= .10:
            return '我这会儿心情偏愉快。'
        if self.valence <= -.10:
            return '我这会儿心里有些不舒服。'
        if self.arousal >= .30:
            return '我这会儿心里还有一点波动。'
        return '我这会儿心情比较平静。'

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> AffectState:
        return cls(
            valence=float(d.get("valence", BASELINE_VALENCE)),
            arousal=float(d.get("arousal", BASELINE_AROUSAL)),
            social_caution=float(d.get("social_caution", BASELINE_CAUTION)),
            last_updated_at=float(d.get("last_updated_at", 0.0)),
            last_updated_cycle=d.get("last_updated_cycle"),
        ).clamped()


@dataclass
class SituationSnapshot:
    owner_key: str
    timestamp: float
    timezone: str = "Asia/Ulaanbaatar"
    trigger_source: str = "inbound_message"
    audience: str = "private"
    user_stated_availability: str = "unknown"  # "busy", "free", "unknown"
    availability_expires_at: Optional[float] = None
    pending_items: List[Dict[str, Any]] = field(default_factory=list)
    active_contact_rules: List[str] = field(default_factory=list)
    evidence_ids: List[str] = field(default_factory=list)
    affect: AffectState = field(default_factory=AffectState)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["affect"] = self.affect.to_dict()
        return d


class SituationStore:
    """情境快照与情绪事件持久化存储"""

    def __init__(self, db):
        self.db = db
        self._init_tables()

    def _init_tables(self):
        with self.db._get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""
            CREATE TABLE IF NOT EXISTS affect_state_records (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                valence REAL NOT NULL,
                arousal REAL NOT NULL,
                social_caution REAL NOT NULL,
                last_updated_at REAL NOT NULL
            )""")
            conn.execute("""
            CREATE TABLE IF NOT EXISTS affect_event_ledger (
                ledger_id TEXT PRIMARY KEY,
                source_event_id TEXT UNIQUE NOT NULL,
                owner_key TEXT,
                event_type TEXT NOT NULL,
                delta_v REAL NOT NULL,
                delta_a REAL NOT NULL,
                delta_c REAL NOT NULL,
                status TEXT NOT NULL,  -- 'active' or 'replaced'
                replaced_by_event_id TEXT,
                created_at REAL NOT NULL
            )""")
            conn.execute("""
            CREATE TABLE IF NOT EXISTS user_availability_states (
                owner_key TEXT PRIMARY KEY,
                state TEXT NOT NULL,
                source_event_id TEXT,
                expires_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )""")
            for table, column in (('affect_state_records', 'updated_cycle'), ('affect_event_ledger', 'created_cycle')):
                if column not in {row[1] for row in conn.execute(f'PRAGMA table_info({table})')}:
                    conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} INTEGER')

    def load_affect_state(self, now_ts: float) -> AffectState:
        cycle = current_cycle()
        with self.db._get_connection() as conn:
            r = conn.execute("SELECT * FROM affect_state_records WHERE id = 1").fetchone()
            if not r:
                init_state = AffectState(BASELINE_VALENCE, BASELINE_AROUSAL, BASELINE_CAUTION, now_ts, cycle)
                conn.execute(
                    "INSERT INTO affect_state_records (id, valence, arousal, social_caution, last_updated_at, updated_cycle) VALUES (1, ?, ?, ?, ?, ?)",
                    (init_state.valence, init_state.arousal, init_state.social_caution, init_state.last_updated_at, cycle)
                )
                return init_state
            st = AffectState(r["valence"], r["arousal"], r["social_caution"], r["last_updated_at"], r["updated_cycle"])
            # 计算持久化时间经过后的衰减
            return st.decayed(now_ts, cycle=cycle)

    def save_affect_state(self, state: AffectState):
        c = state.clamped()
        cycle = current_cycle()
        with self.db._get_connection() as conn:
            conn.execute("""
            INSERT INTO affect_state_records (id, valence, arousal, social_caution, last_updated_at, updated_cycle)
            VALUES (1, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                valence=excluded.valence,
                arousal=excluded.arousal,
                social_caution=excluded.social_caution,
                last_updated_at=excluded.last_updated_at,
                updated_cycle=excluded.updated_cycle
            """, (c.valence, c.arousal, c.social_caution, c.last_updated_at,
                  cycle if c.last_updated_cycle is None else c.last_updated_cycle))

    def record_affect_event(
        self,
        *,
        source_event_id: str,
        owner_key: str,
        event_type: str,
        delta_v: float,
        delta_a: float,
        delta_c: float,
        now_ts: float,
    ) -> Optional[str]:
        """记录情绪事件账本；若同一来源事件已存在则返回 None (幂等)"""
        lid = f"afl_{int(now_ts*1000)}_{uuid.uuid4().hex[:6]}"
        with self.db._get_connection() as conn:
            cur = conn.execute(
                """INSERT OR IGNORE INTO affect_event_ledger
                   (ledger_id, source_event_id, owner_key, event_type, delta_v, delta_a, delta_c, status, created_at, created_cycle)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)""",
                (lid, source_event_id, owner_key, event_type, delta_v, delta_a, delta_c, now_ts, current_cycle())
            )
            return lid if cur.rowcount > 0 else None

    def apply_observed_event(self, conn, *, source_event_id, owner_key, event_type, deltas, now_ts):
        """Settle one sourced contribution together with its owning receipt."""
        cycle = current_cycle()
        row = conn.execute('SELECT * FROM affect_state_records WHERE id=1').fetchone()
        prior = AffectState(row['valence'], row['arousal'], row['social_caution'], row['last_updated_at'],
                            row['updated_cycle']) if row else AffectState(last_updated_at=now_ts,
                                                                         last_updated_cycle=cycle)
        before = prior.decayed(now_ts, cycle=cycle)
        ledger_id = 'afl_' + uuid.uuid4().hex
        inserted = conn.execute('''INSERT OR IGNORE INTO affect_event_ledger
            (ledger_id, source_event_id, owner_key, event_type, delta_v, delta_a, delta_c, status, created_at, created_cycle)
            VALUES (?,?,?,?,?,?,?,'active',?,?)''',
            (ledger_id, source_event_id, owner_key, event_type, *deltas, before.last_updated_at, cycle))
        if not inserted.rowcount:
            return None
        dv, da, dc = deltas
        after = AffectState(before.valence + dv, before.arousal + da, before.social_caution + dc,
                            before.last_updated_at, cycle).clamped()
        conn.execute('''INSERT INTO affect_state_records
            (id,valence,arousal,social_caution,last_updated_at,updated_cycle) VALUES (1,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET valence=excluded.valence, arousal=excluded.arousal,
            social_caution=excluded.social_caution, last_updated_at=excluded.last_updated_at,
            updated_cycle=excluded.updated_cycle''',
            (after.valence, after.arousal, after.social_caution, after.last_updated_at, cycle))
        return {'ledger_id': ledger_id, 'before': before.to_dict(), 'after': after.to_dict()}

    def replace_affect_events(self, source_pattern: str, correcting_event_id: str, now_ts: float) -> int:
        """纠正/取消此前产生影响的活跃情绪事件"""
        with self.db._get_connection() as conn:
            cur = conn.execute(
                """UPDATE affect_event_ledger
                   SET status = 'replaced', replaced_by_event_id = ?
                   WHERE status = 'active' AND (source_event_id = ? OR event_type = ?)""",
                (correcting_event_id, source_pattern, source_pattern)
            )
            return cur.rowcount

    def recompute_affect_from_ledger(self, now_ts: float) -> AffectState:
        """从基线与活跃账本重新计算当前情绪"""
        cycle = current_cycle()
        with self.db._get_connection() as conn:
            rows = conn.execute("""SELECT * FROM affect_event_ledger
                WHERE status='active' AND created_at<=? ORDER BY created_at,rowid""", (now_ts,)).fetchall()
        cur = AffectState(BASELINE_VALENCE, BASELINE_AROUSAL, BASELINE_CAUTION, rows[0]["created_at"] if rows else now_ts)
        for r in rows:
            cur = cur.decayed(r["created_at"], cycle=r["created_cycle"])
            cur.valence += r["delta_v"]
            cur.arousal += r["delta_a"]
            cur.social_caution += r["delta_c"]
            cur.last_updated_at = r["created_at"]
            cur = cur.clamped()
        final_state = cur.decayed(now_ts, cycle=cycle)
        self.save_affect_state(final_state)
        return final_state

    def set_user_availability(self, owner_key: str, state: str, source_event_id: str, duration_sec: float, now_ts: float):
        expires_at = now_ts + duration_sec
        with self.db._get_connection() as conn:
            conn.execute("""
            INSERT INTO user_availability_states (owner_key, state, source_event_id, expires_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(owner_key) DO UPDATE SET
                state=excluded.state,
                source_event_id=excluded.source_event_id,
                expires_at=excluded.expires_at,
                updated_at=excluded.updated_at
            """, (owner_key, state, source_event_id, expires_at, now_ts))

    def get_user_availability(self, owner_key: str, now_ts: float) -> Tuple[str, Optional[float]]:
        with self.db._get_connection() as conn:
            r = conn.execute("SELECT state, expires_at FROM user_availability_states WHERE owner_key = ?", (owner_key,)).fetchone()
            if r and r["expires_at"] > now_ts:
                return r["state"], r["expires_at"]
            return "unknown", None


class SituationEngine:
    """情境感知与情绪驱动核心引擎"""

    def __init__(self, db):
        self.db = db
        self.store = SituationStore(db)

    def observe_inbound(
        self,
        *,
        owner_key: str,
        channel: str,
        contact_id: str,
        session_id: str,
        source_event_id: str,
        text: str,
        now_ts: float,
        rule_result: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """入站消息触发情境与情绪观察更新"""
        t = (text or "").strip()
        state = self.store.load_affect_state(now_ts)
        updates: Dict[str, Any] = {"event_id": source_event_id}

        # 1. 显式可用状态更新 (仅取用户明说，不伪造；优先识别空闲/忙完)
        if _FREE_RE.search(t):
            self.store.set_user_availability(owner_key, "free", source_event_id, duration_sec=7200.0, now_ts=now_ts)
            updates["availability"] = "free"
        elif _BUSY_RE.search(t):
            self.store.set_user_availability(owner_key, "busy", source_event_id, duration_sec=3600.0, now_ts=now_ts)
            updates["availability"] = "busy"

        # 2. 情绪纠正事件
        if _CORRECTION_RE.search(t):
            # 用户纠正前言，标记被纠正事件为 replaced，并重算
            replaced_count = self.store.replace_affect_events("setback", source_event_id, now_ts)
            if replaced_count > 0:
                state = self.store.recompute_affect_from_ledger(now_ts)
                updates["affect_correction"] = {"replaced": replaced_count, "state": state.to_dict()}
                return updates

        # 3. 情绪突变规则 (鼓励 / 挫折)
        # 注意：「我现在忙」「别打扰我」只更新情境和勿扰规则，不算被拒绝/挫折
        if _ENCOURAGE_RE.search(t):
            lid = self.store.record_affect_event(
                source_event_id=source_event_id, owner_key=owner_key, event_type="encouragement",
                delta_v=0.25, delta_a=0.15, delta_c=-0.05, now_ts=now_ts)
            if lid:
                state.valence += 0.25
                state.arousal += 0.15
                state.social_caution -= 0.05
                state.last_updated_at = now_ts
                state = state.clamped()
                self.store.save_affect_state(state)
                updates["affect_delta"] = {"type": "encouragement", "ledger_id": lid}
        elif _SETBACK_RE.search(t):
            lid = self.store.record_affect_event(
                source_event_id=source_event_id, owner_key=owner_key, event_type="setback",
                delta_v=-0.25, delta_a=0.30, delta_c=0.15, now_ts=now_ts)
            if lid:
                state.valence -= 0.25
                state.arousal += 0.30
                state.social_caution += 0.15
                state.last_updated_at = now_ts
                state = state.clamped()
                self.store.save_affect_state(state)
                updates["affect_delta"] = {"type": "setback", "ledger_id": lid}
        else:
            # 持续时间自然衰减保存
            self.store.save_affect_state(state)

        updates["current_affect"] = state.to_dict()
        return updates

    def capture_snapshot(
        self,
        *,
        owner_key: str,
        channel: str,
        contact_id: str,
        session_id: str,
        now_ts: float,
        trigger_source: str = "inbound_message",
        timezone: str = "Asia/Ulaanbaatar",
        pending_items: Optional[List[Dict[str, Any]]] = None,
        active_rules: Optional[List[str]] = None,
        evidence_ids: Optional[List[str]] = None,
    ) -> SituationSnapshot:
        """生成当前瞬间的情境快照"""
        avail, exp = self.store.get_user_availability(owner_key, now_ts)
        affect = self.store.load_affect_state(now_ts)
        return SituationSnapshot(
            owner_key=owner_key,
            timestamp=now_ts,
            timezone=timezone,
            trigger_source=trigger_source,
            audience="private",
            user_stated_availability=avail,
            availability_expires_at=exp,
            pending_items=pending_items or [],
            active_contact_rules=active_rules or [],
            evidence_ids=evidence_ids or [],
            affect=affect,
        )

    def select_action(
        self,
        snapshot: SituationSnapshot,
        *,
        incoming_text: Optional[str] = None,
        timing_allowed: bool = True,
        has_unverified_fact: bool = False,
    ) -> Tuple[str, str]:
        """
        确定性行为选择器 (交接文档 §5):
        返回 (choice, reason_code)
        只生成或准备选项，绝不直接外发出站。
        """
        affect = snapshot.affect
        avail = snapshot.user_stated_availability

        # 情境 A: 收到来信 (如「在吗？」)
        if snapshot.trigger_source == "inbound_message":
            text = (incoming_text or "").strip()
            is_greeting = bool(_GREETING_RE.match(text))

            if is_greeting:
                if avail == "busy":
                    return CHOICE_REPLY_BRIEF, "greeting_user_busy_reply_brief"
                elif avail == "free" and len(snapshot.pending_items) > 0:
                    return CHOICE_REPLY_NORMAL, "greeting_user_free_with_pending_items"
                else:
                    return CHOICE_REPLY_NORMAL, "greeting_normal_reply"

            if avail == "busy":
                return CHOICE_REPLY_BRIEF, "user_busy_reply_brief"

            return CHOICE_REPLY_NORMAL, "user_chat_normal_reply"

        # 情境 B: 后台/无新来信 (到期约定、巡检或心跳)
        # 1. 挫折与高谨慎分支：social_caution >= 0.32 且存在待核实事实时，转为内部复查
        if affect.social_caution >= 0.32 and has_unverified_fact:
            return CHOICE_REVIEW_INTERNALLY, "cautious_review_due_to_social_caution"

        # 2. 有未完事项或到期任务
        if snapshot.pending_items:
            if timing_allowed and avail != "busy":
                return CHOICE_PREPARE_ACTION, "timing_allowed_prepare_scheduled_action"
            return CHOICE_REVIEW_INTERNALLY, "timing_unclear_or_busy_review_internally"

        return CHOICE_WAIT, "no_action_needed_wait"

    def sync_from_psyche_settlement(
        self,
        *,
        source_event_id: str,
        owner_key: str = "default",
        pulse_delta: float,
        repress: int,
        trauma_flash: Optional[str] = None,
        now_ts: Optional[float] = None
    ) -> AffectState:
        """
        Phase 3 结算后：仅当内核发生显著内源冲击 (|pulse_delta| >= 0.40、潜意识压抑或创伤闪回) 时，
        通过 SituationStore.record_affect_event() 写入幂等情绪事件账本并调用 recompute_affect_from_ledger()，
        既打通深层本我/超我结算与三维情境情绪，又 100% 保持交接文档 §5 (A2) 账本重算幂等性与基线衰减不变量！
        """
        ts = now_ts if now_ts is not None else time.time()
        if trauma_flash or pulse_delta <= -0.40 or repress == 1:
            lid = self.store.record_affect_event(
                source_event_id=source_event_id,
                owner_key=owner_key,
                event_type="internal_setback",
                delta_v=max(-0.30, 0.35 * pulse_delta),
                delta_a=0.18 if trauma_flash else 0.10,
                delta_c=0.12 if (repress == 1 or trauma_flash) else 0.06,
                now_ts=ts
            )
            if lid:
                return self.store.recompute_affect_from_ledger(ts)
        elif pulse_delta >= 0.40:
            lid = self.store.record_affect_event(
                source_event_id=source_event_id,
                owner_key=owner_key,
                event_type="internal_catharsis",
                delta_v=min(0.25, 0.30 * pulse_delta),
                delta_a=0.08,
                delta_c=-0.05,
                now_ts=ts
            )
            if lid:
                return self.store.recompute_affect_from_ledger(ts)
        return self.store.load_affect_state(ts)

    def project_to_drive_modulation(self, now_ts: Optional[float] = None) -> np.ndarray:
        """
        Phase 1 快通道前：将当前三维情境情绪投射为 5 维本我驱力微调偏置向量
        [eros_connection, eros_curiosity, aggression, thanatos_compulsion, thanatos_nirvana]
        """
        ts = now_ts if now_ts is not None else time.time()
        aff = self.store.load_affect_state(ts)
        dv = aff.valence - BASELINE_VALENCE
        dc = aff.social_caution - BASELINE_CAUTION
        da = aff.arousal - BASELINE_AROUSAL
        return np.array([
            0.12 * dv - 0.10 * max(0.0, dc),          # eros_connection
            0.08 * dv + 0.05 * max(0.0, da),          # eros_curiosity
            0.10 * max(0.0, -dv) + 0.08 * max(0.0, da), # aggression
            0.15 * max(0.0, dc),                      # thanatos_compulsion
            0.12 * max(0.0, -dv) * max(0.0, dc)       # thanatos_nirvana
        ], dtype=np.float64)
