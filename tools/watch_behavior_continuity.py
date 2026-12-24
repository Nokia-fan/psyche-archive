"""Read-only actual behavior journal: contacts, speech, reads and topic drift."""
import argparse
from datetime import datetime,timezone,timedelta
import json
import os
from pathlib import Path
import sqlite3
import time
from urllib.parse import urlsplit,parse_qs
ROOT=Path(__file__).resolve().parents[1]


def sample(out,since):
    out.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row;c.execute('BEGIN')
        states={r['session_id']:json.loads(r['kernel_json']) for r in c.execute("SELECT session_id,kernel_json FROM cognitive_sessions WHERE kernel_json!='{}'")}
        incoming=[dict(r) for r in c.execute("SELECT source_id,session_id,text,status,created_at FROM kernel_inputs WHERE origin='external' AND created_at>=? ORDER BY created_at",(since,))]
        outgoing=[dict(r) for r in c.execute('SELECT source_event_id,session_id,content,status,platform_id,created_at FROM outbound_messages WHERE created_at>=? ORDER BY created_at',(since,))]
        actions=[dict(r) for r in c.execute('SELECT action_id,session_id,tool_name,params_json,status,timestamp FROM actions WHERE timestamp>=? ORDER BY timestamp',(since,))]
        calls=[dict(r) for r in c.execute('SELECT prompt_tokens,completion_tokens FROM model_calls WHERE timestamp>=?',(since,))]
    events=[];questions={};repeats=[]
    for row in incoming:events.append({'kind':'received',**row})
    for row in outgoing:
        matching=[n for n in states.get(row['session_id'],{}).get('needs',[]) if n.get('draft')==row['content'] and n.get('source_id')==row['source_event_id']]
        event={'kind':'spoke',**row,'kernel_needs':[n['id'] for n in matching],
            'primary_episodes':[n.get('primary_episode') for n in matching if n.get('primary_episode')],
            'source_verification':'platform receipt' if row['platform_id'] else 'not yet confirmed'}
        if any(n.get('origin')=='kernel_inquiry_gap' for n in matching):
            key=(row['session_id'],''.join(row['content'].split()))
            if key in questions:repeats.append({'first':questions[key],'again':row['platform_id'],'question':row['content']})
            questions[key]=row['platform_id']
        events.append(event)
    for row in actions:
        params=json.loads(row.pop('params_json') or '{}');q=parse_qs(urlsplit(params.get('url','')).query)
        if row['tool_name']=='web_fetch':
            label=(q.get('srsearch') or q.get('titles') or [params.get('url')])[0]
            kind='searched' if 'srsearch' in q else 'read_web'
        else:label=params.get('path',row['tool_name']);kind='tool'
        events.append({'kind':kind,'target':label,'created_at':row.pop('timestamp'),**row})
    events.sort(key=lambda r:r['created_at'])
    ins=sum(r['prompt_tokens'] or 0 for r in calls);outs=sum(r['completion_tokens'] or 0 for r in calls)
    report={'checked_at':time.time(),'observer_pid':os.getpid(),'since':since,'events':events,'repeated_exact_questions':repeats,
        'usage':{'calls':len(calls),'input_tokens':ins,'output_tokens':outs,'known_estimated_cny':(ins*.35+outs*1.4)/1e6,
                 'unknown_usage':sum(not(r['prompt_tokens'] or r['completion_tokens']) for r in calls)}}
    lines=['# 实际行为连续性日志','','只读，不发消息、不调用模型。按实际说话、来信和工具接触记录；不以投入分数代替行为。',
        '精确重复问题提示不等于完整语义重复检测，转述与偏题仍须结合上下文审查。','']
    for event in events:
        stamp=datetime.fromtimestamp(event['created_at'],timezone(timedelta(hours=8))).strftime('%m-%d %H:%M:%S')
        body=event.get('content',event.get('text',event.get('target','')))
        lines.extend([f"- {stamp} {event['kind']} {event['session_id']}: {body}",
            '  '+json.dumps({k:v for k,v in event.items() if k in ('status','platform_id','action_id','kernel_needs','primary_episodes')},ensure_ascii=False)])
    lines.extend(['','## 已知消耗','',json.dumps(report['usage'],ensure_ascii=False),
        '', '沿用此前单价估算，非提供方账单；未知用量单列。'])
    for name,body in [('report.json',json.dumps(report,ensure_ascii=False,indent=2)),('LOG.md','\n'.join(lines))]:
        tmp=out/(name+'.tmp');tmp.write_text(body,encoding='utf-8');tmp.replace(out/name)
    summary={k:report[k] for k in ('checked_at','observer_pid','since','usage')}
    summary.update(incoming=len(incoming),outgoing=len(outgoing),actions=len(actions),exact_repeat_questions=len(repeats))
    (out/'status.json').write_text(json.dumps(summary,indent=2),encoding='utf-8');print(json.dumps(summary),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('output');p.add_argument('--since',type=float,required=True);p.add_argument('--watch',action='store_true');a=p.parse_args()
    while True:
        try:sample(Path(a.output).resolve(),a.since)
        except Exception as exc:
            print(type(exc).__name__+': '+str(exc),flush=True)
            if not a.watch:raise
        if not a.watch:break
        time.sleep(30)
