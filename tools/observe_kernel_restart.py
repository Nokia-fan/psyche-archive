"""Read-only snapshots of the restarted kernel and metered production calls."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from psyche.service_monitor import probe_services


def snapshot(folder):
    baseline=json.loads((folder/'baseline.json').read_text(encoding='utf-8'))
    report=probe_services()
    db=sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    try:
        calls=[dict(r) for r in db.execute('SELECT caller,status,prompt_tokens,completion_tokens,input_summary,error_message,timestamp FROM model_calls WHERE timestamp>=? ORDER BY timestamp',(baseline['at'],))]
        sessions=[]
        for row in db.execute("SELECT session_id,kernel_json FROM cognitive_sessions WHERE kernel_json!='{}'"):
            state=json.loads(row['kernel_json'])
            sessions.append({'session_id':row['session_id'],'version':state['version'],
                'persona_compiled':bool(state.get('persona_source')),
                'needs_by_mode':dict(Counter(n['mode'] for n in state['needs'])),
                'needs_by_status':dict(Counter(n['status'] for n in state['needs'])),
                'assertions':len(state.get('assertions',[])),
                'relations':len(state.get('relations',[])),
                'inquiry_contacts':sum(len(n.get('contacts',[])) for n in state['needs'] if n['mode']=='inquiry')})
        report['kernel_sessions']=sessions
        report['inputs']=[dict(r) for r in db.execute('SELECT origin,status,COUNT(*) count,SUM(attempts) attempts FROM kernel_inputs GROUP BY origin,status')]
        report['recent_errors']=[dict(r) for r in db.execute('SELECT origin,error,attempts,retry_after FROM kernel_inputs WHERE error IS NOT NULL ORDER BY retry_after DESC LIMIT 5')]
        report['new_expressions']=[dict(r) for r in db.execute('SELECT status,COUNT(*) count FROM expression_intents WHERE created_at>=? GROUP BY status',(baseline['at'],))]
        report['transitions']=dict(db.execute('SELECT kind,COUNT(*) FROM kernel_transitions WHERE created_at>=? GROUP BY kind',(baseline['at'],)))
        ins=sum(c['prompt_tokens'] for c in calls);outs=sum(c['completion_tokens'] for c in calls)
        reservations=[dict(r) for r in db.execute('SELECT category,status,usage_known,COUNT(*) count,SUM(actual_units) actual,SUM(reserved_units) reserved FROM budget_reservations WHERE created_at>=? GROUP BY category,status,usage_known',(baseline['at'],))]
        attempted=sum(r['count'] for r in reservations if r['category']=='model_calls')
        unknown=sum(r['count'] for r in reservations if r['category']=='input_tokens' and not r['usage_known'])
        report['billing']={'calls':len(calls),'input_tokens':ins,'output_tokens':outs,'total_tokens':ins+outs,
            'attempted_requests':attempted,'unknown_usage_requests':unknown,'reservations':reservations,
            'estimated_cny':(ins*.35+outs*1.4)/1e6,'basis':'historical user supplied rates, not invoice',
            'statuses':dict(Counter(c['status'] for c in calls)),'records':calls}
    finally:db.close()
    (folder/'latest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    with (folder/'snapshots.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(report,ensure_ascii=False)+'\n')
    print(json.dumps({'at':report['checked_at'],'services':{k:v['state'] for k,v in report['services'].items()},
        'kernel':report['services']['psyche'].get('local_kernel'),
        'billing':{k:v for k,v in report['billing'].items() if k!='records'},
        'errors':report['recent_errors'],'sessions':sessions},ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--samples',type=int,default=1)
    parser.add_argument('--interval',type=float,default=15)
    args=parser.parse_args()
    for i in range(args.samples):
        if i:time.sleep(args.interval)
        snapshot(args.folder.resolve())
