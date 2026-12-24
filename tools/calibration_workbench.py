"""Serve the isolated language calibration workbench on IPv4 loopback."""

import argparse
from hashlib import sha256
from http import HTTPStatus
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import webbrowser

from tools.calibration_session import CalibrationError, demo
from psyche.conversation_kernel import ConversationError
from tools.live_conversation import LiveConversation


PROJECT = Path(__file__).resolve().parents[1]
DATA_ROOT = PROJECT / "runtime_data" / "language-calibration"
ASSETS = Path(__file__).with_name("calibration_web")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/monitor": ("monitor.html", "text/html; charset=utf-8"),
    "/monitor.js": ("monitor.js", "text/javascript; charset=utf-8"),
    "/monitor.css": ("monitor.css", "text/css; charset=utf-8"),
}
MAX_BODY_BYTES = 64 * 1024
HEALTH = {
    "service": "phi-language-calibration",
    "instance": sha256(str(DATA_ROOT).encode("utf-8")).hexdigest(),
}


class WorkbenchServer(ThreadingHTTPServer):
    daemon_threads = False
    allow_reuse_address = os.name != "nt"

    def __init__(self, port, session):
        super().__init__(("127.0.0.1", port), WorkbenchHandler)
        self.session = session


class WorkbenchHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def _send(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, payload):
        self._send(status, json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _error(self, status, message):
        self._json(status, {"error": message})

    def _trusted_request(self):
        port = self.server.server_port
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or hosts[0].lower() not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self._error(HTTPStatus.FORBIDDEN, "只允许本机访问。")
            return False
        origins = self.headers.get_all("Origin", [])
        if (origins and origins != [f"http://{hosts[0].lower()}"]
                or self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")):
            self._error(HTTPStatus.FORBIDDEN, "只允许同源请求。")
            return False
        return True

    @staticmethod
    def _order(value):
        if value not in ("SVO", "SOV"):
            raise ValueError("语序必须是 SVO 或 SOV。")
        return value

    def _dispatch(self, fn):
        try:
            if not self._trusted_request():
                return
            url = urlsplit(self.path)
            if url.scheme or url.netloc:
                raise ValueError("请求须使用本站路径。")
            fn(url.path, url.query)
        except (CalibrationError, ConversationError) as error:
            self._error(error.status, str(error))
        except ValueError as error:
            self._error(HTTPStatus.BAD_REQUEST, str(error))
        except (BrokenPipeError, ConnectionResetError):
            return
        except TimeoutError:
            self._error(HTTPStatus.REQUEST_TIMEOUT, "等待输入超时。")
        except Exception as error:
            self.log_error("Calibration request failed (%s)", type(error).__name__)
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "校准台执行失败。")

    def do_GET(self):
        self._dispatch(self._get)

    def _get(self, path, query):
        if path in STATIC:
            filename, content_type = STATIC[path]
            self._send(HTTPStatus.OK, (ASSETS / filename).read_bytes(), content_type)
            return
        if path == "/favicon.ico":
            self._send(HTTPStatus.NO_CONTENT, b"", "image/x-icon")
            return
        if path == "/api/health" and not query:
            self._json(HTTPStatus.OK, HEALTH)
            return
        if path == "/api/revision" and not query:
            self._json(HTTPStatus.OK, {"revision": self.server.session.revision()})
            return
        if path == "/api/supervision" and not query:
            self._json(HTTPStatus.OK, self.server.session.supervision())
            return
        if path == "/api/works":
            params = parse_qs(query, keep_blank_values=True, max_num_fields=1)
            if params.keys() - {"id"} or "id" in params and not params["id"][0]:
                raise ValueError("作品查询只接受一个有效的对象标识。")
            payload = self.server.session.works(params.get("id", [None])[0])
            if payload is None:
                self._error(HTTPStatus.NOT_FOUND, "找不到这件作品的创作回执。")
            else:
                self._json(HTTPStatus.OK, payload)
            return
        if path == "/api/trace":
            params = parse_qs(query, keep_blank_values=True, max_num_fields=2)
            if params.keys() - {"after", "limit"} or any(len(v) != 1 for v in params.values()):
                raise ValueError("无效的监控游标。")
            after = int(params.get("after", ["0"])[0])
            limit = int(params.get("limit", ["150"])[0])
            if after < 0 or not 1 <= limit <= 500:
                raise ValueError("无效的监控范围。")
            self._json(HTTPStatus.OK, self.server.session.monitor.read(after, limit))
            return
        if path == "/api/activity-history":
            params = parse_qs(query, keep_blank_values=True, max_num_fields=1)
            if params.keys() - {"before"} or len(params.get("before", [])) > 1:
                raise ValueError("无效的历史游标。")
            before = int(params["before"][0]) if "before" in params else None
            if before is not None and not 0 < before < 2**63:
                raise ValueError("无效的历史范围。")
            self._json(HTTPStatus.OK, self.server.session.activity_history(before))
            return
        if path not in ("/api/state", "/api/demo", "/api/native-example"):
            self._error(HTTPStatus.NOT_FOUND, "找不到该页面。")
            return
        params = parse_qs(query, keep_blank_values=True, max_num_fields=4)
        orders = params.get("order", ["SVO"])
        if len(orders) != 1 or params.keys() - {"order"}:
            raise ValueError("查询参数只接受一个语序。")
        order = self._order(orders[0])
        if path == "/api/demo":
            self._json(HTTPStatus.OK, demo(order))
            return
        if path == "/api/native-example":
            self._native_example(order)
            return
        self._json(HTTPStatus.OK, self.server.session.snapshot(order))

    def _native_example(self, order):
        try:
            from tools.calibration_native_expression import native_example
        except ImportError:
            self._error(HTTPStatus.SERVICE_UNAVAILABLE, "原生表达样例暂不可用。")
            return
        sample = native_example(order)
        if sample is None:
            self._error(HTTPStatus.NOT_FOUND, "当前没有可读取的原生表达样例。")
            return
        self._json(HTTPStatus.OK, sample)

    def do_POST(self):
        self._dispatch(self._post)

    def _post(self, path, query):
        if path not in ("/api/input", "/api/subject-input") or query:
            self._error(HTTPStatus.NOT_FOUND, "找不到该接口。")
            return
        if self.headers.get_content_type() != "application/json":
            self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "输入须使用 JSON。")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal() or self.headers.get("Transfer-Encoding"):
            self._error(HTTPStatus.BAD_REQUEST, "请求必须提供有效的正文长度。")
            return
        if len(lengths[0]) > 8 or int(lengths[0]) > MAX_BODY_BYTES:
            self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "输入超过 64 KiB。")
            return
        size = int(lengths[0])
        data = self.rfile.read(size)
        if len(data) != size:
            raise ValueError("请求正文没有接收完整。")
        try:
            body = json.loads(data.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError, RecursionError):
            raise ValueError("请求正文须为有效的 UTF-8 JSON 对象。") from None
        if not isinstance(body, dict):
            raise ValueError("输入须为 JSON 对象。")
        if path == "/api/subject-input":
            if body.keys() - {"event", "request_id", "retry"} or not isinstance(body.get("request_id"), str):
                raise ValueError("请提供结构化经历和请求 ID。")
            retry = body.get("retry", False)
            if type(retry) is not bool:
                raise ValueError("retry 需要使用布尔值。")
            self._json(HTTPStatus.ACCEPTED, self.server.session.receive_subject(
                body.get("event"), body["request_id"], retry=retry))
            return
        if body.keys() - {"text", "request_id", "order", "retry"}:
            raise ValueError("输入含有未知字段。")
        text, request_id = body.get("text"), body.get("request_id")
        if not isinstance(text, str) or not text.strip() or not isinstance(request_id, str) or not request_id.strip():
            raise ValueError("请提供非空文本和请求 ID。")
        self._order(body.get("order", "SVO"))
        if type(body.get("retry", False)) is not bool:
            raise ValueError("retry 需要使用布尔值。")
        receipt = self.server.session.receive(text, request_id, retry=body.get("retry", False))
        self._json(HTTPStatus.ACCEPTED, receipt)


def _already_running(port):
    connection = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        connection.request("GET", "/api/health")
        response = connection.getresponse()
        return response.status == HTTPStatus.OK and json.loads(response.read(4096)) == HEALTH
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8776, help="local HTTP port (default 8776)")
    parser.add_argument("--open", action="store_true", help="open the workbench in the default browser")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be between 0 and 65535")
    if args.open and args.port and _open_running(args.port):
        return
    try:
        server = WorkbenchServer(args.port, None)
    except OSError as error:
        if args.open and args.port and _open_running(args.port):
            return
        parser.exit(1, f"无法监听本机端口 {args.port}：{error}\n")
    with server:
        server.session = LiveConversation(DATA_ROOT)
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"phi 语义校准台 {url}", flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def _open_running(port):
    if not _already_running(port):
        return False
    url = f"http://127.0.0.1:{port}/"
    print(f"phi 语义校准台正在运行 {url}", flush=True)
    webbrowser.open(url)
    return True


if __name__ == "__main__":
    main()
