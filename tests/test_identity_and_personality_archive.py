import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import PsycheAgentAPI
from config import DynamicHyperparams, LLMConfig, RunMode
from models.schemas import DEFAULT_SELF_CONCEPT, LEGACY_DEFAULT_SELF_CONCEPT, PersonalityCard
from orchestrator import Orchestrator


class TestIdentityAndPersonalityArchive(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def open_api(self, *, auto_load=False):
        with patch("psyche.heartbeat_daemon.HeartbeatDaemon.start"):
            orchestrator = Orchestrator(
                dyn_params=DynamicHyperparams(enable_deliberation_worker=False),
                llm_config=LLMConfig(run_mode=RunMode.DISABLED, openai_api_key="secret-test-key"),
                state_file=str(self.root / "state.json"),
                db_file=str(self.root / "memory.db"),
                matrix_file=str(self.root / "drives.npy"),
                auto_load=auto_load,
            )
        return PsycheAgentAPI(config_path=self.root / "settings.json", orchestrator=orchestrator)

    def test_restore_survives_restart_and_keeps_current_card_and_draft(self):
        api = self.open_api()
        first = api.archive_personality("版本一", {"identity_definition": "独立版本", "emotional_style": "平实"})
        api.update_prompts({"identity_definition": "生效版本", "emotional_style": "沉稳"})
        second = api.archive_personality("版本二")
        self.assertNotEqual(first["id"], second["id"])

        api = self.open_api(auto_load=True)
        self.assertEqual(api.get_prompts()["identity_definition"], "生效版本")
        self.assertEqual(len(api.list_personality_archives()), 2)
        api.restore_personality(first["id"], {"identity_definition": "未保存草稿", "emotional_style": ""})
        api = self.open_api(auto_load=True)
        self.assertEqual(api.get_prompts()["identity_definition"], "独立版本")
        self.assertEqual(api.get_prompts()["emotional_style"], "平实")
        names = {item["name"]: item["id"] for item in api.list_personality_archives()}
        self.assertIn("读取前备份", names)
        self.assertEqual(api.restore_personality(names["读取前的编辑草稿"])["identity_definition"], "未保存草稿")

    def test_failed_archive_and_restore_preserve_state(self):
        api = self.open_api()
        old = api.archive_personality("默认")
        api.update_prompts({"identity_definition": "当前版本"})
        with patch("api.os.replace", side_effect=OSError("磁盘不可写")):
            with self.assertRaises(OSError):
                api.archive_personality("故障")
        self.assertEqual(api.list_personality_archives(), [old])
        with patch.object(api.orchestrator, "save_state", side_effect=OSError("磁盘不可写")):
            with self.assertRaises(OSError):
                api.restore_personality(old["id"])
        with self.assertRaises(KeyError):
            api.restore_personality("../state.json")
        self.assertEqual(api.get_prompts()["identity_definition"], "当前版本")
        self.assertEqual(self.open_api(auto_load=True).get_prompts()["identity_definition"], "当前版本")

    def test_runtime_identity_is_live_and_does_not_export_credentials(self):
        api = self.open_api()
        orch = api.orchestrator
        orch.tools.config.allow_command = False
        local = orch.inspect_identity(local_paths=True)
        task = orch.deliberation_engine.start_deliberation("runtime_identity")
        self.assertTrue(orch.deliberation_engine.step_deliberation_turn(task.task_id)["success"])
        saved_task = orch.db.get_deliberation_task(task.task_id)
        inspection = next(item for item in saved_task.audit_reasons if item.get("action") == "inspect")
        internal = inspection["result"]["content"]
        self.assertEqual(local["locations"]["configuration"], str(self.root / "settings.json"))
        self.assertEqual(local["locations"]["event_and_memory_database"], str(self.root / "memory.db"))
        self.assertEqual(internal["locations"]["event_and_memory_database"], "memory.db")
        self.assertNotIn("secret-test-key", json.dumps(local))
        self.assertEqual(internal["model_mode"], "disabled")
        command = next(tool for tool in internal["tools"] if tool["name"] == "execute_command")
        self.assertFalse(command["enabled"])

    def test_disabled_normal_entry_keeps_learning_without_model_or_mock_actions(self):
        api = self.open_api()
        orch = api.orchestrator
        with (
            patch.object(orch.ego, "_generate_openai", side_effect=AssertionError("远程生成")),
            patch.object(orch.ego, "_generate_gemini", side_effect=AssertionError("远程生成")),
            patch.object(orch.ego, "_generate_procedural_mock", side_effect=AssertionError("Mock 生成")),
            patch.object(orch.tools, "execute", side_effect=AssertionError("意外工具调用")),
        ):
            orch.step("咔沐颉：是指明知且故意伤害，误伤不算。")
            response = orch.step("/cmd echo should-not-run")
        self.assertIsNotNone(orch.db.get_concept_by_name("咔沐颉"))
        self.assertIsNone(response.tool_call)
        self.assertEqual(orch.total_tokens_used, 0)
        self.assertEqual({call.status for call in orch.db.get_model_calls()}, {"disabled"})

    def test_only_the_old_builtin_identity_is_migrated(self):
        self.assertEqual(PersonalityCard(self_concept=LEGACY_DEFAULT_SELF_CONCEPT).self_concept, DEFAULT_SELF_CONCEPT)
        self.assertEqual(PersonalityCard(self_concept="旧档自定义").self_concept, "旧档自定义")

    def test_disabling_model_replaces_all_embedding_provider_references(self):
        api = self.open_api()
        orch = api.orchestrator
        orch.llm_config.run_mode = RunMode.OPENAI
        old_provider = orch.embedder
        api.update_config({"llm": {"run_mode": "disabled"}})
        self.assertIsNot(orch.embedder, old_provider)
        self.assertIs(orch.embedder, orch.sensory_adapter.embedder)
        self.assertIs(orch.embedder, orch.superego.embedding_provider)
        self.assertIs(orch.embedder, orch.superego_synth.embedder)
        self.assertIs(orch.embedder, orch.adaptive_engine.embedder)
