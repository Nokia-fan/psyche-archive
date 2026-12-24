"""Isolated real-model conversations through normal admission and kernel ticks."""
import argparse,json,os,sqlite3,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport


def main():
    p=argparse.ArgumentParser();p.add_argument('out');p.add_argument('--turns-file');p.add_argument('--resume-subject');args=p.parse_args()
    inputs=json.loads(Path(args.turns_file).read_text(encoding='utf-8-sig')) if args.turns_file else ['我刚被老师点名了，还好我反应快。','你还记得我刚才遇到什么吗？']
    if not isinstance(inputs,list) or not inputs or not all(isinstance(t,str) and t for t in inputs):raise ValueError('turns must be nonempty strings')
    if args.resume_subject:inputs=[None]+inputs
    out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False)
    cfg=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))['llm']
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    s=Subject(Path(args.resume_subject).resolve() if args.resume_subject else out/'subject',llm={'run_mode':'openai','remote_calls_enabled':True,
        'ego_model':cfg['ego_model'],'openai_base_url':cfg['openai_base_url']},card=card)
    # Import only historical capacity measurements, never ready language jobs
    # or semantic answers, into this otherwise new test individual.
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as src,s.orch.db._get_connection() as dst:
        src.row_factory=sqlite3.Row
        for purpose in ('symbolize','compile_persona','realize_kernel_expression','interpret_expression'):
            for row in src.execute('SELECT * FROM local_symbolization_calls WHERE purpose=? AND error IS NULL ORDER BY created_at DESC LIMIT 16',(purpose,)).fetchall():
                model=src.execute('SELECT * FROM model_calls WHERE call_id=?',(row['call_id'],)).fetchone()
                for table,item in (('local_symbolization_calls',row),('model_calls',model)):
                    if item:dst.execute('INSERT OR IGNORE INTO '+table+' ('+','.join(item.keys())+') VALUES ('+','.join('?' for _ in item)+')',tuple(item))
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model=cfg['ego_model'],base_url=cfg['openai_base_url'],authorized_profile='daily-dialogue-20261115-extension',token_limit=600000,call_limit=220)
    report={'scope':'isolated web conversation; no QQ delivery; actual production code and model',
            'resumed_subject':args.resume_subject,'turns':[]}
    start=time.time()
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            s.orch.ego.config.openai_api_key=cfg.get('openai_api_key') or os.environ['OPENAI_API_KEY']
            for text in inputs:
                old={m['message_id'] for m in s.messages()};t=time.time()
                admission=s.orch.cognition.accept_web(text) if text is not None else {'resumed_pending_turn':True}
                turn={'text':text,'admission':admission,'steps':[]};report['turns'].append(turn)
                while time.time()-t<180:
                    step=s.turn()
                    turn['steps'].append({k:v for k,v in step.items() if k not in ('proposal','source_context')})
                    messages=[m for m in s.messages() if m['message_id'] not in old]
                    if messages:turn['messages']=messages;break
                    with s.orch.db._get_connection() as c:
                        if c.execute('SELECT COUNT(*) FROM model_calls WHERE timestamp>=?',(start,)).fetchone()[0]>=12:break
                    worker=s.k.symbolizer.jobs.thread
                    if worker and worker.is_alive():worker.join(.5)
                    elif step.get('reason') or step.get('error'):time.sleep(.25)
                turn['seconds']=time.time()-t
                print(json.dumps({k:turn.get(k) for k in ('text','seconds','messages')},ensure_ascii=False),flush=True)
                if not turn.get('messages'):break
        report['passed']=len(report['turns'])==len(inputs) and all(t.get('messages') for t in report['turns'])
    finally:
        worker=s.k.symbolizer.jobs.thread
        if worker and worker.is_alive():worker.join(60)
        with s.orch.db._get_connection() as c:
            report['calls']=[dict(r) for r in c.execute('SELECT input_summary,status,prompt_tokens,completion_tokens FROM model_calls WHERE timestamp>=?',(start,))]
        report['input_tokens']=sum(r['prompt_tokens'] or 0 for r in report['calls'])
        report['output_tokens']=sum(r['completion_tokens'] or 0 for r in report['calls'])
        report['estimated_rmb']=report['input_tokens']*.35/1000000+report['output_tokens']*1.4/1000000
        report['seconds']=time.time()-start
        s.close();(out/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        print(json.dumps({k:report.get(k) for k in ('passed','seconds','input_tokens','output_tokens','estimated_rmb')},ensure_ascii=False))
    if not report.get('passed'):raise SystemExit(1)


if __name__=='__main__':main()
