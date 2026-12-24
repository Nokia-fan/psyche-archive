"""Read-only referent, understanding-change and feedback journal."""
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
        sessions=[]
        for row in c.execute("SELECT session_id,kernel_json FROM cognitive_sessions WHERE kernel_json!='{}'"):
            s=json.loads(row['kernel_json'])
            sessions.append({'session':row['session_id'],
                'references':list(s.get('contact_understandings',{}).values()),
                'reference_history':s.get('contact_understanding_history',[]),
                'discoveries':[{'need_id':n['id'],'focus':s['entities'].get(n['topic'],{}).get('name'),
                    'origin_source':n.get('source_id'),'encounter_bases':n.get('encounter_bases'),
                    'searches':[{**d,'topic_name':s['entities'].get(d['topic'],{}).get('name')} for d in n.get('discoveries',[])]}
                    for n in s.get('needs',[]) if n.get('mode')=='inquiry'],
                'shares':[{k:n.get(k) for k in ('id','source_id','status','phase','understanding_delta','expression_receipt','draft')} for n in s.get('needs',[]) if n.get('response_kind')=='share_learning'],
                'episodes':s.get('primary',{}).get('episodes',{})})
        events=[dict(r) for r in c.execute('SELECT session_id,kind,detail_json,created_at FROM kernel_transitions WHERE created_at>=? AND kind IN (?,?,?) ORDER BY created_at',
            (since,'contact_referent_understood','primary_feedback_integrated','contact_reference_requested'))]
        calls=[dict(r) for r in c.execute("SELECT call_id,source_id,error,created_at FROM local_symbolization_calls WHERE created_at>=? AND source_id LIKE 'contactmeaning_%' ORDER BY created_at",(since,))]
    report={'checked_at':time.time(),'since':since,'sessions':sessions,'events':events,'reference_calls':calls}
    tmp=out/'report.tmp';tmp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(out/'report.json')
    summary={'checked_at':report['checked_at'],'references':dict(Counter(r['status'] for s in sessions for r in s['references'])),
             'relations':dict(Counter(r.get('relation') for s in sessions for r in s['references'] if r['status']=='interpreted')),
             'calls':len(calls),'errors':dict(Counter(r['error'] for r in calls if r['error']))}
    with (out/'samples.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(summary,ensure_ascii=False)+'\n')
    print(json.dumps(summary,ensure_ascii=False),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('output');p.add_argument('--since',type=float,required=True);p.add_argument('--watch',action='store_true');a=p.parse_args()
    while True:
        try:sample(Path(a.output).resolve(),a.since)
        except Exception as e:print(type(e).__name__+': '+str(e),flush=True)
        if not a.watch:break
        time.sleep(30)
