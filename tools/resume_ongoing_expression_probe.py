"""Resume the same isolated individual; never replay input or reset spending."""
import io,json,os,sys,time,urllib.request
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport


def main():
    original=Path(sys.argv[1]).resolve();out=Path(sys.argv[2]).resolve();out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))['llm']
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    card['self_concept']+='\n【隔离实验兴趣】我喜欢植物，想理解植物。'
    profile=sys.argv[3] if len(sys.argv)>3 else 'daily-dialogue-20261115'
    limits=(600000,220) if profile=='daily-dialogue-20261115-extension' else (500000,200)
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model='deepseek-flash',base_url=live['openai_base_url'],authorized_profile=profile,token_limit=limits[0],call_limit=limits[1])
    report={'started_at':time.time(),'original':str(original),'calls':[],'steps':[],'checks':{}};s=None
    def save():(out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    def open_subject():
        s=Subject(original/'individual',card=card)
        s.orch.ego.config.remote_calls_enabled=True
        s.orch.ego.config.openai_api_key=live.get('openai_api_key') or os.environ['OPENAI_API_KEY']
        return s
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def metered(req,*args,**kwargs):
                if len(report['calls'])>=6:raise RuntimeError('resume call cap reached')
                n=len(report['calls'])+1;entry={'number':n};report['calls'].append(entry)
                (out/f'request-{n}.json').write_bytes(req.data)
                try:
                    with transport(req,*args,**kwargs) as response:body=response.read()
                    (out/f'response-{n}.json').write_bytes(body);entry['usage']=json.loads(body).get('usage');return io.BytesIO(body)
                except Exception as exc:entry.update(error=type(exc).__name__,blocked_before_send=type(exc).__name__=='TrialBudgetExceeded');raise
                finally:save();print(json.dumps(entry),flush=True)
            with patch('urllib.request.urlopen',side_effect=metered):
                s=open_subject();before=s.messages();report['before']=before
                with s.orch.db._get_connection() as c:inbound=c.execute('SELECT COUNT(*) FROM inbound_events').fetchone()[0]
                deadline=time.time()+180
                while time.time()<deadline and len(report['calls'])<6:
                    if any(c.get('blocked_before_send') for c in report['calls']):break
                    step=s.turn();report['steps'].append({k:v for k,v in step.items() if k!='proposal'});save()
                    if len(s.messages())>len(before):break
                    if not step.get('handled'):time.sleep(.5)
                report['messages']=s.messages();later=report['messages'][len(before):]
                report['checks']['later_expression_uses_actual_reading']=any('叶绿素' in m['content'] or '适当的水' in m['content'] for m in later)
                with s.orch.db._get_connection() as c:
                    report['checks']['later_expression_without_new_message']=bool(later) and c.execute('SELECT COUNT(*) FROM inbound_events').fetchone()[0]==inbound
                count=len(s.messages());s.close();s=open_subject();s.orch.ego.config.remote_calls_enabled=False
                for _ in range(6):s.turn()
                report['checks']['restart_does_not_replay_completed_expression']=len(s.messages())==count
                report['passed']=all(report['checks'].values())
    finally:
        if s:s.close()
        usage=[c.get('usage',{}) for c in report['calls']];ins=sum(u.get('prompt_tokens',0) for u in usage);outs=sum(u.get('completion_tokens',0) for u in usage)
        report['billing']={'actual_requests':sum(not c.get('blocked_before_send') for c in report['calls']),
            'input_tokens':ins,'output_tokens':outs,'estimated_cny':(ins*.35+outs*1.4)/1e6,
            'unknown_usage':sum(not c.get('usage') and not c.get('blocked_before_send') for c in report['calls'])}
        report['ledger']=guard.summary();save()
    print(json.dumps({k:report.get(k) for k in ('checks','billing','passed')},ensure_ascii=False))


if __name__=='__main__':main()
