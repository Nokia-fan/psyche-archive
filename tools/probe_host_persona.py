"""One real cold-start persona compilation with an account-only owner binding."""
import io
import json
import os
from pathlib import Path
import sys
import urllib.request
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    assert live['llm']['remote_calls_enabled'] is False
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model='deepseek-flash',base_url=live['llm']['openai_base_url'])
    report={'calls':[],'ledger_before':guard.summary(),'scope':'isolated account-only binding; no inbound message, QQ device or seeded identity name'}
    s=Subject(out/'run',llm={'run_mode':'openai','remote_calls_enabled':False,
        'ego_model':'deepseek-flash','openai_base_url':live['llm']['openai_base_url']},card=card)
    try:
        session=s.orch.db.get_or_create_session_binding(channel='qq',bot_account='10000',sender_id='20000').internal_session_id
        s.orch.deliberation_engine.host_session_id=session
        s.orch.ego.config.remote_calls_enabled=True;s.orch.budget_ledger.model_call_control.resume()
        with credential_environment('G:/Hermes/.env'),guard:
            s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
            transport=urllib.request.urlopen
            def counted(req,*args,**kwargs):
                if report['calls']:raise RuntimeError('One persona request only')
                entry={};report['calls'].append(entry);(out/'request.json').write_bytes(req.data)
                with transport(req,*args,**kwargs) as response:body=response.read()
                (out/'response.json').write_bytes(body);entry['usage']=json.loads(body).get('usage')
                return io.BytesIO(body)
            with patch('urllib.request.urlopen',side_effect=counted):report['step']=s.turn()
        state=s.k.state(session);person=next(e for e in state['entities'].values() if e.get('role')=='interlocutor')
        report['participant']=person;report['relations']=state['relations']
        report['passed']=bool(report['step'].get('action')=='compile_persona' and report['step'].get('status')=='interpreted'
            and person['name']=='Lu' and person['binding_role']=='owner'
            and any(r['predicate']=='relationship' and r['subject']==state.get('self_id') and r['value']==person['id'] and r.get('label')=='主人' for r in state['relations']))
    finally:
        s.orch.ego.config.remote_calls_enabled=False;s.close();report['ledger_after']=guard.summary()
        usage=[x.get('usage') or {} for x in report['calls']]
        ins=sum(u.get('prompt_tokens',0) for u in usage);outs=sum(u.get('completion_tokens',0) for u in usage)
        report['billing']={'requests':len(usage),'input_tokens':ins,'output_tokens':outs,'total_tokens':ins+outs,
            'unknown_usage_calls':sum(not u for u in usage),'estimated_cny':(ins*.35+outs*1.4)/1e6}
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:report[k] for k in ('passed','billing','participant')},ensure_ascii=False))


if __name__=='__main__':main()
