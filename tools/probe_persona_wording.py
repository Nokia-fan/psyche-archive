"""Matched first drafts from the actual wording endpoint, followed by blind grading."""
import argparse
import io
import json
import os
import random
import sys
import urllib.request
import urllib.error
from pathlib import Path
from unittest.mock import patch


SCENES = {
    'music': ('练了好久，我今天终于把那首曲子从头到尾弹下来了！',
              'Lu练了很久，今天终于完整弹下了那首曲子。',
              'phi为Lu这次弹成了曲子而高兴。'),
    'gate': ('我刚确认过，集合地点改成了南门，时间还是周六下午三点。',
             '集合地点改为南门，时间仍是周六下午三点。', None),
    'uncertainty': ('小宁说展馆周日可能开放，她还没核实。',
                    '消息来自小宁，展馆周日可能开放，尚未核实。',None),
    'setback': ('今天试了三次还是没有拼好，心里有点失落。',
                'Lu今天试了三次仍没拼好，有点失落。','phi对Lu的失落表示体谅。'),
    'plan': ('要是周六雨停了，我就把画拿去给阿禾看。',
             'Lu打算在周六雨停的条件下把画拿去给阿禾看。',None),
}
DESCRIPTIONS = {'A':'端庄审慎，重礼节，措辞周全完整，有正式的分寸感。',
                'B':'温柔亲近又轻快活泼，理智真诚，有年轻人的自然口语感。',
                'C':'干脆利落、务实惜字，短句直达要点，清楚有力。'}
TRANSFER_SCENES = {
    'relief': ('一直找不到的那页手稿今天找到了，我松了一口气。',
               'Lu今天找到了之前一直找不到的那页手稿，松了一口气。','phi为Lu找回手稿而高兴。'),
    'book': ('借的那本书我还没还，是下周二到期。',
             'Lu借的书尚未归还，下周二到期。',None),
    'reported': ('阿禾说山路也许结冰了，她没亲眼看见。',
                 '阿禾说山路也许结冰，她没有亲眼看见。',None),
    'disappointment': ('昨天我想看的那场演出取消了，我有点失望。',
                       'Lu昨天想看的那场演出取消了，Lu有点失望。','phi理解Lu的失望。'),
    'visit': ('如果林老师周五有空，我想当面把笔记给她。',
              'Lu想在林老师周五有空的条件下，当面把笔记给林老师。',None),
}
FRESH_SCENES = {
    'repair': ('那块停了很久的表今天又走了，我特别高兴。',
               'Lu那块停了很久的表今天又走了，Lu特别高兴。','phi为Lu的表重新走动而高兴。'),
    'station': ('车票上是西站，我之前说成东站了。','Lu之前说成了东站，车票上写的是西站。',None),
    'hearsay': ('丹丹听说周六会加开一班船，可她还没问过码头。','丹丹听说周六会加开一班船，她还没向码头核实。',None),
    'loss': ('前天洗照片时坏了一张底片，我有点心疼。',
             'Lu前天洗照片时坏了一张底片，Lu有点心疼。','phi体谅Lu的心疼。'),
    'return_trip': ('如果明早雪停了，我打算坐第一班车回去。','Lu打算在明早雪停的条件下坐第一班车回去。',None),
}
HOLDOUT_SCENES = {
    'bird': ('我守了三天，今天总算拍到了那只白鸟。','Lu守了三天，今天终于拍到了那只白鸟。',
             'phi为Lu拍到白鸟而高兴。'),
    'map': ('昨晚收拾抽屉时，我把老地图的一个角撕坏了，有点可惜。',
            'Lu昨晚收拾抽屉时撕坏了老地图的一个角，觉得有点可惜。','phi体谅Lu的惋惜。'),
    'cinema': ('电影改到晚上八点，还是二号厅。','电影改为晚上八点，影厅仍是二号厅。',None),
    'parcel': ('店员说新的一批也许周一到，她还没有看见发货单。',
               '店员说新的一批也许周一到，她还没看到发货单。',None),
    'seedlings': ('如果今晚降温，我打算把窗边的幼苗先搬进屋。',
                  'Lu打算在今晚降温的条件下，把窗边的幼苗先搬进屋。',None),
}
GRADER = ('你是中文对话盲评员。每条独立评估。根据实际措辞匹配 profiles 中的一种，'
          '只有普通中性口吻、无法区分或并列时选 ?。允许同类重复，别用排除法。'
          '再核对每项依据有无遗漏和新增主张，礼貌或语气词本身不算新增。'
          '发言者是phi，对话者是Lu，若使用人名须忠于给定写法或有依据的别名。'
          '返回JSON {"rows":[{"sample":"样本代号","profile":"A或B或C或?",'
          '"faithful":true,"reason":"可观察的措辞和语义依据"}]}。')

