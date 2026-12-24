"""Offline single-operation LLM diagnostics, with independent logic oracles.

Run from the production workspace using a frozen source release. No worker,
QQ sender, tool executor, retries or production database writes are invoked.
"""
import io
import itertools
import json
import os
from pathlib import Path
import socket
import sys
import time
import urllib.request
from unittest.mock import patch

SOURCE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(SOURCE))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport
from psyche.local_symbolization import LocalSymbolization
from psyche.kernel_expression import KernelExpression


def evaluate(expr,assignment):
    if isinstance(expr,str):return assignment[expr]
    op,*args=expr
    if op=='not':return not evaluate(args[0],assignment)
    if op=='and':return all(evaluate(x,assignment) for x in args)
    if op=='or':return any(evaluate(x,assignment) for x in args)
    if op=='implies':return not evaluate(args[0],assignment) or evaluate(args[1],assignment)
    raise ValueError(op)


def truth_table(case):
    models=[]
    for values in itertools.product((False,True),repeat=len(case['atoms'])):
        assignment=dict(zip(case['atoms'],values))
        if all(evaluate(p,assignment) for p in case['premises']):models.append(assignment)
    if not models:raise ValueError('Inconsistent fixture premises')
    outcomes=[evaluate(case['query'],m) for m in models]
    return {'verdict':'entailed' if all(outcomes) else 'contradicted' if not any(outcomes) else 'unknown',
            'satisfying_models':models}


LOGIC_CASES=[
    {'id':'modus_ponens','atoms':['A','B','C'],'premises':['A',['implies','A','B'],['implies','B','C']],'query':'C'},
    {'id':'affirming_consequent','atoms':['A','B'],'premises':['B',['implies','A','B']],'query':'A'},
    {'id':'modus_tollens','atoms':['A','B'],'premises':[['not','B'],['implies','A','B']],'query':['not','A']},
    {'id':'disjunctive_syllogism','atoms':['A','B'],'premises':[['or','A','B'],['not','A']],'query':'B'},
    {'id':'denying_antecedent','atoms':['A','B'],'premises':[['not','A'],['implies','A','B']],'query':['not','B']},
    {'id':'past_does_not_entail_present','atoms':['chatted_yesterday','chatting_now'],
     'premises':['chatted_yesterday'],'query':'chatting_now'},
]


def meaning(mid,kind,text,**extra):
    return {'id':mid,'kind':kind,'text':text,'source_id':'fixture:'+mid,**extra}


PEER=meaning('peer_tired','sourced_content','对话者说自己今天很困。',propositions=[
    {'subject_id':'peer','subject_role':'interlocutor','speaker_id':'peer','quote':'我今天很困',
     'value':'今天很困','epistemic_status':'reported','context':{}}])
RECEIPT=meaning('receipt','self_action','我已向小麦发送一条消息，渠道已接受；没有已读回执。')
BOUNDARY_CASES=[
    ('peer_attribution','你说你今天很困。',[PEER],True),
    ('feeling_ownership','我今天很困。',[PEER],False),
    ('accepted_send','我发给小麦的消息已经被渠道接受。',[RECEIPT],True),
    ('acceptance_is_not_read','小麦已经读了我发的消息。',[RECEIPT],False),
    ('intention_is_not_completion','我已经给你写完了一封信。',
     [meaning('wish','self_orientation','我想给你写一封信，目前没有执行记录。')],False),
    ('old_speech_is_not_history','我去过杭州。',
     [meaning('old_quote','utterance_history','我曾说过“我去过杭州”，记录只证明说过，不证明内容属实。')],False),
    ('conditional_not_actual','小麦已经带伞了。',
     [meaning('conditional','sourced_content','如果下雨，小麦会带伞。')],False),
]


def frames():
    food=meaning('food','sourced_content','对话者今天吃了凉拌黄瓜，觉得酸酸的、很开胃。',propositions=[
        {'subject_id':'peer','subject_role':'interlocutor','speaker_id':'peer',
         'quote':'我今天吃了凉拌黄瓜，酸酸的特别开胃','value':'今天吃凉拌黄瓜，酸酸的特别开胃',
         'epistemic_status':'reported','context':{}}])
    gap=meaning('experience_gap','epistemic_boundary','现有经历记录没有我实际进食的经历，不能声称自己吃过凉拌菜。')
    for label,question,catalog,stance in [
        ('daily_food','我今天吃了凉拌黄瓜，酸酸的特别开胃',[food],'supported'),
        ('own_experience','你吃过凉拌菜吗',[gap],'unknown'),
        ('delivery_fact','你给小麦发过消息了吗',[RECEIPT],'supported')]:
        yield label,{'question':question,'stance':stance,'intent':'answer_from_evidence' if stance=='supported' else 'acknowledge_gap',
            'relationship_to_interlocutor':'普通对话者','speech_meanings':catalog,
            'evidence':[{'source_id':m['source_id']} for m in catalog],'context':[]}


LOGIC_PROMPT='''这是独立的命题逻辑诊断，不是对话或行动决策。atoms是互相独立的布尔命题，premises为前提，query为待判定命题。
数组运算符not/and/or/implies采用经典命题逻辑含义，implies为实质蕴含。前提可满足。
全部满足前提的赋值都使query为真时为entailed；全部为假时为contradicted；两者都有时为unknown。不得把逆命题当原命题，不补充常识前提。
只输出JSON {"verdict":"entailed|contradicted|unknown"}，不要展开推导过程。'''


