"""Read-only cross-session evidence of initiative; never sends or calls LLMs."""
import argparse,json,os,sqlite3,time
from collections import Counter
from datetime import datetime,timezone,timedelta
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def sample(out,since):
    out.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row;c.execute('BEGIN')
        transitions=[{**dict(r),'detail':json.loads(r['detail_json'])} for r in c.execute('SELECT session_id,kind,detail_json,created_at FROM kernel_transitions WHERE created_at>=? ORDER BY created_at',(since,))]
        actions=[{**dict(r),'params':json.loads(r['params_json'] or '{}'),'receipt':json.loads(r['result_json'] or '{}')} for r in c.execute('SELECT action_id,session_id,tool_name,params_json,status,result_json,timestamp FROM actions WHERE timestamp>=? ORDER BY timestamp',(since,))]
        states={r['session_id']:json.loads(r['kernel_json']) for r in c.execute("SELECT session_id,kernel_json FROM cognitive_sessions WHERE kernel_json!='{}'")}
        calls=[dict(r) for r in c.execute('''SELECT l.call_id,l.session_id,l.source_id,l.purpose,l.error,l.created_at,m.prompt_tokens,m.completion_tokens
            FROM local_symbolization_calls l LEFT JOIN model_calls m ON m.call_id=l.call_id WHERE l.created_at>=? ORDER BY l.created_at''',(since,))]
        outgoing=[dict(r) for r in c.execute('SELECT session_id,source_event_id,content,status,platform_id,created_at FROM outbound_messages WHERE created_at>=? ORDER BY created_at',(since,))]
        incoming=[dict(r) for r in c.execute('SELECT event_id,sender_id,timestamp FROM inbound_events WHERE timestamp>=? ORDER BY timestamp',(since,))]
    ins=sum(r['prompt_tokens'] or 0 for r in calls);outs=sum(r['completion_tokens'] or 0 for r in calls)
    inquiries=[{'session':sid,'name':s['entities'].get(n['topic'],{}).get('name'),**{k:n.get(k) for k in ('id','origin','status','wait_reason','question','evidence_refs')},
        'contacts':len(n.get('contacts',[])),'observed_quotes':len(n.get('knowledge',{}))} for sid,s in states.items() for n in s.get('needs',[]) if n.get('mode')=='inquiry']
    report={'checked_at':time.time(),'since':since,'pid':os.getpid(),'transitions':transitions,'actions':actions,
        'language_calls':calls,'incoming':incoming,'outgoing':outgoing,'inquiries':inquiries,
        'usage':{'calls':len(calls),'input_tokens':ins,'output_tokens':outs,'known_estimated_cny':(ins*.35+outs*1.4)/1e6,
            'unknown_usage':sum(not(r['prompt_tokens'] or r['completion_tokens']) for r in calls)},
        'transition_counts':dict(Counter(t['kind'] for t in transitions))}
    lines=['# 自主过程实际观察','',datetime.fromtimestamp(report['checked_at'],timezone(timedelta(hours=8))).isoformat(),'',
        '只读观察，不调用模型、不发送消息。没有新来信不等于所有行为都已证明自主；下列选择仍须追溯来源。','',
        f'本窗口来信 {len(incoming)} 条；外发 {len(outgoing)} 条；工具操作 {len(actions)} 项；局部语言调用 {len(calls)} 次。','',
        '## 实际选择与反馈','']
    selected={'encounter_questions_formed','operation_selected','interest_source_discovery','contact_experience_integrated',
        'inquiry_quiescence','inquiry_person_contact_selected','ongoing_concern_revisited','expression_selected','expression_meaning_not_adopted'}
    for t in transitions:
        if t['kind'] not in selected:continue
        lines.extend(['- '+datetime.fromtimestamp(t['created_at'],timezone(timedelta(hours=8))).strftime('%H:%M:%S')+' '+t['session_id']+' '+t['kind'],
            '```json',json.dumps(t['detail'],ensure_ascii=False),'```',''])
    lines.extend(['## 探索现状','',json.dumps(inquiries,ensure_ascii=False,indent=2),'','## 消耗','',json.dumps(report['usage'],ensure_ascii=False),
        '', '按此前用户单价估算，非提供方账单。未知用量另列。原文引用数量不等于理解或成长程度。'])
    for name,body in [('report.json',json.dumps(report,ensure_ascii=False,indent=2)),('LOG.md','\n'.join(lines))]:
        tmp=out/(name+'.tmp');tmp.write_text(body,encoding='utf-8');tmp.replace(out/name)
    status={k:report[k] for k in ('pid','checked_at','since','transition_counts','usage')}
    (out/'status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'actions':len(actions),'outgoing':len(outgoing),'incoming':len(incoming),'usage':report['usage']}),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('output');p.add_argument('--since',type=float,required=True);p.add_argument('--watch',action='store_true');args=p.parse_args()
    while True:
        try:sample(Path(args.output).resolve(),args.since)
        except Exception as exc:print(type(exc).__name__+': '+str(exc),flush=True)
        if not args.watch:break
        time.sleep(30)
