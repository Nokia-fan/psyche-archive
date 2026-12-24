import re
import sys
import unittest
from types import SimpleNamespace

from psyche.kernel_expression import KernelExpression
from psyche.kernel_meaning import KernelMeaning
from psyche.kernel_requests import KernelRequests
from psyche.kernel_social import SocialCognition
from tools.kernel_semantic_trace import semantic_operation


def clean_quote(value):
    if isinstance(value, str) and value.strip() and "REDACT" not in value:
        return value.strip()
    return None


def clean_id(value):
    if isinstance(value, str) and re.fullmatch(r"[\w:-]+", value, flags=re.ASCII):
        return value
    return None


class SemanticTraceTests(unittest.TestCase):
    def trace(self, fn, *args):
        operations = {}

        def profile(frame, phase, result):
            if phase != "return":
                return
            name = frame.f_code.co_qualname
            projected = semantic_operation(frame.f_globals.get("__name__"), name, frame.f_locals,
                                           result, clean_quote, clean_id)
            if projected:
                operations.setdefault(name, []).append(projected)

        previous = sys.getprofile()
        try:
            sys.setprofile(profile)
            fn(*args)
        finally:
            sys.setprofile(previous)
        return operations

    def test_active_traces_only_returned_relations_with_actual_labels(self):
        state = {
            "entities": {"self": {"name": "Psyche"}, "topic": {"name": "灯光"}},
            "relations": [
                {"subject": "self", "predicate": "interested_in", "value": "topic", "source_id": "source-1"},
                {"subject": "self", "predicate": "interested_in", "value": "hidden", "mode": "hypothesis"},
                {"subject": "self", "predicate": "associated_with", "value": "other"},
            ],
        }
        op, = self.trace(SocialCognition.active, state, "interested_in")["SocialCognition.active"]
        self.assertEqual((op["operand_count"], op["result_count"]), (3, 1))
        row, = op["conclusions"]
        self.assertEqual(row["label"], "Psyche · 感兴趣 · 灯光")
        self.assertEqual(row["source_ids"], ["source-1"])
        self.assertEqual(row["status"], "retrieved")
        self.assertNotIn("hidden", str(op))
        missed, = self.trace(SocialCognition.active, state, "unknown")["SocialCognition.active"]
        self.assertEqual(missed["status"], "no_result")

    def test_meaning_helper_observes_actual_appended_record_and_collection(self):
        kernel = SimpleNamespace(social=SocialCognition(None))
        expression = KernelExpression(kernel)
        state = {"needs": [], "relations": [], "entities": {}}
        need = {"id": "need-1"}
        frame = {
            "question": "什么材料",
            "intent": "answer",
            "stance": "supported",
            "evidence": [
                {"source_id": "source-2", "text": "记录的内容", "epistemic_status": "observed_text_not_verified_truth"},
                {"source_id": "source-3", "text": "REDACT this"},
                {"source_id": "source-4", "text": ""},
            ],
        }
        ops = self.trace(expression.meanings, state, need, frame)
        add = ops["KernelExpression.meanings.<locals>.add"]
        collect, = ops["KernelExpression.meanings"]
        self.assertEqual(len(add), collect["result_count"] + 1)
        self.assertEqual(add[0]["evidence"][0]["source_ids"], ["source-2"])
        self.assertEqual(add[0]["conclusions"][0]["quote"], "记录的内容")
        self.assertEqual(add[0]["conclusions"][0]["status"], "assembled")
        self.assertTrue(add[0]["conclusions"][0]["id"].startswith("m_"))
        self.assertEqual(add[-1]["conclusions"], [])
        self.assertNotIn("REDACT", str(ops))

    def test_request_outcome_retains_actual_wait_reason_and_need(self):
        state = {"needs": [{"id": "need-2", "status": "waiting", "phase": "await_receipt"}]}
        request = {"id": "request-2", "source_id": "source-2", "treatment": "request", "need_ids": ["need-2"]}
        requests = KernelRequests(None)
        op, = self.trace(requests.outcome, state, request)["KernelRequests.outcome"]
        self.assertEqual(op["conclusions"][0]["status"], "awaiting_receipt")
        self.assertEqual(op["evidence"][1]["id"], "need-2")

    def test_evidence_trace_preserves_record_type_and_prior_source(self):
        meaning = KernelMeaning(None)
        need = {
            "source_id": "current-source", "quote": "记住这个词", "predicate": "memory",
            "word_retention": {
                "word": "灯光", "future_understanding": {"expectation_quote": ""},
                "antecedents": [{"source_id": "prior-source"}],
            },
        }
        op, = self.trace(meaning.evidence, {}, need)["KernelMeaning.evidence"]
        self.assertEqual(op["evidence"][0]["source_ids"], ["current-source"])
        row, = op["conclusions"]
        self.assertEqual(row["epistemic_status"], "kernel_observed_state")
        self.assertEqual(row["evidence_ids"], ["prior-source"])


if __name__ == "__main__":
    unittest.main()
