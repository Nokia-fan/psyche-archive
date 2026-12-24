"""One metered composition in an isolated individual; no live QQ transport."""
import json,os,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport
from psyche.local_symbolization import LocalSymbolization


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    llm=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))['llm']
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model=llm['ego_model'],base_url=llm['openai_base_url'],authorized_profile='daily-dialogue-20261115-extension',
        token_limit=600000,call_limit=220)
    report={'started_at':time.time(),'passed':False,'scope':'explicit fictional experience fixture; real local composition and IO; no QQ send'}
    subject=None
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            subject=Subject(out/'individual',llm={'run_mode':'openai','remote_calls_enabled':True,
                'ego_model':llm['ego_model'],'openai_base_url':llm['openai_base_url']})
            o=subject.orch;k=subject.k;s=subject.session
            o.ego.config.openai_api_key=llm.get('openai_api_key') or os.environ['OPENAI_API_KEY']
            o.ego.self_concept='我是 phi。我重视理解，也珍惜联系。'
            k.symbolizer=LocalSymbolization(o,background=False);k.prepare_session(s)
            with o.db._get_connection() as c:
                c.execute("UPDATE session_bindings SET channel='qq',bot_account='isolated-test-bot',sender_id='fictional-peer' WHERE internal_session_id=?",(s,))
            k.adopt(s,'persona_fixture',o.ego.self_concept,{'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
                'relations':[{'subject':'s','predicate':'values','value':v,'mode':'reported','source':'personality_card','quote':q}
                    for v,q in [('understanding','我重视理解'),('connection','珍惜联系')]]},'explicit-fixture')
            text='我最近练琴，有时会停下来听窗外的声音。'
            k.ingest(s,'fictional-peer',text)
            k.adopt(s,'fictional-peer',text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'实验对话者'}],
                'assertions':[{'subject':'p','predicate':'recent_activity','value':'练琴时停下来听窗外的声音',
                               'mode':'reported','quote':text}]},'explicit-fixture')
            with o.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id='fictional-peer'")
            k.desire.ensure(s);k.relationship_concerns.reconcile(s)
            task=k.work.offer(s,'如果有想整理的事情，可以选一件写成一段随笔，保存在电脑上。','isolated-free-work')
            report['task']=task;rows=[]
            for _ in range(35):
                row=k.advance(s);rows.append(row)
                root=next(n for n in k.state(s)['needs'] if n['id']==task['need_id'])
                if root.get('composition_call'):o.ego.config.remote_calls_enabled=False
                if root.get('verified_receipt'):
                    report['root']=root;report['passed']=True;break
                if row.get('reason')=='work_language_unavailable':break
            report['rows']=rows
            with o.db._get_connection() as c:
                calls=[dict(r) for r in c.execute('select call_id,status,prompt_tokens,completion_tokens,input_summary from model_calls')]
            report['calls']=calls
            ins=sum(r['prompt_tokens'] or 0 for r in calls);outs=sum(r['completion_tokens'] or 0 for r in calls)
            report['billing']={'requests':len(calls),'input_tokens':ins,'output_tokens':outs,'known_tokens':ins+outs,
                'estimated_cny':(ins*.35+outs*1.4)/1e6,'unknown_usage':sum(not(r['prompt_tokens'] or r['completion_tokens']) for r in calls),
                'basis':'historical assumed rates, not provider invoice'}
    except Exception as exc:report['error']=type(exc).__name__+': '+str(exc)
    finally:
        if subject:subject.close()
        report['finished_at']=time.time()
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({k:report.get(k) for k in ('passed','error','billing')},ensure_ascii=False),flush=True)
    return 0 if report['passed'] else 1


if __name__=='__main__':sys.exit(run(Path(sys.argv[1]).resolve()))
