import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from psyche.grounded_reasoning import initial, think
from psyche.kernel_contact import KernelContact
from psyche.kernel_native_dialogue import NativeDialogue
from psyche.local_symbolization import validate_coverage
from psyche.private_study import investigate, recall_excerpt
from psyche.quiet_memory import advance, perspective, review_recalled_premise
from tests.test_grounded_reasoning import present
from tools.kernel_function_monitor import KernelFunctionMonitor, KernelFunctionMonitorReader


class KernelFunctionMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "function-traces.sqlite3"

    def monitor(self, **kwargs):
        monitor = KernelFunctionMonitor(self.path, **kwargs)
        self.addCleanup(monitor.close)
        return monitor

    def test_actual_call_and_return_are_readable_before_observer_exits(self):
        monitor = self.monitor()
        previous = sys.getprofile()
        with monitor.observe("input-1", ""):
            think(initial(), 1)
            result = monitor.read()
        self.assertIs(sys.getprofile(), previous)
        calls = [(e["function"].rsplit(".", 1)[-1], e["phase"]) for e in result["events"]]
        self.assertEqual(calls[0], ("think", "call"))
        self.assertEqual(calls[-1], ("think", "return"))
        self.assertIn(("retrieve", "call"), calls)
        self.assertIn(("prove", "call"), calls)
        self.assertIn(("closure", "call"), calls)
        self.assertIn("elapsed_ms", result["events"][-1])
        self.assertEqual(result["events"][-1]["operation"]["status"], "no_operands")
        self.assertTrue(monitor.flush())
        self.assertEqual(KernelFunctionMonitorReader(self.path).read(), result)

    def completed_operation(self, monitor, name, after=0):
        rows = [event["operation"] for event in monitor.read(after=after, limit=400)["events"]
                if event["phase"] == "return" and event["function"].endswith("." + name)]
        return rows[-1]

    def test_inference_projects_actual_atoms_and_proof_references_for_this_invocation(self):
        monitor = self.monitor()
        state = initial()
        present(state, "A>B", "rule-source")
        present(state, "A", "premise-source")
        with monitor.observe("scheduler"):
            candidates = think(state, 0)
        operation = self.completed_operation(monitor, "think")
        self.assertEqual(operation["status"], "result")
        self.assertEqual({term["label"] for term in operation["concepts"]}, {"A", "B"})
        candidate, = candidates.values()
        conclusion, = operation["conclusions"]
        self.assertEqual(conclusion["evidence_ids"], candidate["proof"])
        self.assertEqual(conclusion["quote"], "B")
        evidence = {row["quote"]: row for row in operation["evidence"]}
        self.assertEqual(evidence["A>B"]["source_ids"], ["rule-source"])
        self.assertEqual(evidence["A"]["source_ids"], ["premise-source"])
        self.assertEqual(evidence["A>B"]["premises"], [evidence["A"]["head"]])
        self.assertEqual({atom["id"]: atom["predicate"] for atom in operation["atoms"]}, {
            evidence["A"]["head"]: "A", evidence["A>B"]["head"]: "B",
        })
        cursor = monitor.read()["cursor"]
        other = initial()
        present(other, "X", "different-source")
        with monitor.observe("other"):
            think(other, 0)
        next_operation = self.completed_operation(monitor, "think", cursor)
        self.assertEqual(next_operation["status"], "no_result")
        self.assertEqual(next_operation["conclusions"], [])
        row, = next_operation["evidence"]
        self.assertEqual(row["source_ids"], ["different-source"])

    def test_strength_reports_score_separately_and_redacts_sensitive_quote(self):
        monitor = self.monitor()
        state = initial()
        present(state, "A 密码123", "safe-reference")
        with monitor.observe("scheduler"):
            think(state, 0)
        operation = self.completed_operation(monitor, "strength")
        self.assertEqual(operation["score"], 1.0)
        self.assertEqual(operation["conclusions"], [])
        self.assertEqual(operation["evidence"][0]["source_ids"], ["safe-reference"])
        self.assertNotIn("quote", operation["evidence"][0])

    def test_study_strength_names_concepts_from_its_actual_reasoning_memory(self):
        monitor = self.monitor()
        state = initial()
        present(state, "A", "shelf-source")
        present(state, "B", "other-source")
        with monitor.observe("scheduler"):
            self.assertEqual(recall_excerpt(state, "shelf-source", "real", "", "", 0, 0), "A")
        strength = self.completed_operation(monitor, "strength")
        self.assertEqual([term["label"] for term in strength["concepts"]], ["A"])
        self.assertEqual([atom["predicate"] for atom in strength["atoms"]], ["A"])
        self.assertEqual(strength["evidence"][0]["source_ids"], ["shelf-source"])

    def test_quiet_strength_follows_only_its_matching_reasoning_record(self):
        monitor = self.monitor()
        reasoning = initial()
        present(reasoning, "A", "fact-source")
        state = {"entities": {}, "needs": [], "assertions": [{
            "id": "report", "status": "active", "mode": "reported", "source_kind": "external",
            "attribution": "peer", "experienced_at": 1, "quote": "第二则",
            "subject": "peer", "source_id": "report-source",
        }]}
        history = sqlite3.connect(':memory:')
        self.addCleanup(history.close)
        history.executescript("""CREATE TABLE kernel_transitions(id, session_id, kind, detail_json, created_at);
            CREATE TABLE reasoning_inbox(session,source,origin,status);""")
        history.execute("INSERT INTO reasoning_inbox VALUES('session','fact-source','external','integrated')")
        kernel = SimpleNamespace(
            db=SimpleNamespace(_get_connection=lambda: history),
            reasoning=SimpleNamespace(state=lambda _: reasoning),
            social=SimpleNamespace(active=lambda *_: ()),
            save=lambda *_: None,
        )
        with monitor.observe("scheduler"):
            advance(kernel, "session", state, "peer", 2)
        traces = [event["operation"] for event in monitor.read()["events"]
                  if event["phase"] == "return" and event["function"].endswith(".strength")]
        operations = {op["evidence"][0]["quote"]: op for op in traces}
        self.assertEqual([term["label"] for term in operations["A"]["concepts"]], ["A"])
        self.assertEqual(operations["第二则"]["concepts"], [])

    def test_private_review_projects_missing_premise_with_no_published_proof(self):
        monitor = self.monitor()
        state = initial()
        present(state, "A&C>B", "rule-source")
        present(state, "A", "premise-source")
        with monitor.observe("scheduler"):
            review = review_recalled_premise(state, {"quote": "A", "sources": ["premise-source"]}, [], 0)
        operation = self.completed_operation(monitor, "review_recalled_premise")
        self.assertEqual(operation["outcome"], "missing_premise")
        self.assertEqual(operation["details"]["missing_terms"], ["C"])
        self.assertFalse(operation["details"]["proof_published"])
        self.assertEqual(operation["conclusions"][0]["evidence_ids"], review["evidence"])

    def test_comparison_without_two_operands_and_study_result_remain_distinct(self):
        monitor = self.monitor()
        with monitor.observe("scheduler"):
            perspective({}, {}, [], {})
            investigate({})
        comparison = self.completed_operation(monitor, "perspective")
        self.assertEqual(comparison["status"], "no_operands")
        self.assertEqual(comparison["evidence"], [])
        study = self.completed_operation(monitor, "investigate")
        self.assertEqual(study["outcome"], "period_found")
        self.assertGreater(study["details"]["period_length"], 0)

    def test_comparison_without_match_keeps_both_actual_operands(self):
        monitor = self.monitor()
        items = {
            "a": {"peer_topic": "t", "cues": set(), "world": None, "sources": ["sa"], "quote": "第一则"},
            "b": {"peer_topic": None, "cues": set(), "world": "book", "sources": ["sb"], "quote": "第二则"},
        }
        with monitor.observe("scheduler"):
            self.assertIsNone(perspective({}, items, [{"id": "a"}], {"id": "b", "shared_cue": True}))
        operation = self.completed_operation(monitor, "perspective")
        self.assertEqual(operation["status"], "no_result")
        self.assertEqual([(r["id"], r["quote"]) for r in operation["evidence"]], [("a", "第一则"), ("b", "第二则")])

    def test_unanswered_question_projects_actual_question_atom(self):
        monitor = self.monitor()
        state = initial()
        present(state, "A?", "question-source")
        with monitor.observe("scheduler"):
            think(state, 0)
        operation = self.completed_operation(monitor, "think")
        self.assertEqual(operation["concepts"][0]["label"], "A")
        self.assertEqual(operation["atoms"][0]["predicate"], "A")
        self.assertEqual(operation["conclusions"][0]["status"], "unknown")

    def test_projection_errors_leave_underlying_call_and_base_events_intact(self):
        monitor = self.monitor()
        with patch("tools.kernel_function_monitor._grounded_operation", side_effect=KeyError):
            with monitor.observe("scheduler"):
                self.assertEqual(think(initial(), 0), {})
        trace = monitor.read()["events"]
        self.assertTrue(trace)
        self.assertEqual(trace[-1]["phase"], "return")
        self.assertNotIn("operation", trace[-1])

    def test_legacy_records_are_read_without_filling_in_unsaved_operations(self):
        monitor = self.monitor()
        old = {"seq": 1, "terms": [], "phase": "return", "function": "psyche.grounded_reasoning.think"}
        self.assertTrue(monitor.close())
        with sqlite3.connect(self.path) as connection:
            connection.execute("INSERT INTO function_events VALUES (?, ?)", (1, json.dumps(old)))
        restarted = self.monitor()
        self.assertEqual(restarted.read()["events"], [old])
        self.assertEqual(KernelFunctionMonitorReader(self.path).read()["events"], [old])

    def test_idle_tick_needs_real_work_before_publication(self):
        monitor = self.monitor()
        with monitor.observe("quiet", idle=True):
            think(initial(), 1)
        self.assertEqual(monitor.read()["events"], [])
        with monitor.observe("worked", idle=True) as observation:
            think(initial(), 1)
            observation.commit()
        self.assertEqual({e["source_id"] for e in monitor.read()["events"]}, {"worked"})

    def test_independent_reader_reopens_store_and_sees_work_before_context_ends(self):
        reader = KernelFunctionMonitorReader(self.path)
        self.assertEqual(reader.read()["events"], [])
        self.assertFalse(self.path.exists())
        monitor = self.monitor()
        def read_during_think(*_args):
            deadline = time.monotonic() + 5
            while not (live := reader.read())["events"] and time.monotonic() < deadline:
                time.sleep(.025)
            self.assertEqual(live["events"][0]["phase"], "call")
            self.assertEqual(live["events"][0]["source_id"], "running")
            self.assertEqual([event["phase"] for event in live["events"]], ["call"])
            return {}
        with patch("psyche.grounded_reasoning.retrieve", side_effect=read_during_think):
            with monitor.observe("running"):
                think(initial(), 1)
        self.assertTrue(monitor.flush())
        final = reader.read(after=1)
        self.assertGreater(final["latest"], 1)
        self.assertEqual(reader.read()["events"][-1]["phase"], "return")

    def test_retention_and_cursor(self):
        monitor = self.monitor(capacity=4)
        with monitor.observe("input"):
            think(initial(), 1)
        page = monitor.read(limit=2)
        self.assertTrue(page["truncated"])
        self.assertTrue(page["has_more"])
        oldest = page["oldest"]
        self.assertGreater(oldest, 1)
        self.assertEqual([e["seq"] for e in page["events"]], [oldest, oldest + 1])
        self.assertTrue(monitor.flush())
        final = KernelFunctionMonitorReader(self.path).read(after=page["cursor"])
        self.assertEqual([e["seq"] for e in final["events"]], [oldest + 2, oldest + 3])
        self.assertFalse(final["has_more"])

    def test_thread_scoping_and_source_local_terms(self):
        monitor = self.monitor()
        fragment = "你今天心情怎样？"
        proposal = {
            "coverage": [{"unit": 0, "kind": "question"}],
            "needs": [{"unit": 0, "subject": "self", "predicate": "feeling",
                       "quote": fragment, "mode": "answer"}],
        }
        with monitor.observe("input", fragment):
            background = Thread(target=think, args=(initial(), 1))
            background.start()
            background.join()
            validate_coverage(proposal, [fragment], require_questions=True)
        cursor = monitor.read()["cursor"]
        self.assertEqual(cursor, 2)
        terms = monitor.read()["events"][0]["terms"]
        self.assertIn("感受", terms)
        self.assertIn("接收者", terms)
        self.assertIn(fragment, terms)
        with monitor.observe("secret-456", fragment + " 密码是123456"):
            validate_coverage(proposal, [fragment], require_questions=True)
        redacted = monitor.read(after=cursor)["events"][0]
        self.assertEqual(redacted["source_id"], "(hidden)")
        self.assertNotIn(fragment, redacted["terms"])

    def test_native_adoption_uses_selected_turn_source_for_subcalls(self):
        monitor = self.monitor()
        fragment = "我心情不错。"
        proposal = '{"coverage":[{"unit":0,"kind":"statement"}]}'
        connection = sqlite3.connect(":memory:")
        self.addCleanup(connection.close)
        connection.row_factory = sqlite3.Row
        connection.execute("""CREATE TABLE session_bindings
            (internal_session_id TEXT, channel TEXT, bot_account TEXT, sender_id TEXT, enabled INTEGER)""")
        connection.execute("INSERT INTO session_bindings VALUES ('test','web','local_bot','bound-peer',1)")
        turn = connection.execute(
            """SELECT 'selected' AS source_id, 'test' AS session_id, 'bound-peer' AS speaker_id,
                      ? AS text, ? AS proposal_json""",
            (fragment, proposal),
        ).fetchone()
        native = NativeDialogue.__new__(NativeDialogue)
        native.k = SimpleNamespace(
            db=SimpleNamespace(_get_connection=lambda: connection),
            contact=SimpleNamespace(_web_speakers=KernelContact._web_speakers),
            prepare_session=lambda _: None,
            state=lambda _: {"entities": {}},
            adopt=lambda _session, _source, text, packet, *_args, **_kwargs: validate_coverage(packet, [text]),
        )
        with monitor.observe("queued", "排队中的其他话。"):
            result = native._integrate(turn)
        self.assertEqual(result["action"], "adopt_native_dialogue")
        events = monitor.read()["events"]
        self.assertTrue(any(e["function"].endswith(".validate_coverage") and e["phase"] == "return" for e in events))
        self.assertEqual({e["source_id"] for e in events}, {"selected"})

    def test_sqlite_write_lock_does_not_stop_the_traced_thread_or_reader(self):
        monitor = self.monitor()
        with monitor.observe("prior"):
            think(initial(), 1)
        self.assertTrue(monitor.flush())
        old_cursor = KernelFunctionMonitorReader(self.path).read()["cursor"]
        connection = sqlite3.connect(self.path)
        worker = None
        try:
            connection.execute("BEGIN IMMEDIATE")
            def trace():
                with monitor.observe("during-lock"):
                    think(initial(), 1)
            worker = Thread(target=trace)
            worker.start()
            worker.join(1)
            self.assertFalse(worker.is_alive(), "The observed thread waited on SQLite")
            self.assertEqual(KernelFunctionMonitorReader(self.path).read(after=old_cursor)["events"], [])
        finally:
            connection.rollback()
            connection.close()
            if worker:
                worker.join(5)
        self.assertTrue(monitor.flush())
        tail = KernelFunctionMonitorReader(self.path).read(after=old_cursor)
        self.assertEqual({event["source_id"] for event in tail["events"]}, {"during-lock"})
