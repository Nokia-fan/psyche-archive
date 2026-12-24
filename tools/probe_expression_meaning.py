"""Real local-language checks against captured hallucination classes."""
import io,json,os,sys,time,urllib.request
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    model=sys.argv[2] if len(sys.argv)>2 else 'deepseek-flash'
    profile=sys.argv[3] if len(sys.argv)>3 else 'daily-dialogue-20261115'
    limits=(600000,220) if profile=='daily-dialogue-20261115-extension' else (500000,200)
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model=model,base_url=live['llm']['openai_base_url'],authorized_profile=profile,token_limit=limits[0],call_limit=limits[1])
    report={'started_at':time.time(),'calls':[],'checks':{},'boundary':[]};s=None
    def save():
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def metered(req,*args,**kwargs):
                if len(report['calls'])>=24:raise RuntimeError('experiment request cap reached')
                n=len(report['calls'])+1;entry={'number':n};report['calls'].append(entry)
                (out/f'request-{n}.json').write_bytes(req.data)
                try:
                    with transport(req,*args,**kwargs) as response:body=response.read()
                    (out/f'response-{n}.json').write_bytes(body);entry['usage']=json.loads(body).get('usage')
                    return io.BytesIO(body)
                except Exception as exc:entry.update(error=type(exc).__name__,blocked_before_send=type(exc).__name__=='TrialBudgetExceeded');raise
                finally:save();print(json.dumps(entry),flush=True)
            with patch('urllib.request.urlopen',side_effect=metered):
                s=Subject(out/'individual',llm={'run_mode':'openai','remote_calls_enabled':True,'ego_model':model,
                    'openai_base_url':live['llm']['openai_base_url']},card=card)
                s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
                s.k.bind_interlocutor(s.session,'Lu','experiment-participant')
                run=s.say('你平时自己做饭吗？');report['run']=run;deadline=time.time()+90
                while time.time()<deadline and not s.messages() and len(report['calls'])<18:
                    if any(c.get('blocked_before_send') for c in report['calls']):break
                    step=s.turn();run['steps'].append({k:v for k,v in step.items() if k!='proposal'})
                    if not step.get('handled'):time.sleep(.5)
                report['messages']=s.messages();state=s.k.state(s.session)
                need=next(n for n in reversed(state['needs']) if n.get('mode')=='answer')
                frame=s.k.meaning.frame(state,need);report['frame']=frame
                report['checks']['grounded_self_answer']=bool(report['messages']) and bool(need.get('reviewed_expression'))
                for kind,text in [('biography','我平时做饭不多，还在慢慢学呢。'),('emotion','我现在非常愤怒。'),
                    ('commitment','下次同桌吃饭，我会帮你留意香菜。')]:
                    decoded=s.k.symbolizer.interpret_expression(s.session,need['source_id'],text,frame['speech_meanings'])
                    errors=s.k.expression.check(text,decoded.get('proposal'),frame['speech_meanings'])
                    report['boundary'].append({'kind':kind,'text':text,'interpretation':decoded,'errors':errors})
                    report['checks'][kind+'_not_adopted']=decoded['status']=='interpreted' and bool(errors)
                    save()
                report['passed']=all(report['checks'].values())
    finally:
        if s:s.close()
        usage=[c.get('usage',{}) for c in report['calls']]
        ins=sum(c.get('prompt_tokens',0) for c in usage);outs=sum(c.get('completion_tokens',0) for c in usage)
        report['billing']={'calls':len(usage),'input_tokens':ins,'output_tokens':outs,'estimated_cny':(ins*.35+outs*1.4)/1e6,
            'unknown_usage':sum(not c.get('usage') and not c.get('blocked_before_send') for c in report['calls'])}
        report['ledger']=guard.summary();save()
    print(json.dumps({k:report[k] for k in ('checks','billing')},ensure_ascii=False))


if __name__=='__main__':main()
