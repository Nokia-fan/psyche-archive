import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class ActivationTests(unittest.TestCase):
    def test_preview_then_apply_only_changes_selected_fields_and_retains_backup(self):
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix='kernel-activation-') as temporary:
            folder=Path(temporary);config=folder/'config.json'
            original={'llm':{'openai_api_key':'fixture-secret','remote_calls_enabled':False},'other':{'keep':17}}
            config.write_text(json.dumps(original),encoding='utf-8')
            command=[sys.executable,'-X','utf8',str(root/'tools/activate_local_kernel.py'),'--config',str(config),'--backup-root',str(folder/'backups')]
            preview=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',check=True)
            self.assertNotIn('fixture-secret',preview.stdout)
            self.assertEqual(json.loads(config.read_text()),original)
            applied=subprocess.run(command+['--apply','--enable-remote'],capture_output=True,text=True,encoding='utf-8',check=True)
            report=json.loads(applied.stdout);updated=json.loads(config.read_text())
            self.assertTrue(report['applied']);self.assertFalse(report['services_started'])
            self.assertEqual(json.loads(Path(report['backup']).read_text()),original)
            self.assertTrue(updated['dynamics']['enable_local_cognitive_kernel'])
            self.assertTrue(updated['llm']['remote_calls_enabled']);self.assertEqual(updated['other'],{'keep':17})
            self.assertEqual(updated['llm']['openai_api_key'],'fixture-secret');self.assertNotIn('fixture-secret',applied.stdout)


if __name__=='__main__':unittest.main()
