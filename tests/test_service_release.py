import json
from pathlib import Path
import tempfile
import unittest
from psyche.service_release import stage,activate,launcher
from psyche.source_version import source_fingerprint


class ServiceReleaseTests(unittest.TestCase):
    def test_recovery_uses_released_source_while_development_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for name in ('api.py','server.py','orchestrator.py','config.py','run_snowluma_qq.py','cli.py'):
                (root/name).write_text('# released\n',encoding='utf-8')
            (root/'psyche').mkdir();(root/'psyche/kernel.py').write_text('value=1\n',encoding='utf-8')
            (root/'psyche_live_config.json').write_text('{"secret":"fixture"}',encoding='utf-8')
            (root/'psyche/psyche_history.db').write_bytes(b'actual-data')
            release=stage(root);activate(root,release)
            (root/'psyche/kernel.py').write_text('value=2\n',encoding='utf-8')
            frozen=Path(release['source_root'])
            self.assertEqual(Path(launcher(root)),frozen/'run_snowluma_qq.py')
            self.assertEqual(source_fingerprint(frozen),release['fingerprint'])
            self.assertNotEqual(source_fingerprint(root),release['fingerprint'])
            self.assertFalse((frozen/'psyche_live_config.json').exists())
            self.assertFalse((frozen/'psyche/psyche_history.db').exists())
            self.assertEqual((root/'psyche/psyche_history.db').read_bytes(),b'actual-data')
