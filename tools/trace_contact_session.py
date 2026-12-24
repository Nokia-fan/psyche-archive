"""Read-only causal journal for one real contact observation; no model or sends."""
import argparse,json,os,sqlite3,time
from datetime import datetime,timezone,timedelta
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
ZONE=timezone(timedelta(hours=8))


def stamp(value):return datetime.fromtimestamp(value,ZONE).strftime('%m-%d %H:%M:%S')


def sample(out):
    admission=json.loads((out/'contact-request.json').read_text(encoding='utf-8'))
    since=admission['started_at'];session=admission['request']['session_id']
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row;c.execute('BEGIN')
        state=json.loads(c.execute('SELECT kernel_json FROM cognitive_sessions WHERE session_id=?',(session,)).fetchone()[0])
        binding=c.execute('SELECT * FROM session_bindings WHERE internal_session_id=?',(session,)).fetchone()
        incoming=[dict(r) for r in c.execute('SELECT event_id,content,timestamp FROM inbound_events WHERE sender_id=? AND bot_account=? AND timestamp>=? ORDER BY timestamp',(binding['sender_id'],binding['bot_account'],since))]
        outgoing=[dict(r) for r in c.execute('SELECT outbound_id,source_event_id,content,status,platform_id,created_at FROM outbound_messages WHERE session_id=? AND created_at>=? ORDER BY created_at',(session,since))]
        transitions=[{**dict(r),'detail':json.loads(r['detail_json'])} for r in c.execute('SELECT id,kind,detail_json,created_at FROM kernel_transitions WHERE session_id=? AND created_at>=? ORDER BY created_at',(session,since))]
        calls=[dict(r) for r in c.execute('''SELECT l.call_id,l.source_id,l.purpose,l.error,l.created_at,m.prompt_tokens,m.completion_tokens
            FROM local_symbolization_calls l LEFT JOIN model_calls m ON m.call_id=l.call_id WHERE l.session_id=? AND l.created_at>=? ORDER BY l.created_at''',(session,since))]
        jobs=[dict(r) for r in c.execute('SELECT job_id,session_id,source_id,purpose,status,created_at,completed_at FROM kernel_language_jobs WHERE created_at>=? ORDER BY created_at',(since,))] if c.execute("SELECT 1 FROM sqlite_master WHERE name='kernel_language_jobs'").fetchone() else []
        progress=[dict(r) for r in c.execute("SELECT id,session_id,kind,created_at FROM kernel_transitions WHERE created_at>=? AND kind IN ('need_satisfied','operation_selected','encounter_appraised','association_integrated_into_encounter','contact_considered','primary_investment_selected','expression_selected','internal_understanding_formed') ORDER BY created_at",(since,))]
    baseline=json.loads((out/'baseline-kernel.json').read_text(encoding='utf-8')).get(session,{})
    delta={field:{'before':len(baseline.get(field,[])),'after':len(state.get(field,[])),
        'added_or_changed':[item for item in state.get(field,[]) if item not in baseline.get(field,[])]}
        for field in ('assertions','relations','needs','contact_experiences')}
    ins=sum(r['prompt_tokens'] or 0 for r in calls);outs=sum(r['completion_tokens'] or 0 for r in calls)
    report={'checked_at':time.time(),'session':session,'origin':admission,'incoming':incoming,'outgoing':outgoing,
        'transitions':transitions,'memory_and_needs':delta,'ongoing_attention':state.get('ongoing_attention',{}),
        'primary':state.get('primary'),'language_jobs':jobs,
        'local_progress_during_language':[{'job_id':j['job_id'],'transition':p} for j in jobs for p in progress
            if j['created_at']<=p['created_at']<=(j['completed_at'] or time.time()) and j['status']!='interrupted'],
        'language_calls':calls,'usage':{'calls':len(calls),'input_tokens':ins,'output_tokens':outs,
            'known_estimated_cny':(ins*.35+outs*1.4)/1e6,'unknown_usage':sum(not(r['prompt_tokens'] or r['completion_tokens']) for r in calls)}}
    findings=[]
    observed_sources={r['event_id'] for r in incoming}
    waiting_all=[n for n in state['needs'] if n.get('status')=='waiting' and n.get('wait_reason')=='wait_for_relationship']
    waiting=[n for n in waiting_all if observed_sources.intersection({n['source_id'],*n.get('evidence_refs',[])})]
    report['older_waiting_associations']=[{'need_id':n['id'],'source_id':n['source_id']} for n in waiting_all if n not in waiting]
    if waiting and incoming and outgoing:
        findings.append({'kind':'relationship_label_gate_after_observed_exchange','need_ids':[n['id'] for n in waiting],
            'meaning':'已有实际往来，但联想表达仍等待关系标签；记录决策路径差异，不自动补关系。'})
    stalled=[n for n in state['needs'] if n.get('status')=='open' and n.get('phase')=='interpret_expression']
    for need in stalled:
        errors=[c for c in calls if c['source_id']==need.get('source_id') and c['purpose']=='interpret_expression' and c['error']]
        if len(errors)>=2:findings.append({'kind':'selected_expression_waiting_for_language','need_id':need['id'],
            'errors':len(errors),'first_failure_at':errors[0]['created_at'],
            'meaning':'该项内核已有表达决定，但语言读回连续失败；该项尚未实际表达，不能据此推断其他工作也已停下。'})
    rejected=[t for t in transitions if t['kind']=='expression_meaning_not_adopted']
    if rejected:findings.append({'kind':'semantic_attribution_requires_review','transitions':[t['id'] for t in rejected],
        'meaning':'未采纳可能包含真实越界或语义误判，日志不能把所有拒绝都当作正确。'})
    if not state.get('primary'):findings.append({'kind':'primary_not_connected','meaning':'当前会话没有 PrimaryProcess 感知反馈链。'})
    report['review_findings']=findings
    lines=['# 小麦真实接触：内核观察日志','',f'更新时间：{stamp(report["checked_at"])}（UTC+8）。进程 {os.getpid()} 每 30 秒只读刷新，不调用模型，不发送消息。','',
        '本次开场源于用户授权。是否联系、记忆线索与问题由内核选择；最初 LLM 改写未获采纳，最终开场是本地精确表达内核已选问题。后续自由语言仍使用 LLM 措辞与语义读回。不能把此次开场统计为无外部推动的自主起意。','',
        '## 实际交流与回执','']
    transcript=[(r['timestamp'],'小麦',r['content'],r['event_id']) for r in incoming]
    transcript += [(r['created_at'],'phi / '+r['status'],r['content'],str(r['platform_id'] or r['outbound_id'])) for r in outgoing]
    for at,speaker,text,ref in sorted(transcript):lines.extend([f'- {stamp(at)} **{speaker}**：{text.replace(chr(10)," / ")}（记录 `{ref}`）',''])
    if not transcript:lines.extend(['尚无此次授权之后的实际发出或来信记录。',''])
    lines.extend(['accepted 表示平台接受，不代表对方已读；平台历史回读另存 bridge-receipt.json。','', '## 内核因果链',''])
    selected={'contact_opportunity_admitted','contact_considered','encounter_appraised','ongoing_concern_revisited',
        'meaning_expression_selected','kernel_question_realized','kernel_meanings_realized','expression_meaning_not_adopted','expression_meaning_adopted','expression_selected',
        'internal_understanding_formed','primary_perception','primary_investment_selected','association_integrated_into_encounter',
        'association_context_revised','dialogue_context_link_withdrawn'}
    for row in transitions:
        if row['kind'] not in selected:continue
        detail=row['detail'];summary={k:v for k,v in detail.items() if k not in ('frame','instruction')}
        if detail.get('frame'):
            f=detail['frame'];summary['frame']={k:f.get(k) for k in ('intent','question','evidence','speech_meanings')}
        lines.extend([f'### {stamp(row["created_at"])} {row["kind"]}', '', '```json',json.dumps(summary,ensure_ascii=False,indent=2),'```',''])
    lines.extend(['## 持续结构检查（不是自动语义裁判）',''])
    for finding in findings:lines.extend(['- '+finding['kind']+'：'+finding['meaning'],''])
    lines.extend([f'- 语言任务等待期间已观察到的本地进展记录：{len(report["local_progress_during_language"])} 条；跨会话详细对应见 core-report.json。零条表示该时段未观察到，不代表本地工作被阻塞。',''])
    lines.extend(['## 记忆与局部语言消耗',''])
    for field,d in delta.items():lines.append(f'- {field}：{d["before"]} → {d["after"]}；新增或改变 {len(d["added_or_changed"])} 条。数量不能代替对决策影响的验证。')
    lines.extend([f'- PrimaryProcess：{"已配置，详见 core-report.json" if state.get("primary") else "未配置，不能声称去符号化层已有成长"}。',
        f'- 局部语言调用 {len(calls)} 次，输入 {ins}、输出 {outs} tokens；已知估算 ¥{report["usage"]["known_estimated_cny"]:.6f}，未知用量 {report["usage"]["unknown_usage"]} 条。按此前用户单价估算，非提供方账单。','',
        '这里只采集事实和可追溯因果，不自动认证情绪真实性，也不把措辞不自然视为内核错误。完整差异和每次调用来源见 core-report.json，原始增量见 observations.jsonl。',''])
    for name,body in [('core-report.json',json.dumps(report,ensure_ascii=False,indent=2)),('CORE_LOG.md','\n'.join(lines))]:
        temp=out/(name+'.tmp');temp.write_text(body,encoding='utf-8');temp.replace(out/name)
    (out/'core-journal-status.json').write_text(json.dumps({'pid':os.getpid(),'checked_at':time.time(),'incoming':len(incoming),'outgoing':len(outgoing),'calls':len(calls),'model_calls_by_journal':0},indent=2),encoding='utf-8')
    return {'incoming':len(incoming),'outgoing':len(outgoing),'calls':len(calls)}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('output');parser.add_argument('--watch',action='store_true');args=parser.parse_args()
    while True:
        try:print(json.dumps(sample(Path(args.output).resolve())),flush=True)
        except Exception as exc:print(type(exc).__name__+': '+str(exc),flush=True)
        if not args.watch:break
        time.sleep(30)
