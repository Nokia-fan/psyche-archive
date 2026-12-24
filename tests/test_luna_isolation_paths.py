"""L04 regressions for declared-path isolation using disposable paths only."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from psyche_acceptance.checker import assert_isolated_environment


class LunaIsolationPathRegressions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="psyche-l04-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        self.run = self.workspace / "runtime_data" / "run"
        self.run.mkdir(parents=True)
        self.env = patch.dict(os.environ)
        self.env.start()
        self.addCleanup(self.env.stop)
        for name in ("PSYCHE_DB_PATH", "PSYCHE_STATE_PATH",
                     "PSYCHE_HEBBIAN_MATRIX_PATH", "PSYCHE_CONFIG_PATH"):
            os.environ.pop(name, None)

    def write_config(self, data):
        path = self.run / "config" / "psyche_config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_config_path_variants_reject_escape_and_accept_local_paths(self):
        # Relative traversal and absolute paths both point only into this
        # disposable workspace; no user or production resource is consulted.
        outside = self.workspace / "temporary-outside" / "resource.dat"
        escaped_variants = [
            {"storage": {"db_path": "../temporary-outside/resource.dat"}},
            {"storage": {"matrix_file": str(outside)}},
            {"workspace_path": str(self.workspace)},
            {"nested": {"more": {"outbound_path": "../../outside"}}},
        ]
        for config in escaped_variants:
            with self.subTest(config=config):
                self.write_config(config)
                with self.assertRaises(PermissionError):
                    assert_isolated_environment(str(self.run), self.workspace)

        self.write_config({"storage": {"db_file": "db/local.db"},
                           "paths": {"skills_dir": "skills/local"}})
        self.assertTrue(assert_isolated_environment(str(self.run), self.workspace))

    def test_exceptional_config_documents_are_rejected(self):
        for raw in ("{", "[]", "null", '"text"'):
            with self.subTest(raw=raw):
                self.write_config({})
                (self.run / "config" / "psyche_config.json").write_text(raw, encoding="utf-8")
                with self.assertRaises(ValueError):
                    assert_isolated_environment(str(self.run), self.workspace)

        # A recognized path key must be a nonempty path, even when nested.
        for bad in (None, "", 17, ["db/local.db"]):
            with self.subTest(path_value=bad):
                self.write_config({"nested": {"db_file": bad}})
                with self.assertRaises(ValueError):
                    assert_isolated_environment(str(self.run), self.workspace)

    def test_environment_path_variants_reject_escape_and_allow_run_local(self):
        env_variants = [
            "../outside.db",
            str(self.workspace / "runtime_data" / "neighbor.db"),
            "",
        ]
        for value in env_variants:
            with self.subTest(value=value), patch.dict(os.environ, {"PSYCHE_DB_PATH": value}):
                with self.assertRaises((PermissionError, ValueError)):
                    assert_isolated_environment(str(self.run), self.workspace)

        with patch.dict(os.environ, {"PSYCHE_DB_PATH": str(self.run / "db" / "local.db")}):
            self.assertTrue(assert_isolated_environment(str(self.run), self.workspace))

    def test_run_root_path_spelling_and_container_boundaries(self):
        self.assertTrue(assert_isolated_environment(str(self.run / "nested" / ".."), self.workspace))
        for path in (self.workspace, self.workspace / "runtime_data", self.workspace / "runtime_data" / ".."):
            with self.subTest(path=path), self.assertRaises(PermissionError):
                assert_isolated_environment(str(path), self.workspace)

    def test_directory_symlink_escape_is_rejected_or_skipped_when_unavailable(self):
        destination = self.workspace / "isolated_env" / "other-run"
        destination.mkdir(parents=True)
        link = self.run / "workspace"
        try:
            link.symlink_to(destination, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"directory symlinks unavailable on this platform: {exc}")
        with self.assertRaises(PermissionError):
            assert_isolated_environment(str(self.run), self.workspace,
                                        resource_paths={"workspace": str(link / "subdir")})

    def test_directory_junction_escape_is_rejected_or_skipped_when_unavailable(self):
        if os.name != "nt":
            self.skipTest("Windows directory junctions are not supported on this platform")
        destination = self.workspace / "isolated_env" / "other-run"
        destination.mkdir(parents=True)
        link = self.run / "junction"
        result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(destination)],
                                capture_output=True, text=True, timeout=10)
        if result.returncode != 0:
            self.skipTest(f"directory junction creation unavailable: {result.stderr.strip()}")
        with self.assertRaises(PermissionError):
            assert_isolated_environment(str(self.run), self.workspace,
                                        resource_paths={"logs": str(link / "logs")})

    def test_file_symlink_escape_is_rejected_or_skipped_when_unavailable(self):
        target = self.workspace / "isolated_env" / "temporary.db"
        target.parent.mkdir(parents=True)
        target.write_text("temporary test data", encoding="utf-8")
        link = self.run / "db" / "linked.db"
        link.parent.mkdir()
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"file symlinks unavailable on this platform: {exc}")
        with self.assertRaises(PermissionError):
            assert_isolated_environment(str(self.run), self.workspace,
                                        resource_paths={"db": str(link)})


if __name__ == "__main__":
    unittest.main()
