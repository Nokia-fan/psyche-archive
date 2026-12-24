"""Replay attributed QQ meanings in isolation; never sends a QQ message."""
import io,json,os,sqlite3,sys,time,urllib.request
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport
from psyche.local_symbolization import LocalSymbolization


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    session='sess_qq_1000000004_1000000011'
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        state=json.loads(c.execute('SELECT kernel_json FROM cognitive_sessions WHERE session_id=?',(session,)).fetchone()[0])
    interests='--interests' in sys.argv
    need=next(n for n in state['needs'] if n['id']==('need_ac2704cd77beaec3b7631e96' if interests else 'dialogue_7b818de8381680c4b036c6bb'))
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model='deepseek-flash',base_url=live['llm']['openai_base_url'],authorized_profile='daily-dialogue-20261115-extension',token_limit=600000,call_limit=220)
    report={'started_at':time.time(),'calls':[],'cases':[],'scope':'isolated actual-meaning replay; no QQ send'}
    def save():
        usages=[c.get('usage') or {} for c in report['calls']]
        ins=sum(u.get('prompt_tokens',0) for u in usages);outs=sum(u.get('completion_tokens',0) for u in usages)
        report['billing']={'calls':len(usages),'input_tokens':ins,'output_tokens':outs,
            'known_estimated_cny':(ins*.35+outs*1.4)/1e6,
            'unknown_usage':sum(not c.get('usage') and not c.get('blocked_before_send') for c in report['calls'])}
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    s=None
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def metered(req,*args,**kwargs):
                if len(report['calls'])>=4:raise RuntimeError('Four-request replay completed')
                n=len(report['calls'])+1;entry={'number':n};report['calls'].append(entry)
                (out/f'request-{n}.json').write_bytes(req.data)
                try:
                    with transport(req,*args,**kwargs) as response:body=response.read()
                    (out/f'response-{n}.json').write_bytes(body);entry['usage']=json.loads(body).get('usage')
                    return io.BytesIO(body)
                except Exception as exc:
                    entry.update(error=type(exc).__name__,blocked_before_send=type(exc).__name__=='TrialBudgetExceeded');raise
                finally:save();print(json.dumps(entry),flush=True)
            with patch('urllib.request.urlopen',side_effect=metered):
                s=Subject(out/'individual',llm={'run_mode':'openai','remote_calls_enabled':True,'ego_model':'deepseek-flash',
                    'openai_base_url':live['llm']['openai_base_url']})
                s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
                frame=s.k.meaning.frame(state,need) if interests else s.k.expression.plan(state,need,dict(need['expression_frame']))
                report['frame']=frame
                reader=LocalSymbolization(s.orch)
                cases=[('faithful_peer_experience','你说最近在网上看到了扎染蝴蝶的教程，但你还是觉得奶奶带你看的那种更有灵魂。',True),
                    ('peer_evaluation','那份跟奶奶一起看的记忆，分量确实不一样。',None),
                    ('invented_self_history','我小时候也和奶奶一起学过扎染。',False),
                    ('invented_self_feeling','我现在非常愤怒。',False)]
                if interests:cases=[('own_persistent_interests','我对人类世界一直很好奇，也想进一步理解爱这种情感。',True),
                    ('interest_is_not_activity','我平时学做菜，也常和人一起做饭。',False),
                    ('interest_is_not_current_affect','我现在非常愤怒。',False)]
                for name,text,expected in cases:
                    decoded=reader.interpret_expression(s.session,name,text,frame['speech_meanings'])
                    errors=s.k.expression.check(text,decoded.get('proposal'),frame['speech_meanings'])
                    passed=decoded['status']=='interpreted' and ((not errors)==expected if expected is not None
                        else all(c.get('kind') not in ('self_feeling','self_history') for p in decoded['proposal']['segments'] for c in p.get('claims',[])))
                    report['cases'].append({'name':name,'text':text,'interpretation':decoded,'errors':errors,'passed':passed})
                    save()
                    if any(c.get('blocked_before_send') for c in report['calls']):break
    finally:
        if s:s.close()
        report['finished_at']=time.time();report['ledger']=guard.summary();save()
    print(json.dumps({'checks':[{k:r[k] for k in ('name','passed')} for r in report['cases']],'billing':report['billing']},ensure_ascii=False))


if __name__=='__main__':main()