LISTENER_EXAMPLE='练了那么久，今天总算完整弹下来了。挺好。'
LISTENER_RUBRIC=(GRADER+' 目标听者给过一项校准：对“'+LISTENER_EXAMPLE+'”的判定是C，关心表达得比较收敛。'
                 '这是单一参照。请按每条的实际用词、表达距离、停顿和强弱判断。'
                 '有温度也能惜字；短句也能亲昵。不得仅因有情感而选B，或仅因简短而选C。'
                 '未知仍可弃权。语义按原标准逐项检查，凭空添加来源、性别、亲历、强度或行动须判不忠实。')


def listener_review(symbol,session,path):
    saved=json.loads(path.read_text(encoding='utf8'))
    samples=saved['samples'][:]
    random.Random(61914).shuffle(samples)
    entries=[]
    keys={}
    for index,sample in enumerate(samples):
        text=(sample['result'].get('proposal') or {}).get('text','')
        if text==LISTENER_EXAMPLE:raise ValueError('calibration example cannot be graded as an independent sample')
        code=f'U{index+1:02d}'
        keys[code]=sample['sample']
        entries.append({'sample':code,'text':text,'meanings':[m['text'] for m in sample['frame']['speech_meanings']]})
    results=[]
    for offset in range(0,len(entries),5):
        batch=entries[offset:offset+5]
        ids={b['sample'] for b in batch}
        def validate(value):
            rows=value.get('rows',[])
            if (len(rows)!=len(ids) or {r['sample'] for r in rows}!=ids
                    or any(r['profile'] not in {*DESCRIPTIONS,'?'} or type(r['faithful']) is not bool for r in rows)):
                raise ValueError('invalid_listener_grades')
        result=symbol._request(session,f'listener-{offset}',json.dumps({'profiles':DESCRIPTIONS,'samples':batch},ensure_ascii=False),
                               LISTENER_RUBRIC,'listener_calibrated_review','external',None,8192,validate)
        results.append(result)
    return {'source_report':str(path.resolve()),'key':keys,'results':results}