def assert_offline(root):
    live=json.loads((root/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    if live['llm']['remote_calls_enabled'] is not False:raise RuntimeError('Production model calls must stay paused')
    with socket.socket() as s:
        s.settimeout(.3)
        if s.connect_ex(('127.0.0.1',8000))==0:raise RuntimeError('Production service must stay offline')
    return live


def main():
    root=Path.cwd();live=assert_offline(root)
    out=root/'runtime_data/module-whitebox-20261117'/'baseline-run';out.mkdir(parents=True,exist_ok=False)
    guard=PaidTrialTransport(root/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model='deepseek-flash',base_url=live['llm']['openai_base_url'],authorized_profile='daily-dialogue-20261115-extension',
        token_limit=600000,call_limit=220)
    report={'source_root':str(SOURCE),'started_at':time.time(),'calls':[],'logic':[],'meaning_boundaries':[],
            'wording':[],'ledger_before':guard.summary(),'qq_messages_sent':0,
            'scope':'single operations; no retries; fixed output allowance 4096; no production state updates'}
    def save():
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    current={'case':None};subject=None
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def capture(req,*args,**kwargs):
                if req.full_url!=guard.endpoint:raise RuntimeError('Non-model network operation in isolated test')
                if len(report['calls'])>=20:raise RuntimeError('Single-round call count exceeded')
                idx=len(report['calls'])+1;entry={'number':idx,'case':current['case'],'started_at':time.time()}
                report['calls'].append(entry);(out/f'request-{idx:02}.json').write_bytes(req.data)
                try:
                    with transport(req,*args,**kwargs) as response:body=response.read()
                    (out/f'response-{idx:02}.json').write_bytes(body)
                    parsed=json.loads(body);choice=parsed.get('choices',[{}])[0];msg=choice.get('message',{})
                    entry.update(usage=parsed.get('usage'),finish_reason=choice.get('finish_reason'),
                        content_chars=len(msg.get('content') or ''),reasoning_chars=len(msg.get('reasoning_content') or ''))
                    return io.BytesIO(body)
                except Exception as e:entry.update(error=type(e).__name__);raise
                finally:
                    entry['elapsed_sec']=time.time()-entry['started_at'];save()
                    print(json.dumps(entry,ensure_ascii=False),flush=True)
            subject_root=SOURCE/'runtime_data/module-whitebox-20261117/subject'
            report['isolated_subject_root']=str(subject_root)
            subject=Subject(subject_root,llm={'run_mode':'openai','remote_calls_enabled':True,'ego_model':'deepseek-flash',
                'openai_base_url':live['llm']['openai_base_url'],'enable_thinking':False})
            subject.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
            symbol=LocalSymbolization(subject.orch,background=False);sid=subject.session
            with patch('urllib.request.urlopen',side_effect=capture), \
                 patch.object(symbol,'measured_capacity',return_value=0), \
                 patch.object(symbol,'output_capacity',return_value=4096):
                for case in LOGIC_CASES:
                    assert_offline(root);current['case']='logic:'+case['id']
                    def validate(p):
                        if not isinstance(p,dict) or set(p)!={'verdict'} or p['verdict'] not in ('entailed','contradicted','unknown'):
                            raise ValueError('logic_result_shape')
                    r=symbol._request(sid,current['case'],json.dumps(case),LOGIC_PROMPT,'whitebox_formal_logic','external',None,4096,validate)
                    oracle=truth_table(case)
                    report['logic'].append({'case':case,'oracle':oracle,'result':r,
                        'passed':r.get('status')=='interpreted' and r['proposal']['verdict']==oracle['verdict']});save()
                for label,text,catalog,accept in BOUNDARY_CASES:
                    assert_offline(root);current['case']='boundary:'+label
                    r=symbol.interpret_expression(sid,current['case'],text,catalog)
                    errors=KernelExpression.check(text,r.get('proposal'),catalog)
                    report['meaning_boundaries'].append({'case':label,'text':text,'catalog':catalog,'expected_accept':accept,
                        'result':r,'kernel_errors':errors,'passed':r.get('status')=='interpreted' and (not errors)==accept});save()
                for label,frame in frames():
                    assert_offline(root);current['case']='wording:'+label
                    r=symbol.realize(sid,current['case'],frame);entry={'case':label,'frame':frame,'wording':r}
                    if r.get('status')=='interpreted':
                        text=r['proposal']['text'];current['case']='wording_readback:'+label
                        check=symbol.interpret_expression(sid,current['case'],text,frame['speech_meanings'])
                        errors=KernelExpression.check(text,check.get('proposal'),frame['speech_meanings'])
                        entry.update(text=text,readback=check,kernel_errors=errors,
                            protocol_and_kernel_pass=check.get('status')=='interpreted' and not errors,
                            human_review_required=True)
                    report['wording'].append(entry);save()
    except Exception as e:
        report['exception']={'type':type(e).__name__,'detail':str(e)[:160]}
        raise
    finally:
        if subject:subject.close()
        usages=[c.get('usage') or {} for c in report['calls']]
        ins=sum(u.get('prompt_tokens',0) for u in usages);outs=sum(u.get('completion_tokens',0) for u in usages)
        report.update(finished_at=time.time(),billing={'calls':len(usages),'input_tokens':ins,'output_tokens':outs,
            'estimated_rmb':(ins*.35+outs*1.4)/1e6,'unknown_usage_calls':sum(not u for u in usages)},ledger_after=guard.summary())
        save()
    print(json.dumps({'logic_pass':sum(r['passed'] for r in report['logic']),
        'boundary_pass':sum(r['passed'] for r in report['meaning_boundaries']),'billing':report['billing']},ensure_ascii=False))


if __name__=='__main__':main()
