"""Regression checks for truthful QQ receipts and persisted outreach cooldown."""
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from config import LLMConfig

from devices.contracts import DeviceActionRequest, DeviceActionStatus
from devices.qq.device import QQDevice, QQDeviceConfig
from models.schemas import ContactRecord, ExpressionIntent
from psyche.channel_adapters import RelationEngine
from psyche.continuous_runtime import ContinuousRuntime
from psyche.external_gateway import ExternalGatewayService, _message_status
from psyche.persistence import PsycheDatabase
from psyche.ego_agent import EgoAgent


class GatewayHandler(BaseHTTPRequestHandler):
    response = {"status": "ok", "retcode": 0, "data": {"message_id": 12345}}
    calls = []

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.calls.append((self.path, payload))
        body = json.dumps(self.response).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class RealQQReceiptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = PsycheDatabase(str(Path(self.tmp.name)/'test.db'))

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def request(self, action_id='test'):
        return DeviceActionRequest(action_id=action_id, action_type='proactive_send', target='123456', params={'content':'真实回执测试'})

    def live_call(self, response):
        GatewayHandler.response = response
        GatewayHandler.calls = []
        server = ThreadingHTTPServer(('127.0.0.1',0), GatewayHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            device = QQDevice(QQDeviceConfig(is_mock=False, onebot_http_url=f'http://127.0.0.1:{server.server_port}'))
            receipt = device.execute_action(self.request())
            self.assertEqual(GatewayHandler.calls, [('/send_private_msg', {'user_id':123456,'message':'真实回执测试'})])
            return receipt
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_gateway_message_id_means_accepted(self):
        receipt = self.live_call({'status':'ok','retcode':0,'data':{'message_id':12345}})
        self.assertEqual(receipt.status, DeviceActionStatus.ACCEPTED)
        self.assertEqual(receipt.platform_id,'12345')
        self.assertFalse(receipt.data['is_mock'])
        self.assertEqual(_message_status(receipt),'accepted')

    def test_model_timeout_can_fit_real_reasoning_latency(self):
        captured=[]
        def provider(context, params):
            captured.append(params['timeout'])
            return ('{}',1,1)
        EgoAgent._try_model(provider,'test',{'request_timeout_sec':45,'generation_deadline':time.monotonic()+60})
        self.assertGreater(captured[0],12)
        self.assertLessEqual(captured[0],45)
        captured.clear()
        EgoAgent._try_model(provider,'test',{'request_timeout_sec':45,'generation_deadline':time.monotonic()+5})
        self.assertLessEqual(captured[0],5)

    def test_deepseek_respects_explicit_thinking_switch(self):
        import io
        config=LLMConfig(ego_model='deepseek-v4-pro')
        for enabled,expected in [(False,'disabled'),(True,'enabled')]:
            config.enable_thinking=enabled
            response=io.BytesIO(json.dumps({'choices':[{'message':{'content':'OK'}}]}).encode())
            with patch('urllib.request.urlopen',return_value=response) as send:
                EgoAgent(config)._generate_openai('test',{'strict':True})
                payload=json.loads(send.call_args.args[0].data)
                self.assertEqual(payload['thinking']['type'],expected)
                if not enabled:self.assertEqual(payload['reasoning_effort'],'none')
                else:self.assertNotIn('reasoning_effort',payload)

    def test_missing_message_id_is_unknown(self):
        receipt = self.live_call({'status':'ok','retcode':0,'data':{}})
        self.assertEqual(receipt.status, DeviceActionStatus.UNKNOWN)
        self.assertIsNone(receipt.platform_id)
        self.assertEqual(_message_status(receipt),'unknown')

    def test_nonzero_retcode_is_failure(self):
        receipt = self.live_call({'status':'ok','retcode':1,'data':{'message_id':123}})
        self.assertEqual(receipt.status, DeviceActionStatus.FAILED)

    def test_live_configuration_cannot_fall_back_to_mock(self):
        device = QQDevice(QQDeviceConfig(is_mock=False))
        receipt = device.execute_action(self.request())
        self.assertEqual(receipt.status,DeviceActionStatus.FAILED)
        self.assertEqual(device.get_outbox_history(),[])

    def test_mock_receipt_is_distinguished(self):
        receipt = QQDevice().execute_action(self.request())
        self.assertEqual(_message_status(receipt),'simulated')

    def test_metadata_survives_database_reopen(self):
        self.db.save_expression_intent(ExpressionIntent(intent_id='i',cycle_id='c',metadata={'attempt_id':'att','context_tag':'idle'}))
        path=self.db.db_path
        self.db.close()
        self.db=PsycheDatabase(path)
        expected={'attempt_id':'att','context_tag':'idle'}
        self.assertEqual(self.db.get_expression_intent('i').metadata,expected)
        self.assertEqual(self.db.list_pending_expression_intents()[0].metadata,expected)

    def test_existing_database_migrates_metadata_column(self):
        path=self.db.db_path
        self.db.save_expression_intent(ExpressionIntent(intent_id='old',cycle_id='old'))
        self.db.close()
        with sqlite3.connect(path) as conn:
            conn.execute('ALTER TABLE expression_intents DROP COLUMN metadata_json')
        self.db=PsycheDatabase(path)
        self.assertEqual(self.db.get_expression_intent('old').metadata,{})

    def test_queued_and_failed_attempts_do_not_repeat_each_tick(self):
        self.db.save_contact(ContactRecord(contact_id='123456',allowed_channels=['qq'],quiet_hours=[],cooldown_interval=100))
        engine=RelationEngine(self.db)
        now=time.time()
        first=engine.evaluate_outreach(connection_drive=.85,current_ts=now,send_immediately=False)
        self.assertEqual(first['action'],'outreach_intent_created')
        next_result=engine.evaluate_outreach(connection_drive=.85,current_ts=now+.5,send_immediately=False)
        self.assertEqual(next_result['action'],'internal_rumination')
        self.db.update_outreach_attempt(first['attempt_id'],'failed','offline')
        self.assertEqual(engine.evaluate_outreach(connection_drive=.85,current_ts=now+1,send_immediately=False)['action'],'internal_rumination')
        self.assertEqual(len(self.db.list_pending_expression_intents()),1)

    def test_runtime_preserves_receipt_and_updates_cooldown(self):
        now=time.time()
        self.db.save_contact(ContactRecord(contact_id='123456',allowed_channels=['qq'],quiet_hours=[]))
        engine=RelationEngine(self.db)
        result=engine.evaluate_outreach(connection_drive=.85,current_ts=now,send_immediately=False)
        receipt=SimpleNamespace(model_dump=lambda:{'status':'accepted','platform_id':'12345','data':{'is_mock':False}})
        gateway=SimpleNamespace(send_direct_message=lambda **kw:receipt)
        runtime=ContinuousRuntime(SimpleNamespace(db=self.db,external_gateway=gateway,device_registry=None,relation_engine=engine))
        self.assertEqual(runtime._dispatch_pending_expression_intents(now+.5),1)
        self.assertEqual(self.db.get_expression_intent(result['intent_id']).status,'accepted')
        self.assertEqual(self.db.list_outreach_attempts()[0].status,'accepted')
        self.assertEqual(self.db.get_contact('123456').last_contacted_at,now+.5)
        self.assertEqual(runtime._dispatch_pending_expression_intents(now+1),0)


if __name__=='__main__':
    unittest.main()
