"""No-network regression fixtures for the controlled HTTP fetch boundary."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from psyche.http_fetch import HttpFetchTool, check_url_security, is_blocked_ip


PUBLIC_IP = "93.184.216.34"


def _ok_resolver(host, port):
    return [PUBLIC_IP]


class HttpFetchBoundaryTests(unittest.TestCase):
    def test_fake_ip_cannot_be_enabled_by_legacy_flag(self):
        self.assertTrue(is_blocked_ip("198.18.0.1", allow_fake_ip=True))

    def test_literal_fake_private_and_loopback_are_blocked_by_default(self):
        for ip in ("198.18.0.1", "192.168.1.4", "127.0.0.1", "::1"):
            with self.subTest(ip=ip):
                safe, reason, _ = check_url_security(f"http://{f'[{ip}]' if ':' in ip else ip}/", resolver=_ok_resolver)
                self.assertFalse(safe)
                self.assertTrue(reason.startswith("blocked_literal_ip"), reason)

    def test_allow_loopback_does_not_allow_private_and_allows_loopback_port(self):
        safe, _, resolved = check_url_security("http://127.0.0.1:8765/", allow_loopback=True,
                                               resolver=lambda _host, _port: ["127.0.0.1"])
        self.assertTrue(safe)
        self.assertEqual(resolved, "127.0.0.1")
        safe, reason, _ = check_url_security("http://192.168.1.4/", allow_loopback=True,
                                             resolver=lambda _host, _port: ["192.168.1.4"])
        self.assertFalse(safe)
        self.assertTrue(reason.startswith("blocked_literal_ip"), reason)

    def test_credentials_and_invalid_ports_are_rejected(self):
        for url, expected in (("http://user:pass@example.com/", "url_credentials_forbidden"),
                              ("http://example.com:99999/", "invalid_port")):
            with self.subTest(url=url):
                safe, reason, _ = check_url_security(url, resolver=_ok_resolver)
                self.assertFalse(safe)
                self.assertEqual(reason, expected)

    def test_mixed_public_and_private_dns_answers_reject_entire_host(self):
        safe, reason, resolved = check_url_security("https://mixed.example/",
            resolver=lambda _host, _port: [PUBLIC_IP, "10.10.0.7"])
        self.assertFalse(safe)
        self.assertIn("10.10.0.7", reason)
        self.assertEqual(resolved, "10.10.0.7")

    def test_empty_invalid_and_failed_resolver_results_are_rejected(self):
        safe, reason, _ = check_url_security("https://empty.example/", resolver=lambda _h, _p: [])
        self.assertFalse(safe)
        self.assertEqual(reason, "dns_no_addresses")
        safe, reason, _ = check_url_security("https://invalid.example/", resolver=lambda _h, _p: ["not-an-ip"])
        self.assertFalse(safe)
        self.assertEqual(reason, "invalid_resolver_address")
        def fail(_host, _port):
            raise OSError("fixture resolver failure")
        safe, reason, _ = check_url_security("https://failure.example/", resolver=fail)
        self.assertFalse(safe)
        self.assertTrue(reason.startswith("dns_resolution_failed:"), reason)

    def test_proxy_accepts_only_credential_free_loopback_http_endpoints(self):
        for proxy in ("http://127.0.0.1:8080", "http://[::1]:7890/"):
            with self.subTest(proxy=proxy):
                HttpFetchTool(curl_exe="fixture-curl", proxy_url=proxy)
        for proxy in ("http://proxy.example:8080", "http://192.168.1.2:8080",
                      "http://user:pass@127.0.0.1:8080", "https://127.0.0.1:8080",
                      "http://127.0.0.1", "http://127.0.0.1:8080/path"):
            with self.subTest(proxy=proxy):
                with self.assertRaises(ValueError):
                    HttpFetchTool(curl_exe="fixture-curl", proxy_url=proxy)

    def test_mock_curl_pins_verified_address_and_disables_environment_proxy(self):
        with tempfile.TemporaryDirectory(prefix="http-fetch-boundary-") as temp:
            tool = HttpFetchTool(curl_exe="fixture-curl", artifacts_dir=Path(temp), proxy_url="")
            calls = []
            def fake_run(command, **kwargs):
                calls.append((command, kwargs))
                header_path = command[command.index("-D") + 1]
                body_path = command[command.index("-o") + 1]
                Path(header_path).write_bytes(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n\r\n")
                Path(body_path).write_bytes(b"fixture")
                return subprocess.CompletedProcess(command, 0,
                    stdout="200\ntext/plain\nhttp://public.example/data\n7", stderr="")
            with patch.object(tool, "_resolve_addresses", return_value=[PUBLIC_IP]), \
                 patch("psyche.http_fetch.subprocess.run", side_effect=fake_run), \
                 patch.dict(os.environ, {"HTTP_PROXY": "http://external-proxy.invalid:8123",
                                         "HTTPS_PROXY": "http://external-proxy.invalid:8123",
                                         "PSYCHE_HTTP_PROXY": ""}):
                result = tool.fetch("http://public.example/data")
            self.assertEqual(result["status"], "success")
            command = calls[0][0]
            self.assertIn("public.example:80:93.184.216.34:80", command)
            proxy_index = command.index("--proxy")
            self.assertEqual(command[proxy_index + 1], "")
            self.assertEqual(command[command.index("--noproxy") + 1], "*")
            self.assertEqual(result["content_sha256"], hashlib.sha256(b"fixture").hexdigest())
            self.assertIn("fetched_at", result)

    def test_mock_redirect_to_private_ip_is_rejected_before_second_curl(self):
        with tempfile.TemporaryDirectory(prefix="http-fetch-redirect-") as temp:
            tool = HttpFetchTool(curl_exe="fixture-curl", artifacts_dir=Path(temp), proxy_url="")
            calls = []
            def fake_run(command, **kwargs):
                calls.append(command)
                Path(command[command.index("-D") + 1]).write_bytes(
                    b"HTTP/1.1 302 Found\r\nLocation: http://10.0.0.7/private\r\n\r\n")
                Path(command[command.index("-o") + 1]).write_bytes(b"")
                return subprocess.CompletedProcess(command, 0,
                    stdout="302\ntext/plain\nhttp://public.example/start\n0", stderr="")
            with patch.object(tool, "_resolve_addresses", return_value=[PUBLIC_IP]), \
                 patch("psyche.http_fetch.subprocess.run", side_effect=fake_run):
                result = tool.fetch("http://public.example/start")
            self.assertEqual(result["status"], "failed")
            self.assertTrue(result["error"].startswith("blocked_literal_ip"), result)
            self.assertEqual(len(calls), 1)
            self.assertNotIn("content_sha256", result)
            self.assertNotIn("fetched_at", result)

    def test_http_503_remains_failed_and_preserves_body_hash_and_fetch_time(self):
        with tempfile.TemporaryDirectory(prefix="http-fetch-failure-") as temp:
            tool = HttpFetchTool(curl_exe="fixture-curl", artifacts_dir=Path(temp), proxy_url="")
            def fake_run(command, **kwargs):
                Path(command[command.index("-D") + 1]).write_bytes(b"HTTP/1.1 503 unavailable\r\n\r\n")
                Path(command[command.index("-o") + 1]).write_bytes(b"unavailable")
                return subprocess.CompletedProcess(command, 0,
                    stdout="503\ntext/plain\nhttp://public.example/fail\n11", stderr="")
            with patch.object(tool, "_resolve_addresses", return_value=[PUBLIC_IP]), \
                 patch("psyche.http_fetch.subprocess.run", side_effect=fake_run):
                result = tool.fetch("http://public.example/fail")
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["error"], "http_status_503")
            self.assertEqual(result["content_sha256"], hashlib.sha256(b"unavailable").hexdigest())
            self.assertIsInstance(result["fetched_at"], (int, float))
            self.assertGreater(result["fetched_at"], 0)

    def test_explicit_proxy_dns_helper_uses_only_fixed_doh_upstream(self):
        tool = HttpFetchTool(curl_exe="fixture-curl", proxy_url="http://127.0.0.1:8080")
        command_seen = []
        response = {"Status": 0, "TC": False,
                    "Question": [{"name": "public.example", "type": 1}],
                    "Answer": [{"type": 1, "data": PUBLIC_IP}]}
        def fake_run(command, **kwargs):
            command_seen.extend(command)
            return subprocess.CompletedProcess(command, 0, stdout=json.dumps(response).encode(), stderr=b"")
        with patch("psyche.http_fetch.socket.getaddrinfo", side_effect=socket_error()), \
             patch("psyche.http_fetch.subprocess.run", side_effect=fake_run):
            self.assertEqual(tool._resolve_addresses("public.example", 80), [PUBLIC_IP])
        query_arg = command_seen[-1]
        self.assertTrue(query_arg.startswith("https://cloudflare-dns.com/dns-query?"), query_arg)
        self.assertEqual(command_seen[command_seen.index("--proxy") + 1], "http://127.0.0.1:8080")


def socket_error():
    import socket
    return socket.gaierror("fixture DNS miss")


if __name__ == "__main__":
    unittest.main()
