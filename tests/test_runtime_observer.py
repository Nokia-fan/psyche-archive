import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from tools import runtime_observer


URL = "http://127.0.0.1:8080/api/autonomy/acceptance/snapshot"


class FakeClock:
    def __init__(self):
        self.value = 0.0
        self.sleeps = []

    def __call__(self):
        return self.value

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.value += seconds


class RuntimeObserverTests(unittest.TestCase):
    def test_real_loopback_snapshot_endpoint(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"fixture":"local-only"}')

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}{runtime_observer.SNAPSHOT_PATH}"
            with tempfile.TemporaryDirectory() as temp:
                summary = runtime_observer.observe(url, 0.05, 0.1, Path(temp) / "loopback")
                row = json.loads((Path(temp) / "loopback" / "samples.jsonl").read_text(encoding="utf-8").splitlines()[0])
        finally:
            server.shutdown()
            worker.join(timeout=2)
            server.server_close()
        self.assertEqual(summary["status"], "OBSERVED")
        self.assertEqual((row["http_status"], row["snapshot"]), (200, {"fixture": "local-only"}))

    def test_records_normal_http_samples_as_jsonl_and_summary(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "observation"
            clock = FakeClock()
            calls = []

            def fetch(url):
                calls.append(url)
                return 200, {"sequence": len(calls)}

            summary = runtime_observer.observe(URL, 1, 0.5, out, fetch, clock, clock.sleep)
            rows = [json.loads(line) for line in (out / "samples.jsonl").read_text(encoding="utf-8").splitlines()]
            saved_summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))

        self.assertEqual(len(rows), 3)
        self.assertEqual([row["snapshot"]["sequence"] for row in rows], [1, 2, 3])
        self.assertTrue(all(row["http_status"] == 200 and row["error_type"] is None for row in rows))
        self.assertEqual(summary, saved_summary)
        self.assertEqual(summary["scope"], "observation_only_not_behavior_certification")
        self.assertEqual(summary["status"], "OBSERVED")
        self.assertEqual(summary["missing_samples"], 0)
        self.assertLessEqual(max(clock.sleeps), 1.0)
        self.assertFalse(any(key.lower() in {"pass", "healthy"} for key in summary))

    def test_service_failure_is_kept_and_reflected_in_summary(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "down"
            clock = FakeClock()

            def fetch(_url):
                raise ConnectionRefusedError("fixture outage")

            summary = runtime_observer.observe(URL, 0.2, 0.1, out, fetch, clock, clock.sleep)
            rows = [json.loads(line) for line in (out / "samples.jsonl").read_text(encoding="utf-8").splitlines()]

        self.assertEqual(len(rows), 3)
        self.assertEqual(summary["failed_sample_count"], 3)
        self.assertEqual(summary["status"], "OBSERVATION_ERRORS")
        self.assertEqual([row["error_type"] for row in rows], ["ConnectionRefusedError"] * 3)

    def test_slow_request_records_actual_elapsed_and_missing_samples(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "slow"
            clock = FakeClock()

            def fetch(_url):
                clock.value += 1.4
                return 200, {"slow": True}

            summary = runtime_observer.observe(URL, 1, 0.25, out, fetch, clock, clock.sleep)
            rows = [json.loads(line) for line in (out / "samples.jsonl").read_text(encoding="utf-8").splitlines()]

        self.assertEqual(len(rows), 1)
        self.assertEqual(summary["sample_count"], 1)
        self.assertEqual(summary["missing_samples"], 4)
        self.assertGreaterEqual(summary["elapsed_sec"], 1.4)
        self.assertEqual(rows[0]["elapsed_monotonic"], 0.0)

    def test_nonpositive_duration_and_interval_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            for duration, interval in ((0, 1), (-1, 1), (1, 0), (1, -0.5)):
                with self.subTest(duration=duration, interval=interval):
                    out = Path(temp) / f"bad-{duration}-{interval}"
                    with self.assertRaises(ValueError):
                        runtime_observer.observe(URL, duration, interval, out, lambda _: (200, {}), FakeClock(), lambda _: None)
                    self.assertFalse(out.exists())

    def test_existing_output_directory_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "old"
            out.mkdir()
            marker = out / "history.txt"
            marker.write_text("preserve", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "already exists"):
                runtime_observer.observe(URL, 1, 1, out, lambda _: (200, {}), FakeClock(), lambda _: None)
            self.assertEqual(marker.read_text(encoding="utf-8"), "preserve")

    def test_rejects_nonlocal_or_non_http_urls(self):
        with tempfile.TemporaryDirectory() as temp:
            for url in (
                "https://127.0.0.1:8080/api/autonomy/acceptance/snapshot",
                "http://example.com:8080/api/autonomy/acceptance/snapshot",
                "http://user:pass@localhost:8080/api/autonomy/acceptance/snapshot",
            ):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    runtime_observer.observe(url, 1, 1, Path(temp) / str(len(url)), lambda _: (200, {}), FakeClock(), lambda _: None)

    def test_cli_rejects_nonpositive_duration_with_exit_two(self):
        with self.assertRaises(SystemExit) as raised:
            runtime_observer.main(["--url", URL, "--duration-sec", "0", "--interval-sec", "1", "--out-dir", "unused"])
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
