"""Read-only history audit: stored decision -> delivery -> platform evidence."""
import argparse,json,sqlite3,sys,time,urllib.request
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def audit(out,since):
    out.mkdir(parents=True,exist_ok=True)
    session='sess_qq_1000000004_1000000011'
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row;c.execute('BEGIN')
        states={r['session_id']:json.loads(r['kernel_json']) for r in c.execute("SELECT session_id,kernel_json FROM cognitive_sessions WHERE kernel_json!='{}'")}
        calls=[dict(r) for r in c.execute('''SELECT l.call_id,l.source_id,l.purpose,l.error,l.created_at,m.prompt_tokens,m.completion_tokens
            FROM local_symbolization_calls l LEFT JOIN model_calls m ON m.call_id=l.call_id
            WHERE l.session_id=? AND l.created_at>=? ORDER BY l.created_at''',(session,since))]
        outgoing=[dict(r) for r in c.execute('SELECT outbound_id,source_event_id,content,status,platform_id,created_at FROM outbound_messages WHERE session_id=? AND created_at>=? ORDER BY created_at',(session,since))]
        transitions=[{**dict(r),'detail':json.loads(r['detail_json'])} for r in c.execute('SELECT id,kind,detail_json,created_at FROM kernel_transitions WHERE session_id=? AND created_at>=? ORDER BY created_at',(session,since))]
        input_states=[dict(r) for r in c.execute('SELECT status,COUNT(*) AS count FROM kernel_inputs GROUP BY status')]
    with urllib.request.urlopen('http://127.0.0.1:8000/api/runtime/status',timeout=12) as response:runtime=json.load(response)
    from run_snowluma_qq import settings,DEFAULT_SNOWLUMA
    listener,_=settings(DEFAULT_SNOWLUMA,'1000000004','1000000008',8000)
    request=urllib.request.Request('http://127.0.0.1:'+str(listener['port'])+'/get_friend_msg_history',
        data=json.dumps({'user_id':1000000011,'count':30,'message_id':0,'reverse_order':True}).encode(),
        headers={'Content-Type':'application/json','Authorization':'Bearer '+listener['accessToken']})
    with urllib.request.urlopen(request,timeout=12) as response:history=json.load(response)
    messages=history.get('data',{}).get('messages',[])
    ins=sum(r['prompt_tokens'] or 0 for r in calls);outs=sum(r['completion_tokens'] or 0 for r in calls)
    report={'checked_at':time.time(),'since':since,'session':session,'runtime':runtime,'input_states':input_states,
        'outgoing':outgoing,'transitions':transitions,'language_calls':calls,
        'usage':{'calls':len(calls),'input_tokens':ins,'output_tokens':outs,'known_estimated_cny':(ins*.35+outs*1.4)/1e6,
                 'unknown_usage':sum(not(r['prompt_tokens'] or r['completion_tokens']) for r in calls)},
        'session_state':states.get(session),
        'individual_sessions':[{'session':sid,'primary_configured':bool(s.get('primary')),
            'inquiries':[{k:n.get(k) for k in ('id','topic','status','wait_reason','contacts')} for n in s.get('needs',[]) if n.get('mode')=='inquiry']}
            for sid,s in states.items()],
        'platform_confirmation':[{'platform_id':r['platform_id'],'found':any(str(m.get('message_id'))==str(r['platform_id']) for m in messages)} for r in outgoing]}
    (out/'audit.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    (out/'platform-history.json').write_text(json.dumps(history,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'checked_at':report['checked_at'],'pid':runtime.get('pid'),'runtime_alive':runtime.get('runtime_alive'),
        'outgoing':outgoing,'platform_confirmation':report['platform_confirmation'],'usage':report['usage'],
        'primary_sessions':sum(s['primary_configured'] for s in report['individual_sessions'])},ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('output');parser.add_argument('--since',type=float,required=True)
    args=parser.parse_args();audit(Path(args.output).resolve(),args.since)
