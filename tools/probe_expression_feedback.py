"""Replay an actual stalled QQ need in an isolated kernel; never send QQ."""
import argparse,json,os,sqlite3,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport
from psyche.local_symbolization import LocalSymbolization


def main():
    p=argparse.ArgumentParser();p.add_argument('out');p.add_argument('--need-id',default='need_96b069fefd469be6d2075363')
    p.add_argument('--method',action='store_true');args=p.parse_args()
    out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False)
    cfg=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))['llm']
    s=Subject(out/'subject',llm={'run_mode':'openai','remote_calls_enabled':True,
        'ego_model':cfg['ego_model'],'openai_base_url':cfg['openai_base_url']})
    k=s.k;k.symbolizer=LocalSymbolization(s.orch,background=False)
    live_session='sess_qq_1000000004_1000000011'
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as src,s.orch.db._get_connection() as dst:
        src.row_factory=sqlite3.Row
        state=json.loads(src.execute('SELECT kernel_json FROM cognitive_sessions WHERE session_id=?',(live_session,)).fetchone()[0])
        def insert(table,row,**updates):
            record={**dict(row),**updates}
            dst.execute('INSERT OR IGNORE INTO '+table+' ('+','.join(record)+') VALUES ('+','.join('?' for _ in record)+')',tuple(record.values()))
        for row in src.execute('SELECT * FROM kernel_inputs WHERE session_id=?',(live_session,)).fetchall():
            insert('kernel_inputs',row,session_id=s.session)
            event=src.execute('SELECT * FROM inbound_events WHERE event_id=?',(row['source_id'],)).fetchone()
            if event:insert('inbound_events',event)
        for row in src.execute('SELECT * FROM outbound_messages WHERE session_id=?',(live_session,)).fetchall():
            insert('outbound_messages',row,session_id=s.session)
        for purpose in ('realize_kernel_expression','interpret_expression'):
            for row in src.execute('SELECT * FROM local_symbolization_calls WHERE purpose=? AND error IS NULL ORDER BY created_at DESC LIMIT 16',(purpose,)).fetchall():
                insert('local_symbolization_calls',row)
                model=src.execute('SELECT * FROM model_calls WHERE call_id=?',(row['call_id'],)).fetchone()
                if model:insert('model_calls',model)
    need=next(n for n in state['needs'] if n['id']==args.need_id)
    if need.get('expression_receipt'):raise RuntimeError('need already expressed; choose an unsent need')
    before={'phase':need.get('phase'),'mismatch':need.get('expression_mismatch')}
    k.save(s.session,state,'isolated_actual_experience_replay',{})
    changed=k.meaning.expression_feedback.reconcile(s.session,state,need) if not args.method else False
    if not changed and not args.method:raise RuntimeError('no grounded communication feedback adopted')
    frame=k.meaning.frame(state,need)
    report={'scope':'actual QQ evidence, isolated replay, no QQ send','before':before,
        'appraisal':need.get('communication_adjustment'),'frame':frame,'attempts':[]}
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model=cfg['ego_model'],base_url=cfg['openai_base_url'],authorized_profile='daily-dialogue-20261115-extension',token_limit=600000,call_limit=220)
    start=time.time()
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            s.orch.ego.config.openai_api_key=cfg.get('openai_api_key') or os.environ['OPENAI_API_KEY']
            if args.method:
                for _ in range(3):
                    result=k.meaning.method_consultation.prepare(s.session,state,need,frame)
                    report.setdefault('consultation_attempts',[]).append(result)
                    if need.get('method_consultation'):break
                report['method_consultation']=need.get('method_consultation')
                if not need.get('method_consultation',{}).get('selected'):
                    raise RuntimeError('no local method adopted')
                frame=k.meaning.frame(state,need);report['frame']=frame
            draft=None
            for attempt in range(3):
                item={};report['attempts'].append(item)
                if draft is None:
                    wording=k.symbolizer.realize(s.session,need['source_id'],frame);item['wording']=wording
                    if wording['status']!='interpreted':continue
                    draft=wording['proposal']['text']
                review=k.symbolizer.interpret_expression(s.session,need['source_id'],draft,frame['speech_meanings'])
                item['review']=review
                if review['status']!='interpreted':continue
                errors=k.expression.check(draft,review['proposal'],frame['speech_meanings']);item['errors']=errors
                if not errors:report.update(passed=True,accepted_expression=draft);break
                frame['previous_meaning_mismatch']=errors
                draft=None
    finally:
        report['seconds']=time.time()-start
        with s.orch.db._get_connection() as c:
            report['calls']=[dict(r) for r in c.execute('SELECT input_summary,status,prompt_tokens,completion_tokens FROM model_calls WHERE timestamp>=?',(start,))]
        report['input_tokens']=sum(r['prompt_tokens'] or 0 for r in report['calls'])
        report['output_tokens']=sum(r['completion_tokens'] or 0 for r in report['calls'])
        report['estimated_rmb']=report['input_tokens']*.35/1e6+report['output_tokens']*1.4/1e6
        (out/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');s.close()
        print(json.dumps({k:report.get(k) for k in ('passed','accepted_expression','seconds','input_tokens','output_tokens','estimated_rmb')},ensure_ascii=False))
    if not report.get('passed'):raise SystemExit(1)


if __name__=='__main__':main()
