"""Isolated real persona symbolization, autonomous web contacts and feedback."""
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
    out=Path(sys.argv[1]);out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    assert live['llm']['remote_calls_enabled'] is False
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    card={**card,'self_concept':'我是 phi。我重视理解和学习。我喜欢学习 Python，愿意通过阅读了解它。',
          'emotional_style':'好奇，重视观察与核实。'}
    (out/'experimental-persona.json').write_text(json.dumps(card,ensure_ascii=False,indent=2),encoding='utf-8')
    run=Path(sys.argv[2]) if len(sys.argv)>2 else out/'run'
    s=Subject(run,llm={'run_mode':'openai','remote_calls_enabled':True,'ego_model':'deepseek-flash',
        'openai_base_url':live['llm']['openai_base_url']},card=card)
    s.orch.tools.config.allow_web=True
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model='deepseek-flash',base_url=live['llm']['openai_base_url'])
    result={'scope':'isolated experimental persona; not a claim of the production persona having this interest',
            'run_root':str(run),'ledger_before':guard.summary(),'model_calls':[],'steps':[]}
    def step():
        r=s.turn();result['steps'].append({k:v for k,v in r.items() if k!='proposal'});return r
    try:
        s.k.continuity.encounter(s.session,kind='web',location='https://docs.python.org/3/tutorial/',
                                topic_names=['Python'],source_id='initial_observed_resource')
        modules=s.k.continuity.encounter(s.session,kind='web',location='https://docs.python.org/3/tutorial/modules.html',
                                topic_names=['modules'],source_id='initial_observed_resource')
        with credential_environment('G:/Hermes/.env'),guard:
            s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
            s.orch.budget_ledger.model_call_control.resume()
            transport=urllib.request.urlopen
            def capture(req,*a,**kw):
                if not req.full_url.endswith('/chat/completions'):return transport(req,*a,**kw)
                if len(result['model_calls'])>=3:raise RuntimeError('three-call experiment cap')
                n=len(result['model_calls'])+1;entry={'number':n};result['model_calls'].append(entry)
                (out/f'request-{n}.json').write_bytes(req.data)
                with transport(req,*a,**kw) as response:body=response.read()
                (out/f'response-{n}.json').write_bytes(body)
                entry['usage']=json.loads(body).get('usage')
                return io.BytesIO(body)
            with patch('urllib.request.urlopen',side_effect=capture):
                feedback_only=len(sys.argv)>3 and sys.argv[3]=='--feedback'
                if feedback_only:
                    first={'success':bool(s.k.state(s.session).get('contact_experiences'))}
                else:
                    compiled=step()
                    if compiled.get('status')!='interpreted':return
                    s.orch.ego.config.remote_calls_enabled=False
                    first=step()
                    if first.get('action')!='inquiry_contact':return
                # A small local interpretation of the just-observed material.
                s.orch.ego.config.remote_calls_enabled=True
                meaning=step()
                s.orch.ego.config.remote_calls_enabled=False
                second=step()
                state=s.k.state(s.session)
                result['contacts']=[{**c,'resource_entity':state['entities'][c['resource']]} for c in state.get('contact_experiences',[])]
                result['passed']=first.get('success') is True and second.get('action')=='inquiry_contact' and second.get('success') is True
                result['new_association_selected']=second.get('resource')==modules
                result['local_feedback_interpreted']=meaning.get('status')=='interpreted'
                result['expressions']=s.messages()
    finally:
        s.close();result['ledger_after']=guard.summary()
        usages=[c.get('usage') or {} for c in result['model_calls']]
        i=sum(u.get('prompt_tokens',0) for u in usages);o=sum(u.get('completion_tokens',0) for u in usages)
        result['billing']={'input_tokens':i,'output_tokens':o,'total_tokens':i+o,
            'known_usage_estimated_rmb':round((i*.35+o*1.4)/1000000,10),'unknown_usage_calls':sum(not u for u in usages),
            'ledger_delta_including_unknown_reservations_rmb':round(result['ledger_after']['accounted_rmb']-result['ledger_before']['accounted_rmb'],10),
            'pricing':'existing user-supplied input 0.35 / output 1.4 RMB per million; not verified provider debit'}
        (out/'report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({'passed':result.get('passed'),'feedback':result.get('local_feedback_interpreted'),
            'steps':[x.get('action') for x in result['steps']],'billing':result['billing']},ensure_ascii=False))


if __name__=='__main__':main()
