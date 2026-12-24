import os
import tempfile
import unittest
from pathlib import Path

from computer_runtime.save_verification import capture_file_version, verify_saved_file


class SaveVerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "workspace"
        self.root.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def test_capture_new_and_existing_file_version(self):
        path = self.root / "doc.txt"
        self.assertIsNone(capture_file_version(path, self.root))
        path.write_text("old", encoding="utf-8")
        version = capture_file_version(path, self.root)
        self.assertEqual(set(version), {"mtime_ns", "size", "sha256"})
        self.assertEqual(version["size"], 3)
        self.assertEqual(len(version["sha256"]), 64)

    def test_new_file_with_exact_text_and_same_window_verifies(self):
        path = self.root / "new.txt"
        path.write_bytes(b"alpha\r\nbeta")
        self.assertTrue(verify_saved_file(path, self.root, "alpha\nbeta", None, "window-1", "window-1"))

    def test_existing_unchanged_old_file_is_not_verified(self):
        path = self.root / "old.txt"
        path.write_text("the exact expected text", encoding="utf-8")
        before = capture_file_version(path, self.root)
        self.assertFalse(verify_saved_file(path, self.root, "the exact expected text", before, "w", "w"))

    def test_changed_version_with_exact_full_text_verifies(self):
        path = self.root / "edit.txt"
        path.write_text("old contents", encoding="utf-8")
        before = capture_file_version(path, self.root)
        path.write_text("new full contents", encoding="utf-8")
        os.utime(path, ns=(before["mtime_ns"] + 2_000_000, before["mtime_ns"] + 2_000_000))
        self.assertTrue(verify_saved_file(path, self.root, "new full contents", before, "w", "w"))

    def test_substring_and_wrong_window_do_not_verify(self):
        path = self.root / "partial.txt"
        path.write_text("prefix expected suffix", encoding="utf-8")
        self.assertTrue(capture_file_version(path, self.root))
        self.assertFalse(verify_saved_file(path, self.root, "expected", None, "w", "w"))
        self.assertFalse(verify_saved_file(path, self.root, "prefix expected suffix", None, "w1", "w2"))
        self.assertFalse(verify_saved_file(path, self.root, "prefix expected suffix", None, "", ""))

    def test_escape_and_symlink_escape_are_rejected(self):
        outside = Path(self.temp.name) / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        with self.assertRaises(PermissionError):
            capture_file_version(outside, self.root)
        with self.assertRaises(PermissionError):
            verify_saved_file("../outside.txt", self.root, "secret", None, "w", "w")

        link = self.root / "outside-link"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation is unavailable in this environment")
        with self.assertRaises(PermissionError):
            capture_file_version(link, self.root)

    def test_invalid_utf8_and_non_string_expected_text_fail_closed(self):
        path = self.root / "bad.txt"
        path.write_bytes(b"\xff")
        self.assertFalse(verify_saved_file(path, self.root, "x", None, "w", "w"))
        with self.assertRaises(TypeError):
            verify_saved_file(path, self.root, None, None, "w", "w")


if __name__ == "__main__":
    unittest.main()
