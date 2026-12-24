"""Lexicon learning and persistence stay inside an isolated runtime root."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from config import LLMConfig, RunMode
from models.embeddings import OpenAIEmbeddingProvider, get_embedding_provider
from psyche.runtime_assembly import assemble_isolated_api
from psyche_acceptance.checker import RESOURCE_ENV
from psyche_acceptance.resource_audit import ManagedResourceAudit


PRODUCTION_LEXICON = Path(__file__).resolve().parents[1] / "psyche" / "distributional_lexicon.json"


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class IsolatedLexiconTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ)
        self.env.start()
        self.addCleanup(self.env.stop)
        for name in RESOURCE_ENV:
            os.environ.pop(name, None)
        self.temp = tempfile.TemporaryDirectory(prefix="psyche-isolated-lexicon-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def make_api(self, name="run"):
        root = self.base / name
        root.mkdir()
        config = root / "config" / "psyche_config.json"
        config.parent.mkdir()
        config.write_text(json.dumps({"llm": {"run_mode": "disabled"}}), encoding="utf-8")
        api = assemble_isolated_api(root, instance_id=f"lexicon-{name}", auto_load=False)
        return root, api

    def test_isolated_learning_and_close_have_no_outside_writes(self):
        prod_before = file_sha256(PRODUCTION_LEXICON)
        root = self.base / "managed-run"
        root.mkdir()
        config = root / "config" / "psyche_config.json"
        config.parent.mkdir()
        config.write_text(json.dumps({"llm": {"run_mode": "disabled"}}), encoding="utf-8")
        audit = ManagedResourceAudit(root, protected_paths=(PRODUCTION_LEXICON,))

        with audit.capture():
            api = assemble_isolated_api(root, instance_id="lexicon-audit", auto_load=False)
            embedder = api.orchestrator.embedder
            local = getattr(embedder, "fallback", embedder)
            expected = root / "state" / "distributional_lexicon.json"
            self.assertEqual(Path(local.lexicon.lexicon_path).resolve(), expected.resolve())

            local.observe_and_learn("澄光让我感到温暖", valence_hint=0.8)
            local.lexicon.save()
            self.assertIn("澄光", local.lexicon.vocab)
            self.assertTrue(expected.is_file())
            manifest = json.loads((root / "logs" / "resource-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(
                Path(manifest["auxiliary_resources"]["distributional_lexicon"]).resolve(),
                expected.resolve(),
            )
            api.close()

        writes = [event for event in audit.events if event.get("write")]
        outside_writes = [event for event in writes if not event.get("inside_run_root")]
        self.assertEqual(outside_writes, [])
        self.assertEqual([event for event in audit.events if event.get("violation")], [])
        self.assertTrue(writes, "audit should observe isolated runtime writes")
        self.assertEqual(file_sha256(PRODUCTION_LEXICON), prod_before)

    def _assert_lexicon_link_escape_rejected(self, link_kind):
        root, api = self.make_api(f"{link_kind}-escape")
        outside = self.base / f"outside-{link_kind}.json"
        outside.write_text('{"sentinel":"unchanged"}', encoding="utf-8")
        outside_before = file_sha256(outside)
        local = api.orchestrator.embedder
        lexicon_path = Path(local.lexicon.lexicon_path)
        link = lexicon_path if link_kind == "target" else Path(str(lexicon_path) + ".tmp")
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError) as exc:
            api.close()
            self.skipTest(f"this platform cannot create the required symlink: {exc}")
        try:
            with self.assertRaises(PermissionError):
                local.observe_and_learn("澄光让我感到温暖", valence_hint=0.8)
            self.assertEqual(file_sha256(outside), outside_before)
        finally:
            api.close()

    def test_symlinked_lexicon_target_cannot_escape_state_root(self):
        self._assert_lexicon_link_escape_rejected("target")

    def test_symlinked_lexicon_temporary_file_cannot_escape_state_root(self):
        self._assert_lexicon_link_escape_rejected("tmp")

    def test_remote_embedding_fallback_uses_explicit_lexicon_without_network(self):
        lexicon_path = self.base / "explicit-fallback" / "distributional_lexicon.json"
        config = LLMConfig(run_mode=RunMode.OPENAI, openai_api_key="fixture-key")
        with patch.dict(os.environ, {"USE_REMOTE_EMBEDDING": "1"}), \
             patch("urllib.request.urlopen", side_effect=OSError("fixture blocks network")) as urlopen:
            provider = get_embedding_provider(config, dim=64, lexicon_path=str(lexicon_path))
            self.assertIsInstance(provider, OpenAIEmbeddingProvider)
            self.assertEqual(Path(provider.fallback.lexicon.lexicon_path), lexicon_path)
            vector = provider.embed_text("澄光温暖")
            self.assertEqual(vector.shape[0], 64)
            provider.fallback.observe_and_learn("澄光让我感到温暖", valence_hint=0.8)
            # The provider request is intercepted by the fixture; no network
            # request leaves the process, and the local fallback is exercised.
            urlopen.assert_called_once()
        self.assertTrue(lexicon_path.is_file())


if __name__ == "__main__":
    unittest.main()
