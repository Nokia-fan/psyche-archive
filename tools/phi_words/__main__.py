"""Run the loopback word board next to an existing, intent-only Φ host."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sqlite3

from psyche.conversation_kernel import ConversationError
from .bridge import InvalidSelection, Unavailable, WordBridge


ASSETS = {'/': ('index.html', 'text/html'), '/board.css': ('board.css', 'text/css'),
          '/board.js': ('board.js', 'text/javascript'), '/mark.svg': ('mark.svg', 'image/svg+xml')}


class BoardServer(ThreadingHTTPServer):
    def __init__(self, bridge, port=8777):
        self.bridge = bridge
        self.token = secrets.token_urlsafe(24)
        self.assets = {url: (Path(__file__).with_name(file).read_bytes(), mime)
                       for url, (file, mime) in ASSETS.items()}
        super().__init__(('127.0.0.1', port), Handler)
        self.host = f'127.0.0.1:{self.server_port}'


class Handler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def respond(self, status, data, mime='application/json'):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False, allow_nan=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; object-src 'none'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def dispatch(self, posting):
        host = self.server.host
        origin = self.headers.get('Origin')
        if (self.headers.get('Host') != host or (origin and origin != 'http://' + host)
                or (posting and (origin != 'http://' + host or
                                 self.headers.get('X-Phi-Board') != self.server.token))):
            return self.respond(403, {'error': '请从本机选词台打开。'})
        try:
            if not posting:
                if self.path in self.server.assets:
                    return self.respond(200, *self.server.assets[self.path])
                if self.path == '/api/desk':
                    return self.respond(200, dict(token=self.server.token, **self.server.bridge.desk()))
                if self.path == '/api/status':
                    return self.respond(200, self.server.bridge.status())
            elif self.path == '/api/send':
                if (self.headers.get_content_type() != 'application/json'
                        or self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1):
                    return self.respond(400, {'error': '请从词表中选词。'})
                size = self.headers.get('Content-Length', '')
                if not size.isascii() or not size.isdecimal() or len(size) > 4 or not 0 < int(size) <= 1024:
                    return self.respond(413, {'error': '选词长度超出限制。'})
                packet = json.loads(self.rfile.read(int(size)).decode('utf-8'))
                if not isinstance(packet, dict) or set(packet) != {'id', 'selection'}:
                    raise InvalidSelection('只接收选词。')
                return self.respond(202, self.server.bridge.send(packet['id'], packet['selection']))
            self.respond(404, {'error': '找不到该页面。'})
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            self.respond(400, {'error': '无法读取选词。'})
        except InvalidSelection as exc:
            self.respond(400, {'error': str(exc)})
        except ConversationError as exc:
            self.respond(exc.status, {'error': '内核未接受这次选词，请刷新后核对。'})
        except Unavailable as exc:
            self.respond(503, {'error': str(exc)})
        except sqlite3.Error:
            self.respond(503, {'error': '本地收件箱忙，请稍后核对发送状态。'})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path, help='Root containing instance/db')
    parser.add_argument('--port', type=int, default=8777)
    options = parser.parse_args()
    bridge = WordBridge(options.root / 'instance' / 'db' / 'psyche_history.db')
    with BoardServer(bridge, options.port) as server:
        print(f'选词台已打开 http://{server.host}/', flush=True)
        server.serve_forever(poll_interval=1)


if __name__ == '__main__':
    main()
