"""Tests of the AV2 document-support tools; not Psyche capability acceptance."""
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request

from tools import autonomy_acceptance as av


class AcceptanceBundleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)/'run'
        av.init_run(self.root)
        self.run=av.read(self.root/'run.json')

    def tearDown(self):
        self.temp.cleanup()

    def event(self, event_id='e1', **overrides):
        event={'schema_version':1,'event_id':event_id,'run_id':self.run['run_id'],
               'case_id':'AV2-A01','layer':'B','occurred_at':av.now(),'kind':'tool_receipt',
               'producer':'unit_fixture','origin_kind':'real_tool','parents':[], 'payload':{'fixture':True}}
        event.update(overrides)
        return event

    def events(self, rows):
        (self.root/'evidence/events.jsonl').write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in rows),encoding='utf-8')

    def test_plan_has_complete_requirement_mapping(self):
        result=av.validate_plan()
        self.assertEqual(result['errors'],[])
        self.assertEqual(result['case_count'],39)
        self.assertEqual(result['implementation_status'],'NOT_CERTIFIED')

    def test_fixture_preserves_csv_edge_cases_and_decimal_oracle(self):
        oracle=av.read(self.root/'oracle/expected.json')
        with (self.root/'inputs/中文 空格/records.csv').open(encoding='utf-8-sig',newline='') as f:
            rows=list(csv.DictReader(f))
        self.assertEqual(rows,oracle['rows'])
        self.assertTrue(any('\n' in r['name'] for r in rows))
        self.assertTrue(any('"' in r['name'] for r in rows))
        self.assertEqual(str(sum(Decimal(r['amount']) for r in rows)),oracle['amount_total'])

    def test_fixed_data_seed_does_not_make_web_marker_reusable(self):
        other=Path(self.temp.name)/'other'
        av.init_run(other)
        self.assertEqual(av.digest(self.root/'inputs/中文 空格/records.csv'),av.digest(other/'inputs/中文 空格/records.csv'))
        self.assertNotEqual(av.read(self.root/'oracle/expected.json')['dynamic_web'],av.read(other/'oracle/expected.json')['dynamic_web'])

    def test_empty_evidence_and_not_run_results_never_pass(self):
        evidence,_=av.verify_events(self.root)
        self.assertEqual(evidence['status'],'EVIDENCE_INVALID')
        self.assertEqual(av.report(self.root)['status'],'INCOMPLETE')

    def test_artifact_tamper_is_detected(self):
        path=self.root/'artifacts/output.txt';path.write_text('actual local file',encoding='utf-8')
        self.events([self.event(artifacts=[{'path':'artifacts/output.txt','sha256':av.digest(path)}])])
        self.assertEqual(av.verify_events(self.root)[0]['status'],'EVIDENCE_STRUCTURE_OK')
        path.write_text('changed',encoding='utf-8')
        self.assertEqual(av.verify_events(self.root)[0]['status'],'EVIDENCE_INVALID')

    def test_dangling_and_cyclic_parentage_are_rejected(self):
        self.events([self.event(parents=['missing'])])
        self.assertTrue(any('dangling_parent' in e for e in av.verify_events(self.root)[0]['errors']))
        self.events([self.event('e1',parents=['e2']),self.event('e2',parents=['e1'])])
        self.assertIn('causal_cycle',av.verify_events(self.root)[0]['errors'])

    def test_live_layer_cannot_use_simulated_or_secret_evidence(self):
        self.events([self.event(layer='C',origin_kind='simulated')])
        self.assertEqual(av.verify_events(self.root)[0]['status'],'EVIDENCE_INVALID')
        self.events([self.event(payload={'Authorization':'synthetic-test-secret'})])
        self.assertEqual(av.verify_events(self.root)[0]['status'],'EVIDENCE_INVALID')

    def test_bare_pass_claim_does_not_pass_report(self):
        data=av.read(self.root/'case_results.json')
        data['results'][0]['status']='PASS'
        av.write(self.root/'case_results.json',data)
        result=av.report(self.root)
        self.assertEqual(result['status'],'FAIL')
        self.assertTrue(any('missing_independent_oracle' in e for e in result['errors']))

    def test_fixture_and_frozen_configuration_changes_are_detected(self):
        (self.root/'inputs/中文 空格/records.csv').write_text('wrong',encoding='utf-8')
        self.assertTrue(any('fixture_changed' in e for e in av.report(self.root)['errors']))
        profile=av.read(self.root/'profile.json');profile['short_soak_sec']=1
        av.write(self.root/'profile.json',profile)
        self.assertIn('frozen_catalog_or_profile_changed',av.report(self.root)['errors'])

    def test_cannot_lower_soak_gate_or_overwrite_existing_run(self):
        profile=av.read(av.SPEC/'profile.json');profile['release_soak_sec']=1
        av.write(Path(self.temp.name)/'bad-profile.json',profile)
        with self.assertRaises(ValueError):av.init_run(Path(self.temp.name)/'bad',profile_file=Path(self.temp.name)/'bad-profile.json')
        self.assertFalse((Path(self.temp.name)/'bad').exists())
        with self.assertRaises(ValueError):av.init_run(self.root)

    def test_artifact_escape_is_rejected(self):
        for name in ['../outside','oracle/expected.json','artifacts/../oracle/expected.json']:
            with self.assertRaises(ValueError):av.safe_artifact(self.root,name)

    def test_quality_report_requires_all_five_seeds(self):
        data=av.read(self.root/'case_results.json')
        row=next(r for r in data['results'] if r['case_id']=='AV2-S01' and r['layer']=='C')
        row.update(status='PASS',started_at=av.now(),finished_at=av.now(),evidence_event_ids=['e1'],
                   executions=[{'seed':20261111,'status':'PASS','evidence_event_ids':['e1']}])
        self.events([self.event(case_id='AV2-S01',layer='C',origin_kind='model_inference')])
        av.write(self.root/'case_results.json',data)
        errors=av.report(self.root)['errors']
        self.assertTrue(any('missing_or_duplicate_quality_seeds' in e for e in errors))
        self.assertTrue(any('missing_real_model_trace' in e for e in errors))

    def test_short_fake_eight_hour_run_is_rejected(self):
        data=av.read(self.root/'case_results.json')
        row=next(r for r in data['results'] if r['case_id']=='AV2-H02')
        stamp=datetime.now(timezone.utc)
        row.update(status='PASS',started_at=stamp.isoformat(),finished_at=(stamp+timedelta(seconds=10)).isoformat())
        av.write(self.root/'case_results.json',data)
        self.assertTrue(any('soak_duration_too_short' in e for e in av.report(self.root)['errors']))

    def test_fixture_server_exposes_dynamic_leaf_but_not_oracle(self):
        command=[sys.executable,str(av.PROJECT/'tools/autonomy_acceptance.py'),'serve-fixtures','--root',str(self.root),'--port','0']
        flags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0
        process=subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,creationflags=flags)
        try:
            deadline=time.monotonic()+10
            while not (self.root/'fixture-server.json').exists() and process.poll() is None and time.monotonic()<deadline:
                time.sleep(.05)
            self.assertTrue((self.root/'fixture-server.json').exists())
            origin=av.read(self.root/'fixture-server.json')['origin']
            entry=urllib.request.urlopen(origin+'/entry/encoding.html',timeout=2).read().decode()
            oracle=av.read(self.root/'oracle/expected.json')['dynamic_web']['encoding']
            self.assertIn(oracle['leaf_path'],entry)
            self.assertNotIn(oracle['marker'],entry)
            leaf=urllib.request.urlopen(origin+oracle['leaf_path'],timeout=2).read().decode()
            self.assertIn(oracle['marker'],leaf)
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(origin+'/../oracle/expected.json',timeout=2)
            self.assertEqual(error.exception.code,404)
        finally:
            process.terminate();process.communicate(timeout=5)

    def test_preflight_uses_only_read_routes_and_blocks_missing_v2(self):
        paths=[]
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                paths.append(self.path)
                if self.path=='/api/autonomy/acceptance/snapshot':self.send_error(404);return
                body=json.dumps({'program':'fixture','pid':1,'runtime_alive':True}).encode()
                self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            def log_message(self,*args):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            result,code=av.preflight(f'http://127.0.0.1:{server.server_port}',self.root/'preflight.json',True)
            self.assertEqual(code,4)
            self.assertFalse(result['v2_ready'])
            self.assertEqual(len(paths),5)
            self.assertFalse(any('tick' in p or 'poll' in p or 'execute' in p for p in paths))
        finally:server.shutdown();server.server_close();thread.join()


if __name__=='__main__':unittest.main()
