"""Replay a real question against a read-only production state copy.

Only local input symbolization may call the provider. The observed self state
and expression use the kernel; this isolated web subject has no QQ adapter.
"""
import argparse,copy,json,os,sqlite3,sys,time
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport
from psyche.local_symbolization import LocalSymbolization


def main():
    parser=argparse.ArgumentParser();parser.add_argument('out');parser.add_argument('--real',action='store_true');args=parser.parse_args()
    out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False)
    host='sess_qq_1000000004_1000000008'
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        copied=json.loads(c.execute('SELECT kernel_json FROM cognitive_sessions WHERE session_id=?',(host,)).fetchone()[0])
    config=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))['llm']
    subject=Subject(out/'subject',llm={'run_mode':'openai','remote_calls_enabled':args.real,
        'ego_model':config['ego_model'],'openai_base_url':config['openai_base_url']})
    k=subject.k;s=subject.session;source='isolated-self-state-question';question='你现在感觉如何'
    # Copy shared-substrate membership into the isolated session; other
    # people's experiences remain attributed to their original session.
    for e in copied.get('primary',{}).get('episodes',{}).values():
        if e.get('session')==host:e['session']=s
    k.save(s,copied,'production_copy_for_isolated_replay',{'original_session':host})
    k.ingest(s,source,question)
    k.symbolizer=LocalSymbolization(subject.orch,background=False)
    report={'scope':'copied real state; local web output only; no QQ send','real_input_symbolization':args.real,'steps':[]}
    try:
        if args.real:
            guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
                model=config['ego_model'],base_url=config['openai_base_url'],authorized_profile='daily-dialogue-20261115-extension',
                token_limit=600000,call_limit=220)
            with credential_environment('G:/Hermes/.env'),guard:
                subject.orch.ego.config.openai_api_key=config.get('openai_api_key') or os.environ['OPENAI_API_KEY']
                for _ in range(3):
                    result=k.symbolizer.interpret(s,source,question)
                    report['steps'].append({key:result.get(key) for key in ('status','error','input_tokens','output_tokens')})
                    if result['status']=='interpreted':break
            if result['status']!='interpreted':raise RuntimeError('bounded_real_symbolization_failed')
            proposal=result['proposal'];report['proposal']=proposal
        else:
            proposal={'entities':[{'id':'self','kind':'person','role':'self','name':'phi'}],
                'needs':[{'subject':'self','predicate':'feeling','mode':'answer','quote':question}]}
        subject.orch.ego.config.remote_calls_enabled=False
        with patch.object(subject.orch.ego,'_try_model',side_effect=AssertionError('No LLM after local input interpretation')):
            formed=k.adopt(s,source,question,proposal,'real_input' if args.real else 'explicit_symbolic_fixture')
            with k.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id=?",(source,))
            state=k.state(s);need=next(n for n in state['needs'] if n['id'] in formed and n.get('mode')=='answer')
            started=time.perf_counter()
            for _ in range(3):
                result=k.meaning.advance(s,state,need);report['steps'].append(result)
                state=k.state(s);need=next(n for n in state['needs'] if n['source_id']==source and n.get('mode')=='answer')
                if result.get('action')=='express':break
            report.update(kernel_seconds=time.perf_counter()-started,expression=result.get('content'),
                self_observation=need.get('self_observation'),frame_stance=need.get('expression_frame',{}).get('stance'))
            control=copy.deepcopy(state);test_need=copy.deepcopy(need)
            test_need.pop('self_observation',None);test_need.pop('expression_frame',None)
            control['needs']=[test_need]
            report['without_concerns']=k.self_observation.evidence(control,test_need)
            report['passed']=bool(result.get('action')=='express' and result.get('model_calls')==0
                and report['self_observation'] and report['frame_stance']=='supported'
                and [e['observation'] for e in report['without_concerns']]==['current_attention'])
        with k.db._get_connection() as c:
            c.row_factory=sqlite3.Row
            calls=[dict(r) for r in c.execute('SELECT input_summary,status,prompt_tokens,completion_tokens FROM model_calls')]
        report['calls']=calls
        report['input_tokens']=sum(r['prompt_tokens'] or 0 for r in calls)
        report['output_tokens']=sum(r['completion_tokens'] or 0 for r in calls)
        saved=copy.deepcopy(report['self_observation'])
        subject.close();subject=Subject(out/'subject');subject.orch.ego.config.remote_calls_enabled=False
        state=subject.k.state(subject.session);need=next(n for n in state['needs'] if n.get('source_id')==source and n.get('self_observation'))
        report['restart_preserved']=subject.k.meaning.frame(state,need)['evidence']==saved['evidence']
        report['passed']=report['passed'] and report['restart_preserved']
    finally:
        subject.close()
        (out/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:report.get(k) for k in ('passed','expression','kernel_seconds','restart_preserved','input_tokens','output_tokens','calls')},ensure_ascii=False))
    if not report['passed']:raise SystemExit(1)


if __name__=='__main__':main()
