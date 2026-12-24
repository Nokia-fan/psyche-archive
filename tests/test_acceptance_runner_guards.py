"""Acceptance anti-false-pass and production isolation regressions.

No live kernel, model, QQ or desktop is used. Production paths are represented
by disposable files, or passed only to the checker without being opened.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from psyche_acceptance.__main__ import main
from psyche_acceptance.checker import (RESOURCE_ENV, WORKSPACE_ROOT,
    assert_isolated_environment, resolve_run_root)
from psyche_acceptance.runner import run_soak, run_av2_s01, run_dg03_natural_language_file_loop


class AcceptanceRunnerGuards(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ws = Path(self.temp.name) / "production"
        self.run = self.ws / "runtime_data" / "run-1"
        self.run.mkdir(parents=True)
        self.env_patch = patch.dict(os.environ)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        for key in RESOURCE_ENV:
            os.environ.pop(key, None)

    def invoke(self, *arguments):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = main([*arguments, "--run-root", str(self.run)])
            except SystemExit as exc:
                code = exc.code
        return code, stdout.getvalue(), stderr.getvalue()

    def test_unknown_case_is_unimplemented_not_pass(self):
        code, out, _ = self.invoke("run", "--case", "DG999", "--layer", "C")
        self.assertEqual(code, 4)
        self.assertEqual(json.loads(out)["status"], "NOT_IMPLEMENTED")

    def test_invalid_layer_rejected(self):
        code, out, _ = self.invoke("run", "--case", "AV2-S01", "--layer", "NOT_A_LAYER")
        self.assertEqual(code, 2)
        self.assertNotIn('"PASS"', out)

    def test_s01_all_layers_cannot_pass_without_executor(self):
        for layer in "ABCD":
            with self.subTest(layer=layer):
                code, out, _ = self.invoke("run", "--case", "AV2-S01", "--layer", layer)
                self.assertEqual(code, 4)
                self.assertFalse(json.loads(out)["executed"])
        self.assertEqual(list(self.run.iterdir()), [])

    def test_dg03_never_writes_its_own_expected_artifact(self):
        for layer in "ABCD":
            code, out, _ = self.invoke("run", "--case", "DG03", "--layer", layer)
            self.assertEqual(code, 4)
            self.assertEqual(json.loads(out)["evidence_event_ids"], [])
        self.assertEqual(list(self.run.iterdir()), [])

    def test_direct_python_entrypoints_cannot_bypass_cli_guards(self):
        self.assertEqual(run_av2_s01(self.run, "C")["status"], "NOT_IMPLEMENTED")
        self.assertEqual(run_dg03_natural_language_file_loop(self.run, "C")["status"], "NOT_IMPLEMENTED")
        with self.assertRaises(ValueError):
            run_av2_s01(self.run, "INVALID")

    def test_h01_rejects_one_second(self):
        code, out, err = self.invoke("soak", "--case", "AV2-H01", "--duration-sec", "1")
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(err)["status"], "REJECTED")
        self.assertNotIn('"PASS"', out)

    def test_h02_rejects_zero_negative_and_subminimum(self):
        for duration in [0, -1, 3600, 28799]:
            with self.subTest(duration=duration):
                code, out, _ = self.invoke("soak", "--case", "AV2-H02", "--duration-sec", str(duration))
                self.assertEqual(code, 2)
                self.assertNotIn('"PASS"', out)

    def test_full_duration_without_observer_is_unimplemented_not_fake_healthy(self):
        with patch("time.sleep", side_effect=AssertionError("must not run a fake monitoring loop")):
            for case, seconds in [("AV2-H01", 3600), ("AV2-H02", 28800)]:
                code, out, _ = self.invoke("soak", "--case", case, "--duration-sec", str(seconds))
                self.assertEqual(code, 4)
                self.assertEqual(json.loads(out)["layer"], "D")
        self.assertEqual(list(self.run.iterdir()), [])

    def test_unknown_soak_not_pass(self):
        code, out, _ = self.invoke("soak", "--case", "H999", "--duration-sec", "3600")
        self.assertEqual(code, 4)
        self.assertEqual(json.loads(out)["status"], "NOT_IMPLEMENTED")

    def test_soak_requires_explicit_duration(self):
        code, _, _ = self.invoke("soak", "--case", "AV2-H01")
        self.assertEqual(code, 2)

    def test_dg24_is_only_a_b_path_preflight(self):
        code, out, _ = self.invoke("run", "--case", "DG24", "--layer", "B")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["scope"], "declared writable path preflight only")
        for layer in "CD":
            code, _, _ = self.invoke("run", "--case", "DG24", "--layer", layer)
            self.assertEqual(code, 4)

    def test_actual_and_legacy_production_paths_are_rejected(self):
        cases = [
            ("PSYCHE_DB_PATH", "psyche/psyche_history.db"),
            ("PSYCHE_STATE_PATH", "psyche/psyche_state.json"),
            ("PSYCHE_HEBBIAN_MATRIX_PATH", "psyche/hebbian_w.npy"),
            ("PSYCHE_STATE_PATH", "psyche_state.json"),
            ("PSYCHE_HEBBIAN_MATRIX_PATH", "hebbian_w.npy"),
            ("PSYCHE_CONFIG_PATH", "psyche_live_config.json"),
        ]
        for env_name, relative in cases:
            with self.subTest(env=env_name, path=relative), patch.dict(os.environ, {env_name: str(self.ws / relative)}):
                with self.assertRaises(PermissionError):
                    assert_isolated_environment(str(self.run), self.ws)

    def test_relative_environment_paths_are_not_interpreted_as_isolated(self):
        with patch.dict(os.environ, {"PSYCHE_HEBBIAN_MATRIX_PATH": "psyche/hebbian_w.npy"}):
            with self.assertRaises(PermissionError):
                assert_isolated_environment(str(self.run), self.ws)

    def test_dedicated_local_resources_are_allowed(self):
        with patch.dict(os.environ, {"PSYCHE_DB_PATH": str(self.run / "db/test.db")}):
            self.assertTrue(assert_isolated_environment(str(self.run), self.ws))

    def test_root_container_and_similar_name_are_rejected(self):
        for path in [self.ws, self.ws / "psyche", self.ws / "runtime_data", self.ws / "runtime_database/run"]:
            with self.subTest(path=path), self.assertRaises(PermissionError):
                assert_isolated_environment(str(path), self.ws)

    def test_explicit_resource_escape_rejected(self):
        with self.assertRaises(PermissionError):
            assert_isolated_environment(str(self.run), self.ws,
                resource_paths={"matrix": str(self.ws / "psyche/hebbian_w.npy")})
        with self.assertRaises(PermissionError):
            assert_isolated_environment(str(self.run), self.ws, resource_paths={"state": "../../psyche_state.json"})

    def test_config_nested_production_resource_rejected(self):
        config = self.run / "config/psyche_config.json"
        config.parent.mkdir()
        config.write_text(json.dumps({"storage": {"matrix_file": str(self.ws / "psyche/hebbian_w.npy")}}), encoding="utf-8")
        with self.assertRaises(PermissionError):
            assert_isolated_environment(str(self.run), self.ws)

    def test_valid_config_and_invalid_json(self):
        config = self.run / "config/psyche_config.json"
        config.parent.mkdir()
        config.write_text(json.dumps({"storage": {"db_file": "db/isolated.db"}}), encoding="utf-8")
        self.assertTrue(assert_isolated_environment(str(self.run), self.ws))
        config.write_text("{", encoding="utf-8")
        with self.assertRaises(ValueError):
            assert_isolated_environment(str(self.run), self.ws)

    def test_link_to_production_resource_rejected(self):
        production = self.ws / "psyche"
        production.mkdir()
        link = self.run / "state"
        if os.name == "nt":
            # Junction creation needs no symlink privilege. Both endpoints are
            # disposable test directories; no production link is ever created.
            created = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(production)],
                capture_output=True, timeout=10)
            self.assertEqual(created.returncode, 0, created.stderr)
        else:
            link.symlink_to(production, target_is_directory=True)
        with self.assertRaises(PermissionError):
            assert_isolated_environment(str(self.run), self.ws)

    def test_relative_run_root_has_stable_workspace_base(self):
        with tempfile.TemporaryDirectory() as unrelated, patch("os.getcwd", return_value=unrelated):
            self.assertEqual(resolve_run_root("runtime_data/run-1", self.ws), self.run.resolve())

    def test_cli_explicit_production_state_is_rejected_without_opening_it(self):
        code, _, err = self.invoke("run", "--case", "DG24", "--state-path", str(WORKSPACE_ROOT / "psyche/psyche_state.json"))
        self.assertEqual(code, 5)
        self.assertEqual(json.loads(err)["status"], "REJECTED")

    def test_external_cli_exit_code_matches_unimplemented(self):
        p = subprocess.run([sys.executable, "-X", "utf8", "-m", "psyche_acceptance", "run",
            "--run-root", str(self.run), "--case", "DG999", "--layer", "C"],
            cwd=WORKSPACE_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(p.returncode, 4, p.stderr)
        self.assertEqual(json.loads(p.stdout)["status"], "NOT_IMPLEMENTED")


if __name__ == "__main__":
    unittest.main()
