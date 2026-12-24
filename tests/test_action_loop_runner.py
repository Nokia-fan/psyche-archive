"""Runner negative checks; these are isolated component tests, never C evidence."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from psyche_acceptance.action_loop import run_action_loop
from psyche_acceptance.checker import RESOURCE_ENV


class ActionLoopRunnerNegatives(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='psyche-runner-negative-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'run'
        self.root.mkdir()
        self.config = self.root / 'config' / 'psyche_config.json'
        self.config.parent.mkdir()
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for key in RESOURCE_ENV:
            os.environ.pop(key, None)

    def configure(self, mode):
        self.config.write_text(json.dumps({'llm': {'run_mode': mode,
            'openai_api_key': 'fixture-key'}, 'dynamics': {'enable_deliberation_worker': False}}), encoding='utf-8')

    def test_disabled_model_cannot_pass_and_produces_no_result(self):
        self.configure('disabled')
        with patch('urllib.request.urlopen', side_effect=AssertionError('no network')):
            result = run_action_loop(self.root, seed=1)
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertFalse(result['executed'])
        self.assertFalse((self.root / 'workspace' / 'result.json').exists())

    def test_model_failure_cannot_pass_or_invent_artifact(self):
        self.configure('openai')
        with patch('psyche.ego_agent.EgoAgent._generate_openai', side_effect=TimeoutError), \
             patch('psyche.meta_judge.MetaJudge.should_trigger', return_value=False), \
             patch('psyche.ego_agent.time.sleep'):
            result = run_action_loop(self.root, seed=2)
        self.assertEqual(result['status'], 'FAIL')
        self.assertFalse((self.root / 'workspace' / 'result.json').exists())
        self.assertFalse(result['independent_check']['independent_result_match'])

    def test_existing_evidence_is_not_overwritten(self):
        self.configure('disabled')
        run_action_loop(self.root, seed=3)
        evidence = self.root / 'logs' / 'dg03-result.json'
        original = evidence.read_bytes()
        with self.assertRaisesRegex(ValueError, 'overwrite'):
            run_action_loop(self.root, seed=4)
        self.assertEqual(evidence.read_bytes(), original)
