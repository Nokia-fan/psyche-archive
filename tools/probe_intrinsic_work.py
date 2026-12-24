"""Same experience, different real operation feedback, no writing instruction.

Text understanding is an explicit fixture. Optional real language is used only
after the production kernel has chosen to reformulate; there is no QQ adapter.
"""
import argparse,json,os,sys,time
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport
from psyche.local_symbolization import LocalSymbolization


def branch(out,blocked,llm):
    subject=Subject(out,llm={'run_mode':'openai','remote_calls_enabled':True,
        'ego_model':llm['ego_model'],'openai_base_url':llm['openai_base_url']})
    try:
        o=subject.orch;k=subject.k;s=subject.session
        o.ego.config.openai_api_key=llm.get('openai_api_key') or os.environ['OPENAI_API_KEY']
        o.ego.self_concept='我是 phi。我重视理解，也珍惜联系。'
        k.symbolizer=LocalSymbolization(o,background=False);k.prepare_session(s)
        with o.db._get_connection() as c:c.execute("UPDATE session_bindings SET channel='qq',bot_account='isolated-test-bot',sender_id='fictional-peer' WHERE internal_session_id=?",(s,))
        k.adopt(s,'persona_fixture',o.ego.self_concept,{'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
            'relations':[{'subject':'s','predicate':'values','value':v,'mode':'reported','source':'personality_card','quote':q}
                for v,q in [('understanding','我重视理解'),('connection','珍惜联系')]]},'explicit-fixture')
        state=k.state(s);state['dialogue']={'closed':True,'last_material':'安静整理经历'};k.save(s,state,'fixture_quiet_context',{})
        def peer(source,text):
            k.ingest(s,source,text)
            k.adopt(s,source,text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'实验对话者'}],
                'assertions':[{'subject':'p','predicate':'recent_activity','value':text,'mode':'reported','quote':text}]},'explicit-fixture')
            with o.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id=?",(source,))
        peer('first','我最近在练琴。')
        for _ in range(20):
            if not k.advance(s)['handled']:break
        peer('later','我最近开始准备演出，练习时会留一段停顿。')
        execute=o.tools.execute;failures=[];steps=[]
        def feedback(name,params,**kwargs):
            if blocked and name=='write_file' and 'concern-' in params.get('path',''):
                failures.append(kwargs.get('action_id'))
                return {'success':False,'status':'failed','result':{'error':'fixture_destination_unavailable'}}
            return execute(name,params,**kwargs)
        with patch.object(o.tools,'execute',side_effect=feedback):
            for _ in range(60):
                result=k.advance(s)
                steps.append({key:result.get(key) for key in ('action','reason','success','model_calls')})
                works=[n for n in k.state(s)['needs'] if n.get('origin')=='kernel_representational_opportunity']
                if not works:continue
                work=works[-1]
                if work.get('verified_receipt') or work.get('wait_reason')=='aim_already_met':break
                if result.get('reason')=='work_language_unavailable':break
        state=k.state(s);work=next(n for n in state['needs'] if n.get('origin')=='kernel_representational_opportunity')
        with o.db._get_connection() as c:
            calls=[dict(r) for r in c.execute('select call_id,status,prompt_tokens,completion_tokens from model_calls')]
            transitions=[dict(r) for r in c.execute("select kind,detail_json,created_at from kernel_transitions where kind in ('primary_production_choice','primary_production_feedback','work_reality_reconciled')")]
        ins=sum(c['prompt_tokens'] or 0 for c in calls);outs=sum(c['completion_tokens'] or 0 for c in calls)
        artifact=state['entities'].get(work.get('artifact'),{})
        result={'blocked_original_destination':blocked,'writing_request_admitted':False,'work':work,'steps':steps,
            'failed_operations':failures,'calls':calls,'transitions':transitions,'artifact':artifact,
            'passed':bool(work.get('verified_receipt')) if blocked else work.get('wait_reason')=='aim_already_met' and not calls,
            'billing':{'requests':len(calls),'input_tokens':ins,'output_tokens':outs,'known_tokens':ins+outs,
                'estimated_cny':(ins*.35+outs*1.4)/1e6,'unknown_usage':sum(not(c['prompt_tokens'] or c['completion_tokens']) for c in calls)}}
        (out/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
        return {key:result[key] for key in ('blocked_original_destination','passed','billing','failed_operations','artifact')}
    finally:subject.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('out');args=parser.parse_args()
    out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False)
    llm=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))['llm']
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model=llm['ego_model'],base_url=llm['openai_base_url'],authorized_profile='daily-dialogue-20261115-extension',
        token_limit=600000,call_limit=220)
    report={'started_at':time.time(),'scope':'fictional symbolic input; real file IO; controlled destination failure; no QQ send','branches':[]}
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            for blocked in (False,True):report['branches'].append(branch(out/('failure' if blocked else 'success'),blocked,llm))
    except Exception as exc:report['error']=type(exc).__name__+': '+str(exc)
    report['finished_at']=time.time();report['passed']=len(report['branches'])==2 and all(r['passed'] for r in report['branches'])
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(report,ensure_ascii=False))
    sys.exit(0 if report['passed'] else 1)
