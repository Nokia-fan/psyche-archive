"""Owner-authorized work admission and read-only correlated production evidence."""
import argparse,json,sqlite3,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from psyche.service_monitor import request_json,probe_services


def connect():
    c=sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True);c.row_factory=sqlite3.Row
    return c


def owner(c):
    for row in c.execute("SELECT b.*,c.kernel_json FROM session_bindings b JOIN cognitive_sessions c ON b.internal_session_id=c.session_id WHERE b.channel='qq' AND b.bot_account='1000000004'"):
        state=json.loads(row['kernel_json'])
        if any(e.get('role')=='interlocutor' and e.get('binding_role')=='owner' for e in state.get('entities',{}).values()):
            return row['internal_session_id'],row['sender_id']
    raise RuntimeError('No verified owner QQ binding')


def admit(out,kind):
    with connect() as c:session,recipient=owner(c)
    if (out/(kind+'-admission.json')).exists():raise RuntimeError('Already admitted; inspect existing evidence')
    body={'session_id':session,'request_id':'work-observation-'+kind+'-'+str(time.time_ns())}
    if kind=='free':
        body.update(kind='opportunity',instruction='这是一项可自由安排的写作机会：如果现在有想整理的事情，可以从自己的经历与当前关切里选一件，写一小段随笔或记事，题材和形式由你决定，保存在电脑上的合适位置。')
    else:
        body.update(kind='requested',instruction='请把这份连接测试记录保存到文件，核对后通过 QQ 告诉我保存的位置和内容。',
            literal='这是一份由明确任务要求生成的交付记录，用于核对文件保存、完整读回与 QQ 送达。',deliver=True)
    start=time.time()
    pending=out/(kind+'-request.json')
    if pending.exists():raise RuntimeError('Request already attempted; reconcile its ID before retrying')
    pending.write_text(json.dumps({'started_at':start,'body':body},ensure_ascii=False,indent=2),encoding='utf-8')
    response=request_json('http://127.0.0.1:8000/api/cognition/work',body=body,timeout=55)
    record={'started_at':start,'recipient':recipient,'body':body,'response':response}
    (out/(kind+'-admission.json')).write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(record,ensure_ascii=False))


def sample(out):
    admissions=[json.loads(p.read_text(encoding='utf-8')) for p in out.glob('*-admission.json')]
    since=min((a['started_at'] for a in admissions),default=time.time())
    with connect() as c:
        session,recipient=owner(c)
        state=json.loads(c.execute('select kernel_json from cognitive_sessions where session_id=?',(session,)).fetchone()[0])
        ids={a['response']['need_id'] for a in admissions}
        needs=[n for n in state.get('needs',[]) if n['id'] in ids or n.get('origin_concern') in ids]
        roots=[n for n in needs if n['id'] in ids]
        outgoing=[dict(r) for r in c.execute('select source_event_id,content,status,platform_id,created_at from outbound_messages where session_id=? and created_at>=? order by created_at',(session,since))]
        actions=[dict(r) for r in c.execute('select action_id,tool_name,status,timestamp from actions where session_id=? and timestamp>=? order by timestamp',(session,since))]
        transitions=[{**dict(r),'detail':json.loads(r['detail_json'])} for r in c.execute("select kind,detail_json,created_at from kernel_transitions where session_id=? and created_at>=? and (kind like 'work_%' or kind='primary_production_choice' or kind='expression_selected') order by created_at",(session,since))]
        for row in transitions:row.pop('detail_json')
        calls=[dict(r) for r in c.execute('select call_id,status,prompt_tokens,completion_tokens,input_summary,timestamp from model_calls where timestamp>=?',(since,))]
    ins=sum(r['prompt_tokens'] or 0 for r in calls);outs=sum(r['completion_tokens'] or 0 for r in calls)
    artifacts=[]
    for root in roots:
        entity=state['entities'].get(root.get('artifact'),{});path=Path(entity.get('path','__missing__'))
        artifacts.append({'root':root['id'],'path':str(path),'exists':path.is_file(),
            'readback':root.get('verified_receipt'),'text':path.read_text(encoding='utf-8') if path.is_file() else None})
    health=probe_services()
    report={'checked_at':time.time(),'since':since,'elapsed_seconds':time.time()-since,'session':session,
        'admissions':admissions,'needs':needs,'artifacts':artifacts,'outgoing':outgoing,'actions':actions,
        'transitions':transitions,'calls':calls,'health':health,
        'usage_all_production_in_window':{'requests':len(calls),'input_tokens':ins,'output_tokens':outs,
            'known_tokens':ins+outs,'estimated_cny':(ins*.35+outs*1.4)/1e6,
            'unknown_usage':sum(not(r['prompt_tokens'] or r['completion_tokens']) for r in calls)}}
    (out/'latest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    summary={'checked_at':report['checked_at'],'elapsed':report['elapsed_seconds'],'health':health['state'],
        'needs':[{'id':n['id'],'mode':n['mode'],'status':n['status'],'phase':n.get('phase'),'wait_reason':n.get('wait_reason')} for n in needs],
        'artifacts':[{'path':a['path'],'exists':a['exists'],'verified':bool(a['readback'])} for a in artifacts],
        'outgoing':[{'source':r['source_event_id'],'status':r['status'],'platform_id':r['platform_id']} for r in outgoing],
        'usage':report['usage_all_production_in_window']}
    with (out/'timeline.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(summary,ensure_ascii=False)+'\n')
    print(json.dumps(summary,ensure_ascii=False),flush=True)


def receipts(out):
    from run_snowluma_qq import settings,DEFAULT_SNOWLUMA
    config,_=settings(DEFAULT_SNOWLUMA,'1000000004','1000000008',8000)
    current=json.loads((out/'latest.json').read_text(encoding='utf-8'))
    sources={a['body']['request_id'] for a in current['admissions']};records=[]
    for sent in current['outgoing']:
        if sent['source_event_id'] not in sources or not sent.get('platform_id'):continue
        response=request_json('http://127.0.0.1:'+str(config['port'])+'/get_msg',token=config['accessToken'],body={'message_id':sent['platform_id']})
        records.append({'local':sent,'qq':response})
    (out/'qq-receipts.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'verified_messages':len(records),'statuses':[r['qq'].get('status') for r in records]}))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('out');p.add_argument('mode',choices=['free','control','sample','receipts']);a=p.parse_args()
    out=Path(a.out).resolve();out.mkdir(parents=True,exist_ok=True)
    if a.mode in ('free','control'):admit(out,a.mode)
    elif a.mode=='sample':sample(out)
    else:receipts(out)
