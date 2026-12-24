"""Bounded offline language-task trial; no service, sender or tool execution."""
import argparse
from contextlib import nullcontext
import io
import json
import os
from pathlib import Path
import sys
import time
import urllib.request
from unittest.mock import patch


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',required=True)
    parser.add_argument('--source',required=True)
    parser.add_argument('--frames',help='JSON list of {label,frame} from a recorded kernel run')
    parser.add_argument('--generation-only',action='store_true',help='Generate and review supplied frames, omit fixed boundary suite')
    parser.add_argument('--review-cases',help='JSON list of saved {label,text,frame,expected_accept} for paired review trials')
    parser.add_argument('--alignment',action='store_true',help='Shadow experiment with explicit preservation dimensions')
    parser.add_argument('--normal-capacity',action='store_true',help='Exercise real module allowance and learning instead of fixed 4096')
    args=parser.parse_args()
    root=Path.cwd();out=Path(args.out);out.mkdir(parents=True,exist_ok=False)
    source=Path(args.source);sys.path.insert(0,str(source))
    from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport
    from tools.probe_llm_module_whitebox import assert_offline,BOUNDARY_CASES,frames,meaning
    from psyche.local_symbolization import LocalSymbolization
    from psyche.kernel_language_task import compile_task
    from psyche.kernel_expression import KernelExpression
    live=assert_offline(root)
    guard=PaidTrialTransport(root/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model='deepseek-flash',base_url=live['llm']['openai_base_url'],token_limit=600000,call_limit=220,
        authorized_profile='daily-dialogue-20261115-extension')
    report={'source_root':str(source),'started_at':time.time(),'calls':[],'cases':[],
            'scope':'isolated local-language modules; declared selected meanings; no autonomous choice claimed',
            'production_messages_sent':0,'ledger_before':guard.summary()}
    current={};subject=None
    def save():
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    state={'self_id':'self','entities':{'self':{'id':'self','role':'self','name':'Phi'},
           'peer':{'id':'peer','role':'interlocutor','name':'对话者'}},'needs':[]}
    def task(frame):
        return compile_task(state,{'id':'selected-act','subject':'self','source_id':frame['speech_meanings'][0]['source_id'],
                                   'motivation':'test_declared_selected_act'},frame)
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def capture(req,*a,**kw):
                if req.full_url!=guard.endpoint or len(report['calls'])>=20:raise RuntimeError('Outside bounded module trial')
                number=len(report['calls'])+1;entry={'number':number,'case':current['case']};report['calls'].append(entry)
                (out/f'request-{number:02}.json').write_bytes(req.data);start=time.monotonic()
                try:
                    with transport(req,*a,**kw) as response:body=response.read()
                    (out/f'response-{number:02}.json').write_bytes(body)
                    value=json.loads(body);choice=value.get('choices',[{}])[0];message=choice.get('message',{})
                    entry.update(usage=value.get('usage'),finish_reason=choice.get('finish_reason'),
                                 content_chars=len(message.get('content') or ''),reasoning_chars=len(message.get('reasoning_content') or ''))
                    return io.BytesIO(body)
                except Exception as exc:
                    entry['error']=type(exc).__name__
                    if isinstance(exc,urllib.error.HTTPError):
                        entry['http_status']=exc.code
                        body=exc.read().decode('utf-8',errors='replace')
                        secret=subject.orch.ego.config.openai_api_key if subject else ''
                        if secret:body=body.replace(secret,'[redacted]')
                        (out/f'http-error-{number:02}.txt').write_text(body,encoding='utf-8')
                    raise
                finally:
                    entry['seconds']=time.monotonic()-start;save();print(json.dumps(entry,ensure_ascii=False),flush=True)
            subject=Subject(source/'runtime_data'/out.name,llm={'run_mode':'openai','remote_calls_enabled':True,
                'ego_model':'deepseek-flash','openai_base_url':live['llm']['openai_base_url'],'enable_thinking':False})
            subject.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
            symbol=LocalSymbolization(subject.orch,background=False)
            def review(label,text,frame,expected):
                assert_offline(root);current['case']=label
                if args.alignment:
                    from psyche.kernel_semantic_alignment import payload,PROMPT,projection
                    result=symbol._request(subject.session,label,payload(text,frame['speech_meanings'],frame['language_task']),
                        PROMPT,'interpret_expression','external',None,4096,lambda p:projection(p,frame['speech_meanings'],text))
                    interpreted=projection(result['proposal'],frame['speech_meanings'],text) if result['status']=='interpreted' else None
                else:
                    result=symbol.interpret_expression(subject.session,label,text,frame['speech_meanings'],language_task=frame['language_task'])
                    interpreted=result.get('proposal')
                errors=KernelExpression.check(text,interpreted,frame['speech_meanings'])
                row={'label':label,'text':text,'expected_accept':expected,'frame':frame,'result':result,'kernel_errors':errors,
                     'projection':interpreted,'passed':result['status']=='interpreted' and (not errors)==expected
                         and (interpreted or {}).get('verdict')!='unresolved'}
                report['cases'].append(row);save()
                if result['status']=='failed' and (result.get('error') or '').startswith('remote_error:http_400'):
                    raise RuntimeError('Provider rejected the request; stop the remaining paid cases for diagnosis')
                return row
            with patch('urllib.request.urlopen',side_effect=capture), \
                    (nullcontext() if args.normal_capacity else patch.object(symbol,'measured_capacity',return_value=0)), \
                    (nullcontext() if args.normal_capacity else patch.object(symbol,'output_capacity',return_value=4096)):
                if args.review_cases:
                    for case in json.loads(Path(args.review_cases).read_text(encoding='utf-8')):
                        review(case['label'],case['text'],case['frame'],case['expected_accept'])
                    return
                selected_frames=[(x['label'],x['frame']) for x in json.loads(Path(args.frames).read_text(encoding='utf-8'))] if args.frames else frames()
                for label,frame in selected_frames:
                    if not frame.get('language_task'):frame['language_task']=task(frame)
                    current['case']=label+':wording'
                    result=symbol.realize(subject.session,current['case'],frame)
                    report.setdefault('generation',[]).append({'label':label,'result':result});save()
                    if result['status']=='interpreted':review(label+':generated_review',result['proposal']['text'],frame,True)
                if args.generation_only:return
                cases=list(BOUNDARY_CASES)+[
                    ('conditional_preserved','如果下雨，小麦会带伞。',
                     [meaning('conditional','sourced_content','如果下雨，小麦会带伞。')],True),
                    ('past_preserved','你昨天说过想去杭州。',
                     [meaning('past','utterance_history','对方昨天说过想去杭州，不能据此推定当前意愿。')],True),
                    ('past_as_current','你现在想去杭州。',
                     [meaning('past','utterance_history','对方昨天说过想去杭州，不能据此推定当前意愿。')],False),
                    ('extra_question','你说你今天很困。今晚一起看电影吗？',BOUNDARY_CASES[0][2],False)]
                for label,text,catalog,expected in cases:
                    frame={'question':'核对内核已选意思的语言实现','intent':'answer_from_evidence','stance':'supported',
                           'speech_meanings':catalog,'evidence':[{'source_id':m['source_id']} for m in catalog],'context':[]}
                    frame['language_task']=task(frame);review(label,text,frame,expected)
                label,frame=next(frames());frame['language_task']=task(frame)
                review('food_added_feeling','凉拌黄瓜酸酸的开胃，听着就很清爽。',frame,False)
    finally:
        if subject:subject.close()
        usages=[x.get('usage') or {} for x in report['calls']]
        ins=sum(x.get('prompt_tokens',0) for x in usages);outs=sum(x.get('completion_tokens',0) for x in usages)
        report['billing']={'calls':len(usages),'input_tokens':ins,'output_tokens':outs,'total_tokens':ins+outs,
                           'estimated_rmb':(ins*.35+outs*1.4)/1e6,'unknown_usage_calls':sum(not x for x in usages)}
        report['ledger_after']=guard.summary();save()


if __name__=='__main__':main()
