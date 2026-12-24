"""L01 regression tests for the existing ToolRequest input contract."""
import unittest

from pydantic import ValidationError

from models.schemas import ToolRequest


class ToolRequestContractTests(unittest.TestCase):
    def assertRejected(self, payload):
        with self.assertRaises((ValidationError, ValueError)):
            ToolRequest.model_validate(payload)

    def test_tool_name_aliases_are_accepted_and_trimmed(self):
        for key in ("tool_name", "tool", "name"):
            with self.subTest(key=key):
                request = ToolRequest.model_validate({key: "  read_file  "})
                self.assertEqual(request.tool_name, "read_file")
                self.assertEqual(request.params, {})

    def test_matching_name_aliases_agree_after_trimming(self):
        request = ToolRequest.model_validate({
            "tool_name": " read_file ", "tool": "read_file", "name": " read_file "
        })
        self.assertEqual(request.tool_name, "read_file")

    def test_conflicting_name_aliases_are_rejected(self):
        for keys in (("tool_name", "tool"), ("tool_name", "name"), ("tool", "name")):
            payload = {keys[0]: "read_file", keys[1]: "write_file"}
            with self.subTest(payload=payload):
                self.assertRejected(payload)

    def test_parameter_aliases_are_accepted_and_canonicalized(self):
        expected = {"path": "sample.txt"}
        for key in ("params", "parameters", "args", "arguments"):
            with self.subTest(key=key):
                request = ToolRequest.model_validate({"tool": "read_file", key: expected})
                self.assertEqual(request.params, expected)

    def test_matching_parameter_aliases_are_accepted(self):
        expected = {"path": "sample.txt"}
        request = ToolRequest.model_validate({
            "name": "read_file", "params": expected, "parameters": dict(expected),
            "args": dict(expected), "arguments": dict(expected),
        })
        self.assertEqual(request.params, expected)

    def test_conflicting_parameter_aliases_are_rejected(self):
        payloads = (
            {"params": {"path": "a"}, "args": {"path": "b"}},
            {"parameters": {"path": "a"}, "arguments": {"path": "b"}},
        )
        for params in payloads:
            with self.subTest(params=params):
                self.assertRejected({"tool_name": "read_file", **params})

    def test_each_supplied_parameter_alias_must_be_a_dict(self):
        for key in ("params", "parameters", "args", "arguments"):
            with self.subTest(key=key):
                self.assertRejected({"tool_name": "read_file", key: ["path"]})

    def test_missing_tool_name_is_rejected(self):
        self.assertRejected({"params": {"path": "sample.txt"}})

    def test_action_id_is_preserved_with_alias_normalization(self):
        request = ToolRequest.model_validate({
            "tool": " read_file ", "arguments": {"path": "sample.txt"},
            "action_id": "action-l01-keep",
        })
        self.assertEqual(request.tool_name, "read_file")
        self.assertEqual(request.params, {"path": "sample.txt"})
        self.assertEqual(request.action_id, "action-l01-keep")


if __name__ == "__main__":
    unittest.main()
