"""Isolated counterexamples for computer-runtime MCP receipt handling.

These tests use only in-memory stdio fixtures; they never launch the desktop driver.
"""
import io
import json
import unittest

from computer_runtime.desktop import CuaMcpClient


class _Proc:
    def __init__(self, response):
        self.stdin = io.StringIO()
        self.stdout = io.StringIO(json.dumps(response) + "\n")
        self.stderr = io.StringIO()

    def poll(self):
        return None


class CuaMcpErrorReceiptTests(unittest.TestCase):
    def _client_for_result(self, result):
        client = CuaMcpClient("unused-fixture-binary")
        client.proc = _Proc({"jsonrpc": "2.0", "id": 1, "result": result})
        client.is_connected = True
        client._req_id = 0
        return client

    def test_is_error_true_must_not_be_returned_as_successful_driver_payload(self):
        client = self._client_for_result({
            "isError": True,
            "content": [{"type": "text", "text": "permission denied"}],
        })
        with self.assertRaisesRegex(RuntimeError, "permission denied"):
            client.call_tool("hotkey", {"keys": ["ctrl", "s"]})

    def test_is_error_false_keeps_normal_payload(self):
        client = self._client_for_result({
            "isError": False,
            "content": [{"type": "text", "text": "{\"ok\":true}"}],
        })
        self.assertEqual(client.call_tool("hotkey", {"keys": ["ctrl", "s"]}), {"ok": True})


if __name__ == "__main__":
    unittest.main()
