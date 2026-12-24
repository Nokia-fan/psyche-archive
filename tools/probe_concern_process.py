"""Small no-paid-call causal probe with retained actual local IO evidence."""
import copy
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tests.test_kernel_concern_process import ConcernProcessTests,ConcernProductionTests
from psyche.local_cognitive_kernel import LocalCognitiveKernel


def main(out):
    out.mkdir(parents=True,exist_ok=True);reports=[]
    for failed in (False,True):
        f=ConcernProcessTests();f.setUp()
        try:
            execute=f.orch.tools.execute;events=[]
            def adapter(name,params,**kw):
                if failed and name=='read_file':
                    return {'success':False,'status':'failed','result':{'error':'explicit experimental unavailable reader'}}
                return execute(name,params,**kw)
            with patch.object(f.orch.tools,'execute',side_effect=adapter):
                for _ in range(8):
                    r=f.k.advance(f.s);events.append(r)
                    if f.k.state(f.s)['needs'][0]['status']=='satisfied':break
            state=f.k.state(f.s)
            with f.orch.db._get_connection() as c:
                assert c.execute('SELECT count(*) FROM model_calls').fetchone()[0]==0
            reports.append({'case':'reader_unavailable' if failed else 'reader_available','events':events,
                'actual_output':f.f.target.read_text(encoding='utf-8'),'state':state})
        finally:f.doCleanups()
    f=ConcernProductionTests();f.setUp()
    try:
        _,read=f.f.read('experienced.txt','植物需要水。','observed-local-source')
        events=[]
        for index in range(8):
            events.append(f.k.advance(f.s))
            if index==2:f.orch.local_kernel=f.k=LocalCognitiveKernel(f.orch)
            f.k.desire.reconcile(f.s)
            if any(n.get('response_kind')=='prepare_material' and n['status']=='satisfied' for n in f.k.state(f.s)['needs']):break
        state=f.k.state(f.s);need=next(n for n in state['needs'] if n.get('response_kind')=='prepare_material')
        with f.orch.db._get_connection() as c:
            assert c.execute('SELECT count(*) FROM model_calls').fetchone()[0]==0
        artifact=Path(state['entities'][need['subject']]['path']).read_text(encoding='utf-8')
        (out/'actual-preparation.json').write_text(artifact,encoding='utf-8')
        reports.append({'case':'understood_experience_then_restart','read':read,'events':events,'state':state,'actual_artifact':json.loads(artifact)})
    finally:f.doCleanups()
    report={'created_at':time.time(),'paid_model_calls':0,'paid_tokens':0,'test_cost_cny':0,
        'fixtures':'persona, local text meaning and failing reader are explicit fixtures; file IO and kernel selection are real',
        'cases':reports}
    (out/'contrast.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'cases':[{ 'case':r['case'],'actions':[e.get('action') for e in r['events']]} for r in reports],
                      'paid_model_calls':0,'paid_tokens':0},ensure_ascii=False))


if __name__=='__main__':main(Path(sys.argv[1]))
