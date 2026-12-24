"""Two bounded real calls against a previously isolated, persisted session."""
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
    result={'ledger_before':guard.summary(),'calls':[]}
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
            transport=urllib.request.urlopen
            def counted(req,*args,**kwargs):
                if len(result['calls'])>=2:raise RuntimeError('two fragment requests exhausted')
                n=len(result['calls'])+1;entry={'number':n};result['calls'].append(entry)
                (out/f'request-{n}.json').write_bytes(req.data)
                with transport(req,*args,**kwargs) as response:body=response.read()
                (out/f'response-{n}.json').write_bytes(body)
                entry['usage']=json.loads(body).get('usage')
                return io.BytesIO(body)
            with patch('urllib.request.urlopen',side_effect=counted):
                text=sys.argv[3] if len(sys.argv)>3 else '现在可以主动交流了。请回答你自己的名字。'
                result['run']=s.say(text)
        content=''.join(m['content'] for m in result['run']['new_messages'])
        result['passed']=('phi' in content or len(sys.argv)>3) and '小桥' in content and not any('failed' in x.get('action','') for x in result['run']['steps'])
    finally:
        s.close();result['ledger_after']=guard.summary()
        (out/'report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'passed':result.get('passed'),'calls':result['calls'],'steps':[x.get('action') for x in result['run']['steps']]},ensure_ascii=False))


if __name__=='__main__':main()
