"""Resume the retained failed real-language input in a copied isolated runtime."""
import io,json,os,shutil,sys,urllib.request
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport


def main():
    previous=Path(sys.argv[1]).resolve();out=Path(sys.argv[2]).resolve();out.mkdir(parents=True,exist_ok=False)
    shutil.copytree(previous/'run',out/'run')
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model='deepseek-flash',base_url=live['llm']['openai_base_url'])
    report={'calls':[],'steps':[],'ledger_before':guard.summary(),'scope':'copied isolated web runtime; resume existing real input; no QQ'}
    s=None
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def counted(req,*args,**kwargs):
                if len(report['calls'])>=3:raise RuntimeError('three-call continuation exhausted')
                n=len(report['calls'])+1;entry={'number':n};report['calls'].append(entry)
                (out/f'request-{n}.json').write_bytes(req.data)
                with transport(req,*args,**kwargs) as response:body=response.read()
                (out/f'response-{n}.json').write_bytes(body)
                entry['usage']=json.loads(body).get('usage');return io.BytesIO(body)
            with patch('urllib.request.urlopen',side_effect=counted):
                s=Subject(out/'run',card=card)
                s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
                before={m['message_id'] for m in s.messages()}
                for _ in range(8):
                    step=s.turn();report['steps'].append(step)
                    if not step.get('handled'):break
                report['messages']=[m for m in s.messages() if m['message_id'] not in before]
                report['passed']=any('小麦' in m['content'] for m in report['messages'])
    finally:
        if s:s.close()
        report['ledger_after']=guard.summary()
        usages=[c.get('usage') or {} for c in report['calls']]
        ins=sum(u.get('prompt_tokens',0) for u in usages);outs=sum(u.get('completion_tokens',0) for u in usages)
        report['billing']={'attempts':len(usages),'input_tokens':ins,'output_tokens':outs,'total_tokens':ins+outs,
            'unknown_usage_calls':sum(not u for u in usages),'known_usage_estimated_cny':(ins*.35+outs*1.4)/1e6}
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:report.get(k) for k in ('passed','messages','billing')},ensure_ascii=False))


if __name__=='__main__':main()
