"""Actual local HTTP contrast plus read-only production-state projection."""
import copy,json,sqlite3,sys,time
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tests.test_concern_alternatives import ConcernAlternativesTests
from tests.test_local_cognitive_kernel import LocalKernelTests


def run(out):
    out.mkdir(parents=True,exist_ok=True)
    f=ConcernAlternativesTests();f.setUp()
    try:
        f.frustrate();f.enable_discovery();state=f.k.state(f.s)
        selected=f.k.select(state,session=f.s)
        observed={'need_id':selected[0]['id'],'choice':selected[1]}
        ablated=copy.deepcopy(state);ablated['primary']['traces']=[];ablated['primary']['sequence']=0
        f.k.save(f.s,ablated,'explicit_counterfactual',{})
        counter=f.k.select(ablated,session=f.s)[1]
        f.k.save(f.s,state,'restore_actual_experience',{})
        actual=f.k.advance(f.s);f.k.desire.reconcile(f.s)
        with f.orch.db._get_connection() as c:
            calls=c.execute('select count(*) from model_calls').fetchone()[0]
            receipts=[dict(r) for r in c.execute('select action_id,tool_name,status,result_json from actions order by timestamp')]
        assert calls==0 and f.requests==['/search']
        evidence={'selected_with_experience':observed,'without_experience':counter,
            'actual':actual,'http_requests':f.requests,'receipts':receipts,
            'model_calls':calls,'final_state':f.k.state(f.s)}
    finally:f.doCleanups()
    f=ConcernAlternativesTests();f.setUp()
    try:
        f.test_later_actual_reading_revises_prior_search_outcome_once_after_restart()
        with f.orch.db._get_connection() as c:
            late_calls=c.execute('select count(*) from model_calls').fetchone()[0]
            late_receipts=[dict(r) for r in c.execute('select action_id,tool_name,status,result_json from actions order by timestamp')]
        assert late_calls==0
        delayed={'http_requests':f.requests,'receipts':late_receipts,'model_calls':late_calls,
            'final_state':f.k.state(f.s),'restarts':1,'repeated_learning':False}
    finally:f.doCleanups()
    f=ConcernAlternativesTests();f.setUp()
    try:
        f.test_cached_reading_can_be_reconsidered_without_another_tool_call()
        with f.orch.db._get_connection() as c:
            cached_calls=c.execute('select count(*) from model_calls').fetchone()[0]
            cached_receipts=[dict(r) for r in c.execute('select action_id,tool_name,status,result_json from actions order by timestamp')]
        assert cached_calls==0 and len(cached_receipts)==1
        recovered={'receipts':cached_receipts,'model_calls':cached_calls,'final_state':f.k.state(f.s),
            'restarts':1,'new_tool_calls_for_reconsideration':0}
    finally:f.doCleanups()
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        states={sid:json.loads(raw or '{}') for sid,raw in c.execute('select session_id,kernel_json from cognitive_sessions')}
    f=LocalKernelTests();f.setUp();projection=[]
    try:
        f.orch.dyn_params.enable_kernel_web_discovery=True;f.orch.tools.config.allow_web=True
        for sid,s in states.items():
            p=s.get('primary',{})
            if p.get('binding')!='production_opportunities_v1':continue
            for e in p['traces']+list(p['episodes'].values()):
                if len(e['cue'])==4:e['cue'].extend([0.]*4)
            with patch.object(f.kernel.desire,'substrate',return_value=(sid,s,p)):
                for need in s['needs']:
                    if need['status']!='open' or need.get('mode')!='inquiry':continue
                    choice=f.kernel.evaluate(s,need)
                    options=f.kernel.continuity.alternatives(s,need,choice)
                    ranks=f.kernel.desire.rank(sid,s,[(2,0,0,need['id'],need,o) for o in options])
                    chosen=min(ranks,key=lambda r:r[:4])[-1] if ranks else None
                    projection.append({'need_id':need['id'],'prior_local_choice':choice,
                        'available_means':options,'proposed_choice':chosen})
    finally:f.doCleanups()
    report={'created_at':time.time(),'fixtures':'Declared persona, semantic fixtures and local search endpoint. Production projection executes no actions.',
        'isolated':evidence,'delayed_feedback':delayed,'recovered_reading':recovered,'production_projection':projection}
    (out/'contrast.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'model_calls':calls,'actual':actual['action'],'http_requests':evidence['http_requests'],
        'production_projection':[{'need_id':r['need_id'],'before':r['prior_local_choice']['operation'],
            'after':(r['proposed_choice'] or {}).get('operation')} for r in projection]},ensure_ascii=False))


if __name__=='__main__':run(Path(sys.argv[1]))