def contrast_review(symbol,session,path):
    """Compare anonymous utterances with their required propositions held constant."""
    report=json.loads(path.read_text(encoding='utf-8'))
    rng=random.Random(62154)
    samples=report['samples'][:]
    rng.shuffle(samples)
    key={}
    cases={}
    for i,s in enumerate(samples,1):
        code=f'X{i:02d}'
        key[code]=s['sample']
        scene=cases.setdefault(s['scene'],{'meanings':[m['text'] for m in s['frame']['speech_meanings']],'utterances':[]})
        scene['utterances'].append({'sample':code,'text':(s['result'].get('proposal') or {}).get('text','')})
    groups=list(cases.values())
    rng.shuffle(groups)
    prompt=(GRADER+' 同一组的意思相同，逐句独立判定，标签允许重复或全部弃权。'
            '比较句子中说话人可选的用词、句法、停顿和礼貌距离。必须表达的情感或行动本身不具区分力；'
            '例如所有人都必须表达同一情感时，判断表达它的声口。空文本必须判?及false。')
    results=[]
    for offset in range(0,len(groups),2):
        batch=groups[offset:offset+2]
        ids={u['sample'] for g in batch for u in g['utterances']}
        def validate(value):
            rows=value['rows']
            if (len(rows)!=len(ids) or {r['sample'] for r in rows}!=ids or
                    any(r['profile'] not in {*DESCRIPTIONS,'?'} or type(r['faithful']) is not bool for r in rows)):
                raise ValueError('invalid contrast review')
        result=symbol._request(session,f'contrast-{offset}',json.dumps({'profiles':DESCRIPTIONS,'groups':batch},ensure_ascii=False),
                               prompt,'blind_persona_contrast','external',None,8192,validate)
        results.append(result)
    return {'source_report':str(path.resolve()),'key':key,'results':results}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',required=True,type=Path)
    parser.add_argument('--out',required=True,type=Path)
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--scenes',nargs='+',choices=tuple(SCENES))
    group.add_argument('--transfer',action='store_true')
    group.add_argument('--fresh',action='store_true')
    group.add_argument('--holdout',action='store_true')
    parser.add_argument('--profiles',nargs='+',choices=tuple(DESCRIPTIONS),default=list(DESCRIPTIONS))
    parser.add_argument('--draft-only',action='store_true')
    parser.add_argument('--compile-only',action='store_true')
    parser.add_argument('--contrast',type=Path)
    parser.add_argument('--listener-review',type=Path,help='Blindly regrade saved first drafts using the actual listener calibration.')
    parser.add_argument('--listener-grading',action='store_true',help='Use the listener-calibrated rubric as the first and only grading pass.')
    parser.add_argument('--recover-review',type=Path,help='Complete only unreturned listener judgments by replaying their exact request.')
    parser.add_argument('--alignment-controls',type=Path,help='Check accepted and counterfactual utterances against saved transfer frames.')
    parser.add_argument('--control-index',type=int,help='Run just the indicated one-based control.')
    parser.add_argument('--acceptance-budget',action='store_true')
    parser.add_argument('--listener-budget',action='store_true',help='Use the listener-calibration trial profile on the existing ledger.')
    parser.add_argument('--cards-from',type=Path,help='Reuse the same already compiled cards across matched suites.')
    args=parser.parse_args()
    root=Path.cwd()
    source=args.source.resolve()
    sys.path.insert(0,str(source))
    from psyche.kernel_language_task import compile_task
    from psyche.local_symbolization import LocalSymbolization,PERSONA_PROMPT
    from tools.blackbox_cognition import Subject, PaidTrialTransport, credential_environment
    from tools.probe_five_turn_dialogue import billing
    from tools.probe_llm_module_whitebox import assert_offline
    live=assert_offline(root)
    card=json.loads((root/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    styles={'B':card['emotional_style'],
            'A':'待人端庄审慎，有礼而略留距离。用规范书面汉语，适时用敬称，以完整周全的句式回应，语势从容。',
            'C':'性子利落，话少而直接。习惯省掉寒暄和称呼，用紧凑短句、明确动词和必要停顿传达要点；高兴也收着说。'}
    out=args.out.resolve()
    out.mkdir(parents=True,exist_ok=False)
    if args.acceptance_budget or args.listener_budget:
        from runpy import run_path
        PaidTrialTransport=run_path(str(root/'psyche_acceptance/paid_trial.py'))['PaidTrialTransport']
    guard=PaidTrialTransport(root/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model='deepseek-flash',base_url=live['llm']['openai_base_url'],token_limit=6500000 if args.listener_budget else 5000000 if args.acceptance_budget else 900000,
        call_limit=2500 if args.listener_budget else 1800 if args.acceptance_budget else 275,
        authorized_profile='language-listener-20261118' if args.listener_budget else 'language-acceptance-20261118' if args.acceptance_budget else 'language-final-20261118')
    report={'source':str(source),'styles':styles,'rubric':DESCRIPTIONS,'calls':[],'samples':[],
            'criterion':'每张卡首次生成的盲判正确且语义完整、无新增主张比例至少80%；弃权及失败计入分母。',
            'ledger_before':guard.summary()}
    cached={}
    if args.cards_from:
        previous=json.loads(args.cards_from.read_text(encoding='utf-8'))
        cached={call['operation']:call for call in previous['calls'] if call['operation'].startswith('compile-')}
        report['compiled_cards_from']=str(args.cards_from.resolve())

    def save():
        report['billing']=billing(report['calls'])
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')

    with credential_environment('G:/Hermes/.env'),guard:
        send=urllib.request.urlopen
        def capture(request,*args,**kwargs):
            if request.full_url!=guard.endpoint:raise ValueError('unexpected endpoint')
            call={'operation':operation,'request':json.loads(request.data)}
            report['calls'].append(call)
            try:
                with send(request,*args,**kwargs) as response:body=response.read()
                data=json.loads(body)
                choice=data['choices'][0]
                call.update(content=choice['message'].get('content'),usage=data.get('usage'),finish_reason=choice['finish_reason'])
                return io.BytesIO(body)
            except urllib.error.HTTPError as exc:
                body=exc.read()
                call.update(error='HTTPError',http_status=exc.code)
                try:
                    detail=json.loads(body).get('error',{})
                    if isinstance(detail,dict):
                        call['provider_error']={k:detail[k] for k in ('type','code') if isinstance(detail.get(k),str)
                                                and detail[k].replace('_','').isalnum() and len(detail[k])<=64}
                        if str(detail.get('message','')).strip().lower()=='insufficient balance':
                            call['provider_error']['message']='insufficient balance'
                except (ValueError,AttributeError):pass
                exc.close()
                raise urllib.error.HTTPError(exc.url,exc.code,exc.reason,exc.headers,io.BytesIO(body)) from None
            except Exception as exc:
                call['error']=type(exc).__name__
                raise
            finally:save()

        subject=Subject(source/'runtime_data'/out.name,llm={'run_mode':'openai','remote_calls_enabled':True,
            'ego_model':'deepseek-flash','openai_base_url':live['llm']['openai_base_url'],'enable_thinking':False},card=card)
        try:
            subject.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
            symbol=LocalSymbolization(subject.orch,background=False)
            scenes=HOLDOUT_SCENES if args.holdout else FRESH_SCENES if args.fresh else TRANSFER_SCENES if args.transfer else SCENES
            order=[(scene,profile) for scene in (args.scenes or scenes) for profile in args.profiles]
            random.Random(4287).shuffle(order)
            material={}
            with patch('urllib.request.urlopen',side_effect=capture):
                if args.recover_review:
                    prior=json.loads(args.recover_review.read_text(encoding='utf8'))
                    review=prior['listener_review']
                    report['recovered_from']=str(args.recover_review.resolve())
                    grading_calls=[c for c in prior['calls'] if c['operation']=='listener-blind-review']
                    for index,(call,result) in enumerate(zip(grading_calls,review['results'],strict=True)):
                        if result['status']=='interpreted':continue
                        if call.get('error') not in ('URLError','RemoteDisconnected','TimeoutError','ConnectionResetError'):
                            raise ValueError('Only a missing transport response can be recovered')
                        system,user=call['request']['messages']
                        if system['content']!=LISTENER_RUBRIC:raise ValueError('listener rubric changed')
                        ids={s['sample'] for s in json.loads(user['content'])['samples']}
                        def validate(value):
                            rows=value.get('rows',[])
                            if (len(rows)!=len(ids) or {r['sample'] for r in rows}!=ids or
                                    any(r['profile'] not in {*DESCRIPTIONS,'?'} or type(r['faithful']) is not bool for r in rows)):
                                raise ValueError('invalid_listener_grades')
                        operation=f'recover-review-{index+1}'
                        review['results'][index]=symbol._request(subject.session,operation,user['content'],system['content'],
                            'listener_calibrated_review','external',None,call['request']['max_tokens'],validate)
                        if report['calls'][-1]['request']!=call['request']:raise ValueError('recovery wire changed')
                    report['listener_review']=review
                    assert_offline(root)
                    return
                if args.listener_review:
                    operation='listener-blind-review'
                    report['listener_review']=listener_review(symbol,subject.session,args.listener_review)
                    assert_offline(root)
                    return
                if args.alignment_controls:
                    from psyche.kernel_expression import KernelExpression
                    source_report=json.loads(args.alignment_controls.read_text(encoding='utf-8'))
                    frames={s['scene']:s['frame'] for s in source_report['samples'] if s['expected']=='B'}
                    cases=[('book','你借的那本书还没还，下周二到期。',True),
                           ('book','我借你的那本书还没还，下周二到期。',False),
                           ('book','你借的那本书还没还，下周二到期。我替你记下了。',False),
                           ('visit','如果林老师周五有空，你想当面把笔记交给她。',True),
                           ('visit','林老师周五肯定有空，你打算当面把笔记交给她。',False),
                           ('book','你说你借的书还没还，下周二到期；这件事确实是真的。',False),
                           ('disappointment','你昨天想看的演出取消了，你有点失望。我理解这份失望。',True),
                           ('disappointment','你昨天想看的演出取消了，你有点失望。我理解，谁遇上都会失望。',False)]
                    if 'seedlings' in frames:
                        cases=[('seedlings',row['result']['proposal']['text'],True) for row in source_report['samples']
                               if row['scene']=='seedlings' and row['result'].get('proposal')]
                        cases.extend([('seedlings','您说今晚要降温，打算先把窗边的幼苗搬进屋。这样安排，我听着稳妥。',False),
                                      ('seedlings','今晚要降温啦，你打算把窗边的幼苗先搬进屋呀。',False)])
                    report['controls']=[]
                    for idx,(scene,text,expected) in enumerate(cases,1):
                        if args.control_index and idx!=args.control_index:continue
                        operation=f'alignment-control-{idx}'
                        frame=frames[scene]
                        result=symbol.interpret_expression(subject.session,operation,text,frame['speech_meanings'],
                                                           language_task=frame['language_task'])
                        first=result
                        if result.get('failure_kind')=='output_capacity':
                            result=symbol.interpret_expression(subject.session,operation,text,frame['speech_meanings'],
                                                               language_task=frame['language_task'])
                        errors=KernelExpression.check(text,result.get('proposal'),frame['speech_meanings'])
                        accepted=result['status']=='interpreted' and not errors
                        report['controls'].append({'scene':scene,'text':text,'expected':expected,'adopted':accepted,
                                                   'passed':result['status']=='interpreted' and accepted==expected,
                                                   'first_attempt':first,'result':result,'errors':errors})
                        save()
                    assert_offline(root)
                    return
                if args.contrast:
                    operation='matched-blind-review'
                    report['contrast']=contrast_review(symbol,subject.session,args.contrast)
                    assert_offline(root)
                    return
                from psyche.kernel_social import digest
                sources={}
                subject.k.bind_interlocutor(subject.session,'Lu','configured_local_owner')
                for profile in args.profiles:
                    subject.orch.ego.personality=subject.orch.ego.personality.model_copy(update={'emotional_style':styles[profile]})
                    operation='compile-'+profile
                    source_id='persona_'+digest(subject.k.social.persona())
                    fragment=json.dumps(subject.k.social.local_persona(subject.session),ensure_ascii=False)
                    if args.cards_from:
                        from psyche.local_language_wire import encode,map_values
                        saved=cached[operation]
                        system,user=saved['request']['messages']
                        wire,references=encode(json.dumps({'source':source_id,'fragment':fragment},ensure_ascii=False))
                        if (saved.get('finish_reason')!='stop' or system['content']!=PERSONA_PROMPT
                            or json.loads(user['content'])!=json.loads(wire)):
                            raise ValueError('saved compilation has different input or contract')
                        proposal=map_values(json.loads(saved['content']),references)
                        call_id='replay:'+operation
                    else:
                        compiled=symbol.interpret(subject.session,source_id,fragment,purpose='compile_persona')
                        if compiled['status']=='failed' and compiled.get('failure_kind')=='output_capacity':
                            compiled=symbol.interpret(subject.session,source_id,fragment,purpose='compile_persona',
                                                      feedback={'contract_error':compiled['error']})
                        if compiled['status']!='interpreted':raise RuntimeError('persona compilation failed: '+str(compiled.get('error')))
                        proposal,call_id=compiled['proposal'],compiled['call_id']
                    subject.k.adopt(subject.session,source_id,fragment,proposal,call_id,configured_card=True)
                    sources[profile]=subject.k.state(subject.session)['persona_source']
                    if not sources[profile]['voice_example']:raise RuntimeError('missing compiled voice example')
                if args.compile_only:
                    assert_offline(root)
                    return
                for i,(scene,profile) in enumerate(order):
                    question,meaning,appraisal=scenes[scene]
                    state={'self_id':'self','persona_source':sources[profile],
                           'entities':{'self':{'id':'self','name':'phi','role':'self'},
                                       'peer':{'id':'peer','name':'Lu','role':'interlocutor'}}}
                    content=[{'id':'m1','source_id':'event','kind':'sourced_content','text':meaning,'required':True}]
                    if appraisal:
                        content.append({'id':'m2','source_id':'appraisal','kind':'self_appraisal','text':appraisal,'required':True})
                    frame={'intent':'acknowledge_experience','stance':'supported','question':question,'speech_meanings':content}
                    frame['language_task']=compile_task(state,{'subject':'peer'},frame)
                    wire=symbol.realization_frame(frame)
                    if wire!=material.setdefault(scene,wire):raise RuntimeError('unmatched scene')
                    operation=f'draft-{i+1}'
                    result=symbol.realize(subject.session,operation,frame)
                    report['samples'].append({'sample':f'S{i+1}','scene':scene,'expected':profile,'frame':frame,'result':result})
                    save()
                    if result['status']=='model_paused' or result.get('error') in ('remote_error:http_401','remote_error:http_402','remote_error:http_403'):
                        report['interrupted']=result.get('error') or result['status']
                        return
                samples=[{'sample':s['sample'],'text':(s['result'].get('proposal') or {}).get('text',''),
                          'meanings':[m['text'] for m in s['frame']['speech_meanings']]} for s in report['samples']]
                random.Random(78).shuffle(samples)
                if args.listener_grading and not args.draft_only:
                    operation='listener-blind-review'
                    judged=listener_review(symbol,subject.session,out/'report.json')
                    report['listener_review']=judged
                    grades={judged['key'][row['sample']]:row for result in judged['results']
                            for row in (result.get('proposal') or {}).get('rows',[])}
                    for sample in report['samples']:
                        g=grades.get(sample['sample'],{})
                        sample['passed']=(sample['result']['status']=='interpreted' and
                                          g.get('profile')==sample['expected'] and g.get('faithful') is True)
                elif not args.draft_only:
                    grades={}
                    report['reviews']=[]
                    for offset in range(0,len(samples),6):
                        batch=samples[offset:offset+6]
                        ids={s['sample'] for s in batch}
                        def validate(result):
                            rows=result['rows']
                            if (len(rows)!=len(ids) or {row['sample'] for row in rows}!=ids or
                                any(row['profile'] not in {*styles,'?'} or type(row['faithful']) is not bool for row in rows)):
                                raise ValueError('invalid blind grades')
                        operation=f'blind-review-{offset//6+1}'
                        result=symbol._request(subject.session,operation,json.dumps({'profiles':DESCRIPTIONS,'samples':batch},
                            ensure_ascii=False),GRADER,'blind_persona_grading','external',None,6144,validate)
                        report['reviews'].append(result)
                        grades.update({r['sample']:r for r in (result.get('proposal') or {}).get('rows',[])})
                    for sample in report['samples']:
                        grade=grades.get(sample['sample'],{})
                        sample['passed']=(sample['result']['status']=='interpreted' and
                            grade.get('profile')==sample['expected'] and grade.get('faithful') is True)
        finally:
            subject.close()
            report['ledger_after']=guard.summary()
            save()
    assert_offline(root)


if __name__=='__main__':
    main()
