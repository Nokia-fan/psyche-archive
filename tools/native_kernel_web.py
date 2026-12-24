"""Local workbench for numerical rounds, symbolic reasoning and relational affect."""

import argparse
import errno
from http.client import HTTPConnection, HTTPException
import json
import math
import os
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sqlite3
import socket
import sys
import threading
import time
import traceback
from urllib.parse import urlsplit
import uuid
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from psyche.runtime_lease import RuntimeLease
from psyche_acceptance.primary_environment import PrimaryEnvironment
from tools.blackbox_cognition import Subject
from tools.native_kernel_affect_web import AffectRequestError, request as affect_request
from tools.probe_native_rounds import PORTS, TARGET, configure

STATIC = Path(__file__).with_name("native_kernel_web")
DEFAULT_EFFECTS = {"a0": [.4, 0.], "a1": [-.2, 0.]}
SERVICE_NAME = "psyche-native-kernel-web"


class RequestError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def vector(value, label, *, bound=None):
    if not isinstance(value, list) or len(value) != 2 or any(type(x) not in (float, int) for x in value):
        raise RequestError(f"{label} 需要两个有限数值")
    try:
        numbers = [float(x) for x in value]
    except OverflowError as exc:
        raise RequestError(f"{label} 超出浮点数范围") from exc
    if not all(math.isfinite(x) for x in numbers):
        raise RequestError(f"{label} 需要两个有限数值")
    if bound and not all(bound[0] <= x <= bound[1] for x in numbers):
        raise RequestError(f"{label} 超出可用范围 {bound[0]:g} 到 {bound[1]:g}")
    return numbers


def step_input(body):
    effects = body.get("effects")
    if not isinstance(effects, dict) or set(effects) != set(PORTS):
        raise RequestError("effects 需要 a0 和 a1 两组效果")
    effects = {name: vector(effects[name], name) for name in PORTS}
    if "observation" not in body:
        raise RequestError("缺少 observation，无新输入请传 null")
    observation = body["observation"]
    if observation is None:
        return None, effects
    if not isinstance(observation, dict) or set(observation) != {"cue", "sensed", "available"}:
        raise RequestError("观察需要 cue、sensed 和 available")
    available = observation["available"]
    if (not isinstance(available, list) or any(x not in PORTS for x in available)
            or len(set(available)) != len(available)):
        raise RequestError("available 只能包含互不重复的 a0、a1")
    # Distances between cue pairs are squared then summed by the kernel.
    safe_distance = math.sqrt(sys.float_info.max) / 4
    return dict(cue=vector(observation["cue"], "cue", bound=(-safe_distance, safe_distance)),
                sensed=vector(observation["sensed"], "sensed", bound=(0, 1)),
                available=available), effects


