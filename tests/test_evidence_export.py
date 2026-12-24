import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from psyche_acceptance.evidence_export import export_evidence


class EvidenceExportTests(unittest.TestCase):
    def test_redacts_nested_credentials_without_erasing_status_nonce_or_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "sample.json"
            original = {
                "schema": "fixture-v1", "status": "PASS", "nonce": "ordinary-nonce",
                "evidence_hash": "a" * 64,
                "config": {"APIKey": "fixture-api", "accessToken": "fixture-token",
                           "Authorization": "Basic abc", "password": "pw", "clientSecret": "secret-value"},
                "message": "Authorization: Bearer abc.def.ghi and sk-proj-1234567890abcdef",
                "note": "contains fixture-extra precisely",
            }
            source.write_text(json.dumps(original), encoding="utf-8")
            before = source.read_bytes()
            out = root / "export"
            manifest = export_evidence([source], out, secret_values=("fixture-extra",))
            target = out / manifest["files"][0]["output_file"]
            copied = json.loads(target.read_text(encoding="utf-8"))
            output_hash = hashlib.sha256(target.read_bytes()).hexdigest()
            source_unchanged = source.read_bytes() == before
            row = manifest["files"][0]

        self.assertTrue(source_unchanged)
        self.assertEqual(row["original_sha256"], hashlib.sha256(before).hexdigest())
        self.assertEqual(row["sanitized_sha256"], output_hash)
        self.assertEqual(row["redactions"], 8)
        self.assertEqual((copied["schema"], copied["status"], copied["nonce"], copied["evidence_hash"]),
                         ("fixture-v1", "PASS", "ordinary-nonce", "a" * 64))
        for key in ("APIKey", "accessToken", "Authorization", "password", "clientSecret"):
            self.assertEqual(copied["config"][key], "[REDACTED]")
        self.assertEqual(copied["message"], "Authorization: [REDACTED] and [REDACTED]")
        self.assertEqual(copied["note"], "contains [REDACTED] precisely")
        self.assertEqual(manifest["scope"], "sanitized_copy_not_behavior_certification")

    def test_jsonl_is_read_back_and_copied_line_by_line(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "events.jsonl"
            source.write_text('{"event":"one","api_key":"secret"}\n{"event":"two","status":"FAIL"}\n', encoding="utf-8")
            manifest = export_evidence([source], root / "out")
            target = root / "out" / manifest["files"][0]["output_file"]
            rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(rows, [{"event": "one", "api_key": "[REDACTED]"}, {"event": "two", "status": "FAIL"}])

    def test_missing_and_damaged_inputs_are_manifested_without_fake_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            missing = root / "absent.json"
            damaged = root / "broken.json"
            damaged.write_bytes(b'{"unterminated":')
            damaged_hash = hashlib.sha256(damaged.read_bytes()).hexdigest()
            manifest = export_evidence([missing, damaged], root / "out")
            missing_row, damaged_row = manifest["files"]
            self.assertEqual(missing_row["error_type"], "FileNotFoundError")
            self.assertTrue(missing_row["missing"])
            self.assertIsNone(missing_row["output_file"])
            self.assertEqual(damaged_row["error_type"], "JSONDecodeError")
            self.assertFalse(damaged_row["missing"])
            self.assertEqual(damaged_row["original_sha256"], damaged_hash)
            self.assertIsNone(damaged_row["output_file"])
            self.assertEqual(list((root / "out").glob("*.json")), [(root / "out" / "manifest.json")])

    def test_existing_output_directory_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "fixture.json"
            source.write_text('{"status":"NOT_RUN"}', encoding="utf-8")
            out = root / "old"
            out.mkdir()
            marker = out / "keep.txt"
            marker.write_text("history", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "already exists"):
                export_evidence([source], out)
            self.assertEqual(marker.read_text(encoding="utf-8"), "history")


if __name__ == "__main__":
    unittest.main()
