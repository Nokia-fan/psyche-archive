"""Repeat an isolated two-fragment input and report metered usage estimates."""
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
    run,out=map(Path,sys.argv[1:3]);out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    assert live['llm']['remote_calls_enabled'] is False
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    s=Subject(run,card=card)
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model='deepseek-flash',base_url=live['llm']['openai_base_url'])
    result={'ledger_before':guard.summary(),'calls':[],
            'pricing':{'input_rmb_per_million':.35,'output_rmb_per_million':1.4,
                       'basis':'existing user-supplied trial rates; not verified provider invoice; cache charged as input'}}
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
            transport=urllib.request.urlopen
            def counted(req,*args,**kwargs):
                if len(result['calls'])>=2:raise RuntimeError('two requests exhausted')
                n=len(result['calls'])+1;entry={'number':n};result['calls'].append(entry)
                (out/f'request-{n}.json').write_bytes(req.data)
                with transport(req,*args,**kwargs) as response:body=response.read()
                (out/f'response-{n}.json').write_bytes(body)
                entry['usage']=json.loads(body).get('usage')
                return io.BytesIO(body)
            with patch('urllib.request.urlopen',side_effect=counted):
                if len(sys.argv)>3 and sys.argv[3]=='--resume':
                    before={m['message_id'] for m in s.messages()};steps=[]
                    for _ in range(8):
                        step=s.turn();steps.append({k:v for k,v in step.items() if k!='proposal'})
                        if not step.get('handled') or 'failed' in step.get('action',''):break
                    result['run']={'input':'resume persisted unfinished fragment','steps':steps,
                        'new_messages':[m for m in s.messages() if m['message_id'] not in before]}
                else:
                    result['run']=s.say('现在可以主动交流了。请回答你自己的名字。')
        state=s.k.state(s.session)
        person=next(e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor')
        result['preference']=s.k.social.preference(state,person)
        result['passed']=result['preference']=='welcome' and any('phi' in m['content'] for m in result['run']['new_messages']) and not any('failed' in x.get('action','') for x in result['run']['steps'])
    finally:
        s.close();result['ledger_after']=guard.summary()
        usage=[c.get('usage') or {} for c in result['calls']]
        inputs=sum(u.get('prompt_tokens',0) for u in usage)
        outputs=sum(u.get('completion_tokens',0) for u in usage)
        result['billing']={'input_tokens':inputs,'output_tokens':outputs,'total_tokens':inputs+outputs,
            'unknown_usage_calls':sum(not u for u in usage),'known_usage_estimated_rmb':(inputs*.35+outputs*1.4)/1000000,
            'ledger_delta_including_unknown_reservations_rmb':round(result['ledger_after']['accounted_rmb']-result['ledger_before']['accounted_rmb'],10)}
        (out/'report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'passed':result.get('passed'),'calls':result['calls'],'billing':result['billing'],
                      'messages':result['run']['new_messages']},ensure_ascii=False))


if __name__=='__main__':main()
