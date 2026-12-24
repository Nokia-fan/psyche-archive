"""Connectivity probes must use the actual configuration schema and client ID."""
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from api import PsycheAgentAPI
from config import LLMConfig, RunMode


class ConnectionProbeTests(unittest.TestCase):
    def test_current_config_schema_reaches_provider_without_key_disclosure(self):
        config = LLMConfig(run_mode=RunMode.OPENAI, openai_api_key='fixture-secret',
                           openai_base_url='https://example.invalid/v1', ego_model='fixture-model')
        api = SimpleNamespace(orchestrator=SimpleNamespace(llm_config=config))
        class Response(io.BytesIO):
            status = 200
        with patch('urllib.request.urlopen', return_value=Response(b'{}')) as send:
            result = PsycheAgentAPI.test_llm_connection(api, {})
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, 'https://example.invalid/v1/models')
        self.assertEqual(request.get_header('User-agent'), 'Psyche/1.0')
        self.assertEqual(request.get_header('Authorization'), 'Bearer fixture-secret')
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['model'], 'fixture-model')
        self.assertNotIn('fixture-secret', json.dumps(result))


if __name__ == '__main__':
    unittest.main()