class Experiment:
    def __init__(self, path):
        self.path = path
        self.subject = Subject(path)
        self.kernel = self.subject.k
        self.session = self.subject.session
        self.rollback = path / "unfinished-turn.sqlite"
        try:
            with self.kernel.db._get_connection() as db:
                self.restore(db)
                db.execute("CREATE TABLE IF NOT EXISTS native_lab_history(turn INTEGER PRIMARY KEY, row_json TEXT NOT NULL)")
                db.execute("""CREATE TABLE IF NOT EXISTS native_language_sessions(
                    session_id TEXT PRIMARY KEY, state_json TEXT NOT NULL)""")
                db.execute("""CREATE TABLE IF NOT EXISTS native_language_history(
                    session_id TEXT NOT NULL, turn INTEGER NOT NULL, row_json TEXT NOT NULL,
                    PRIMARY KEY(session_id, turn), FOREIGN KEY(session_id) REFERENCES native_language_sessions(session_id))""")
                if not db.execute("SELECT 1 FROM native_language_sessions LIMIT 1").fetchone():
                    self.new_language(db)
            self.world = PrimaryEnvironment(self.kernel.db, "numeric", [DEFAULT_EFFECTS[k] for k in PORTS])
            self.kernel.primary.register_effector("lab.numeric", self.world.act)
            if not self.kernel.state(self.session).get("primary"):
                configure(self.subject, PORTS)
        except BaseException:
            self.subject.close()
            raise

    def restore(self, db):
        if self.rollback.exists():
            with closing(sqlite3.connect(self.rollback)) as previous:
                previous.backup(db)
            self.rollback.unlink()

    def state(self):
        with self.kernel.db._get_connection() as db:
            history = [json.loads(row[0]) for row in db.execute(
                "SELECT row_json FROM native_lab_history ORDER BY turn")]
        return dict(session_id=self.path.name, turn=len(history), history=history, target=TARGET,
                    effects=history[-1]["effects"] if history else DEFAULT_EFFECTS)

    @staticmethod
    def new_language(db):
        session_id = uuid.uuid4().hex
        db.execute("INSERT INTO native_language_sessions(session_id,state_json) VALUES(?,?)",
                   (session_id, "null"))
        return session_id

    def language_request(self, endpoint, body):
        with self.kernel.db._get_connection() as db:
            active = db.execute("""SELECT session_id,state_json FROM native_language_sessions
                                   ORDER BY rowid DESC LIMIT 1""").fetchone()
            session_id = active["session_id"]
            if endpoint != "/api/language/state":
                turn = db.execute("SELECT COALESCE(MAX(turn),0) FROM native_language_history WHERE session_id=?",
                                  (session_id,)).fetchone()[0]
                check_version(body, session_id, turn)
                if endpoint == "/api/language/new":
                    session_id = self.new_language(db)
                else:
                    from tools.native_kernel_language import interpret
                    if not isinstance(body.get("statement"), dict):
                        raise RequestError("缺少有效的 statement")
                    next_turn = turn + 1
                    try:
                        state, row = interpret(json.loads(active["state_json"]), body["statement"],
                                               f"L{next_turn}", time.time())
                    except ValueError as exc:
                        raise RequestError(str(exc)) from exc
                    row = {**row, "turn": next_turn}
                    db.execute("UPDATE native_language_sessions SET state_json=? WHERE session_id=?",
                               (json.dumps(state, ensure_ascii=False, allow_nan=False), session_id))
                    db.execute("INSERT INTO native_language_history VALUES(?,?,?)",
                               (session_id, next_turn, json.dumps(row, ensure_ascii=False, allow_nan=False)))
            history = [json.loads(r[0]) for r in db.execute(
                "SELECT row_json FROM native_language_history WHERE session_id=? ORDER BY turn", (session_id,))]
        return dict(session_id=session_id, turn=len(history), history=history)

    def retain_language(self, previous):
        # A fresh numerical runtime owns a different database. Carry the active
        # language branch forward; all archived branches stay in the prior DB.
        with previous.kernel.db._get_connection() as old, self.kernel.db._get_connection() as new:
            session = old.execute("""SELECT session_id,state_json FROM native_language_sessions
                                     ORDER BY rowid DESC LIMIT 1""").fetchone()
            new.execute("DELETE FROM native_language_sessions")
            new.execute("INSERT INTO native_language_sessions VALUES(?,?)", tuple(session))
            rows = old.execute("SELECT session_id,turn,row_json FROM native_language_history WHERE session_id=?",
                               (session["session_id"],))
            new.executemany("INSERT INTO native_language_history VALUES(?,?,?)", rows)

    def step(self, number, obs, effects):
        # The kernel and world commit independently. A SQLite backup lets the
        # lab roll the entire unfinished turn back, including after a restart.
        with self.kernel.db._get_connection() as db:
            self.restore(db)
            scratch = self.path / "next-checkpoint.sqlite"
            with closing(sqlite3.connect(scratch)) as previous:
                db.backup(previous)
            scratch.replace(self.rollback)
        try:
            started = time.perf_counter()
            self.world.effects = [effects[k] for k in PORTS]
            if obs is not None:
                self.world.set_body(obs["sensed"])
                accepted = self.kernel.primary.perceive(self.session, cue=obs["cue"], sensed=self.world.sense(),
                    available=obs["available"], observation_id=f"native-{number}")
                if not accepted:
                    raise RuntimeError("duplicate numerical observation")
            state = self.kernel.state(self.session)
            before = state["primary"]
            appraisal = self.kernel.primary.evaluate(state)
            result = self.kernel.advance(self.session)
            after = self.kernel.state(self.session)["primary"]
            traces = after["traces"][len(before["traces"]):]
            with self.kernel.db._get_connection() as db:
                receipt = db.execute("SELECT * FROM primary_lab_receipts WHERE action_id=?",
                                     (result.get("action_id"),)).fetchone()
                row = dict(turn=number, observation=obs, effects=effects, appraisal=appraisal, result=result,
                           before=before["frame"], after=after["frame"], receipt=dict(receipt) if receipt else None,
                           trace=traces[0] if traces else None, tension=after["tension"],
                           elapsed_ms=round((time.perf_counter() - started) * 1000, 3))
                db.execute("INSERT INTO native_lab_history VALUES(?,?)", (number, json.dumps(row, ensure_ascii=False)))
            self.rollback.unlink()
        except BaseException:
            with self.kernel.db._get_connection() as db:
                self.restore(db)
            raise


