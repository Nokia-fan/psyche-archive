"""One metered compatibility probe of the existing DeepSeek relay."""
import json
import os
from pathlib import Path
import sys
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from psyche_acceptance.paid_trial import PaidTrialTransport
from tools.run_authorized_sandbox_probe import credential_environment


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    assert live['llm']['remote_calls_enabled'] is False
    payload=json.loads((ROOT/'runtime_data/delivery-language-20261115/request-8.json').read_text(encoding='utf-8'))
    payload['reasoning_effort']='none'
    model=sys.argv[2] if len(sys.argv)>2 else 'deepseek-flash'
    if model not in ('deepseek-flash','deepseek-v4.1-flash'):raise ValueError('Only listed Flash model aliases may be probed')
    payload['model']=model
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model=model,base_url=live['llm']['openai_base_url'])
    report={'ledger_before':guard.summary(),'request_count':0,
        'documentation':'https://api-docs.deepseek.com/api/create-chat-completion/',
        'controls':{k:payload[k] for k in ('model','thinking','reasoning_effort','max_tokens')}}
    (out/'request.json').write_text(json.dumps(payload,ensure_ascii=False),encoding='utf-8')
    with credential_environment('G:/Hermes/.env'),guard:
        key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
        request=urllib.request.Request(live['llm']['openai_base_url'].rstrip('/')+'/chat/completions',
            data=json.dumps(payload).encode('utf-8'),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json','User-Agent':'Psyche/1.0'})
        report['request_count']=1
        try:
            with urllib.request.urlopen(request,timeout=60) as response:body=response.read()
            (out/'response.json').write_bytes(body)
            result=json.loads(body);message=result['choices'][0]['message']
            report.update(usage=result.get('usage'),reasoning_characters=len(message.get('reasoning_content') or ''),
                finish_reason=result['choices'][0].get('finish_reason'),content_characters=len(message.get('content') or ''))
            report['contract_honored']=not report['reasoning_characters'] and report['usage']['completion_tokens']<=payload['max_tokens']
        except Exception as exc:report.update(error_type=type(exc).__name__,contract_honored=False)
    report['ledger_after']=guard.summary()
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if not k.startswith('ledger')},ensure_ascii=False))


if __name__=='__main__':main()
