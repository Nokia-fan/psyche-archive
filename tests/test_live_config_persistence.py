"""Production-path configuration keeps pause across restart without copying env keys."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from api import PsycheAgentAPI
from config import LLMConfig,DynamicHyperparams


class LiveConfigPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.api=PsycheAgentAPI.__new__(PsycheAgentAPI)
        self.api.config_path=str(Path(self.temp.name)/'live.json')
        self.api.orchestrator=SimpleNamespace(runtime_resources=None)
        self.api.llm_config=LLMConfig(remote_calls_enabled=False,openai_api_key='fixture-env-key')
        self.api.dyn_params=DynamicHyperparams(enable_local_cognitive_kernel=True)

    def test_model_pause_and_kernel_survive_production_config_roundtrip(self):
        self.api.save_config()
        llm,dyn=self.api._load_persisted_config()
        self.assertFalse(llm.remote_calls_enabled);self.assertTrue(dyn.enable_local_cognitive_kernel)
        self.api.llm_config.remote_calls_enabled=True;self.api.save_config()
        self.assertTrue(self.api._load_persisted_config()[0].remote_calls_enabled)

    def test_environment_credential_is_not_copied_by_unrelated_update(self):
        self.api.save_config()
        self.assertNotIn('openai_api_key',json.loads(Path(self.api.config_path).read_text())['llm'])

    def test_explicit_file_credential_retains_existing_storage_contract(self):
        Path(self.api.config_path).write_text(json.dumps({'llm':{'openai_api_key':'fixture-prior-key'}}))
        self.api.save_config()
        self.assertEqual(json.loads(Path(self.api.config_path).read_text())['llm']['openai_api_key'],'fixture-env-key')


if __name__=='__main__':unittest.main()
