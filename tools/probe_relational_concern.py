"""Persistent relation goals: local causal contrasts and a bounded language test."""
import argparse,io,json,os,sys,time,urllib.request
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tests.test_relational_concern import RelationalConcernTests


def offline(out):
    report={}
    for name,test in [('restart_expression','test_selected_expression_survives_restart_and_model_pause_then_gets_real_feedback'),
        ('new_tool','test_new_tool_contract_can_serve_existing_relation_aim'),
        ('later_association','test_later_observation_reawakens_person_concern_without_new_peer_input'),
        ('opposed_feedback','test_feedback_changes_later_contact_selection_for_same_relationship')]:
        case=RelationalConcernTests();case.setUp()
        try:
            getattr(case,test)()
            with case.orch.db._get_connection() as c:
                actions=[dict(r) for r in c.execute('SELECT action_id,tool_name,status,params_json,result_json FROM actions')]
                calls=c.execute('SELECT count(*) FROM model_calls').fetchone()[0]
                expressions=[dict(r) for r in c.execute('SELECT * FROM expression_intents')]
            report[name]={'passed':True,'model_calls':calls,'actions':actions,'expressions':expressions,
                'root':case.root(),'primary':case.k.state(case.s)['primary'],
                'scope':'explicit semantic and transport fixtures; actual kernel execution and local IO'}
        finally:case.doCleanups()
    (out/'offline.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'offline':{k:{'passed':v['passed'],'model_calls':v['model_calls'],'tools':len(v['actions'])} for k,v in report.items()}},ensure_ascii=False),flush=True)


def real_language(out,reuse=None):
    from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport
    from psyche.local_symbolization import LocalSymbolization
    from psyche.kernel_social import digest
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))['llm']
    model=live['ego_model'];ledger=ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3'
    guard=PaidTrialTransport(ledger,model=model,base_url=live['openai_base_url'],
        authorized_profile='daily-dialogue-20261115-extension',token_limit=600000,call_limit=220)
    report={'started_at':time.time(),'calls':[],'ledger_before':guard.summary(),'passed':False,
        'scope':'fictional participant; real persona/utterance symbolization and local expression; no QQ transmission'}
    subject=None
    def save():(out/'language.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def metered(req,*args,**kwargs):
                if len(report['calls'])>=8:raise RuntimeError('local experiment completed its eight-request allowance')
                index=len(report['calls'])+1;entry={'number':index};report['calls'].append(entry)
                (out/f'request-{index}.json').write_bytes(req.data)
                try:
                    with transport(req,*args,**kwargs) as response:body=response.read()
                    (out/f'response-{index}.json').write_bytes(body);entry['usage']=json.loads(body).get('usage')
                    return io.BytesIO(body)
                except Exception as exc:
                    entry.update(error=type(exc).__name__,blocked_before_send=type(exc).__name__=='TrialBudgetExceeded');raise
                finally:save();print(json.dumps(entry),flush=True)
            with patch('urllib.request.urlopen',side_effect=metered):
                if reuse:
                    import shutil
                    shutil.copytree(Path(reuse)/'individual',out/'individual')
                    report['reused_actual_symbolization']=str(Path(reuse).resolve())
                subject=Subject(out/'individual',llm={'run_mode':'openai','remote_calls_enabled':True,
                    'ego_model':model,'openai_base_url':live['openai_base_url']})
                s=subject;k=s.k;session=s.session
                s.orch.ego.config.openai_api_key=live.get('openai_api_key') or os.environ['OPENAI_API_KEY']
                s.orch.ego.self_concept='我是 phi。我重视理解，也珍惜与人的联系。'
                s.orch.ego.personality.emotional_style='自然、具体，不夸大。'
                k.symbolizer=LocalSymbolization(s.orch,background=False)
                k.prepare_session(session);k.bind_interlocutor(session,'小岚','fictional-experiment-participant')
                with s.orch.db._get_connection() as c:
                    c.execute("UPDATE session_bindings SET channel='qq',bot_account='isolated-test-bot',sender_id='fictional-peer' WHERE internal_session_id=?",(session,))
                if not reuse:
                    persona=json.dumps(k.social.local_persona(session),ensure_ascii=False);source='persona_'+digest(k.social.persona())
                    decoded=k.symbolizer.interpret(session,source,persona,purpose='compile_persona')
                    report['persona']=decoded;save()
                    if decoded['status']!='interpreted':return
                    k.adopt(session,source,persona,decoded['proposal'],decoded['call_id']);k.desire.ensure(session)
                for source,text in ([] if reuse else [('earlier','我最近一直在练琴。'),('later','我最近不再练琴了，改成准备摄影展。')]):
                    s.orch.ego.config.remote_calls_enabled=True;k.ingest(session,source,text)
                    decoded=k.symbolizer.interpret(session,source,text)
                    report[source]=decoded;save()
                    if decoded['status']!='interpreted':return
                    k.adopt(session,source,text,decoded['proposal'],decoded['call_id'])
                    with s.orch.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id=?",(source,))
                    s.orch.ego.config.remote_calls_enabled=False
                    steps=[]
                    for _ in range(24):
                        step=k.advance(session,local_only=True);steps.append(step)
                        if not step['handled']:break
                    report[source+'_local_steps']=steps;save()
                state=k.state(session);root=next(n for n in state['needs'] if n.get('mode')=='relational')
                if reuse:
                    # Reconstruct this UNSENT laboratory frame from the actual
                    # saved review using the corrected evidence adapter.
                    state['needs']=[n for n in state['needs'] if n.get('response_kind')!='relational_expression']
                    k.relationship_concerns.form_means(session,state,root,root['review'])
                    k.save(session,state,'laboratory_expression_reconstructed',{'review':root['review']['receipt_id']})
                need=next(n for n in reversed(state['needs']) if n.get('response_kind')=='relational_expression')
                frame=k.meaning.frame(state,need);report['root']=root;report['frame']=frame
                s.orch.ego.config.remote_calls_enabled=True
                wording=k.symbolizer.realize(session,need['source_id'],frame,source_kind='background');report['wording']=wording;save()
                if wording['status']!='interpreted':return
                text=wording['proposal']['text'];decoded=k.symbolizer.interpret_expression(session,need['source_id'],text,frame['speech_meanings'],source_kind='background')
                errors=k.expression.check(text,decoded.get('proposal'),frame['speech_meanings'])
                report['readback']=decoded;report['meaning_errors']=errors
                report['passed']=bool(root['review']['delta'] and decoded['status']=='interpreted' and not errors)
                report['outbound_count']=0
    finally:
        if subject:subject.close()
        usage=[c.get('usage') or {} for c in report['calls']]
        ins=sum(u.get('prompt_tokens',0) for u in usage);outs=sum(u.get('completion_tokens',0) for u in usage)
        report['billing']={'requests':len(usage),'input_tokens':ins,'output_tokens':outs,'total_tokens':ins+outs,
            'unknown_usage':sum(not c.get('usage') and not c.get('blocked_before_send') for c in report['calls']),
            'known_estimated_cny':(ins*.35+outs*1.4)/1e6,'basis':'historical assumed rates; not provider invoice'}
        report['ledger_after']=guard.summary();save()
        print(json.dumps({'passed':report['passed'],'billing':report['billing']},ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('output');parser.add_argument('--language',action='store_true');parser.add_argument('--reuse')
    args=parser.parse_args();out=Path(args.output);out.mkdir(parents=True,exist_ok=False)
    offline(out)
    if args.language:real_language(out,args.reuse)
