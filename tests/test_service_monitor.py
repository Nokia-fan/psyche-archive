import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from psyche.service_monitor import probe_services,recover_services


class ServiceMonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        (self.root/'runtime_data').mkdir()
        (self.root/'runtime_data/token.txt').write_text('fixture',encoding='utf-8')
        (self.root/'psyche').mkdir()
        with closing(sqlite3.connect(self.root/'psyche/psyche_history.db')) as conn, conn:
            conn.executescript('''CREATE TABLE model_calls(caller TEXT,status TEXT,timestamp REAL);
              INSERT INTO model_calls VALUES ('deliberation','remote_success',100);
              CREATE TABLE cognitive_sessions(session_id TEXT,resume_at REAL,active_task_id TEXT);
              CREATE TABLE deliberation_tasks(task_id TEXT,status TEXT);''')

    def request(self,url,**kwargs):
        if url.endswith('/status'):
            return {'runtime_alive':True,'pid':123}
        if url.endswith('/snapshot'):
            return {'business':{'ongoing_cognition':{'enabled':True,'worker_alive':True}}}
        if url.endswith('/health'):
            return {'ready':True,'backends':{'browser':{'ready':True}}}
        if url.endswith('/get_status'):
            return {'status':'ok','data':{'online':True}}
        if url.endswith('/get_login_info'):
            return {'data':{'user_id':1000000004}}
        raise AssertionError(url)

    def test_actual_receipt_age_does_not_certify_a_stalled_model(self):
        report=probe_services(self.root,self.request,now=1000)
        self.assertEqual('stalled',report['services']['model']['state'])
        self.assertEqual('degraded',report['state'])

    def test_current_runtime_health_does_not_depend_on_expensive_acceptance_snapshot(self):
        def request(url,**kwargs):
            if url.endswith('/snapshot'):raise AssertionError('Acceptance is not a health probe')
            result=self.request(url,**kwargs)
            if url.endswith('/api/runtime/status'):
                result['ongoing_cognition']={'enabled':True,'worker_alive':True,'last_error':None}
            return result
        report=probe_services(self.root,request,now=100)
        self.assertEqual(report['services']['psyche']['state'],'ok')

    def test_lightweight_health_still_detects_a_dead_cognitive_worker(self):
        def request(url,**kwargs):
            if url.endswith('/snapshot'):raise AssertionError('Acceptance is not a health probe')
            result=self.request(url,**kwargs)
            if url.endswith('/api/runtime/status'):
                result['ongoing_cognition']={'enabled':True,'worker_alive':False,'last_error':None}
            return result
        self.assertEqual(probe_services(self.root,request,now=100)['services']['psyche']['state'],'unhealthy')

    def test_local_progress_without_language_demand_is_not_model_stall(self):
        def request(url,**kwargs):
            result=self.request(url,**kwargs)
            if url.endswith('/api/runtime/status'):
                result['local_kernel']={'enabled':True,'model_required':False,'runnable_needs':2,'last_progress_at':999}
            return result
        report=probe_services(self.root,request,now=1000)
        self.assertEqual(report['services']['model']['state'],'waiting')
        self.assertEqual(report['services']['model']['last_call_at'],100)

    def test_local_pending_language_does_not_hide_an_outage(self):
        def request(url,**kwargs):
            result=self.request(url,**kwargs)
            if url.endswith('/api/runtime/status'):
                result['local_kernel']={'enabled':True,'model_required':True,'pending_inputs':1}
            return result
        report=probe_services(self.root,request,now=1000)
        self.assertEqual(report['services']['model']['state'],'stalled')

    def test_local_kernel_receipt_is_visible_and_monitor_releases_database(self):
        path=self.root/'psyche/psyche_history.db'
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("UPDATE model_calls SET caller='local_symbolization',timestamp=999")
        report=probe_services(self.root,self.request,now=1000)
        self.assertEqual(report['services']['model']['last_call_at'],999)
        self.assertEqual(report['services']['model']['state'],'ok')
        path.rename(path.with_suffix('.closed.db'))

    def test_explicit_paid_pause_is_visible_without_being_reported_as_model_success(self):
        def request(url,**kwargs):
            result=self.request(url,**kwargs)
            if url.endswith('/api/runtime/status'):
                result['model_calls']={'enabled':False,'reason':'user_paused'}
            return result
        report=probe_services(self.root,request,now=1000)
        self.assertEqual(report['services']['model']['state'],'paused')
        self.assertEqual(report['services']['model']['availability']['reason'],'user_paused')
        self.assertEqual(report['services']['model']['last_call_at'],100)

    def test_token_idle_is_waiting_even_with_old_failed_receipts(self):
        def request(url, **kwargs):
            result = self.request(url, **kwargs)
            if url.endswith('/api/runtime/status'):
                result['token_idle'] = {'active': True, 'until_at':2000}
            return result
        report = probe_services(self.root, request, now=1000)
        self.assertEqual(report['services']['model']['state'], 'waiting')
        self.assertEqual(report['state'], 'ok')

    def test_token_idle_does_not_hide_failed_external_processing(self):
        with closing(sqlite3.connect(self.root/'psyche/psyche_history.db')) as conn, conn:
            conn.execute("INSERT INTO model_calls VALUES ('deliberation','remote_failed',999)")
        def request(url, **kwargs):
            result = self.request(url, **kwargs)
            if url.endswith('/api/runtime/status'):
                result['token_idle'] = {'active':True, 'pending_external_stimuli':1}
            return result
        report = probe_services(self.root, request, now=1000)
        self.assertEqual(report['services']['model']['state'], 'recovering')

    def test_deliberate_wait_is_distinguished_from_an_outage(self):
        with closing(sqlite3.connect(self.root/'psyche/psyche_history.db')) as conn, conn:
            conn.execute("INSERT INTO cognitive_sessions VALUES ('s',2000,'t')")
            conn.execute("INSERT INTO deliberation_tasks VALUES ('t','waiting')")
        report=probe_services(self.root,self.request,now=1000)
        self.assertEqual('waiting',report['services']['model']['state'])
        self.assertEqual('ok',report['state'])

    def test_one_broken_link_does_not_hide_other_links(self):
        def request(url,**kwargs):
            if '/v1/health' in url:
                raise TimeoutError()
            return self.request(url,**kwargs)
        report=probe_services(self.root,request,now=101)
        self.assertEqual('unreachable',report['services']['computer']['state'])
        self.assertEqual('ok',report['services']['qq']['state'])

    def test_background_model_failure_is_visible_during_deliberate_wait(self):
        with closing(sqlite3.connect(self.root/'psyche/psyche_history.db')) as conn, conn:
            conn.execute("INSERT INTO cognitive_sessions VALUES ('s',2000,'t')")
            conn.execute("INSERT INTO deliberation_tasks VALUES ('t','waiting')")
            conn.execute("INSERT INTO model_calls VALUES ('legacy_archive','remote_failed',999)")
        report=probe_services(self.root,self.request,now=1000)
        self.assertEqual('recovering',report['services']['model']['state'])

    def test_recovery_recognizes_the_real_relative_launcher(self):
        report={'services':{name:{'state':'unhealthy' if name=='psyche' else 'ok'} for name in ('psyche','computer','qq')}}
        owner={'ProcessId':123,'CommandLine':'python.exe run_snowluma_qq.py --account 1000000004 --contact 1000000008 --run'}
        with patch('psyche.service_monitor.service_owner',return_value=owner),patch('psyche.service_monitor.subprocess.run') as run:
            run.return_value.returncode=0
            result=recover_services(report,self.root)
        self.assertEqual('stopped_unhealthy_owned_process',result[0]['action'])
        self.assertEqual(2,run.call_count)

    def test_short_timeouts_do_not_restart_and_recovery_resets_the_grace(self):
        from psyche.service_monitor import recovery_candidates
        report={'services':{n:{'state':'ok'} for n in ('psyche','computer','qq')}};failures={}
        report['services']['psyche']['state']='unreachable'
        self.assertEqual(recovery_candidates(report,failures,0),[])
        self.assertEqual(recovery_candidates(report,failures,30),[])
        report['services']['psyche']['state']='ok'
        self.assertEqual(recovery_candidates(report,failures,60),[])
        report['services']['psyche']['state']='unreachable'
        self.assertEqual(recovery_candidates(report,failures,70),[])
        self.assertEqual(recovery_candidates(report,failures,249),[])
        self.assertEqual(recovery_candidates(report,failures,250),['psyche'])

    def test_recovery_does_not_kill_another_service_with_one_recent_timeout(self):
        report={'services':{n:{'state':'unreachable' if n!='qq' else 'ok'} for n in ('psyche','computer','qq')}}
        with patch('psyche.service_monitor.service_owner',return_value=None) as owner,patch('psyche.service_monitor.subprocess.run') as run:
            run.return_value.returncode=0
            recover_services(report,self.root,candidates=['psyche'])
        owner.assert_called_once_with(8000)
