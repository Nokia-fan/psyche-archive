"""Isolated budget and HTTP-wrapper tests for PaidTrialTransport."""
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import urllib.request
from unittest.mock import patch

from psyche_acceptance.paid_trial import PaidTrialTransport, TrialBudgetExceeded


BASE = "https://fixture.invalid/v1"
MODEL = "deepseek-v4-pro"


def payload(*, max_tokens=128, model=MODEL, stream=False):
    return {"model": model, "messages": [{"role": "user", "content": "fixture prompt"}],
            "max_tokens": max_tokens, "stream": stream}


def request_for(url, body):
    return urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                  headers={"Content-Type": "application/json"}, method="POST")


class FixtureResponse:
    def __init__(self, body, status=200):
        self.body = body.encode("utf-8") if isinstance(body, str) else body
        self.status = status
        self.headers = {"Content-Type": "application/json"}
        self.read_calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, *args, **kwargs):
        self.read_calls += 1
        if args or kwargs:
            size = args[0] if args else kwargs.get("amt", -1)
            if size is not None and size >= 0:
                result, self.body = self.body[:size], self.body[size:]
                return result
        result, self.body = self.body, b""
        return result

    def getcode(self):
        return self.status


class PaidTrialBudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="paid-trial-budget-")
        self.ledger = Path(self.temp.name) / "ledger.sqlite3"
        self.addCleanup(self.temp.cleanup)

    def transport(self, **kwargs):
        return PaidTrialTransport(self.ledger, base_url=BASE, **kwargs)

    def transport_at(self, path, **kwargs):
        return PaidTrialTransport(path, base_url=BASE, **kwargs)

    def rows(self):
        with closing(sqlite3.connect(self.ledger)) as conn:
            return conn.execute("SELECT reserved_cost,reserved_tokens,actual_cost,actual_tokens,status FROM calls").fetchall()

    def test_two_instances_and_threads_share_atomic_money_limit(self):
        # One maximum reservation fits the cap; two reservations cannot.
        cost_one = (len(json.dumps(payload(), ensure_ascii=False).encode("utf-8")) + 4096) * 350 + 128 * 1400
        cap = cost_one + cost_one // 2
        first, second = self.transport(limit_rmb=cap / 1_000_000_000), self.transport(limit_rmb=cap / 1_000_000_000)
        barrier = threading.Barrier(2)
        outcomes = []
        lock = threading.Lock()

        def reserve(transport):
            barrier.wait()
            try:
                result = ("reserved", transport.reserve(payload()))
            except TrialBudgetExceeded:
                result = ("denied", None)
            with lock:
                outcomes.append(result)

        threads = [threading.Thread(target=reserve, args=(item,)) for item in (first, second)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)

        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertCountEqual([kind for kind, _ in outcomes], ["reserved", "denied"])
        self.assertEqual(len(self.rows()), 1)
        self.assertLessEqual(first.summary()["accounted_rmb"], cap / 1e9)
        self.assertLessEqual(second.summary()["accounted_rmb"], cap / 1e9)
        self.assertEqual((first.summary()["calls"], second.summary()["calls"]), (1, 1))

    def test_unknown_usage_reservation_survives_transport_rebuild(self):
        first = self.transport()
        call_id = first.reserve(payload())
        before = first.summary()
        reopened = self.transport()
        after = reopened.summary()
        self.assertEqual((before["calls"], before["unknown_usage_calls"]), (1, 1))
        self.assertEqual((after["calls"], after["unknown_usage_calls"]), (1, 1))
        self.assertEqual(after["accounted_tokens"], before["accounted_tokens"])
        self.assertEqual(after["accounted_rmb"], before["accounted_rmb"])
        self.assertEqual(self.rows()[0][2:], (None, None, "reserved_unknown"))
        self.assertTrue(call_id)

    def test_timeout_and_missing_usage_keep_full_reservations(self):
        transport = self.transport()
        with patch("urllib.request.urlopen", side_effect=TimeoutError("fixture timeout")):
            with transport:
                with self.assertRaises(TimeoutError):
                    urllib.request.urlopen(request_for(transport.endpoint, payload()))
        timeout_reservation = self.rows()[0]
        self.assertIsNone(timeout_reservation[2])
        self.assertEqual(timeout_reservation[4], "reserved_unknown")
        self.assertEqual(transport.summary()["accounted_rmb"], timeout_reservation[0] / 1e9)
        self.assertEqual(transport.summary()["accounted_tokens"], timeout_reservation[1])

        missing_usage = self.transport()
        response = FixtureResponse('{"choices":[]}')
        with patch("urllib.request.urlopen", return_value=response):
            with missing_usage:
                with urllib.request.urlopen(request_for(missing_usage.endpoint, payload())) as wrapped:
                    self.assertEqual(json.loads(wrapped.read()), {"choices": []})
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row[2] is None and row[3] is None and row[4] == "reserved_unknown" for row in rows))
        missing_summary = missing_usage.summary()
        self.assertEqual(missing_summary["unknown_usage_calls"], 2)
        self.assertEqual(missing_summary["accounted_rmb"], sum(row[0] for row in rows) / 1e9)
        self.assertEqual(missing_summary["accounted_tokens"], sum(row[1] for row in rows))

    def test_usage_settles_at_user_prices_including_cached_input_and_only_once(self):
        transport = self.transport()
        call_id = transport.reserve(payload())
        # Cached input is included in prompt_tokens and conservatively billed at input rate.
        body = json.dumps({"usage": {"prompt_tokens": 4, "completion_tokens": 3,
                                     "prompt_tokens_details": {"cached_tokens": 2}}})
        transport.settle(call_id, body)
        row_after = self.rows()[0]
        self.assertEqual(row_after[2:4], (4 * 350 + 3 * 1400, 7))
        self.assertEqual(row_after[4], "usage_reported")
        transport.settle(call_id, json.dumps({"usage": {"prompt_tokens": 100, "completion_tokens": 100}}))
        row_again = self.rows()[0]
        self.assertEqual(row_again, row_after)
        summary = transport.summary()
        self.assertEqual(summary["unknown_usage_calls"], 0)
        self.assertEqual(summary["accounted_tokens"], 7)
        self.assertAlmostEqual(summary["accounted_rmb"], (4 * 350 + 3 * 1400) / 1e9)

    def test_complete_http_wrapper_uses_fixture_response_and_settles(self):
        transport = self.transport()
        fixture = FixtureResponse(json.dumps({"id": "fixture-response", "usage": {
            "prompt_tokens": 11, "completion_tokens": 5}, "choices": []}))
        calls = []

        def opener(request, *args, **kwargs):
            calls.append((request.full_url, kwargs.get("timeout")))
            return fixture

        with patch("urllib.request.urlopen", side_effect=opener):
            with transport:
                with urllib.request.urlopen(request_for(transport.endpoint, payload()), timeout=2) as response:
                    data = json.loads(response.read())
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.headers["Content-Type"], "application/json")
        self.assertEqual(calls, [(transport.endpoint, 2)])
        self.assertEqual(data["id"], "fixture-response")
        self.assertEqual(transport.summary()["unknown_usage_calls"], 0)
        self.assertEqual(transport.summary()["accounted_tokens"], 16)

    def test_unapproved_model_stream_and_endpoint_fail_before_network(self):
        transport = self.transport()
        sent = []

        def opener(*args, **kwargs):
            sent.append((args, kwargs))
            return FixtureResponse('{}')

        requests = [
            request_for(transport.endpoint, payload(model="unapproved-model")),
            request_for(transport.endpoint, payload(stream=True)),
            request_for("https://evil.invalid/v1/chat/completions", payload()),
        ]
        with patch("urllib.request.urlopen", side_effect=opener):
            with transport:
                for request in requests:
                    with self.subTest(url=request.full_url), self.assertRaises(TrialBudgetExceeded):
                        urllib.request.urlopen(request)
        self.assertEqual(sent, [])
        self.assertEqual(self.rows(), [])

    def test_token_and_call_caps_are_enforced(self):
        probe = self.transport()
        request_payload = payload(max_tokens=20)
        input_bound = len(json.dumps(request_payload, ensure_ascii=False).encode("utf-8")) + 4096
        token_bound = input_bound + request_payload["max_tokens"]
        token_limited = self.transport(token_limit=token_bound)
        token_limited.reserve(request_payload)
        with self.assertRaises(TrialBudgetExceeded):
            token_limited.reserve(request_payload)
        self.assertEqual(token_limited.summary()["accounted_tokens"], token_bound)

        call_limited = self.transport_at(Path(self.temp.name) / "call-cap.sqlite3", call_limit=1)
        call_limited.reserve(request_payload)
        with self.assertRaises(TrialBudgetExceeded):
            call_limited.reserve(request_payload)
        self.assertEqual(call_limited.summary()["calls"], 1)
        with self.assertRaises(ValueError):
            self.transport(token_limit=250001)
        with self.assertRaises(ValueError):
            self.transport(call_limit=121)
        self.assertIsNotNone(probe)

    def test_rolling_window_reopens_without_resetting_unknown_money(self):
        clock = [1700000000.0]
        first = self.transport(call_limit=1, clock=lambda: clock[0])
        first.reserve(payload())
        old_cost = first.summary()['accounted_rmb']
        with self.assertRaises(TrialBudgetExceeded):
            first.reserve(payload())
        clock[0] += 28801
        reopened = self.transport(call_limit=1, clock=lambda: clock[0])
        reopened.reserve(payload())
        summary = reopened.summary()
        self.assertEqual((summary['calls'], summary['window_calls'], summary['unknown_usage_calls']), (2, 1, 2))
        self.assertAlmostEqual(summary['accounted_rmb'], old_cost * 2)
        self.assertTrue(summary['within_budget'])

    def test_old_window_money_cannot_be_spent_again(self):
        clock = [1700000000.0]
        cost = (len(json.dumps(payload(), ensure_ascii=False).encode()) + 4096) * 350 + 128 * 1400
        guard = self.transport(limit_rmb=cost * 1.5 / 1e9, clock=lambda: clock[0])
        guard.reserve(payload())
        clock[0] += 28801
        reopened = self.transport(limit_rmb=cost * 1.5 / 1e9, clock=lambda: clock[0])
        with self.assertRaises(TrialBudgetExceeded):
            reopened.reserve(payload())
        self.assertEqual(reopened.summary()['calls'], 1)


if __name__ == "__main__":
    unittest.main()
