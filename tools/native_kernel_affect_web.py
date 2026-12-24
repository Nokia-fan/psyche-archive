"""Persistent sessions for the local relational affect experiment."""
import json
import time
import uuid

from psyche.relational_affect import apply_event


class AffectRequestError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


SIGNALS = ("approach", "praise", "criticism", "withdrawal", "repair", "clarification")
CONTEXTS = ("direct", "playful", "quoted", "public", "repeated", "ambiguous")
AUDIENCES = ("private", "public")
RESPONSE_SPACES = ("offered", "pressured")
MEANINGS = ("playful", "quoted", "sincere")
PROFILE = ("recognition", "closeness", "autonomy", "caution")
OWNER_PERSON = "@affect-lab:lu"
OWNER_RELATIONSHIP = 0.85
OWNER_ADMIRATION = 0.70


def dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def number(value, lower, upper, label):
    if type(value) not in (int, float) or not lower <= value <= upper:
        raise AffectRequestError(f"{label}需要 {lower} 到 {upper} 之间的数值")
    return float(value)


def line(value, limit, label):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise AffectRequestError(f"{label}长度需要在 1 到 {limit} 字之间")
    value = value.strip()
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise AffectRequestError(f"{label}含有无效字符") from exc
    return value


def event_input(raw, turn, history):
    fields = {"person", "signal", "context", "text", "profile", "relationship"}
    optional = {"clarifies", "meaning", "replay_of", "role", "audience", "response_space"}
    if not isinstance(raw, dict) or not fields <= raw.keys() or raw.keys() - fields - optional:
        raise AffectRequestError("关系体验缺少必要字段或含有未知字段")
    role = raw.get("role")
    if role not in (None, "owner"):
        raise AffectRequestError("未知的实验角色")
    person = line(raw["person"], 60, "对象名")
    if role is None and person == OWNER_PERSON:
        raise AffectRequestError("请通过实验对象菜单选择主人角色")
    event = {
        "id": f"R{turn}",
        "person": OWNER_PERSON if role == "owner" else person,
        "text": line(raw["text"], 1000, "事件文本"),
        "signal": raw["signal"],
        "context": raw["context"],
        "relationship": number(raw["relationship"], -1, 1, "关系初始值"),
    }
    if role == "owner":
        event.update(role=role, relationship=OWNER_RELATIONSHIP, admiration=OWNER_ADMIRATION)
    if event["signal"] not in SIGNALS or event["context"] not in CONTEXTS:
        raise AffectRequestError("未知的事件类型或语境")
    for field, values, label in (
        ("audience", AUDIENCES, "场合"), ("response_space", RESPONSE_SPACES, "回应空间"),
    ):
        if field in raw:
            if raw[field] not in values:
                raise AffectRequestError(f"未知的{label}选项")
            event[field] = raw[field]
    if event["context"] == "public" and event.get("audience") == "private":
        raise AffectRequestError("旧式公开语境无法与私下场合同时使用")
    profile = raw["profile"]
    if not isinstance(profile, dict) or profile.keys() != set(PROFILE):
        raise AffectRequestError("人格输入需要四个维度")
    event["profile"] = {key: number(profile[key], 0, 1, key) for key in PROFILE}
    if history and event["profile"] != history[0]["input"]["profile"]:
        raise AffectRequestError("本次实验的人格输入已固定，请新建实验后再更换")
    existing = next((row["input"] for row in history if row["input"]["person"] == event["person"]), None)
    if existing:
        event["relationship"] = existing["relationship"]
    if "replay_of" in raw:
        original = next((row["input"] for row in history if row["input"]["id"] == raw["replay_of"]), None)
        if not original or "replay_of" in original:
            raise AffectRequestError("请选择一个原始事件重新提交")
        event["replay_of"] = original["id"]
    if event["signal"] == "clarification":
        target = next((row for row in history if row["input"]["id"] == raw.get("clarifies")), None)
        if (not target or target["input"]["person"] != event["person"]
                or target["input"]["signal"] == "clarification" or not target["changed"]):
            raise AffectRequestError("请选择同一对象已有的事件作为核对目标")
        if raw.get("meaning") not in MEANINGS:
            raise AffectRequestError("请填写对方确认的意思")
        event.update(clarifies=raw["clarifies"], meaning=raw["meaning"])
    elif "clarifies" in raw or "meaning" in raw:
        raise AffectRequestError("只有核对事件接受核对目标与确认意思")
    return event


def new_session(db):
    session_id = uuid.uuid4().hex
    db.execute("INSERT INTO affect_sessions VALUES (?, '{}')", (session_id,))
    return session_id


def request(db, endpoint, body=None):
    if endpoint not in ("/api/affect/state", "/api/affect/step", "/api/affect/new"):
        raise AffectRequestError("关系体验接口不存在", 404)
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS affect_sessions (
            session_id TEXT PRIMARY KEY, state_json TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS affect_history (
            session_id TEXT NOT NULL REFERENCES affect_sessions (session_id),
            turn INTEGER NOT NULL, row_json TEXT NOT NULL,
            PRIMARY KEY (session_id, turn))""")
        active = db.execute(
            "SELECT session_id, state_json FROM affect_sessions ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        session_id, state_json = active if active else (new_session(db), "{}")
        history = [
            json.loads(row[0]) for row in db.execute(
                "SELECT row_json FROM affect_history WHERE session_id=? ORDER BY turn", (session_id,)
            )
        ]
        if endpoint == "/api/affect/state":
            return {"session_id": session_id, "turn": len(history), "history": history}
        if not isinstance(body, dict) or type(body.get("expected_turn")) is not int:
            raise AffectRequestError("缺少有效的 expected_turn")
        if body.get("expected_session") != session_id or body["expected_turn"] != len(history):
            raise AffectRequestError("实验或轮次已改变，请刷新后再试", 409)
        if endpoint == "/api/affect/new":
            return {"session_id": new_session(db), "turn": 0, "history": []}

        turn = len(history) + 1
        event = event_input(body.get("event"), turn, history)
        try:
            state, row = apply_event(json.loads(state_json), event, time.time())
        except ValueError as exc:
            raise AffectRequestError("事件与已记录的资料不符，请检查原始记录或核对目标") from exc
        row = {**row, "turn": turn, "input": event}
        db.execute("UPDATE affect_sessions SET state_json=? WHERE session_id=?", (dump(state), session_id))
        db.execute("INSERT INTO affect_history VALUES (?, ?, ?)", (session_id, turn, dump(row)))
        history.append(row)
        return {"session_id": session_id, "turn": turn, "history": history}
