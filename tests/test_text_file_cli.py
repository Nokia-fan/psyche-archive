import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tools.text_file_cli import TextFileError, initialize_root


_PROJECT = Path(__file__).resolve().parents[1]


class TextFileCliTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "训练文件"

    def cli(self, *args, root=None, isolated=False):
        script = (
            ["-I", str(_PROJECT / "tools" / "text_file_cli.py")]
            if isolated
            else ["-m", "tools.text_file_cli"]
        )
        return subprocess.run(
            [sys.executable, *script, "--root", str(root or self.root), *args],
            cwd=_PROJECT,
            capture_output=True,
            check=False,
        )

    def test_real_cli_lifecycle_preserves_utf8_whitespace_and_newlines(self):
        self.assertEqual(initialize_root(self.root), self.root)
        initialize_root(self.root)
        name = "记录 draft.txt"
        first = " 中英文 text\n\nsecond\r\n  "
        created = self.cli("create", name, first)
        self.assertEqual((created.returncode, created.stdout, created.stderr), (0, b"", b""))
        self.assertEqual((self.root / name).read_bytes(), first.encode("utf-8"))
        self.assertEqual(self.cli("create", name, "other").returncode, 5)
        read = self.cli("read", name, isolated=True)
        self.assertEqual((read.returncode, read.stdout, read.stderr), (0, first.encode("utf-8"), b""))

        for value in ("", "-开头\nEnd"):
            with self.subTest(value=value):
                changed = self.cli("update", "--", name, value)
                self.assertEqual((changed.returncode, changed.stdout, changed.stderr), (0, b"", b""))
                self.assertEqual(self.cli("read", name).stdout, value.encode("utf-8"))
                self.assertEqual((self.root / name).read_bytes(), value.encode("utf-8"))

        deleted = self.cli("delete", name)
        self.assertEqual((deleted.returncode, deleted.stdout, deleted.stderr), (0, b"", b""))
        self.assertFalse((self.root / name).exists())
        for verb in ("read", "update", "delete"):
            args = [verb, name, "value"] if verb == "update" else [verb, name]
            missing = self.cli(*args)
            self.assertEqual(missing.returncode, 4)
            self.assertIn(b"does not exist", missing.stderr)

    def test_operations_cannot_reach_other_directories_or_unowned_files(self):
        self.root.mkdir()
        existing = self.root / "existing.txt"
        existing.write_bytes(b"external")
        with self.assertRaises(TextFileError):
            initialize_root(self.root)
        self.assertEqual(self.cli("update", existing.name, "new").returncode, 3)
        self.assertEqual(existing.read_bytes(), b"external")

        existing.unlink()
        initialize_root(self.root)
        existing.write_bytes(b"external")
        self.assertEqual(self.cli("create", existing.name, "new").returncode, 5)
        self.assertEqual(self.cli("update", existing.name, "new").returncode, 3)
        self.assertEqual(self.cli("delete", existing.name).returncode, 3)
        self.assertEqual(existing.read_bytes(), b"external")

        for name in ("../existing.txt", "a/b.txt", "a\\b.txt", "x.txt:stream", "C:other.txt",
                     "NUL.txt", "name.md", ".txt"):
            with self.subTest(name=name):
                self.assertEqual(self.cli("create", name, "blocked").returncode, 2)

    def test_file_replacement_and_hard_links_are_blocked(self):
        initialize_root(self.root)
        name = "tracked.txt"
        self.assertEqual(self.cli("create", name, "training").returncode, 0)
        external = self.base / "external.txt"
        external.write_bytes(b"external")
        external.replace(self.root / name)
        self.assertEqual(self.cli("update", name, "new").returncode, 3)
        self.assertEqual((self.root / name).read_bytes(), b"external")

        linked = self.base / "linked.txt"
        linked.write_bytes(b"outside")
        try:
            os.link(linked, self.root / "alias.txt")
        except OSError as exc:
            self.skipTest(f"hard links unavailable: {exc}")
        self.assertEqual(self.cli("read", "alias.txt").returncode, 3)
        self.assertEqual(self.cli("delete", "alias.txt").returncode, 3)
        self.assertEqual(linked.read_bytes(), b"outside")

    def test_symbolic_links_to_files_and_root_are_blocked(self):
        initialize_root(self.root)
        outside = self.base / "outside.txt"
        outside.write_bytes(b"outside")
        directory_alias = self.base / "alias"
        try:
            (self.root / "alias.txt").symlink_to(outside)
            directory_alias.symlink_to(self.root, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"symbolic links unavailable: {exc}")
        self.assertEqual(self.cli("read", "alias.txt").returncode, 3)
        self.assertEqual(self.cli("update", "alias.txt", "blocked").returncode, 3)
        self.assertEqual(self.cli("delete", "alias.txt").returncode, 3)
        with self.assertRaises(TextFileError):
            initialize_root(directory_alias)
        self.assertEqual(self.cli("create", "x.txt", "blocked", root=directory_alias).returncode, 3)
        self.assertEqual(outside.read_bytes(), b"outside")

    @unittest.skipUnless(os.name == "nt", "Windows directory junction")
    def test_windows_directory_junction_is_blocked_even_as_an_ancestor(self):
        from _winapi import CreateJunction

        initialize_root(self.root)
        alias = self.base / "junction"
        CreateJunction(str(self.root), str(alias))
        self.assertEqual(self.cli("create", "x.txt", "blocked", root=alias).returncode, 3)
        with self.assertRaises(TextFileError):
            initialize_root(alias / "child")
        self.assertFalse((self.root / "x.txt").exists())
        self.assertFalse((self.root / "child").exists())

    def test_isolated_script_has_root_and_subcommand_help(self):
        script = str(_PROJECT / "tools" / "text_file_cli.py")
        result = subprocess.run([sys.executable, "-I", script, "--help"], capture_output=True)
        self.assertEqual(result.returncode, 0)
        self.assertIn(b"training root directory", result.stdout)
        for verb in ("create", "read", "update", "delete"):
            result = self.cli(verb, "--help", isolated=True)
            self.assertEqual(result.returncode, 0)
            self.assertIn(b"name", result.stdout)
            if verb in {"create", "update"}:
                self.assertIn(b"content", result.stdout)


if __name__ == "__main__":
    unittest.main()
