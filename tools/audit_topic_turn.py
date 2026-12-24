"""Read-only accounting and causal snapshots for the live topic-turn repair."""
import argparse
from collections import Counter
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import sqlite3
import time

ROOT=Path(__file__).resolve().parents[1]
PEER='sess_qq_1000000004_1000000011'
HOME='sess_qq_1000000004_1000000008'


def sample(out,since):
    out.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row;c.execute('BEGIN')
        states={r['session_id']:json.loads(r['kernel_json']) for r in c.execute(
            'SELECT session_id,kernel_json FROM cognitive_sessions WHERE session_id IN (?,?)',(PEER,HOME))}
        calls=[dict(r) for r in c.execute('''SELECT m.call_id,m.status,m.prompt_tokens,m.completion_tokens,
            m.error_message,m.timestamp,l.purpose,l.error FROM model_calls m
            LEFT JOIN local_symbolization_calls l ON l.call_id=m.call_id WHERE m.timestamp>=?''',(since,))]
        transitions=[dict(r) for r in c.execute('SELECT kind,detail_json,created_at,session_id FROM kernel_transitions WHERE created_at>=? ORDER BY created_at',(since,))]
        outgoing=[dict(r) for r in c.execute('SELECT source_event_id,session_id,content,status,platform_id,created_at FROM outbound_messages WHERE created_at>=? ORDER BY created_at',(since,))]
    blocked=[r for r in calls if 'budget_denied:' in str(r['error_message']) or 'budget_denied:' in str(r['error'])]
    unknown=[r for r in calls if not (r['prompt_tokens'] or r['completion_tokens']) and r not in blocked]
    ins=sum(r['prompt_tokens'] or 0 for r in calls);outs=sum(r['completion_tokens'] or 0 for r in calls)
    peer=states.get(PEER,{});home=states.get(HOME,{})
    changes=[]
    for row in transitions:
        if row['kind'] not in {'encounter_closure_reconnected','encounter_question_support_revised',
            'source_candidates_understood','expression_meaning_not_adopted','expression_meaning_adopted',
            'interest_continuation_reconciled','observation_language_demand_revised','inquiry_quiescence'}:continue
        detail=json.loads(row.pop('detail_json'));changes.append({**row,'detail':detail})
    report={'checked_at':time.time(),'since':since,
        'usage':{'recorded_rows':len(calls),'blocked_before_send_rows':len(blocked),
            'unknown_usage_rows_excluding_blocked':len(unknown),'input_tokens':ins,'output_tokens':outs,
            'known_estimated_cny':(ins*.35+outs*1.4)/1e6,'statuses':dict(Counter(r['status'] for r in calls))},
        'outgoing':outgoing,'changes':changes,'encounter_closures':peer.get('encounter_closures_applied',{}),
        'inquiries':[{'id':n['id'],'topic':home['entities'].get(n['topic'],{}).get('name'),
            **{k:n.get(k) for k in ('status','wait_reason','origin','encounter_bases','contacts')}}
            for n in home.get('needs',[]) if n.get('mode')=='inquiry'],
        'source_catalogs':list(home.get('source_catalogs',{}).values())}
    (out/'audit.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    stamp=lambda t:datetime.fromtimestamp(t,timezone(timedelta(hours=8))).isoformat()
    lines=['# 换话题后的内核与实际表达核对','',f'检查时间：{stamp(report["checked_at"])}',
        '','本文件只读采样；意图、理解和实际平台回执分别记录。','',
        '## 生产消耗','',json.dumps(report['usage'],ensure_ascii=False),
        '','估价沿用先前输入 0.35、输出 1.4 元/百万 token；非提供方账单。预算拦截不算实际网络调用。',
        '','## 当前探索','']
    for n in report['inquiries']:
        lines.append(f'- {n["topic"]}：{n["status"]}；等待依据 {n["wait_reason"]}；实际接触 {len(n["contacts"] or [])} 次。')
    lines.extend(['','## 实际发出',''])
    for r in outgoing:lines.append(f'- {stamp(r["created_at"])} {r["session_id"]}：{r["content"]}；状态 {r["status"]}，平台 ID {r["platform_id"]}')
    if not outgoing:lines.append('本采样窗口尚无新发送记录，不能以内部进展代替。')
    lines.extend(['','## 理解与状态转换（不是发送）',''])
    for r in changes:lines.append(f'- {stamp(r["created_at"])} {r["kind"]}：'+json.dumps(r['detail'],ensure_ascii=False))
    (out/'LOG.md').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps({'checked_at':report['checked_at'],'usage':report['usage'],'outgoing':outgoing,
        'kernel_changes':len(changes),'closure_count':len(report['encounter_closures'])},ensure_ascii=False),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('output');p.add_argument('--since',type=float,required=True)
    p.add_argument('--watch',action='store_true');a=p.parse_args()
    while True:
        try:sample(Path(a.output).resolve(),a.since)
        except Exception as e:
            print(type(e).__name__+': '+str(e),flush=True)
            if not a.watch:raise
        if not a.watch:break
        time.sleep(30)
