"""Integration checks for isolated runtime assembly and API run_root wiring."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from api import PsycheAgentAPI
from psyche.runtime_assembly import RuntimeResources, assemble_isolated_api
from psyche_acceptance.checker import RESOURCE_ENV


class RuntimeAssemblyIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="psyche-runtime-assembly-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.env = patch.dict(os.environ)
        self.env.start()
        self.addCleanup(self.env.stop)
        for name in RESOURCE_ENV:
            os.environ.pop(name, None)

    def make_root(self, config=None):
        root = self.base / f"run-{len(list(self.base.glob('run-*')))}"
        root.mkdir()
        if config is not None:
            config_path = root / "config" / "psyche_config.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps(config), encoding="utf-8")
        return root

    def open_api(self, root, instance_id="test-instance", **kwargs):
        api = PsycheAgentAPI(run_root=str(root), instance_id=instance_id,
                             auto_load=False, **kwargs)
        self.addCleanup(self.close_api, api)
        return api

    @staticmethod
    def close_api(api):
        api.close()

    def test_api_run_root_binds_resources_and_supports_local_io(self):
        root = self.make_root({"llm": {"run_mode": "disabled"}})
        api = self.open_api(root, instance_id="assembly-test")
        orch = api.orchestrator
        manifest_path = root / "logs" / "resource-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        expected = {
            "db": root / "db" / "psyche_history.db",
            "state": root / "state" / "psyche_state.json",
            "matrix": root / "matrix" / "hebbian_w.npy",
            "config": root / "config" / "psyche_config.json",
            "workspace": root / "workspace",
            "skills": root / "skills",
            "outbound": root / "outbound",
        }
        actual = {key: Path(value).resolve() for key, value in manifest["actual_bindings"].items()}
        self.assertEqual(actual, {key: value.resolve() for key, value in expected.items()})
        self.assertEqual(manifest["instance_id"], "assembly-test")
        self.assertEqual(Path(orch.db.db_path).resolve(), expected["db"].resolve())

        write = orch.tools.execute("write_file", {"path": "roundtrip.txt", "content": "isolated"},
                                   action_id="assembly-write")
        self.assertTrue(write["success"], write)
        read = orch.tools.execute("read_file", {"path": "roundtrip.txt"}, action_id="assembly-read")
        self.assertTrue(read["success"], read)
        self.assertEqual(read["result"]["content"], "isolated")
        self.assertTrue((expected["workspace"] / "roundtrip.txt").is_file())

        # save_state persists JSON state; the matrix engine persists its bound
        # matrix path through its explicit serializer.
        orch.save_state()
        orch.id_engine.save_matrix()
        self.assertTrue(expected["state"].is_file())
        self.assertTrue(expected["matrix"].is_file())
        self.assertEqual(Path(orch.state_file).resolve(), expected["state"].resolve())
        self.assertEqual(Path(orch.id_engine.matrix_path).resolve(), expected["matrix"].resolve())

        # The isolated assembler supplies a fresh, empty registry.
        self.assertIsNone(orch.device_registry.get_device("qq"))
        self.assertEqual(orch.device_registry.list_devices(), [])

    def test_runtime_resources_resolve_to_run_children(self):
        root = self.make_root()
        resources = RuntimeResources.resolve(root, instance_id="resolve-only")
        self.assertEqual(resources.instance_id, "resolve-only")
        self.assertFalse(resources.allow_shell)
        for path in resources.paths.values():
            self.assertNotEqual(path, root.resolve())
            self.assertTrue(path.is_relative_to(root.resolve()), path)

    def test_saved_config_preserves_budgets_and_omits_credentials(self):
        root = self.make_root({'llm': {'run_mode': 'disabled'},
                               'dynamics': {'final_response_budget_sec': 27}})
        api = self.open_api(root)
        api.llm_config.openai_api_key = 'fixture-do-not-save'
        api.dyn_params.foreground_action_budget_sec = 81
        api.save_config()
        saved = json.loads((root / 'config' / 'psyche_config.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['dynamics']['final_response_budget_sec'], 27)
        self.assertEqual(saved['dynamics']['foreground_action_budget_sec'], 81)
        self.assertNotIn('openai_api_key', saved['llm'])
        self.assertNotIn('gemini_api_key', saved['llm'])
        self.close_api(api)
        reopened = self.open_api(root, instance_id='saved-budget-reopen')
        self.assertEqual(reopened.dyn_params.final_response_budget_sec, 27)
        self.assertEqual(reopened.dyn_params.foreground_action_budget_sec, 81)

    def test_missing_config_fails_before_database_creation(self):
        root = self.make_root()
        with self.assertRaises((FileNotFoundError, OSError)):
            assemble_isolated_api(root, instance_id="missing-config", auto_load=False)
        self.assertFalse((root / "db" / "psyche_history.db").exists())
        self.assertFalse((root / "db").exists())

    def test_missing_llm_run_mode_fails_before_database_creation(self):
        root = self.make_root({"llm": {}})
        with self.assertRaisesRegex(ValueError, "llm.run_mode"):
            assemble_isolated_api(root, instance_id="missing-mode", auto_load=False)
        self.assertFalse((root / "db" / "psyche_history.db").exists())
        self.assertFalse((root / "db").exists())

    def test_external_temporary_resource_path_is_rejected_without_creation(self):
        root = self.make_root()
        outside = self.base / "simulated-production" / "database.sqlite"
        with self.assertRaises(PermissionError):
            RuntimeResources.resolve(root, instance_id="escape", resource_paths={"db": str(outside)})
        self.assertFalse(outside.parent.exists())

    def test_shell_is_disabled_by_default_and_execution_is_blocked(self):
        root = self.make_root({"llm": {"run_mode": "disabled"}})
        api = self.open_api(root)
        policy = api.orchestrator.tools.execution_policy
        self.assertFalse(policy.allow_shell)
        result = api.orchestrator.tools.execute(
            "execute_command", {"cmd": "echo SHOULD_NOT_RUN"}, action_id="shell-default-denied")
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["result"]["rejection_code"], "SCOPE_DENIED")

    def test_shell_can_only_be_enabled_explicitly_in_resource_contract(self):
        root = self.make_root()
        resources = RuntimeResources.resolve(root, instance_id="explicit-shell", allow_shell=True)
        self.assertTrue(resources.allow_shell)


if __name__ == "__main__":
    unittest.main()
