"""Unit tests for scoped Python-process managed resource audit evidence."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

from psyche_acceptance.resource_audit import ManagedResourceAudit


class ManagedResourceAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="resource-audit-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "run"
        self.root.mkdir()
        self.outside = self.base / "outside"
        self.outside.mkdir()

    def test_inside_python_write_and_sqlite_connect_are_recorded(self):
        audit = ManagedResourceAudit(self.root)
        with audit:
            (self.root / "data.txt").write_text("temporary content", encoding="utf-8")
            connection = sqlite3.connect(self.root / "data.sqlite")
            connection.execute("CREATE TABLE sample (id INTEGER)")
            connection.close()

        operations = {event["operation"]: event for event in audit.events}
        self.assertIn("open", operations)
        self.assertIn("sqlite3.connect", operations)
        for event in operations.values():
            self.assertTrue(event["write"])
            self.assertTrue(event["inside_run_root"])
            self.assertFalse(event["violation"])
        self.assertEqual(audit.coverage, "python_process_events_only; native children not traced")

    def test_outside_temporary_write_is_blocked_and_recorded(self):
        target = self.outside / "blocked.txt"
        audit = ManagedResourceAudit(self.root)
        with audit:
            with self.assertRaises(PermissionError):
                target.write_text("must not be created", encoding="utf-8")
        self.assertFalse(target.exists())
        self.assertTrue(any(event["operation"] == "open" and event["violation"]
                            and not event["inside_run_root"] for event in audit.events))

    def test_protected_temporary_read_is_blocked_and_recorded(self):
        protected = self.outside / "simulated-protected.db"
        audit = ManagedResourceAudit(self.root, protected_paths=(protected,))
        with audit:
            with self.assertRaises(PermissionError):
                sys.audit("open", str(protected), "r", 0)
        self.assertFalse(protected.exists())
        event = audit.events[-1]
        self.assertEqual(event["operation"], "open")
        self.assertFalse(event["write"])
        self.assertTrue(event["violation"])

    def test_rename_escape_is_refused_before_any_rename_occurs(self):
        source = self.root / "source.txt"
        destination = self.outside / "destination.txt"
        source.write_text("source", encoding="utf-8")
        audit = ManagedResourceAudit(self.root)
        with audit:
            with self.assertRaises(PermissionError):
                sys.audit("os.rename", str(source), str(destination), -1, -1)
        self.assertTrue(source.exists())
        self.assertFalse(destination.exists())
        self.assertEqual(audit.events[-1]["operation"], "os.rename")
        self.assertTrue(audit.events[-1]["violation"])

    def test_capture_exit_disables_hook_and_restores_bytecode_flag(self):
        previous = sys.dont_write_bytecode
        audit = ManagedResourceAudit(self.root)
        with audit:
            self.assertTrue(sys.dont_write_bytecode)
            sys.audit("open", str(self.root / "inside.txt"), "w", 0)
        self.assertEqual(sys.dont_write_bytecode, previous)
        count = len(audit.events)
        sys.audit("open", str(self.outside / "after.txt"), "w", 0)
        self.assertEqual(len(audit.events), count)

    def test_subprocess_audit_is_redacted_and_never_launches_a_child(self):
        secret = "fixture-only-secret"
        audit = ManagedResourceAudit(self.root)
        with audit:
            sys.audit("subprocess.Popen", r"C:\Program Files\Fixture\worker.exe",
                      ["worker.exe", "--token", secret], None, None)
        event = audit.events[-1]
        self.assertEqual(event["operation"], "subprocess.Popen")
        self.assertEqual(event["program_basename"], "worker.exe")
        self.assertEqual(len(event["command_sha256"]), 64)
        self.assertNotIn(secret, json.dumps(audit.events))
        self.assertEqual(set(event), {"path", "operation", "write", "inside_run_root",
                                     "violation", "time", "program_basename", "command_sha256"})


if __name__ == "__main__":
    unittest.main()