def check_version(body, session_id, turn):
    if not isinstance(body, dict) or type(body.get("expected_turn")) is not int:
        raise RequestError("缺少有效的 expected_turn")
    if body.get("expected_session") != session_id or body["expected_turn"] != turn:
        raise RequestError("实验或轮次已改变，请刷新后再试", 409)


class Workbench:
    def __init__(self, root):
        self.lock = threading.RLock()
        self.article_lock = threading.Lock()
        self.article_db = None
        self.article_reader = None
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lease = RuntimeLease(self.root, self.root, "native-kernel-web")
        self.pointer = self.root / "active.txt"
        self.experiment = None
        try:
            if self.pointer.exists():
                experiment_id = uuid.UUID(hex=self.pointer.read_text(encoding="ascii").strip()).hex
                self.experiment = Experiment(self.root / experiment_id)
            else:
                self.new()
        except BaseException:
            self.lease.close()
            raise

    def new(self):
        experiment_id = uuid.uuid4().hex
        next_experiment = Experiment(self.root / experiment_id)
        try:
            if self.experiment:
                next_experiment.retain_language(self.experiment)
            temp = self.pointer.with_suffix(".tmp")
            temp.write_text(experiment_id, encoding="ascii")
            os.replace(temp, self.pointer)
        except BaseException:
            next_experiment.subject.close()
            raise
        previous, self.experiment = self.experiment, next_experiment
        if previous:
            previous.subject.close()

    def article_request(self, action, body):
        from psyche.article_reading import article_memory, author_feedback
        required = {"assess": {"text"}, "teach": {"text", "labels"}, "concepts": set(),
                    "resolve": {"form"}, "name": {"form", "concept_id"}, "ask": {"form", "text"}}
        optional = {"assess": {"article_id"}, "resolve": {"context"}, "name": {"context"}, "ask": {"context", "article_id"}}
        if (action not in required or not isinstance(body, dict) or not required[action] <= body.keys()
                or body.keys() - required[action] - optional.get(action, set())):
            raise RequestError("请提交本次所需的字段")
        for key in body.keys() - {"labels"}:
            if not isinstance(body[key], str) or not body[key].strip():
                raise RequestError("正文、称呼、对象编号及语境须为非空文本")
        try:
            with self.article_lock:
                if self.article_db is None:
                    self.article_db = sqlite3.connect(self.root / "article-learning.sqlite", check_same_thread=False)
                with self.article_db:
                    if self.article_reader is None:
                        self.article_reader = article_memory(self.article_db)
                    reader = self.article_reader
                    if action == "assess":
                        return reader.assess(body["text"], article_id=body.get("article_id"))
                    if action == "teach":
                        return {"source_id": author_feedback(reader, body["text"], body["labels"])}
                    if action == "concepts":
                        return {"concepts": reader.list_genre_concepts()}
                    if action == "ask":
                        return reader.assess_named_facet(body["text"], body["form"],
                                                       designation_context=body.get("context"), article_id=body.get("article_id"))
                    if action == "name":
                        reader.define_genre_alias(body["form"], body["concept_id"], context=body.get("context"))
                    return reader.resolve_genre_alias(body["form"], context=body.get("context"))
        except ValueError as exc:
            raise RequestError(str(exc)) from exc

    def request(self, endpoint, body=None):
        if endpoint.startswith("/api/article/"):
            return self.article_request(endpoint.rsplit("/", 1)[-1], body)
        if endpoint == "/api/triad/run":
            from tools.native_kernel_triad import run
            try:
                return run(body)
            except ValueError as exc:
                raise RequestError(str(exc)) from exc
        if endpoint == "/api/dyad/run":
            from psyche.dyadic_perspective import run_exchange
            if not isinstance(body, dict) or not {"lu", "phi"} <= body.keys() or body.keys() - {"lu", "phi", "check_cost", "rounds"}:
                raise RequestError("请提交两位参与者的私有动机参数")
            try:
                return run_exchange(**body)
            except ValueError as exc:
                raise RequestError(str(exc)) from exc
        if endpoint.startswith("/api/affect/"):
            with closing(sqlite3.connect(self.root / "affect.sqlite")) as db:
                return affect_request(db, endpoint, body)
        with self.lock:
            if endpoint.startswith("/api/language/"):
                return self.experiment.language_request(endpoint, body)
            state = self.experiment.state()
            if endpoint == "/api/state":
                return state
            check_version(body, state["session_id"], state["turn"])
            if endpoint == "/api/new":
                self.new()
            else:
                observation, effects = step_input(body)
                self.experiment.step(state["turn"] + 1, observation, effects)
            return self.experiment.state()

    def close(self):
        try:
            with self.article_lock:
                if self.article_db is not None:
                    self.article_db.close()
                    self.article_db = self.article_reader = None
            self.experiment.subject.close()
        finally:
            self.lease.close()


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, data, content_type):
        self.send_response(status)
        self.send_header("X-Psyche-Service", SERVICE_NAME)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def json(self, status, value):
        self.reply(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode(), "application/json; charset=utf-8")

    def dispatch(self, method):
        port = self.server.server_port
        host = self.headers.get("Host", "")
        valid_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            valid_hosts.update(("127.0.0.1", "localhost"))
        if host not in valid_hosts or self.headers.get("Origin", f"http://{host}") != f"http://{host}":
            raise RequestError("只接受本机实验台请求", 403)
        path = urlsplit(self.path).path
        if method == "GET" and path == "/api/health":
            return self.json(200, {"service": SERVICE_NAME})
        if method == "GET" and path in ("/api/state", "/api/language/state", "/api/affect/state"):
            return self.json(200, self.server.lab.request(path))
        if method == "POST" and path in ("/api/step", "/api/new", "/api/language/step", "/api/language/new",
                                         "/api/affect/step", "/api/affect/new", "/api/dyad/run", "/api/triad/run",
                                         "/api/article/teach", "/api/article/assess", "/api/article/concepts",
                                         "/api/article/resolve", "/api/article/name", "/api/article/ask"):
            if self.headers.get_content_type() != "application/json":
                raise RequestError("请求需要 JSON", 415)
            try:
                size = int(self.headers.get("Content-Length", "-1"))
                limit = 512000 if path.startswith("/api/article/") else 16384
                if not 0 <= size <= limit:
                    raise RequestError("请求大小无效", 413)
                body = json.loads(self.rfile.read(size))
            except (ValueError, RecursionError) as exc:
                raise RequestError("无效的 JSON 请求") from exc
            return self.json(200, self.server.lab.request(path, body))
        files = {"/": ("index.html", "text/html"), "/index.html": ("index.html", "text/html"),
                 "/article.html": ("article.html", "text/html"), "/article.js": ("article.js", "application/javascript"),
                 "/guide.html": ("guide.html", "text/html"), "/style.css": ("style.css", "text/css"),
                 "/language.html": ("language.html", "text/html"), "/language.js": ("language.js", "application/javascript"),
                 "/affect.html": ("affect.html", "text/html"), "/affect.js": ("affect.js", "application/javascript"),
                 "/dyad.html": ("dyad.html", "text/html"), "/dyad.js": ("dyad.js", "application/javascript"),
                 "/triad.html": ("triad.html", "text/html"), "/triad.js": ("triad.js", "application/javascript"),
                 "/app.js": ("app.js", "application/javascript")}
        if method == "GET" and path in files:
            name, mime = files[path]
            page = STATIC / name
            if page.is_file():
                return self.reply(200, page.read_bytes(), mime + "; charset=utf-8")
        raise RequestError("页面或接口不存在", 404)

    def handle_request(self, method):
        try:
            self.dispatch(method)
        except (RequestError, AffectRequestError) as exc:
            self.json(exc.status, {"error": str(exc)})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception:
            traceback.print_exc()
            self.json(500, {"error": "实验台执行失败，请查看启动窗口日志"})

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def existing_workbench(port):
    try:
        with closing(HTTPConnection("127.0.0.1", port, timeout=3)) as connection:
            connection.request("GET", "/api/health")
            response = connection.getresponse()
            return response.status == 200 and response.getheader("X-Psyche-Service") == SERVICE_NAME
    except (OSError, HTTPException):
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "runtime_data" / "native-kernel-web")
    parser.add_argument("--open", action="store_true", help="open the local workbench in the default browser")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be in 0..65535")
    try:
        server = LocalServer(("127.0.0.1", args.port), Handler)
    except OSError as exc:
        if exc.errno not in (errno.EADDRINUSE, errno.EACCES, 10048, 10013):
            raise
        if args.port and existing_workbench(args.port):
            url = f"http://127.0.0.1:{args.port}/"
            print(f"实验台已运行  {url}", flush=True)
            if args.open:
                webbrowser.open(url)
            return
        parser.exit(1, f"无法使用本机端口 {args.port}。未检测到内核实验台；请检查占用或用 --port 指定其他端口。\n")
    with server:
        server.lab = Workbench(args.data_dir)
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"内核实验台  {url}\n实验数据  {server.lab.root}", flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.lab.close()


if __name__ == "__main__":
    main()
