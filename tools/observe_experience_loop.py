"""Read-only evidence for experience -> choice -> action -> feedback continuity.

No synthetic messages, model calls or edits to the individual's state.
"""
import argparse
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from psyche.service_monitor import probe_services,request_json


def sample(since):
    report={'checked_at':time.time(),'since':since,'observer_pid':os.getpid(),'read_only':True}
    report['health']=probe_services(ROOT)
    try:report['runtime']=request_json('http://127.0.0.1:8000/api/runtime/status',timeout=10)
    except Exception as exc:report['runtime_error']=type(exc).__name__
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row;c.execute('BEGIN')
        report['individuals']=[]
        for row in c.execute("select session_id,kernel_json from cognitive_sessions where session_id like 'sess_qq_%'"):
            state=json.loads(row['kernel_json'])
            needs=[]
            for n in state['needs']:
                if n.get('mode') in ('inquiry','relational') or n.get('expression_origin')=='kernel_self_continuation':
                    needs.append({k:n.get(k) for k in ('id','mode','status','origin','question','person','topic','source_id',
                        'evidence_refs','encounter_bases','contacts','reflection','revision','reviews','understanding_delta',
                        'expression_receipt','wait_reason','primary_episode') if k in n})
            report['individuals'].append({'session':row['session_id'],'version':state.get('version'),'needs':needs,
                'attention':state.get('ongoing_attention',{}),'recent_traces':state.get('primary',{}).get('traces',[])[-20:]})
        report['actions']=[dict(r) for r in c.execute('select action_id,session_id,tool_name,status,timestamp from actions where timestamp>=? order by timestamp',(since,))]
        report['outgoing']=[dict(r) for r in c.execute('select session_id,source_event_id,content,status,platform_id,created_at from outbound_messages where created_at>=? order by created_at',(since,))]
        calls=[dict(r) for r in c.execute('select status,prompt_tokens,completion_tokens,error_message,timestamp from model_calls where timestamp>=?',(since,))]
        ins=sum(r['prompt_tokens'] or 0 for r in calls);outs=sum(r['completion_tokens'] or 0 for r in calls)
        blocked=[r for r in calls if 'budget_denied:' in str(r['error_message'])]
        unknown=[r for r in calls if not (r['prompt_tokens'] or r['completion_tokens']) and r not in blocked]
        report['usage']={'call_rows':len(calls),'input_tokens':ins,'output_tokens':outs,'known_tokens':ins+outs,
            'unknown_usage_rows':len(unknown),'blocked_before_send':len(blocked),'known_estimated_cny':(ins*.35+outs*1.4)/1e6,
            'basis':'historical assumed rates; not provider invoice'}
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path);parser.add_argument('--since',type=float,required=True)
    parser.add_argument('--watch',action='store_true');args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    while True:
        try:
            report=sample(args.since)
            temporary=args.output/'latest.tmp';temporary.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            os.replace(temporary,args.output/'latest.json')
            runtime=report.get('runtime',{})
            row={'checked_at':report['checked_at'],'observer_pid':os.getpid(),
                'services':{k:v['state'] for k,v in report['health']['services'].items()},
                'runtime_error':report.get('runtime_error'),'service_pid':runtime.get('pid'),
                'loaded_source_fingerprint':runtime.get('loaded_source_fingerprint'),
                'usage':report['usage'],'action_count':len(report['actions']),'outgoing_count':len(report['outgoing']),
                'individual_versions':{i['session']:i['version'] for i in report['individuals']}}
        except Exception as exc:row={'checked_at':time.time(),'observer_pid':os.getpid(),'sample_error':type(exc).__name__}
        with (args.output/'timeline.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(row,ensure_ascii=False)+'\n')
        print(json.dumps(row,ensure_ascii=False),flush=True)
        if not args.watch:break
        time.sleep(30)


if __name__=='__main__':main()
