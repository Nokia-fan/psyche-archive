"""Bounded CLI tests for isolated SnowLuma launch; no live service or QQ."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import run_snowluma_qq
from psyche_acceptance.checker import RESOURCE_ENV


class _JsonResponse(io.BytesIO):
    pass


class _ClosedPort:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def connect_ex(self, _address):
        return 1


class SnowLumaIsolatedLaunchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="snowluma-isolated-launch-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.run_root = self.base / "isolated-run"
        self.run_root.mkdir()
        self.snowluma = self.base / "snowluma"
        (self.snowluma / "config").mkdir(parents=True)
        self.env_patch = patch.dict(os.environ)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        for name in RESOURCE_ENV:
            os.environ.pop(name, None)

    def write_onebot_fixture(self, account="10001", contact="20002", port=8100):
        config = {
            "networks": {
                "httpServers": [{"enabled": True, "name": "psyche-local",
                                 "host": "127.0.0.1", "port": 9200,
                                 "accessToken": "fixture-listener-token"}],
                "httpClients": [{"enabled": True, "name": "psyche-inbound",
                                 "url": f"http://127.0.0.1:{port}/api/qq/inbound",
                                 "accessToken": "fixture-callback-token"}],
            }
        }
        (self.snowluma / "config" / f"onebot_{account}.json").write_text(
            json.dumps(config), encoding="utf-8")

    def write_isolated_config(self, mode="disabled"):
        config = self.run_root / "config" / "psyche_config.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({"llm": {"run_mode": mode},
                                      "dynamics": {"enable_deliberation_worker": False}}),
                          encoding="utf-8")

    def base_argv(self):
        return ["run_snowluma_qq.py", "--snowluma", str(self.snowluma),
                "--account", "10001", "--contact", "20002", "--port", "8100"]

    def test_missing_instance_id_and_orphan_instance_id_fail_before_settings(self):
        with patch.object(sys, "argv", self.base_argv() + ["--run-root", str(self.run_root)]), \
             patch.object(run_snowluma_qq, "settings", side_effect=AssertionError("settings must not run")) as settings:
            with self.assertRaises(SystemExit):
                run_snowluma_qq.main()
        settings.assert_not_called()

        with patch.object(sys, "argv", self.base_argv() + ["--instance-id", "orphan-instance"]), \
             patch.object(run_snowluma_qq, "settings", side_effect=AssertionError("settings must not run")) as settings:
            with self.assertRaises(SystemExit):
                run_snowluma_qq.main()
        settings.assert_not_called()

    def test_missing_isolated_config_is_rejected_before_settings(self):
        with patch.object(sys, "argv", self.base_argv() + ["--run-root", str(self.run_root),
                                                           "--instance-id", "missing-config"]), \
             patch.object(run_snowluma_qq, "settings", side_effect=AssertionError("settings must not run")) as settings:
            with self.assertRaises(SystemExit):
                run_snowluma_qq.main()
        settings.assert_not_called()
        self.assertFalse((self.run_root / "db").exists())

    def test_run_passes_isolated_factory_paths_and_only_paired_qq_device(self):
        self.write_onebot_fixture()
        self.write_isolated_config()
        import server
        original_api = server.PsycheAgentAPI
        captured = {}

        def fixture_urlopen(request, timeout=None):
            url = request.full_url
            if url.endswith("/get_login_info"):
                body = {"status": "ok", "retcode": 0, "data": {"user_id": "10001"}}
            elif url.endswith("/get_status"):
                body = {"status": "ok", "retcode": 0, "data": {"online": True}}
            else:
                raise AssertionError(f"unexpected fixture URL: {url}")
            return _JsonResponse(json.dumps(body).encode("utf-8"))

        original_read_text = Path.read_text
        hermes_reads = []
        def fixture_read_text(path_obj, *args, **kwargs):
            if str(path_obj).replace("\\", "/").lower() == "g:/hermes/.env":
                hermes_reads.append(str(path_obj))
                return "HERMES_HUANLING_DEEPSEEK_035_KEY=fixture-only-not-a-secret\n"
            return original_read_text(path_obj, *args, **kwargs)

        def fixture_run_server(**kwargs):
            captured.update(kwargs)
            api = server.PsycheAgentAPI(run_root=kwargs["run_root"],
                instance_id=kwargs["instance_id"], allow_shell=kwargs["allow_shell"], auto_load=False)
            try:
                orch = api.orchestrator
                captured["resource_root"] = str(orch.runtime_resources.run_root)
                captured["resource_allow_shell"] = orch.runtime_resources.allow_shell
                captured["execution_allow_shell"] = orch.tools.execution_policy.allow_shell
                captured["device_names"] = [cap.adapter_id for cap in orch.device_registry.list_devices()]
                qq = orch.device_registry.get_device("qq")
                captured["allowed_users"] = list(qq.config.allowed_users)
                captured["bot_account"] = qq.config.bot_qq
                captured["runtime_db"] = str(Path(orch.db.db_path).resolve())
                captured["runtime_state"] = str(Path(orch.state_file).resolve())
                captured["runtime_matrix"] = str(Path(orch.id_engine.matrix_path).resolve())
                with orch.db._get_connection() as conn:
                    binding = conn.execute("SELECT bot_account,sender_id FROM session_bindings WHERE internal_session_id=?",
                                           (orch.heartbeat.session_id,)).fetchone()
                captured["paired_binding"] = dict(binding)
            finally:
                api.close()

        argv = self.base_argv() + ["--run", "--run-root", str(self.run_root),
                                   "--instance-id", "isolated-snowluma", "--allow-shell"]
        try:
            with patch.object(sys, "argv", argv), \
                 patch.object(Path, "read_text", fixture_read_text), \
                 patch("psyche.local_http.urlopen", side_effect=fixture_urlopen) as urlopen, \
                 patch.object(run_snowluma_qq.socket, "socket", return_value=_ClosedPort()), \
                 patch.object(run_snowluma_qq.os, "chdir"), \
                 patch.object(server, "run_server", side_effect=fixture_run_server):
                run_snowluma_qq.main()
                self.assertEqual(urlopen.call_count, 2)
        finally:
            server.PsycheAgentAPI = original_api

        self.assertEqual(len(hermes_reads), 1)
        self.assertEqual(hermes_reads[0].replace("\\", "/").lower(), "g:/hermes/.env")
        self.assertEqual(captured["run_root"], str(self.run_root))
        self.assertEqual(captured["instance_id"], "isolated-snowluma")
        self.assertTrue(captured["allow_shell"])
        self.assertEqual(Path(captured["resource_root"]).resolve(), self.run_root.resolve())
        self.assertTrue(captured["resource_allow_shell"])
        self.assertTrue(captured["execution_allow_shell"])
        self.assertEqual(set(captured["device_names"]), {"qq"})
        self.assertEqual(captured["allowed_users"], ["*"])
        self.assertEqual(captured["bot_account"], "10001")
        self.assertEqual(captured["paired_binding"], {"bot_account": "10001", "sender_id": "20002"})
        self.assertEqual(Path(captured["runtime_db"]).resolve(), (self.run_root / "db" / "psyche_history.db").resolve())
        self.assertEqual(Path(captured["runtime_state"]).resolve(), (self.run_root / "state" / "psyche_state.json").resolve())
        self.assertEqual(Path(captured["runtime_matrix"]).resolve(), (self.run_root / "matrix" / "hebbian_w.npy").resolve())


if __name__ == "__main__":
    unittest.main()
