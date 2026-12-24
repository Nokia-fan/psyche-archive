"""Read-only live behavior, concern chain and usage accounting."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import time

ROOT=Path(__file__).resolve().parents[1]


def sample(out,since):
    out.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row;c.execute('BEGIN')
        states={r['session_id']:json.loads(r['kernel_json']) for r in c.execute(
            "SELECT session_id,kernel_json FROM cognitive_sessions WHERE session_id LIKE 'sess_qq_%'")}
        actions=[dict(r) for r in c.execute('SELECT action_id,session_id,tool_name,status,params_json,timestamp FROM actions WHERE timestamp>=? ORDER BY timestamp',(since,))]
        calls=[dict(r) for r in c.execute('SELECT call_id,status,prompt_tokens,completion_tokens,error_message FROM model_calls WHERE timestamp>=?',(since,))]
        transitions=[dict(r) for r in c.execute("SELECT session_id,kind,detail_json,created_at FROM kernel_transitions WHERE created_at>=? AND kind LIKE 'concern_%' ORDER BY created_at",(since,))]
        outgoing=[dict(r) for r in c.execute('SELECT session_id,status,platform_id,content,created_at FROM outbound_messages WHERE created_at>=? ORDER BY created_at',(since,))]
    blocked=[r for r in calls if 'budget_denied:' in str(r.get('error_message'))]
    unknown=[r for r in calls if not (r['prompt_tokens'] or r['completion_tokens']) and r not in blocked]
    ins=sum(r['prompt_tokens'] or 0 for r in calls);outs=sum(r['completion_tokens'] or 0 for r in calls)
    report={'since':since,'checked_at':time.time(),'usage':{'rows':len(calls),'input_tokens':ins,'output_tokens':outs,
        'blocked_before_send':len(blocked),'unknown_usage_rows':len(unknown),
        'known_estimated_cny':(ins*.35+outs*1.4)/1e6,'pricing_basis':'historical assumed CNY/million input .35 output 1.4; not provider invoice'},
        'actions':actions,'outgoing':outgoing,'transitions':transitions,
        'individuals':[{ 'session':s,'concerns':v.get('concerns',{}),'means_experiences':v.get('means_experiences',[]),
            'preparations':[{k:n.get(k) for k in ('id','origin_inquiry','status','primary_episode','revision')}
                for n in v.get('needs',[]) if n.get('response_kind')=='prepare_material']}
            for s,v in states.items() if v.get('concerns')]}
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    compact={'time':report['checked_at'],'usage':report['usage'],'tools':dict(Counter(r['tool_name'] for r in actions)),
        'concern_events':len(transitions),'outgoing':len(outgoing),
        'preparations':dict(Counter(n['status'] for i in report['individuals'] for n in i['preparations']))}
    with (out/'timeline.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(compact,ensure_ascii=False)+'\n')
    print(json.dumps(compact,ensure_ascii=False),flush=True)
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('output');p.add_argument('--since',type=float,required=True);p.add_argument('--watch',action='store_true')
    a=p.parse_args()
    while True:
        sample(Path(a.output),a.since)
        if not a.watch:break
        time.sleep(30)
