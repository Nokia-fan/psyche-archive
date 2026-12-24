"""One metered interpretation of a real, previously collected web receipt."""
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
    ledger=ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3'
    guard=PaidTrialTransport(ledger,model='deepseek-flash',base_url=live['llm']['openai_base_url'])
    s=Subject(ROOT/'runtime_data/interest-discovery-real-20261115/run',card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality'])
    report={'calls':[],'ledger_before':guard.summary()}
    try:
        state=s.k.state(s.session);need=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        observation=next(iter(need['knowledge'].values()));entity=state['entities'][observation['resource']]
        material='来源标题：'+entity['name']+'。\n'+observation['quote']
        report.update(source_receipt=observation['receipt_id'],source_title=entity['name'],material=material)
        from config import RunMode
        s.orch.ego.config.run_mode=RunMode.OPENAI
        s.orch.ego.config.remote_calls_enabled=True
        s.orch.ego.config.ego_model='deepseek-flash';s.orch.ego.config.openai_base_url=live['llm']['openai_base_url']
        s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ.get('OPENAI_API_KEY','')
        s.orch.budget_ledger.model_call_control.resume()
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def counted(req,*args,**kwargs):
                if report['calls']:raise RuntimeError('one-request experiment exhausted')
                entry={};report['calls'].append(entry)
                (out/'request.json').write_bytes(req.data)
                with transport(req,*args,**kwargs) as response:body=response.read()
                (out/'response.json').write_bytes(body);entry['usage']=json.loads(body).get('usage')
                return io.BytesIO(body)
            with patch('urllib.request.urlopen',side_effect=counted):
                result=s.k.symbolizer.interpret(s.session,observation['receipt_id'],material,source_kind='contact_observation')
            report['result']=result
            if result['status']=='interpreted':
                s.k.adopt(s.session,observation['receipt_id'],material,result['proposal'],result['call_id'],source_kind='contact_observation')
        s.orch.ego.config.remote_calls_enabled=False
        report['state_after']=s.k.state(s.session)
    finally:
        s.close();report['ledger_after']=guard.summary()
        usage=[x.get('usage') or {} for x in report['calls']]
        ins=sum(u.get('prompt_tokens',0) for u in usage);outs=sum(u.get('completion_tokens',0) for u in usage)
        report['billing']={'requests':len(usage),'input_tokens':ins,'output_tokens':outs,'total_tokens':ins+outs,
            'unknown_usage_calls':sum(not u for u in usage),'estimated_cny':(ins*.35+outs*1.4)/1e6}
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:report[k] for k in ('billing','result')},ensure_ascii=False))


if __name__=='__main__':main()
