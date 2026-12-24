"""Small metered language experiment: remember, answer, restart, revise."""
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


def affective_outcome(assertions,needs,first,after):
    active=[a for a in assertions if a['status']=='active']
    feelings=[a for a in active if a['predicate']=='feeling' and a['value']=='开心']
    # The event cause and the reported feeling are separate assertions. They
    # must belong to the same correction, not be forced into one quotation.
    linked=any(a['source_id']==f['source_id'] and '考试通过' in a['quote'] for a in active for f in feelings)
    return bool(len(first)==1 and len(after)==1 and first[0]!=after[0] and linked
        and any(a['predicate']=='feeling' and a['status']=='superseded' for a in assertions)
        and sum(n.get('mode')=='answer' and n.get('predicate')=='feeling' and n['status']=='satisfied' for n in needs)==1)


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    affect='--affect' in sys.argv[2:]
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    assert live['llm']['remote_calls_enabled'] is False
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    ledger=ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3'
    guard=PaidTrialTransport(ledger,model='deepseek-flash',base_url=live['llm']['openai_base_url'])
    report={'calls':[],'runs':[],'ledger_before':guard.summary(),'restart':'API reconstruction from disk; independent-process recovery tested separately'}
    subject=None
    def open_subject():
        s=Subject(out/'run',llm={'run_mode':'openai','remote_calls_enabled':True,'ego_model':'deepseek-flash',
                  'openai_base_url':live['llm']['openai_base_url']},card=card)
        s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
        return s
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def counted(req,*args,**kwargs):
                if len(report['calls'])>=8:raise RuntimeError('eight-request experiment exhausted')
                n=len(report['calls'])+1;entry={'number':n};report['calls'].append(entry)
                (out/f'request-{n}.json').write_bytes(req.data)
                with transport(req,*args,**kwargs) as response:body=response.read()
                (out/f'response-{n}.json').write_bytes(body)
                data=json.loads(body);entry['usage']=data.get('usage')
                entry['reasoning_characters']=len(data['choices'][0]['message'].get('reasoning_content') or '')
                return io.BytesIO(body)
            with patch('urllib.request.urlopen',side_effect=counted):
                subject=open_subject();subject.k.bind_interlocutor(subject.session,'Lu','experiment-participant')
                for text in (['我今天考试失利，心里很难过。'] if affect else ['我最近常喝的饮品是绿茶。','我刚才说自己最近常喝的饮品是什么？']):
                    run=subject.say(text);report['runs'].append(run)
                    if any('failed' in s.get('action','') or s.get('action')=='meaning_language_deferred' for s in run['steps']):break
                first=[m['content'] for m in subject.messages()]
                report['before_restart']=first
                if (bool(first) if affect else any('绿茶' in text for text in first)):
                    subject.close();subject=open_subject()
                    run=subject.say('更正一下，考试通过了，我现在很开心。' if affect else '更正刚才的说法：我最近常喝的饮品是红茶，不是绿茶。')
                    report['runs'].append(run)
                report['messages']=subject.messages()
                state=subject.k.state(subject.session)
                report['assertions']=state.get('assertions',[])
                report['needs']=[{k:n.get(k) for k in ('id','mode','predicate','status','autonomous_revision','answered_signature')} for n in state['needs']]
                after=[m['content'] for m in report['messages'][len(first):]]
                if affect:
                    report['passed']=affective_outcome(state.get('assertions',[]),state['needs'],first,after)
                    report['scope']='observed acknowledgment and correction, not human-equivalent empathy'
                else:
                    report['passed']=bool(any('绿茶' in t for t in first) and any('红茶' in t for t in after)
                        and any(n.get('autonomous_revision') and n['status']=='satisfied' for n in state['needs']))
    finally:
        if subject:subject.close()
        report['ledger_after']=guard.summary()
        usage=[c.get('usage') or {} for c in report['calls']]
        inputs=sum(u.get('prompt_tokens',0) for u in usage);outputs=sum(u.get('completion_tokens',0) for u in usage)
        report['billing']={'requests':len(usage),'input_tokens':inputs,'output_tokens':outputs,'total_tokens':inputs+outputs,
            'unknown_usage_calls':sum(not u for u in usage),'known_usage_estimated_cny':(inputs*.35+outputs*1.4)/1e6,
            'basis':'prior user supplied rates; cache charged as input; not provider invoice'}
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:report[k] for k in ('passed','billing','messages')},ensure_ascii=False))


if __name__=='__main__':main()
