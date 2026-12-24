import io
import json
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from threading import Thread
from psyche.local_http import urlopen


class LocalHTTPTests(unittest.TestCase):
    def test_loopback_works_with_broken_system_proxy(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200);self.end_headers();self.wfile.write(b'{"local":true}')
            def log_message(self,*args):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with patch('urllib.request.getproxies',return_value={'http':'http://127.0.0.1:1'}),patch('urllib.request.proxy_bypass',return_value=False):
                with urlopen('http://127.0.0.1:'+str(server.server_port),timeout=2) as response:
                    self.assertEqual(json.load(response),{'local':True})
        finally:server.shutdown();server.server_close();thread.join()

    def test_remote_request_keeps_existing_transport(self):
        with patch('urllib.request.urlopen',return_value=io.BytesIO(b'ok')) as remote:
            with urlopen('https://example.org/',timeout=2) as response:self.assertEqual(response.read(),b'ok')
        remote.assert_called_once_with('https://example.org/',timeout=2)
