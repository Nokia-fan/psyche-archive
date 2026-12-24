"""
psyche/contact_policy.py - 用户联系规则 (勿扰) 存储、解析与共享出站判定

交接文档 §4 (A1)：
1. 用户规则用独立表保存 (contact_rules)，owner_key 为已验证身份 (渠道:机器人账号:发送者)，
   不使用昵称或正文自报身份；只在同一身份 (或显式绑定的身份) 范围内生效。
2. 只从已授权的正常入站路径解析有限句式；来源事件去重，重复事件不延长有效期、不多发确认；
   低置信或冲突只追问，不写规则；否定、转述、引用和假设不更新规则。
3. 共享判定 ContactPolicy.evaluate()：输入已验证联系人、渠道、消息类别、当前时间、可选提醒例外，
   输出 allow / defer / skip / deny、原因码、规则 ID、下次允许时刻。类别由可信调用方给出。
   发送前读取最新规则 (每次判定都直接查库，不缓存入队时快照)。
4. 一次性区间以 UTC 存储；重复窗口保留时区与本地时刻，按本地钟计算 (不是固定 24 小时递推)。
5. 旧 contacts.quiet_hours 继续读取、在判定时合并 (只读，不改写旧数据)；
   旧数据只约束主动联系与回访，不约束用户明确约定的提醒。
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, time as dtime
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# ----------------------------------------------------------------------------- 常量

ALLOW, DEFER, SKIP, DENY = "allow", "defer", "skip", "deny"

CATEGORY_DIRECT_REPLY = "direct_reply"
CATEGORY_PROACTIVE = "proactive_contact"
CATEGORY_FOLLOW_UP = "follow_up"
CATEGORY_REMINDER = "reminder"
TRUSTED_CATEGORIES = {CATEGORY_DIRECT_REPLY, CATEGORY_PROACTIVE, CATEGORY_FOLLOW_UP, CATEGORY_REMINDER}

KIND_TEMPORARY = "temporary"
KIND_ONCE = "once"
KIND_DAILY = "daily"
KIND_REMINDER_EXCEPTION = "reminder_exception"

DEFAULT_TEMPORARY_MINUTES = 60


@dataclass
class PolicyVerdict:
    decision: str
    reason_code: str
    rule_ids: List[str] = field(default_factory=list)
    next_allowed_ts: Optional[float] = None

    @property
    def allowed(self) -> bool:
        return self.decision == ALLOW

    def as_reason(self) -> str:
        """写入任务 cancel_reason 的可追溯原因串"""
        return f"contact_rule:{self.reason_code}:{','.join(self.rule_ids)}"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ContactRule:
    rule_id: str
    owner_key: str
    kind: str
    timezone: Optional[str]
    start_utc: Optional[float] = None
    end_utc: Optional[float] = None
    daily_start: Optional[str] = None
    daily_end: Optional[str] = None
    target_ref: Optional[str] = None
    scope: str = "contact"
    status: str = "active"
    source_event_id: Optional[str] = None
    version: int = 1
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ----------------------------------------------------------------------------- 时间工具

def _zone(tz: Optional[str]) -> Optional[ZoneInfo]:
    if not tz:
        return None
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _hhmm_to_time(s: str) -> dtime:
    h, m = s.split(":")
    return dtime(int(h) % 24, int(m))


def daily_window_contains(daily_start: str, daily_end: str, tz: str, ts: float) -> bool:
    z = _zone(tz)
    if z is None:
        return False
    local = datetime.fromtimestamp(ts, z).time().replace(second=0, microsecond=0)
    st, en = _hhmm_to_time(daily_start), _hhmm_to_time(daily_end)
    if st == en:
        return False
    if st < en:
        return st <= local < en
    return local >= st or local < en


def daily_window_end_after(daily_start: str, daily_end: str, tz: str, ts: float) -> float:
    """ts 落在每日窗口内时，返回该窗口按本地钟计算的结束时刻 (UTC 时间戳)"""
    z = _zone(tz)
    local = datetime.fromtimestamp(ts, z)
    st, en = _hhmm_to_time(daily_start), _hhmm_to_time(daily_end)
    end_date = local.date()
    if st > en and local.time() >= st:
        end_date = end_date + timedelta(days=1)
    end_local = datetime.combine(end_date, en, tzinfo=z)
    return end_local.timestamp()


def fmt_local(ts: float, tz: Optional[str]) -> str:
    z = _zone(tz)
    d = datetime.fromtimestamp(ts, z) if z else datetime.fromtimestamp(ts)
    return d.strftime("%m月%d日 %H:%M")


# ----------------------------------------------------------------------------- 存储

class ContactRuleStore:
    """联系规则独立表 (与 PsycheDatabase 共用 SQLite 文件与连接工厂，CREATE IF NOT EXISTS 迁移)"""

    def __init__(self, db):
        self.db = db
        self._init_tables()

    def _init_tables(self):
        with self.db._get_connection() as conn:
            c = conn.cursor()
            c.execute("""
            CREATE TABLE IF NOT EXISTS contact_rules (
                rule_id TEXT PRIMARY KEY,
                owner_key TEXT NOT NULL,
                scope TEXT NOT NULL,
                kind TEXT NOT NULL,
                timezone TEXT,
                start_utc REAL,
                end_utc REAL,
                daily_start TEXT,
                daily_end TEXT,
                target_ref TEXT,
                status TEXT NOT NULL,
                source_event_id TEXT,
                revoked_by_event_id TEXT,
                version INTEGER DEFAULT 1,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )""")
            c.execute("CREATE INDEX IF NOT EXISTS idx_contact_rules_owner ON contact_rules (owner_key, status)")
            c.execute("""
            CREATE TABLE IF NOT EXISTS contact_rule_events (
                source_event_id TEXT PRIMARY KEY,
                owner_key TEXT NOT NULL,
                result_json TEXT,
                created_at REAL NOT NULL
            )""")
            c.execute("""
            CREATE TABLE IF NOT EXISTS identity_links (
                owner_key TEXT NOT NULL,
                linked_key TEXT NOT NULL,
                source TEXT,
                created_at REAL NOT NULL,
                PRIMARY KEY (owner_key, linked_key)
            )""")
            c.execute("""
            CREATE TABLE IF NOT EXISTS contact_policy_decisions (
                decision_id TEXT PRIMARY KEY,
                owner_keys_json TEXT,
                contact_id TEXT,
                channel TEXT,
                category TEXT NOT NULL,
                task_ref TEXT,
                decision TEXT NOT NULL,
                reason_code TEXT NOT NULL,
                rule_ids_json TEXT,
                next_allowed_ts REAL,
                decided_at REAL NOT NULL
            )""")
            c.execute("CREATE INDEX IF NOT EXISTS idx_policy_decisions_task ON contact_policy_decisions (task_ref)")

    # ---- 来源事件去重 ----
    def get_event_result(self, source_event_id: str) -> Optional[Dict[str, Any]]:
        with self.db._get_connection() as conn:
            r = conn.execute("SELECT result_json FROM contact_rule_events WHERE source_event_id = ?", (source_event_id,)).fetchone()
            return json.loads(r["result_json"]) if r else None

    def claim_event(self, source_event_id: str, owner_key: str, result: Dict[str, Any], now: float) -> bool:
        with self.db._get_connection() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO contact_rule_events (source_event_id, owner_key, result_json, created_at) VALUES (?, ?, ?, ?)",
                (source_event_id, owner_key, json.dumps(result, ensure_ascii=False), now))
            return cur.rowcount > 0

    # ---- 规则读写 ----
    def _row(self, r) -> ContactRule:
        return ContactRule(
            rule_id=r["rule_id"], owner_key=r["owner_key"], kind=r["kind"], timezone=r["timezone"],
            start_utc=r["start_utc"], end_utc=r["end_utc"], daily_start=r["daily_start"], daily_end=r["daily_end"],
            target_ref=r["target_ref"], scope=r["scope"], status=r["status"], source_event_id=r["source_event_id"],
            version=r["version"], created_at=r["created_at"], updated_at=r["updated_at"])

    def insert_rule(self, rule: ContactRule, conn=None):
        sql = """INSERT INTO contact_rules (rule_id, owner_key, scope, kind, timezone, start_utc, end_utc,
                 daily_start, daily_end, target_ref, status, source_event_id, version, created_at, updated_at)
                 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""
        args = (rule.rule_id, rule.owner_key, rule.scope, rule.kind, rule.timezone, rule.start_utc, rule.end_utc,
                rule.daily_start, rule.daily_end, rule.target_ref, rule.status, rule.source_event_id, rule.version,
                rule.created_at, rule.updated_at)
        if conn is not None:
            conn.execute(sql, args)
        else:
            with self.db._get_connection() as c:
                c.execute(sql, args)

    def list_rules(self, owner_keys: List[str], status: Optional[str] = "active", kinds: Optional[List[str]] = None) -> List[ContactRule]:
        if not owner_keys:
            return []
        q = f"SELECT * FROM contact_rules WHERE owner_key IN ({','.join('?' * len(owner_keys))})"
        args: List[Any] = list(owner_keys)
        if status:
            q += " AND status = ?"
            args.append(status)
        if kinds:
            q += f" AND kind IN ({','.join('?' * len(kinds))})"
            args.extend(kinds)
        q += " ORDER BY created_at ASC"
        with self.db._get_connection() as conn:
            return [self._row(r) for r in conn.execute(q, tuple(args)).fetchall()]

    def get_rule(self, rule_id: str) -> Optional[ContactRule]:
        with self.db._get_connection() as conn:
            r = conn.execute("SELECT * FROM contact_rules WHERE rule_id = ?", (rule_id,)).fetchone()
            return self._row(r) if r else None

    def revoke_rule(self, rule_id: str, owner_keys: List[str], source_event_id: Optional[str], now: float) -> bool:
        """只撤销有权操作 (owner_key 属于调用者身份范围) 的规则；版本号递增"""
        if not owner_keys:
            return False
        with self.db._get_connection() as conn:
            cur = conn.execute(
                f"""UPDATE contact_rules SET status = 'revoked', revoked_by_event_id = ?, version = version + 1, updated_at = ?
                    WHERE rule_id = ? AND status = 'active' AND owner_key IN ({','.join('?' * len(owner_keys))})""",
                (source_event_id, now, rule_id, *owner_keys))
            return cur.rowcount > 0

    # ---- 身份范围 ----
    def link_identities(self, key_a: str, key_b: str, source: str = "explicit_binding"):
        now = time.time()
        with self.db._get_connection() as conn:
            for a, b in ((key_a, key_b), (key_b, key_a)):
                conn.execute("INSERT OR IGNORE INTO identity_links (owner_key, linked_key, source, created_at) VALUES (?, ?, ?, ?)",
                             (a, b, source, now))

    def identity_scope(self, owner_keys: List[str]) -> List[str]:
        keys = list(dict.fromkeys(k for k in owner_keys if k))
        if not keys:
            return []
        with self.db._get_connection() as conn:
            rows = conn.execute(
                f"SELECT linked_key FROM identity_links WHERE owner_key IN ({','.join('?' * len(keys))})", tuple(keys)).fetchall()
        for r in rows:
            if r["linked_key"] not in keys:
                keys.append(r["linked_key"])
        return keys

    def owner_keys_for_contact(self, channel: str, contact_id: str, session_id: Optional[str] = None) -> List[str]:
        """由渠道 + 已验证账号解析其绑定身份 (session_bindings.binding_key)，再扩展显式绑定"""
        keys: List[str] = []
        with self.db._get_connection() as conn:
            if session_id:
                for r in conn.execute(
                    "SELECT binding_key FROM session_bindings WHERE internal_session_id = ? AND channel = ? AND sender_id = ? AND enabled = 1",
                    (session_id, channel, contact_id),
                ).fetchall():
                    keys.append(r["binding_key"])
            if not keys:
                keys.extend(r["binding_key"] for r in conn.execute(
                    "SELECT binding_key FROM session_bindings WHERE channel = ? AND sender_id = ? AND enabled = 1",
                    (channel, contact_id),
                ))
            if not keys:
                # 兼容：查询 contact_rules 中该 channel / contact_id 相关的 owner_key
                for r in conn.execute(
                    "SELECT DISTINCT owner_key FROM contact_rules WHERE owner_key LIKE ? OR owner_key = ?",
                    (f"{channel}:%:{contact_id}", f"contact:{contact_id}")
                ).fetchall():
                    if r["owner_key"] not in keys:
                        keys.append(r["owner_key"])
                if not keys and session_id and session_id.startswith(f"sess_{channel}_"):
                    parts = session_id.split("_")
                    if len(parts) >= 4:
                        bot = parts[2]
                        keys.append(f"{channel}:{bot}:{contact_id}")
        return self.identity_scope(keys)

    def timezone_for_contact(self, channel: str, contact_id: str) -> Optional[str]:
        with self.db._get_connection() as conn:
            r = conn.execute("SELECT timezone FROM session_bindings WHERE channel = ? AND sender_id = ? LIMIT 1",
                             (channel, contact_id)).fetchone()
            if r and r["timezone"]:
                return r["timezone"]
            r2 = conn.execute("SELECT timezone FROM contact_rules WHERE owner_key LIKE ? AND timezone IS NOT NULL LIMIT 1",
                              (f"{channel}:%:{contact_id}",)).fetchone()
            return r2["timezone"] if r2 else None

    # ---- 判定审计 ----
    def record_decision(self, owner_keys: List[str], contact_id: str, channel: str, category: str,
                        task_ref: Optional[str], verdict: PolicyVerdict, now: float) -> str:
        did = f"cpd_{int(now*1000)}_{uuid.uuid4().hex[:6]}"
        with self.db._get_connection() as conn:
            conn.execute(
                """INSERT INTO contact_policy_decisions (decision_id, owner_keys_json, contact_id, channel, category, task_ref,
                   decision, reason_code, rule_ids_json, next_allowed_ts, decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (did, json.dumps(owner_keys), contact_id, channel, category, task_ref, verdict.decision, verdict.reason_code,
                 json.dumps(verdict.rule_ids), verdict.next_allowed_ts, now))
        return did

    def list_decisions(self, task_ref: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        q, args = "SELECT * FROM contact_policy_decisions", []
        if task_ref:
            q += " WHERE task_ref = ?"
            args.append(task_ref)
        q += " ORDER BY decided_at ASC LIMIT ?"
        args.append(limit)
        with self.db._get_connection() as conn:
            out = []
            for r in conn.execute(q, tuple(args)).fetchall():
                d = dict(r)
                d["rule_ids"] = json.loads(d.pop("rule_ids_json") or "[]")
                d["owner_keys"] = json.loads(d.pop("owner_keys_json") or "[]")
                out.append(d)
            return out


# ----------------------------------------------------------------------------- 有限句式解析

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_to_int(s: str) -> Optional[int]:
    if s.isdigit():
        return int(s)
    if s == "十":
        return 10
    if s.startswith("十"):
        return 10 + _CN_DIGITS.get(s[1:], -100)
    if s.endswith("十") and len(s) == 2:
        return _CN_DIGITS.get(s[0], -100) * 10
    if "十" in s and len(s) == 3:
        return _CN_DIGITS.get(s[0], -100) * 10 + _CN_DIGITS.get(s[2], -100)
    if len(s) == 1 and s in _CN_DIGITS:
        return _CN_DIGITS[s]
    return None


_NUM = r"(?:\d{1,2}|[零〇一二两三四五六七八九十]{1,3})"
_ANCHOR = r"(?:今天晚上|今天早上|今天下午|今天上午|明天早上|明天上午|明天下午|明天晚上|今天|今晚|今夜|今早|明天|明早|明晚|早上|上午|中午|下午|晚上|凌晨|傍晚)"

def _make_time_token(p: str) -> str:
    return (rf"(?P<{p}a>{_ANCHOR})?\s*(?P<{p}h>{_NUM})\s*(?:[:：]\s*(?P<{p}m>\d{{2}})|点\s*(?P<{p}half>半)?"
            rf"(?:\s*(?P<{p}m2>\d{{1,2}}|[一二三四五]十[一二三四五六七八九]?|十[一二三四五六七八九]?)\s*分?)?|时)")

_RANGE_RE = re.compile(
    _make_time_token("s") + r"\s*(?:到|至|～|~|-|—|–)\s*" + _make_time_token("e"))
_DND_TRIGGER = re.compile(r"(?:别|不要|勿|莫|不许)\s*(?:再)?\s*(?:主动)?\s*(?:找我|打扰我|打扰|联系我|发消息给我|给我发消息|来找我|烦我)|勿扰")
_CANCEL_RE = re.compile(r"(?:不用|不需要|取消|撤销|解除|关掉|关闭)\s*(?:了)?.{0,6}勿扰|勿扰.{0,6}(?:取消|撤销|解除|不用了|关掉|关闭)|可以(?:主动)?(?:找|联系)我了")
_EXCEPTION_RE = re.compile(r"(?:这|那)?(?:一)?(?:条|个)提醒.{0,8}(?:勿扰|免打扰).{0,6}(?:也|都)?(?:照发|照样发|照常发|要发|发给我)")
_QUOTE_RE = re.compile(r"[「『“\"'‘].*?(?:别|不要|勿扰|打扰).*?[」』”\"'’]")
_REPORTED_RE = re.compile(r"(?:他|她|它|别人|朋友|同事|有人|某人|老板|妈妈|爸爸|对方)\s*(?:说|讲|告诉|让|叫|要求)")
_HYPO_RE = re.compile(r"^(?:如果|假如|要是|万一|假设|倘若)|(?:我没(?:有)?说|不是说|并不是|我不是要|并没有说|没让你)")
_QUESTION_RE = re.compile(r"(?:要不要|能不能|可不可以|是否|吗|么)\s*[？?]?\s*$|[？?]\s*$")


def _resolve_time(anchor: Optional[str], hour: int, minute: int, base_local: datetime, prev: Optional[datetime]) -> Tuple[datetime, bool]:
    """把 (锚点, 时, 分) 解析为本地时刻；返回 (时刻, 是否显式日期)"""
    anchor = anchor or ""
    day_offset = 0
    explicit_day = False
    if anchor.startswith("明"):
        day_offset, explicit_day = 1, True
    elif anchor.startswith("今"):
        explicit_day = True
    pm = any(k in anchor for k in ("晚", "夜", "下午", "傍晚")) or (anchor == "中午" and hour < 6)
    if pm and hour < 12:
        hour += 12
    if anchor == "凌晨" and hour == 12:
        hour = 0
    d = base_local.date() + timedelta(days=day_offset)
    dt = datetime.combine(d, dtime(hour % 24, minute), tzinfo=base_local.tzinfo)
    return dt, explicit_day


def _extract_hm(m: re.Match, p: str) -> Optional[Tuple[int, int]]:
    h = _cn_to_int(m.group(f"{p}h"))
    if h is None or h < 0 or h > 24:
        return None
    mi = 0
    if m.group(f"{p}m"):
        mi = int(m.group(f"{p}m"))
    elif m.group(f"{p}half"):
        mi = 30
    elif m.group(f"{p}m2"):
        v = _cn_to_int(m.group(f"{p}m2"))
        if v is None:
            return None
        mi = v
    if mi < 0 or mi > 59:
        return None
    return h, mi


def parse_contact_rule_command(text: str, now_ts: float, timezone: Optional[str]) -> Optional[Dict[str, Any]]:
    """
    解析有限句式的联系规则指令。返回 None 表示不是规则指令 (按普通聊天处理)。
    返回 dict: {"action": "set"|"cancel"|"reminder_exception"|"clarify"|"ignored", ...}
    """
    t = (text or "").strip()
    if not t:
        return None
    has_trigger = bool(_DND_TRIGGER.search(t))
    is_cancel = bool(_CANCEL_RE.search(t))
    is_exception = bool(_EXCEPTION_RE.search(t))
    if not (has_trigger or is_cancel or is_exception):
        return None

    # 否定、转述、引用、假设：不更新规则
    if _QUOTE_RE.search(t) or _REPORTED_RE.search(t) or _HYPO_RE.search(t):
        return {"action": "ignored", "reason": "quoted_reported_or_hypothetical"}

    if is_exception:
        return {"action": "reminder_exception"}

    if is_cancel:
        if "每天" in t or "每晚" in t or "长期" in t:
            scope = "daily"
        elif "临时" in t or "刚才" in t or "刚刚" in t:
            scope = "recent_temporary"
        else:
            scope = "any"
        return {"action": "cancel", "scope": scope}

    # 疑问 / 商量语气：低置信，只追问
    if _QUESTION_RE.search(t):
        return {"action": "clarify", "reason": "question_form", "question": "你是希望我设一段时间不主动找你吗？可以告诉我从几点到几点。"}

    rng = _RANGE_RE.search(t)
    daily = bool(re.search(r"每天|每晚|每日|天天", t))
    if rng:
        s_hm, e_hm = _extract_hm(rng, "s"), _extract_hm(rng, "e")
        if not s_hm or not e_hm:
            return {"action": "clarify", "reason": "time_unparsed", "question": "我没听清具体时间，能再说一下从几点到几点吗？"}
        if daily:
            s_h, s_m = s_hm
            e_h, e_m = e_hm
            s_a, e_a = rng.group("sa") or "", rng.group("ea") or ""
            if any(k in s_a for k in ("晚", "夜", "下午")) and s_h < 12:
                s_h += 12
            if any(k in e_a for k in ("晚", "夜", "下午")) and e_h < 12:
                e_h += 12
            ds, de = f"{s_h % 24:02d}:{s_m:02d}", f"{e_h % 24:02d}:{e_m:02d}"
            if ds == de:
                return {"action": "clarify", "reason": "empty_window", "question": "开始和结束是同一时刻，你想设哪段时间？"}
            if not _zone(timezone):
                return {"action": "clarify", "reason": "timezone_missing", "question": "我还不知道你所在的时区，先告诉我一下，我再按你的本地时间设置。"}
            return {"action": "set", "kind": KIND_DAILY, "daily_start": ds, "daily_end": de, "timezone": timezone}
        z = _zone(timezone)
        if z is None:
            return {"action": "clarify", "reason": "timezone_missing", "question": "我还不知道你所在的时区，先告诉我一下，我再按你的本地时间设置。"}
        base = datetime.fromtimestamp(now_ts, z)
        start, _ = _resolve_time(rng.group("sa"), *s_hm, base_local=base, prev=None)
        e_anchor = rng.group("ea")
        if not e_anchor and rng.group("sa"):
            sa = rng.group("sa")
            # 「今晚 10 点到 11 点」：结束沿用开始的上下午语义
            if any(k in sa for k in ("晚", "夜", "下午", "傍晚")) and e_hm[0] < 12 and e_hm[0] + 12 > start.hour:
                e_anchor = "晚上"
        end, end_explicit_day = _resolve_time(e_anchor, *e_hm, base_local=base, prev=start)
        if not end_explicit_day and rng.group("sa") and rng.group("sa").startswith("明"):
            end = end + timedelta(days=1)
        if end <= start:
            end = end + timedelta(days=1)   # 跨午夜一次性区间
        if end.timestamp() <= now_ts:
            return {"action": "clarify", "reason": "window_in_past", "question": "这段时间已经过去了，你是指明天吗？"}
        if (end - start) > timedelta(hours=36):
            return {"action": "clarify", "reason": "window_too_long", "question": "这段时间有点长，能确认一下起止时间吗？"}
        return {"action": "set", "kind": KIND_ONCE, "start_utc": start.timestamp(), "end_utc": end.timestamp(), "timezone": timezone}

    # 有时间词但不成区间 → 只追问
    if re.search(_NUM + r"\s*(?:点|:|：|时)", t) and not re.search(r"(?:现在|先|暂时|这会儿)", t):
        return {"action": "clarify", "reason": "partial_time", "question": "你是想从什么时候到什么时候不被打扰？"}

    dur = re.search(r"(?P<n>" + _NUM + r")\s*(?P<u>分钟|小时|个小时)\s*(?:内|之内)?", t)
    minutes = DEFAULT_TEMPORARY_MINUTES
    if dur:
        n = _cn_to_int(dur.group("n"))
        if n:
            minutes = n * (60 if "小时" in dur.group("u") else 1)
    return {"action": "set", "kind": KIND_TEMPORARY, "start_utc": now_ts, "end_utc": now_ts + minutes * 60.0,
            "timezone": timezone, "minutes": minutes}


# ----------------------------------------------------------------------------- 共享判定

class ContactPolicy:
    """所有出站路径共用的联系规则判定 (每次判定直接读取最新规则)"""

    def __init__(self, db, store: Optional[ContactRuleStore] = None):
        self.db = db
        self.store = store or ContactRuleStore(db)

    # ---- 窗口工具 ----
    def _rule_contains(self, r: ContactRule, ts: float) -> bool:
        if r.kind in (KIND_TEMPORARY, KIND_ONCE):
            return r.start_utc is not None and r.end_utc is not None and r.start_utc <= ts < r.end_utc
        if r.kind == KIND_DAILY:
            return daily_window_contains(r.daily_start, r.daily_end, r.timezone, ts)
        return False

    def _rule_end(self, r: ContactRule, ts: float) -> float:
        if r.kind in (KIND_TEMPORARY, KIND_ONCE):
            return float(r.end_utc)
        return daily_window_end_after(r.daily_start, r.daily_end, r.timezone, ts)

    def _legacy_windows(self, contact_id: str, tz: Optional[str]) -> List[ContactRule]:
        """旧 contacts.quiet_hours (只读合并，不改写旧数据)"""
        try:
            c = self.db.get_contact(contact_id)
        except Exception:
            c = None
        if not c or not getattr(c, "quiet_hours", None):
            return []
        out = []
        for q in c.quiet_hours:
            try:
                s, e = q.split("-")
                _hhmm_to_time(s), _hhmm_to_time(e)
            except Exception:
                continue
            out.append(ContactRule(rule_id=f"legacy_quiet_hours:{contact_id}:{q}", owner_key=f"contact:{contact_id}",
                                   kind=KIND_DAILY, timezone=tz or "Asia/Ulaanbaatar", daily_start=s.strip(), daily_end=e.strip(),
                                   scope="legacy"))
        return out

    def active_windows(self, owner_keys: List[str], contact_id: Optional[str], tz: Optional[str], category: str) -> List[ContactRule]:
        rules = self.store.list_rules(owner_keys, status="active", kinds=[KIND_TEMPORARY, KIND_ONCE, KIND_DAILY])
        if contact_id and category in (CATEGORY_PROACTIVE, CATEGORY_FOLLOW_UP):
            rules = rules + self._legacy_windows(contact_id, tz)
        return rules

    def next_allowed_after(self, windows: List[ContactRule], ts: float, max_hops: int = 32) -> Tuple[float, List[str]]:
        """必须等所有适用时间规则都解除：反复跳到当前所有覆盖窗口的最晚结束时刻"""
        t = ts
        hit: List[str] = []
        for _ in range(max_hops):
            cover = [w for w in windows if self._rule_contains(w, t)]
            if not cover:
                return t, hit
            for w in cover:
                if w.rule_id not in hit:
                    hit.append(w.rule_id)
            t = max(self._rule_end(w, t) for w in cover)
        return t, hit

    def has_reminder_exception(self, owner_keys: List[str], task_ref: Optional[str]) -> Optional[str]:
        if not task_ref:
            return None
        for r in self.store.list_rules(owner_keys, status="active", kinds=[KIND_REMINDER_EXCEPTION]):
            if r.target_ref == task_ref:
                return r.rule_id
        return None

    # ---- 主判定 ----
    def evaluate(
        self,
        *,
        channel: str,
        contact_id: str,
        category: str,
        now_ts: float,
        owner_keys: Optional[List[str]] = None,
        session_id: Optional[str] = None,
        task_ref: Optional[str] = None,
        timezone: Optional[str] = None,
        authorized: bool = True,
        record: bool = True,
    ) -> PolicyVerdict:
        if category not in TRUSTED_CATEGORIES:
            verdict = PolicyVerdict(DENY, "untrusted_category")
        elif not authorized:
            verdict = PolicyVerdict(DENY, "authorization_revoked")
        else:
            keys = owner_keys if owner_keys is not None else self.store.owner_keys_for_contact(channel, contact_id, session_id)
            keys = self.store.identity_scope(keys)
            tz = timezone or self.store.timezone_for_contact(channel, contact_id)
            if category == CATEGORY_DIRECT_REPLY:
                verdict = PolicyVerdict(ALLOW, "direct_reply_allowed")
            else:
                windows = self.active_windows(keys, contact_id, tz, category)
                covering = [w for w in windows if self._rule_contains(w, now_ts)]
                if not covering:
                    verdict = PolicyVerdict(ALLOW, "no_active_rule")
                elif category == CATEGORY_REMINDER:
                    exc = self.has_reminder_exception(keys, task_ref)
                    if exc:
                        verdict = PolicyVerdict(ALLOW, "reminder_exception", [exc] + [w.rule_id for w in covering])
                    else:
                        nxt, hit = self.next_allowed_after(windows, now_ts)
                        verdict = PolicyVerdict(DEFER, "dnd_defer_reminder", hit, nxt)
                else:
                    nxt, hit = self.next_allowed_after(windows, now_ts)
                    verdict = PolicyVerdict(SKIP, "dnd_skip_" + category, hit, nxt)
            if record:
                self.store.record_decision(keys, contact_id, channel, category, task_ref, verdict, now_ts)
            return verdict
        if record:
            self.store.record_decision(owner_keys or [], contact_id, channel, category, task_ref, verdict, now_ts)
        return verdict

    # ---- 指令落地 (仅供已授权的正常入站路径调用；无公开写接口) ----
    def apply_command(
        self,
        command: Dict[str, Any],
        *,
        owner_key: str,
        source_event_id: str,
        now_ts: float,
        session_type: str = "private",
        channel: str = "qq",
        contact_id: Optional[str] = None,
        pending_reminder_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """返回 {"status", "reply", "rule_ids", "replayed"}；同一来源事件只生效一次"""
        prior = self.store.get_event_result(source_event_id)
        if prior is not None:
            prior = dict(prior)
            prior["replayed"] = True
            return prior

        action = command.get("action")
        result: Dict[str, Any] = {"status": "noop", "reply": None, "rule_ids": [], "replayed": False, "action": action}
        if session_type != "private":
            result.update(status="ignored_group_message")
        elif action == "ignored":
            result.update(status="ignored", reason=command.get("reason"))
        elif action == "clarify":
            result.update(status="clarify", reply=command.get("question"))
        elif action == "set":
            rid = f"cr_{int(now_ts*1000)}_{uuid.uuid4().hex[:6]}"
            rule = ContactRule(
                rule_id=rid, owner_key=owner_key, kind=command["kind"], timezone=command.get("timezone"),
                start_utc=command.get("start_utc"), end_utc=command.get("end_utc"),
                daily_start=command.get("daily_start"), daily_end=command.get("daily_end"),
                source_event_id=source_event_id, created_at=now_ts, updated_at=now_ts)
            tz = command.get("timezone")
            if rule.kind == KIND_DAILY:
                reply = f"好，每天 {rule.daily_start}–{rule.daily_end} 我不主动找你。"
            elif rule.kind == KIND_TEMPORARY:
                reply = f"好，{fmt_local(rule.end_utc, tz)[-5:]} 前我不主动找你。"
            else:
                reply = f"好，{fmt_local(rule.start_utc, tz)} 到 {fmt_local(rule.end_utc, tz)} 我不主动找你。"
            result.update(status="rule_created", reply=reply, rule_ids=[rid], rule=rule.to_dict())
            if self.store.claim_event(source_event_id, owner_key, result, now_ts):
                self.store.insert_rule(rule)
                return result
            prior = dict(self.store.get_event_result(source_event_id) or result)
            prior["replayed"] = True
            return prior
        elif action == "cancel":
            scope_keys = self.store.identity_scope([owner_key])
            active = self.store.list_rules([owner_key], status="active", kinds=[KIND_TEMPORARY, KIND_ONCE, KIND_DAILY])
            active = [r for r in active if r.kind == KIND_DAILY or (r.end_utc or 0) > now_ts]
            sc = command.get("scope")
            if sc == "daily":
                cands = [r for r in active if r.kind == KIND_DAILY]
            elif sc == "recent_temporary":
                cands = [r for r in active if r.kind in (KIND_TEMPORARY, KIND_ONCE)]
                if len(cands) > 1:
                    cands = sorted(cands, key=lambda r: r.created_at)[-1:]
            else:
                cands = active
            if not cands:
                result.update(status="nothing_to_cancel", reply="现在没有需要取消的勿扰安排。")
            elif len(cands) > 1:
                result.update(status="clarify", reply="你现在有好几条勿扰安排（临时的和每天的），想取消哪一条？")
            else:
                ok = self.store.revoke_rule(cands[0].rule_id, [owner_key], source_event_id, now_ts)
                result.update(status="rule_revoked" if ok else "noop", rule_ids=[cands[0].rule_id],
                              reply="好，这条勿扰取消了。" if ok else None)
        elif action == "reminder_exception":
            ids = list(pending_reminder_ids or [])
            if len(ids) == 1:
                rid = f"cre_{int(now_ts*1000)}_{uuid.uuid4().hex[:6]}"
                rule = ContactRule(rule_id=rid, owner_key=owner_key, kind=KIND_REMINDER_EXCEPTION, timezone=None,
                                   target_ref=ids[0], scope="reminder", source_event_id=source_event_id,
                                   created_at=now_ts, updated_at=now_ts)
                result.update(status="exception_created", rule_ids=[rid], target_ref=ids[0],
                              reply="好，这条提醒到点即使在勿扰时段也会发给你。")
                if self.store.claim_event(source_event_id, owner_key, result, now_ts):
                    self.store.insert_rule(rule)
                    return result
                prior = dict(self.store.get_event_result(source_event_id) or result)
                prior["replayed"] = True
                return prior
            elif not ids:
                result.update(status="clarify", reply="我这边没有找到待发的提醒，你指的是哪一条？")
            else:
                result.update(status="clarify", reply="你有好几条待发提醒，想让哪一条在勿扰时也照发？")
        self.store.claim_event(source_event_id, owner_key, result, now_ts)
        return result


_POLICY_CACHE: Dict[str, ContactPolicy] = {}


def get_contact_policy(db) -> ContactPolicy:
    """按数据库路径复用同一个判定实例 (表只初始化一次)"""
    key = getattr(db, "db_path", str(id(db)))
    pol = _POLICY_CACHE.get(key)
    if pol is None or pol.db is not db:
        pol = ContactPolicy(db)
        _POLICY_CACHE[key] = pol
    return pol
