"""Trace actual discovery receipts to retained scoped reference experiences."""
import argparse
import json
from pathlib import Path
import sqlite3
import time

ROOT=Path(__file__).resolve().parents[1]


def audit(out,since):
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row;c.execute('BEGIN')
        states=[dict(r) for r in c.execute("SELECT session_id,kernel_json FROM cognitive_sessions WHERE kernel_json!='{}'")]
        actions={r['action_id']:dict(r) for r in c.execute('SELECT action_id,status,timestamp,tool_name FROM actions WHERE timestamp>=?',(since,))}
        feedback=[dict(r) for r in c.execute("SELECT source_id,text,status,created_at FROM kernel_inputs WHERE session_id=? AND origin='external' AND created_at>=? ORDER BY created_at",('sess_qq_1000000004_1000000011',since))]
        paths=[];expressions=[]
        for row in states:
            s=json.loads(row['kernel_json']);records=list(s.get('contact_understandings',{}).values())+s.get('contact_understanding_history',[])
            for n in s.get('needs',[]):
                if n.get('understanding_delta'):
                    messages=[dict(r) for r in c.execute('SELECT content,status,platform_id,created_at FROM outbound_messages WHERE session_id=? AND source_event_id=? AND created_at>=?',(row['session_id'],n['source_id'],since))]
                    expressions.append({'session':row['session_id'],'need':n['id'],'status':n['status'],'phase':n.get('phase'),
                        'delta':n['understanding_delta'],'actual_messages':messages})
                if n.get('mode')!='inquiry':continue
                for d in n.get('discoveries',[]):
                    action=actions.get(d['receipt_id'])
                    if not action:continue
                    matching=[r for r in records if r.get('referent')==d['topic']
                              and r.get('interpreted_at',float('inf'))<=action['timestamp']]
                    paths.append({'session':row['session_id'],'focus':s['entities'].get(n['topic'],{}).get('name'),
                        'inquiry_source':n.get('source_id'),'query':d.get('query'),'action':action,
                        'reference_paths':[{'request_id':r['request_id'],'material_receipt':r['receipt_id'],
                            'material_title':r['payload']['source']['title'],'relation':r['relation'],'basis':r['basis'],
                            'interpreted_focus':r['payload']['focus']['name'],
                            'source_links':[edge for edge in s.get('relations',[]) if edge.get('source_id')==r['request_id']],
                            'focus_relation':r.get('focus_relation'),'lived_links':r['payload']['focus']['lived_links']} for r in matching]})
    report={'checked_at':time.time(),'since':since,'scope':'actual discovery/expressions and retained reference path; not full causal ablation',
        'discoveries':paths,'expressions':expressions,'peer_feedback':feedback}
    out.parent.mkdir(parents=True,exist_ok=True);out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'queries':[{'query':r['query'],'status':r['action']['status'],'scoped_reference_path':bool(r['reference_paths'])} for r in paths],
        'expressions_with_delta':len(expressions),'sent_with_delta':sum(bool(r['actual_messages']) for r in expressions),
        'latest_peer_feedback':feedback[-4:]},ensure_ascii=False))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('output');p.add_argument('--since',type=float,required=True);a=p.parse_args()
    audit(Path(a.output).resolve(),a.since)
