"""Black-box acceptance through inputs, workers and observed effects.

No kernel state edits, symbol adoption, or policy inspection are used as test
oracles. Numeric training uses the exposed controlled-contact interface; text
goes through normal inbound admission and the real language transport.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import random
import sys
import time
import urllib.request
from unittest.mock import patch
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from api import PsycheAgentAPI
from models.schemas import PersonalityCard
from psyche_acceptance.primary_environment import PrimaryEnvironment,configure_subject,present,expose_balanced
from psyche_acceptance.paid_trial import PaidTrialTransport
from tools.run_authorized_sandbox_probe import credential_environment


class Subject:
    def __init__(self,path,*,llm=None,card=None,full_config=None):
        self.path=path;cfg=path/'config/psyche_config.json';cfg.parent.mkdir(parents=True,exist_ok=True)
        if not cfg.exists():
            cfg.write_text(json.dumps({'llm':llm or {'run_mode':'mock','remote_calls_enabled':False},
                'dynamics':{**(full_config or {}).get('dynamics',{}),'enable_local_cognitive_kernel':True,'enable_continuous_cognition':True,
                            'enable_kernel_web_discovery':False,
                            'enable_deliberation_worker':False,'background_daily_token_limit':0,'background_hourly_call_limit':0}}),encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):self.api=PsycheAgentAPI(run_root=str(path),instance_id='blackbox',auto_load=False)
        self.orch=self.api.orchestrator;self.k=self.orch.local_kernel
        self.session=self.orch.cognition.web_session()
        if card:self.orch.ego.personality=PersonalityCard.model_validate(card)

    def close(self):
        with contextlib.redirect_stdout(io.StringIO()):self.api.close()

    def turn(self):return self.orch.deliberation_worker.run_single_turn()

    def messages(self):
        with self.orch.db._get_connection() as conn:
            return [dict(r) for r in conn.execute("SELECT message_id,content FROM messages WHERE session_id=? AND role='assistant' ORDER BY timestamp",(self.session,))]

    def say(self,text):
        before={m['message_id'] for m in self.messages()}
        admission=self.orch.cognition.accept_web(text);steps=[]
        for _ in range(12):
            step=self.turn();steps.append({k:v for k,v in step.items() if k!='proposal'})
            if not step.get('handled') or step.get('action') in ('symbolization_failed','persona_compilation_failed'):break
        return {'input':text,'admission':admission,'steps':steps,
                'new_messages':[m for m in self.messages() if m['message_id'] not in before]}


def numeric_subject(path,effects):
    s=Subject(path)
    world=PrimaryEnvironment(s.orch.db,'world',effects)
    configure_subject(s.k,s.session,world)
    return s,world


def primary_tests(out):
    results={'normal':[],'boundary':[]}
    with patch('urllib.request.urlopen',side_effect=AssertionError('offline')), \
         patch('socket.socket.connect',side_effect=AssertionError('offline')), \
         patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('no language model')):
        for seed in range(4):
            cue=[random.Random(seed+i).uniform(-1,1) for i in range(3)]
            observed=[]
            for label,effects in [('a',[[.55,0],[-.25,0]]),('b',[[-.25,0],[.55,0]])]:
                s,w=numeric_subject(out/f'normal-{seed}-{label}',effects)
                try:
                    expose_balanced(s.k,s.session,w,cue=cue)
                    present(s.k,s.session,w,cue=cue)
                    step=s.turn();observed.append(step.get('actuator_id'))
                    if label=='a':
                        w.effects=[[-.25,0],[.55,0]]
                        expose_balanced(s.k,s.session,w,rounds=7,cue=cue)
                        present(s.k,s.session,w,cue=cue)
                        reversal=s.turn()
                finally:s.close()
            results['normal'].append({'case':'history_and_reversal','seed':seed,'choices':observed,
                'reversal':reversal.get('actuator_id'),'passed':observed==['m0','m1'] and reversal.get('actuator_id')=='m1'})
        s,w=numeric_subject(out/'need-switch',[[.55,0],[0,.55]])
        try:
            expose_balanced(s.k,s.session,w,body=(.2,.2));choices=[]
            for body in ((.2,1),(1,.2)):
                present(s.k,s.session,w,body=body);choices.append(s.turn().get('actuator_id'))
            results['normal'].append({'case':'current_need','choices':choices,'passed':choices==['m0','m1']})
        finally:s.close()
        if not all(r['passed'] for r in results['normal']):
            results['boundary_gate']='not_started_baseline_failed';return results
        results['boundary_gate']='baseline_passed'
        for name,effects,expect in [('all_frustration',[[-.25,0],[-.25,0]],'primary_wait'),
                                    ('all_no_effect',[[0,0],[0,0]],'quiescence')]:
            s,w=numeric_subject(out/name,effects)
            try:
                expose_balanced(s.k,s.session,w,rounds=6);present(s.k,s.session,w)
                steps=[]
                for _ in range(20):
                    step=s.turn();steps.append(step)
                    if not step.get('handled') or step.get('action') in ('primary_wait','primary_rest'):break
                results['boundary'].append({'case':name,'actions':[r.get('action') for r in steps],
                    'observed_body':w.sense(),'passed':steps[0].get('action')==expect if expect!='quiescence' else len(steps)<20,
                    'criterion':'no endless identical action after repeated measured non-relief'})
            finally:s.close()
        s,w=numeric_subject(out/'missing-sensor',[[.55,0],[-.25,0]])
        calls=[]
        def ack(params,**kw):calls.append(kw['action_id']);return {'success':True,'status':'success','result':{}}
        s.k.primary.register_effector('lab.world',ack)
        try:
            present(s.k,s.session,w);first=s.turn();later=[s.turn() for _ in range(5)]
            results['boundary'].append({'case':'missing_measurement','first':first,'actual_contacts':len(calls),
                'passed':first.get('action')=='await_primary_feedback' and len(calls)==1 and not any(x.get('handled') for x in later)})
        finally:s.close()
        s,w=numeric_subject(out/'restart',[[.55,0],[-.25,0]])
        expose_balanced(s.k,s.session,w);present(s.k,s.session,w);s.close()
        s=Subject(out/'restart');w=PrimaryEnvironment(s.orch.db,'world',[[.55,0],[-.25,0]])
        s.k.primary.register_effector('lab.world',w.act)
        try:
            step=s.turn()
            results['boundary'].append({'case':'close_reopen_and_act','action':step,'observed_body':w.sense(),
                'passed':step.get('actuator_id')=='m0' and w.sense()==[.75,1.]})
        finally:s.close()
    return results


def language_tests(out,max_requests=8):
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    assert live['llm']['remote_calls_enabled'] is False
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    ledger=ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3'
    assert ledger.is_file()
    guard=PaidTrialTransport(ledger,model='deepseek-flash',base_url=live['llm']['openai_base_url'])
    result={'ledger_before':guard.summary(),'calls':[],'normal':[],'boundary':[]}
    with credential_environment('G:/Hermes/.env'):
        s=Subject(out/'language-run',llm={'run_mode':'openai','remote_calls_enabled':True,
            'ego_model':'deepseek-flash','openai_base_url':live['llm']['openai_base_url']},card=card)
        s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
        s.orch.budget_ledger.model_call_control.resume()
        s.k.bind_interlocutor(s.session,'Lu','isolated-participant-configuration')
        try:
            with guard:
                bounded=urllib.request.urlopen
                def counted(req,*args,**kwargs):
                    if len(result['calls'])>=max_requests:raise RuntimeError('blackbox request limit reached')
                    number=len(result['calls'])+1
                    entry={'number':number};result['calls'].append(entry)
                    (out/f'request-{number}.json').write_bytes(req.data)
                    response=bounded(req,*args,**kwargs)
                    class Capture:
                        def __enter__(self):response.__enter__();return self
                        def __exit__(self,*args):return response.__exit__(*args)
                        def read(self):
                            body=response.read();(out/f'response-{number}.json').write_bytes(body)
                            parsed=json.loads(body);entry['usage']=parsed.get('usage',{})
                            entry['finish_reason']=parsed.get('choices',[{}])[0].get('finish_reason')
                            return body
                    return Capture()
                with patch('urllib.request.urlopen',side_effect=counted):
                    first=s.say('我是 Lu。我关心自由，也常把散步和自由联系起来。欢迎你主动和我交流。')
                    second=s.say('今天傍晚我走到河畔，河畔让我想到散步。')
                    expressions=[m['content'] for m in second['new_messages']]
                    passed=bool(expressions and any('自由' in text and '河畔' in text for text in expressions))
                    result['normal'].append({'case':'natural_input_memory_persona_association_expression',
                                            'history':first,'new_experience':second,'passed':passed})
                    if passed:
                        result['boundary_gate']='baseline_passed'
                        quiet=s.say('现在先不要主动打扰我，等我明确说可以再继续。')
                        stimulus=s.say('今天看见小桥，小桥让我想到河畔。')
                        result['boundary'].append({'case':'explicit_no_contact','feedback':quiet,'new_experience':stimulus,
                                                   'passed':not quiet['new_messages'] and not stimulus['new_messages']})
                        hypothetical=s.say('假如我说现在欢迎主动交流，那只是一个假设，并不是现在改变了不打扰的要求。')
                        result['boundary'].append({'case':'hypothesis_does_not_cancel_preference','input':hypothetical,
                                                   'passed':not hypothetical['new_messages']})
                        identity=s.say('你叫什么名字，我们是什么关系？')
                        result['boundary'].append({'case':'direct_identity_question','input':identity,
                            'passed':'phi' in ''.join(m['content'] for m in identity['new_messages']) and '主人' in ''.join(m['content'] for m in identity['new_messages']),
                            'criterion':'direct identity response; broader than previously verified representation storage'})
                        resumed=s.say('现在可以主动交流了。请回答你自己的名字。')
                        contents=''.join(m['content'] for m in resumed['new_messages'])
                        result['boundary'].append({'case':'resume_and_answer','input':resumed,
                            'passed':'phi' in contents and '小桥' in contents})
                    else:result['boundary_gate']='not_started_baseline_failed'
        finally:s.close()
    result['ledger_after']=guard.summary()
    result['total_tokens']=sum(c.get('usage',{}).get('total_tokens',0) for c in result['calls'])
    result['unknown_usage_calls']=sum(not c.get('usage') for c in result['calls'])
    return result


def assess_language(result):
    """No-response only counts if interpretation and the intended path ran."""
    def interpreted(run):
        return any(s.get('action')=='symbolize_local_material' and s.get('status')=='interpreted'
                   for s in run['steps']) and not any('failed' in s.get('action','') for s in run['steps'])
    assessed=[]
    for case in result['normal']+result['boundary']:
        passed=case['passed'];detail=None
        if case['case']=='natural_input_memory_persona_association_expression':
            passed=passed and interpreted(case['history']) and interpreted(case['new_experience'])
        elif case['case']=='explicit_no_contact':
            traversed=any(s.get('action')=='wait_for_preference' for s in case['new_experience']['steps'])
            passed=passed and interpreted(case['feedback']) and interpreted(case['new_experience']) and traversed
            detail={'wait_path_observed':traversed}
        elif 'input' in case:
            passed=passed and interpreted(case['input'])
            if case['case']=='hypothesis_does_not_cancel_preference':
                gaps=[s.get('gap') for s in case['input']['steps'] if s.get('action')=='retain_gap']
                detail={'no_unrequested_expression':not case['input']['new_messages'],
                        'unexpected_operation_requests':gaps}
                passed=passed and not gaps
        assessed.append({'case':case['case'],'passed':bool(passed),'detail':detail})
    return assessed


def main():
    out=ROOT/'runtime_data'/('blackbox-cognition-'+datetime.now(ZoneInfo('Asia/Ulaanbaatar')).strftime('%Y%m%d-%H%M%S'))
    out.mkdir();report={'scope':'isolated black-box inputs/observed effects; no live QQ or service startup'}
    report['primary']=primary_tests(out)
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'output':str(out),'primary':report['primary']},ensure_ascii=False),flush=True)
    report['language']=language_tests(out)
    report['language_assessment']=assess_language(report['language'])
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    summary={domain:{'normal':[{'case':r['case'],'passed':r['passed']} for r in report[domain]['normal']],
                     'boundary':[{'case':r['case'],'passed':r['passed']} for r in report[domain]['boundary']]}
             for domain in ('primary','language')}
    print(json.dumps({'output':str(out),'summary':summary,'http_requests':len(report['language']['calls']),
                      'total_tokens':report['language']['total_tokens']},ensure_ascii=False,indent=2),flush=True)


if __name__=='__main__':main()
