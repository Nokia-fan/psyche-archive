"""Retain actual no-model HTTP/file contrasts for this implementation."""
import copy,json,sys,time
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tests.test_practical_imagination import ImaginationTests
from psyche.local_cognitive_kernel import LocalCognitiveKernel


def run(out):
    out.mkdir(parents=True,exist_ok=True);cases=[]
    for unavailable in (False,True):
        f=ImaginationTests();f.setUp()
        try:
            f.register()
            f.orch.tools.register_kernel_affordance({'id':'direct','kind':'web','operation':'observe','predicate':'payload',
                'tool':'http.fetch','params':{'url':f'http://127.0.0.1:{f.server.server_port}/material','allow_loopback':True},'result_field':'body','cost':1.})
            execute=f.orch.tools.execute;events=[]
            def environment(name,params,**kw):
                if unavailable and name=='http.fetch':return {'success':False,'status':'failed','result':{'error':'explicit experimental unavailable route'}}
                return execute(name,params,**kw)
            with patch.object(f.orch.tools,'execute',side_effect=environment):
                for index in range(8):
                    events.append(f.k.advance(f.s))
                    if unavailable and index==1:f.orch.local_kernel=f.k=LocalCognitiveKernel(f.orch)
                    if f.k.state(f.s)['needs'][0]['status']=='satisfied':break
            state=f.k.state(f.s)
            assert state['needs'][0]['status']=='satisfied'
            with f.orch.db._get_connection() as c:
                assert c.execute('select count(*) from model_calls').fetchone()[0]==0
                actual=[dict(r) for r in c.execute('select action_id,tool_name,status,result_json from actions order by timestamp')]
            ablated=copy.deepcopy(state);ablated['means_experiences']=[];ablated['observations']={}
            need=ablated['needs'][0];goal=f.k.evaluate(ablated,need)
            preferred=min(f.k.concerns.imagination.plans(ablated,need,goal),key=lambda p:p['cost'])['steps'][0]['spec']['id']
            cases.append({'unavailable_direct_route':unavailable,'events':events,'http_requests':f.requests,
                'actual_receipts':actual,'final_state':state,'preferred_without_history':preferred})
        finally:f.doCleanups()
    report={'created_at':time.time(),'model_calls':0,'tokens':0,'cost_cny':0,
        'fixtures':'Explicit goal/tool effect contracts and unavailable-route intervention; HTTP server, receipts and kernel decisions are real.',
        'cases':cases}
    (out/'contrast.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'cases':[{'unavailable':c['unavailable_direct_route'],
        'methods':[e.get('choice',{}).get('method',{}).get('id') for e in c['events']],
        'requests':c['http_requests'],'without_history':c['preferred_without_history']} for c in cases],
        'model_calls':0,'tokens':0},ensure_ascii=False))


if __name__=='__main__':run(Path(sys.argv[1]))
