"""Five raw conversational turns through the isolated real kernel and model.

No injected interpretations, forced replies or production sends. Persist actual
input admission, semantic results, state changes, selected tasks and outputs.
"""
import argparse
import io
import json
import os
import hashlib
import sqlite3
from pathlib import Path
import sys
import threading
import time
import urllib.request
from unittest.mock import patch

INPUTS=[
    '我今天把一盆薄荷放在阳台上了。',
    '我给这盆植物取名叫“小绿”。',
    '刚才说错了，小绿其实是罗勒，不是薄荷。',
    '我明天打算把小绿移到书桌旁，现在还没有搬。',
    '你还记得小绿是什么植物、现在放在哪里，以及我接下来准备做什么吗？',
]
CARD={'self_concept':'我是 Phi。我重视理解，也重视与对话者保持联系。',
      'emotional_style':'平实、自然地交流，尊重经历的真实归属。'}


def billing(calls):
    attempted=[c for c in calls if c.get('error')!='TrialBudgetExceeded']
    usage=[c.get('usage') or {} for c in attempted]
    ins=sum(x.get('prompt_tokens',0) for x in usage);outs=sum(x.get('completion_tokens',0) for x in usage)
    return {'requests':len(attempted),'blocked_before_transport':len(calls)-len(attempted),
            'input_tokens':ins,'output_tokens':outs,'total_tokens':ins+outs,
            'estimated_rmb':(ins*.35+outs*1.4)/1e6,'unknown_usage_calls':sum(not x for x in usage)}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--source',required=True);parser.add_argument('--out',required=True)
    parser.add_argument('--full-configuration',action='store_true')
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--max-rounds',type=int)
    parser.add_argument('--scene-file',type=Path,help='JSON with a title and sequential perceptible messages')
    parser.add_argument('--advance-scenes',action='store_true',help='Keep an unfinished scene as observed and allow the next external event')
    parser.add_argument('--approved-profile',default='daily-dialogue-20261115-extension')
    args=parser.parse_args();root=Path.cwd();source=Path(args.source).resolve();out=Path(args.out).resolve()
    scenario=json.loads(args.scene_file.read_text(encoding='utf-8')) if args.scene_file else {}
    if args.advance_scenes and not args.scene_file:parser.error('--advance-scenes requires --scene-file')
    inputs=scenario.get('inputs',INPUTS)
    if not isinstance(inputs,list) or not inputs or not all(isinstance(s,str) and s.strip() for s in inputs):
        raise ValueError('Scenario needs nonempty messages')
    out.mkdir(parents=True,exist_ok=args.resume)
    local_budget=args.approved_profile in ('language-final-20261118','language-acceptance-20261118','language-listener-20261118')
    if local_budget:
        from runpy import run_path
        PaidTrialTransport=run_path(str(root/'psyche_acceptance/paid_trial.py'))['PaidTrialTransport']
    sys.path.insert(0,str(source))
    from tools.blackbox_cognition import Subject,credential_environment
    if not local_budget:
        from tools.blackbox_cognition import PaidTrialTransport
    from tools.probe_llm_module_whitebox import assert_offline
    live=assert_offline(root)
    saved=json.loads((root/'psyche/psyche_state.json').read_text(encoding='utf-8-sig')) if args.full_configuration else {}
    card=saved.get('personality',CARD)
    revised=args.approved_profile=='current-cognition-20261117-extension'
    final_extension=args.approved_profile=='current-cognition-20261118-extension'
    token_limit,call_limit=(800000 if final_extension else 700000 if revised else 600000,250 if revised or final_extension else 220)
    if args.approved_profile=='language-final-20261118':
        token_limit,call_limit=900000,275
    if args.approved_profile=='language-acceptance-20261118':
        token_limit,call_limit=5000000,1800
    if args.approved_profile=='language-listener-20261118':
        token_limit,call_limit=6500000,2500
    guard=PaidTrialTransport(root/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model='deepseek-flash',base_url=live['llm']['openai_base_url'],token_limit=token_limit,call_limit=call_limit,
        authorized_profile=args.approved_profile)
    report={'source_root':str(source),'scenario':scenario.get('title','同一盆植物的命名、品种更正、当前位置与未来计划'),
        'inputs':inputs,'persona_configuration':card,'started_at':time.time(),'rounds':[],'calls':[],
        'effect_attempts':[],'production_sends':0,'ledger_before':guard.summary(),
        'scope':'raw natural-language admission; real model understanding/wording/alignment; normal kernel tick; isolated web message storage'}
    if args.resume:
        report=json.loads((out/'report.json').read_text(encoding='utf-8'))
        if Path(report['source_root'])!=source or 'final_id_state' not in report or report['inputs']!=inputs:
            raise ValueError('Resume requires the same frozen source and saved individual state')
        report.setdefault('resumptions',[]).append({'at':time.time(),'ledger':guard.summary()})
        for field in ('budget_blocked','stop_reason','ended_at'):report.pop(field,None)
    current={'round':0};subject=None;lock=threading.RLock();operation=threading.local()
    def save():
        with lock:
            tmp=out/'report.tmp'
            tmp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            for attempt in range(6):
                try:
                    tmp.replace(out/'report.json')
                    break
                except PermissionError as error:
                    if getattr(error,'winerror',None) not in (5,32,33) or attempt==5:
                        raise
                    time.sleep(.05 * (attempt + 1))
    def dump(name,value):(out/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def capture(req,*a,**kw):
                if req.full_url!=guard.endpoint or len(report['calls'])>=45:raise RuntimeError('Outside isolated dialogue trial')
                idx=len(report['calls'])+1;entry={'number':idx,'round':current['round'],'started_at':time.time()}
                if getattr(operation,'context',None):
                    entry['operation']=operation.context['purpose']
                    entry['source_id']=operation.context['source_id']
                    entry['source_kind']=operation.context['source_kind']
                    entry['canonical_input_file']=f'call-{idx:02}-canonical-input.json'
                    dump(entry['canonical_input_file'],json.loads(operation.context['text']))
                    dump(f'call-{idx:02}-kernel-before.json',subject.k.state(subject.session))
                    operation.entries.append(entry)
                report['calls'].append(entry);(out/f'request-{idx:02}.json').write_bytes(req.data);start=time.monotonic()
                try:
                    with transport(req,*a,**kw) as response:body=response.read()
                    value=json.loads(body);choice=value.get('choices',[{}])[0];message=choice.get('message',{})
                    entry.update(usage=value.get('usage'),finish_reason=choice.get('finish_reason'),
                        content_chars=len(message.get('content') or ''),reasoning_chars=len(message.get('reasoning_content') or ''))
                    # Export observable messages and usage, not a speculative
                    # narrative of the model's private reasoning.
                    export=json.loads(body)
                    for option in export.get('choices',[]):option.get('message',{}).pop('reasoning_content',None)
                    export['_log_note']='reasoning_content omitted; length recorded in report'
                    dump(f'response-{idx:02}.json',export)
                    return io.BytesIO(body)
                except Exception as exc:
                    entry['error']=type(exc).__name__
                    if type(exc).__name__=='TrialBudgetExceeded':report['budget_blocked']=True
                    if isinstance(exc,urllib.error.HTTPError):
                        entry['http_status']=exc.code;error=exc.read().decode('utf-8',errors='replace')
                        if subject:error=error.replace(subject.orch.ego.config.openai_api_key,'[redacted]')
                        (out/f'http-error-{idx:02}.txt').write_text(error,encoding='utf-8')
                    raise
                finally:
                    entry['seconds']=time.monotonic()-start;save();print(json.dumps(entry,ensure_ascii=False),flush=True)
            llm={k:v for k,v in live['llm'].items() if 'key' not in k.lower() and 'token' not in k.lower()} if args.full_configuration else {}
            llm.update(run_mode='openai',remote_calls_enabled=True,ego_model='deepseek-flash',
                       openai_base_url=live['llm']['openai_base_url'],enable_thinking=False)
            subject=Subject(source/'runtime_data'/out.name,llm=llm,card=card,full_config=live if args.full_configuration else None)
            subject.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
            if args.full_configuration:
                from models.schemas import IdState
                from psyche.situation_engine import AffectState
                subject.orch.id_engine.state=IdState.model_validate(report['final_id_state'] if args.resume else saved['id_state'])
                if not args.resume:subject.orch.id_engine.state.last_update_ts=time.time()
                profile=json.loads((root/'phi_personality_card.json').read_text(encoding='utf-8-sig'))
                subject.orch.deliberation_engine.host_session_id=subject.session
                subject.k.bind_interlocutor(subject.session,profile['master'],'configured_local_owner')
                with sqlite3.connect((root/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
                    c.row_factory=sqlite3.Row
                    row=c.execute('SELECT * FROM affect_state_records WHERE id=1').fetchone()
                if row and not args.resume:subject.orch.situation_engine.store.save_affect_state(AffectState.from_dict(dict(row)))
                configuration={'source':'psyche_live_config.json + psyche/psyche_state.json + existing affect_state_records',
                    'persona_sha256':hashlib.sha256(json.dumps(card,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),
                    'dynamics_sha256':hashlib.sha256(json.dumps(live['dynamics'],sort_keys=True,ensure_ascii=False).encode()).hexdigest(),
                    'identity_binding':'configured owner '+profile['master'],
                    'initial_id_state':subject.orch.id_engine.state.model_dump(),
                    'initial_affect':dict(row) if row else None,
                    'isolation_overrides':['remote enabled only in trial','worker daemon disabled; normal single turns',
                        'web discovery disabled','external tools disconnected','trial background budget 0'],
                    'memory_scope':'fresh scenario memory; production conversation history not replayed'}
                if not args.resume:report['configuration']=configuration
            report['isolated_database']=str(subject.orch.db.db_path) if hasattr(subject.orch.db,'db_path') else str(subject.path)
            report['session_id']=subject.session
            def no_external_effect(tool,params,*a,**kw):
                report['effect_attempts'].append({'round':current['round'],'tool':tool,'params':params})
                return {'success':False,'status':'not_executed_in_dialogue_trial','error':'This isolated conversational trial has no external effector.'}
            perform=subject.k.symbolizer._perform_request
            def observed(session,source_id,text,prompt,purpose,source_kind,stimulus_id,max_tokens,validate):
                operation.context={'purpose':purpose,'source_id':source_id,'source_kind':source_kind,'text':text}
                operation.entries=[]
                try:
                    result=perform(session,source_id,text,prompt,purpose,source_kind,stimulus_id,max_tokens,validate)
                    for entry in operation.entries:
                        entry['local_call_id']=result.get('call_id')
                        entry['module_result']={k:result.get(k) for k in ('status','error','failure_kind')}
                    save();return result
                finally:operation.context=None
            with patch('urllib.request.urlopen',side_effect=capture),patch.object(subject.orch.tools,'execute',side_effect=no_external_effect),patch.object(subject.k.symbolizer,'_perform_request',side_effect=observed):
                for number,text in enumerate(inputs,1):
                    if args.max_rounds is not None and number>args.max_rounds:
                        report['stop_reason']='planned_checkpoint';save();break
                    existing=next((r for r in report['rounds'] if r['number']==number),None)
                    completed={'input_integrated_and_expression_stored','input_integrated_and_quiet'}
                    if existing and existing.get('stop_reason') in completed:continue
                    if args.advance_scenes and existing and existing.get('stop_reason')=='observation_window_or_call_allowance_reached':continue
                    assert_offline(root);current['round']=number;start=time.time();start_calls=len(report['calls'])
                    before=subject.k.state(subject.session)
                    if existing:before=json.loads((out/f'round-{number}-before.json').read_text(encoding='utf-8'))
                    else:dump(f'round-{number}-before.json',before)
                    old_messages={m['message_id'] for m in subject.messages()}
                    with subject.orch.db._get_connection() as c:
                        cursor=c.execute('SELECT COALESCE(MAX(rowid),0) FROM kernel_transitions').fetchone()[0]
                    if existing:
                        row=existing;start=row['started_at'];cursor=row['transition_cursor'];old_messages=set(row['prior_message_ids'])
                        row.pop('stop_reason',None)
                    else:
                        row={'number':number,'input':text,'started_at':start,'steps':[],
                             'transition_cursor':cursor,'prior_message_ids':list(old_messages)}
                        report['rounds'].append(row);row['admission']=subject.orch.cognition.accept_web(text)
                    save()
                    deadline=time.monotonic()+300
                    quiet_ticks=0
                    while time.monotonic()<deadline and len(report['calls'])-start_calls<12 and len(report['calls'])<45:
                        step=subject.turn();row['steps'].append({'at':time.time(),**step});save()
                        jobs=subject.k.symbolizer.jobs
                        if jobs and jobs.thread and jobs.thread.is_alive():jobs.thread.join(.5)
                        if report.get('budget_blocked'):
                            row['stop_reason']='shared_budget_wait';break
                        messages=[m for m in subject.messages() if m['message_id'] not in old_messages]
                        with subject.orch.db._get_connection() as c:
                            incoming=c.execute('SELECT status,offset,error FROM kernel_inputs WHERE source_id=?',
                                (row['admission']['inbound_event_id'],)).fetchone()
                        if messages and incoming and incoming['status']=='integrated' and not subject.k.symbolizer.busy:
                            state=subject.k.state(subject.session)
                            remaining=[n for n in state['needs'] if n.get('source_id')==row['admission']['inbound_event_id']
                                       and n.get('mode') in ('answer','attention') and n.get('status')=='open']
                            if not remaining:row['stop_reason']='input_integrated_and_expression_stored';break
                        if not step.get('handled') and not subject.k.symbolizer.busy:
                            if args.scene_file and incoming and incoming['status']=='integrated' and not messages:
                                quiet_ticks+=1
                                if quiet_ticks>=8:
                                    row['stop_reason']='input_integrated_and_quiet';break
                            time.sleep(.5)
                        else:quiet_ticks=0
                    else:row['stop_reason']='observation_window_or_call_allowance_reached'
                    if subject.k.symbolizer.jobs and subject.k.symbolizer.jobs.thread:
                        subject.k.symbolizer.jobs.thread.join(65)
                    after=subject.k.state(subject.session);dump(f'round-{number}-after.json',after)
                    row['outputs']=[m for m in subject.messages() if m['message_id'] not in old_messages]
                    with subject.orch.db._get_connection() as c:
                        row['transitions']=[{**dict(r),'detail':json.loads(r['detail_json'])} for r in c.execute(
                            'SELECT rowid,* FROM kernel_transitions WHERE rowid>? ORDER BY rowid',(cursor,))]
                        row['language_operations']=[dict(r) for r in c.execute(
                            'SELECT * FROM local_symbolization_calls WHERE created_at>=? ORDER BY created_at',(start,))]
                    row['state_summary']={'entities':after['entities'],'assertions':after.get('assertions',[]),
                        'relations':after['relations'],'needs':after['needs'],'ongoing_attention':after.get('ongoing_attention',{}),
                        'primary':after.get('primary'),'version_before':before.get('version'),'version_after':after.get('version')}
                    row['seconds']=time.time()-start;save()
                    print(json.dumps({'round_complete':number,'outputs':row['outputs'],'reason':row['stop_reason'],
                                      'seconds':row['seconds']},ensure_ascii=False),flush=True)
                    if row['stop_reason'] not in completed and not (args.advance_scenes and row['stop_reason']=='observation_window_or_call_allowance_reached'):
                        report['stop_reason']='unfinished_round';save();break
    finally:
        if subject:
            report['final_id_state']=subject.orch.id_engine.state.model_dump()
            subject.close()
        report['billing']=billing(report['calls'])
        report['ledger_after']=guard.summary();report['ended_at']=time.time();save()


if __name__=='__main__':main()
