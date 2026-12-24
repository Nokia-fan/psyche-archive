"""Real HTTP and file effects. Goals/semantics are explicit lab fixtures."""
import copy
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
from tests import test_local_cognitive_kernel as fixture
from tests import test_production_desire as production
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class ImaginationTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.LocalKernelTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.kernel;self.s=self.f.session;self.orch=self.f.orch
        self.orch.ego.config.remote_calls_enabled=False
        model=patch.object(self.orch.ego,'_generate_openai',side_effect=AssertionError('no LLM'))
        model.start();self.addCleanup(model.stop)
        self.requests=[];requests=self.requests
        class Server(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                data=json.dumps({'next':f'http://127.0.0.1:{self.server.server_port}/material'}) if self.path=='/entry' else 'observed material'
                self.send_response(200);self.send_header('Content-Type','text/plain; charset=utf-8');self.end_headers();self.wfile.write(data.encode())
            def log_message(self,*args):pass
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Server)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        state=self.k.state(self.s)
        state['entities']['resource']={'id':'resource','kind':'web','url':f'http://127.0.0.1:{self.server.server_port}/entry'}
        state['needs']=[{'id':'aim','mode':'observe','subject':'resource','predicate':'payload',
            'status':'open','source_id':'explicit-lab-request','quote':'取得这份材料','depends_on':[],
            'last_selected':0,'failures':[]}]
        self.k.save(self.s,state,'explicit_lab_goal',{})

    def register(self):
        self.orch.tools.register_kernel_affordance({'id':'locate','kind':'web','operation':'observe','predicate':'resolved_url',
            'tool':'web_fetch','params':{'url':{'entity':'url'},'allow_loopback':True},'decode':'json','result_field':'next','cost':1.})
        self.orch.tools.register_kernel_affordance({'id':'retrieve','kind':'web','operation':'observe','predicate':'payload',
            'tool':'web_fetch','requires':[{'predicate':'resolved_url','known':True}],
            'params':{'url':{'observation':'resolved_url'},'allow_loopback':True},'result_field':'body','cost':1.})

    def test_construct_unwritten_http_path_and_continue_after_restart(self):
        self.register();state=self.k.state(self.s);need=state['needs'][0];choice=self.k.evaluate(state,need)
        plans=self.k.concerns.imagination.plans(state,need,choice)
        self.assertEqual([s['spec']['id'] for s in plans[0]['steps']],['locate','retrieve'])
        self.assertEqual(self.requests,[]);self.assertEqual(self.k.state(self.s)['observations'],{})
        first=self.k.advance(self.s)
        self.assertEqual(first['choice']['predicate'],'resolved_url')
        self.assertEqual(self.requests,['/entry'])
        state=self.k.state(self.s);self.assertNotIn('resource::payload',state['observations'])
        self.assertIn('instrumental_plan',state['needs'][0])
        self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
        self.k.advance(self.s);self.k.advance(self.s)
        self.assertEqual(self.requests,['/entry','/material'])
        state=self.k.state(self.s)
        self.assertEqual(state['needs'][0]['status'],'satisfied')
        self.assertEqual(state['observations']['resource::payload']['value'],'observed material')
        with self.orch.db._get_connection() as c:self.assertEqual(c.execute('select count(*) from model_calls').fetchone()[0],0)

    def test_missing_means_retains_aim_and_new_capability_reopens_it(self):
        self.assertEqual(self.k.advance(self.s)['action'],'retain_gap')
        self.assertEqual(self.k.state(self.s)['needs'][0]['status'],'blocked')
        self.register()
        self.k.advance(self.s);self.k.advance(self.s);self.k.advance(self.s)
        self.assertEqual(self.k.state(self.s)['needs'][0]['id'],'aim')
        self.assertEqual(self.k.state(self.s)['needs'][0]['status'],'satisfied')

    def test_cyclic_hypotheses_do_not_create_observations_or_actions(self):
        for predicate,requires in [('payload','other'),('other','payload')]:
            self.orch.tools.register_kernel_affordance({'id':predicate,'kind':'web','operation':'observe','predicate':predicate,
                'requires':[{'predicate':requires,'known':True}],'tool':'web_fetch','params':{'url':{'entity':'url'}},'result_field':'body'})
        result=self.k.advance(self.s)
        self.assertEqual(result['action'],'retain_gap');self.assertEqual(self.requests,[])
        self.assertEqual(self.k.state(self.s)['observations'],{})

    def test_actual_failure_changes_path_without_changing_aim(self):
        self.register()
        self.orch.tools.register_kernel_affordance({'id':'direct','kind':'web','operation':'observe','predicate':'payload',
            'tool':'http.fetch','params':{'url':{'entity':'url'}},'result_field':'body','cost':1.})
        execute=self.orch.tools.execute
        def failing(name,params,**kw):
            if name=='http.fetch':return {'success':False,'status':'failed','result':{'error':'explicit unavailable direct route'}}
            return execute(name,params,**kw)
        with patch.object(self.orch.tools,'execute',side_effect=failing):
            first=self.k.advance(self.s);second=self.k.advance(self.s)
            self.k.advance(self.s);self.k.advance(self.s)
        self.assertEqual(first['choice']['method']['id'],'direct')
        self.assertEqual(second['choice']['method']['id'],'locate')
        self.assertEqual(self.requests,['/entry','/material'])
        self.assertEqual(self.k.state(self.s)['needs'][0]['status'],'satisfied')

    def test_success_ack_without_promised_observation_does_not_satisfy_premise(self):
        self.register()
        with patch.object(self.orch.tools,'execute',return_value={'success':True,'status':'success',
                'result':{'body':'{"status":"success"}'}}):
            self.k.advance(self.s)
        state=self.k.state(self.s)
        self.assertEqual(state['observations'],{})
        self.assertEqual(state['needs'][0]['status'],'blocked')
        self.assertFalse(state['means_experiences'][-1]['effect_observed'])

    def test_contrary_actual_premise_is_not_replaced_by_imagined_value(self):
        self.orch.tools.register_kernel_affordance({'id':'establish','kind':'web','operation':'change','predicate':'ready',
            'provides':True,'tool':'web_fetch','params':{'url':{'entity':'url'},'allow_loopback':True},
            'decode':'json','result_field':'ready'})
        self.orch.tools.register_kernel_affordance({'id':'consume','kind':'web','operation':'observe','predicate':'payload',
            'requires':[{'predicate':'ready','value':True}],'tool':'web_fetch','params':{'url':{'entity':'url'}},'result_field':'body'})
        with patch.object(self.orch.tools,'execute',return_value={'success':True,'status':'success','result':{'body':'{"ready":false}'}}):
            self.k.advance(self.s);self.k.advance(self.s)
        state=self.k.state(self.s)
        self.assertIs(state['observations']['resource::ready']['value'],False)
        self.assertNotIn('resource::payload',state['observations'])
        self.assertFalse(state['means_experiences'][-1]['effect_observed'])
        self.assertNotEqual(state['needs'][0]['status'],'satisfied')

    def test_long_file_opens_measurement_prerequisite_and_finishes(self):
        state=self.k.state(self.s);state['needs']=[];self.k.save(self.s,state,'new_lab_goal',{})
        self.f.seed();text='\n'.join('large observed '+str(i) for i in range(900))
        self.f.source.write_text(text,encoding='utf-8')
        actions=[]
        for _ in range(20):
            r=self.k.advance(self.s);actions.append(r.get('action'))
            if self.k.state(self.s)['needs'][0]['status']=='satisfied':break
        self.assertIn('file.measure',actions)
        self.assertEqual(self.f.target.read_text(encoding='utf-8'),text)
        self.assertEqual(self.k.state(self.s)['needs'][0]['status'],'satisfied')


class CommonAimTests(unittest.TestCase):
    def test_different_means_face_the_same_discrepancy(self):
        f=production.ProductionDesireTests();f.setUp();self.addCleanup(f.doCleanups)
        resource,_=f.read('basis.txt','植物需要水。','a')
        f.k.concerns.reconcile(f.s)
        state=f.k.state(f.s);p=state['primary'];inquiry=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        preparation=next(n for n in state['needs'] if n.get('response_kind')=='prepare_material')
        a=f.k.desire.describe(f.s,state,inquiry,{'operation':'observe','subject':resource},p,state)
        b=f.k.desire.describe(f.s,state,preparation,{'operation':'change'},p,state)
        self.assertEqual(a['sensed'],b['sensed']);self.assertEqual(a['concern_id'],b['concern_id'])
        self.assertNotEqual(a['axis'],b['axis'])
