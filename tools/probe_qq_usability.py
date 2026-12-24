"""Paid, isolated replay of an actual stalled QQ draft and its kernel frame.

The live database is read-only. No QQ adapter is installed in this subject.
Historical call rows warm measured transport allowance, not semantic answers.
"""
import argparse,copy,json,os,sqlite3,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport
from psyche.local_symbolization import LocalSymbolization


def main():
    p=argparse.ArgumentParser();p.add_argument('out');args=p.parse_args()
    out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False)
    cfg=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))['llm']
    subject=Subject(out/'subject',llm={'run_mode':'openai','remote_calls_enabled':True,
        'ego_model':cfg['ego_model'],'openai_base_url':cfg['openai_base_url']})
    k=subject.k;k.symbolizer=LocalSymbolization(subject.orch,background=False)
    need=json.loads((ROOT/'runtime_data/usability-20261117/peer-stalled-need.json').read_text(encoding='utf8'))
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as src:
        src.row_factory=sqlite3.Row
        state=json.loads(src.execute('SELECT kernel_json FROM cognitive_sessions WHERE session_id=?',
            ('sess_qq_1000000004_1000000011',)).fetchone()[0])
        # Replay the captured pre-delivery decision. The live service may have
        # sent this exact need since capture; its later receipt must not remove
        # the captured draft's meaning as already communicated in this trial.
        state['needs']=[copy.deepcopy(need) if n['id']==need['id'] else n for n in state['needs']]
        # Preserve original usage identity. Probe totals exclude these rows.
        with subject.orch.db._get_connection() as dst:
            for purpose in ('symbolize','realize_kernel_expression','interpret_expression'):
                rows=src.execute('SELECT * FROM local_symbolization_calls WHERE purpose=? AND error IS NULL ORDER BY created_at DESC LIMIT 16',(purpose,)).fetchall()
                for row in rows:
                    model=src.execute('SELECT * FROM model_calls WHERE call_id=?',(row['call_id'],)).fetchone()
                    for table,item in (('local_symbolization_calls',row),('model_calls',model)):
                        if item:dst.execute('INSERT OR IGNORE INTO '+table+' ('+','.join(item.keys())+') VALUES ('+','.join('?' for _ in item)+')',tuple(item))
    frame=k.expression.plan(state,need,copy.deepcopy(need['expression_frame']))
    report={'scope':'isolated replay; no QQ send','original_draft':need['draft'],'selected_frame':frame,'steps':[]}
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model=cfg['ego_model'],base_url=cfg['openai_base_url'],authorized_profile='daily-dialogue-20261115-extension',token_limit=600000,call_limit=220)
    started=time.time()
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            subject.orch.ego.config.openai_api_key=cfg.get('openai_api_key') or os.environ['OPENAI_API_KEY']
            for _ in range(3):
                result=k.symbolizer.realize(subject.session,need['source_id'],frame)
                report['steps'].append({key:result.get(key) for key in ('status','call_id','error','input_tokens','output_tokens')})
                if result['status']=='interpreted':break
            if result['status']!='interpreted':raise RuntimeError('realization_failed')
            text=result['proposal']['text'];report['draft']=text
            for _ in range(3):
                result=k.symbolizer.interpret_expression(subject.session,need['source_id'],text,frame['speech_meanings'])
                report['steps'].append({key:result.get(key) for key in ('status','call_id','error','input_tokens','output_tokens')})
                if result['status']=='interpreted':break
            if result['status']!='interpreted':raise RuntimeError('readback_failed')
            report['projection']=result['proposal'];errors=k.expression.check(text,result['proposal'],frame['speech_meanings'])
            report['errors']=errors
            retained=k.expression.supported_sentences(text,result['proposal'],frame) if errors else None
            report['accepted_expression']=retained[0] if retained else text if not errors else None
            report['passed']=bool(report['accepted_expression'])
    finally:
        report['seconds']=time.time()-started
        with subject.orch.db._get_connection() as c:
            report['calls']=[dict(r) for r in c.execute('SELECT input_summary,status,prompt_tokens,completion_tokens FROM model_calls WHERE timestamp>=?',(started,))]
        report['input_tokens']=sum(r['prompt_tokens'] or 0 for r in report['calls'])
        report['output_tokens']=sum(r['completion_tokens'] or 0 for r in report['calls'])
        report['estimated_rmb']=report['input_tokens']*.35/1000000+report['output_tokens']*1.4/1000000
        subject.close();(out/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        print(json.dumps({key:report.get(key) for key in ('passed','seconds','accepted_expression','errors','calls','input_tokens','output_tokens','estimated_rmb')},ensure_ascii=False))
    if not report.get('passed'):raise SystemExit(1)


if __name__=='__main__':main()
