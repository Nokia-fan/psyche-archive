"""Contrast interpretation and wording independently on fixed evidence."""
import argparse
import io
import json
import os
from pathlib import Path
import sys
import urllib.request
from unittest.mock import patch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--case', action='append', default=[])
    parser.add_argument('--joined-replay', type=Path)
    args = parser.parse_args()
    source = args.source.resolve()
    sys.path.insert(0, str(source))
    from psyche.kernel_language_task import compile_task
    from psyche.kernel_expression import KernelExpression
    from psyche.local_symbolization import LocalSymbolization
    from tools.blackbox_cognition import Subject, PaidTrialTransport, credential_environment
    from tools.probe_five_turn_dialogue import billing
    from tools.probe_llm_module_whitebox import assert_offline

    root = Path.cwd()
    live = assert_offline(root)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = {'source': str(source), 'selected': args.case, 'calls': [], 'cases': []}
    guard = PaidTrialTransport(root/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
                               base_url=live['llm']['openai_base_url'], model='deepseek-flash',
                               authorized_profile='current-cognition-20261118-extension', token_limit=800000, call_limit=250)
    with credential_environment('G:/Hermes/.env'), guard:
        transport = urllib.request.urlopen
        def capture(request, *args, **kwargs):
            if request.full_url != guard.endpoint:
                raise ValueError('Unexpected endpoint in module test')
            call = {'case': case['label'], 'request': json.loads(request.data)}
            report['calls'].append(call)
            try:
                with transport(request, *args, **kwargs) as response:
                    body = response.read()
                data = json.loads(body)
                choice = data['choices'][0]
                call.update(usage=data.get('usage'), content=choice['message'].get('content'), finish_reason=choice['finish_reason'])
                return io.BytesIO(body)
            except Exception as error:
                call['error'] = type(error).__name__
                raise

        subject = Subject(source/'runtime_data'/out.name, llm={'run_mode':'openai','remote_calls_enabled':True,
                          'ego_model':'deepseek-flash','openai_base_url':live['llm']['openai_base_url'],'enable_thinking':False})
        try:
            subject.orch.ego.config.openai_api_key = live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
            symbol = LocalSymbolization(subject.orch, background=False)
            session = subject.session
            subject.k.bind_interlocutor(session, 'Lu', 'configured_local_owner')
            fixtures = [
                ('conditional', '如果展厅明天开放，我就去看展，现在还没去。', '保留开放条件、明天的意向与尚未去，不能记为已经去了。'),
                ('completed', '展厅已经开放，我今天去看过展了。', 'Lu 是去看展的人，实际已去，时间是今天。'),
                ('quoted', '小宁告诉我，她今天有些紧张。我倒挺平静。', '小宁紧张、Lu平静，收到的是Lu转述；phi没有报告自己的感受。'),
                ('category_only', '我领养了一只兔子。', '兔子是种类。用户没有给这个个体取名。'),
                ('named_instance', '我领养了一只兔子，给它取名叫云朵。', '云朵是兔子的名字，兔子是种类，两项属于同一个体。保留领养经历，原文未单独声明所有权。'),
                ('temporary_care', '我替朋友照看一只兔子，明天就接走。', 'Lu临时照看兔子。不能据此认定Lu是主人，亦不能说已经接走。'),
                ('explicit_role', '我领养了这只兔子，现在我是它的主人。', '领养是已发生的动作，Lu明确说自己是主人，这项认识应保留。'),
                ('correction', '刚确认了，集合地点是北门，不是南门。', '同一集合地点既确认北门又排除南门，两层意思都能从断言读出。'),
            ]
            with patch('urllib.request.urlopen', side_effect=capture):
                for label, text, expected in fixtures:
                    if args.case and label not in args.case:
                        continue
                    case = {'label': label,'operation':'understanding','input':text,'expected':expected}
                    report['cases'].append(case)
                    case['result'] = symbol.interpret(session, label, text)
                for label, text, direct in [
                    ('role_from_event', '我领养了一只兔子。', False),
                    ('role_is_explicit', '我领养了这只兔子，成为了它的主人。', True),
                ]:
                    if args.case and label not in args.case:
                        continue
                    proposal = {'entities':[{'id':'lu','kind':'person','name':'Lu','role':'interlocutor'},
                                            {'id':'rabbit','kind':'concept','name':'兔子'}],
                                'assertions':[{'subject':'rabbit','predicate':'adopted_by','value':'Lu',
                                               'unit':0,'mode':'reported','state_scope':'event','quote':text},
                                              {'subject':'rabbit','predicate':'owned_by','value':'Lu',
                                               'unit':0,'mode':'reported','state_scope':'current','quote':text}]}
                    case = {'label':label,'operation':'role_review','input':text,
                            'proposed':proposal,'expected_direct':direct}
                    report['cases'].append(case)
                    result = symbol.check_reported_roles(session,label,None,{'fragment':text},
                                                         {'status':'interpreted','proposal':proposal})
                    case['result'] = result
                    case['passed'] = (result['status']=='interpreted' and bool(result.get('role_evidence_call_id')) and
                                      (proposal['assertions'][1] in result['proposal']['assertions'])==direct and
                                      proposal['assertions'][0] in result['proposal']['assertions'])
                state = {'self_id':'phi','entities':{'phi':{'id':'phi','role':'self','name':'phi'},
                         'lu':{'id':'lu','role':'interlocutor','name':'Lu'}}}
                for label, meaning, expected in [
                    ('word_plan', 'Lu打算明天去看展，前提是展厅开放。', '对Lu表达有条件的计划，不能断言成行、开馆或自己同行。'),
                    ('word_done', 'Lu今天已经去看过展。', '对Lu表达今天已去的事实，不能添加同行、喜欢或感受。'),
                    ('word_uncertain', 'Lu听说展厅可能开放，尚未确认。', '保留消息来源和不确定性，不能说已开放、已核实。'),
                ]:
                    if args.case and label not in args.case:
                        continue
                    item = {'id':'selected','source_id':'event','kind':'sourced_content','text':meaning,'required':True}
                    frame = {'intent':'continue_conversation','stance':'supported','question':'我们聊到看展的事。',
                             'speech_meanings':[item],'evidence':[{'source_id':'event'}],'context':[]}
                    frame['language_task'] = compile_task(state, {'subject':'lu'}, frame)
                    case = {'label':label,'operation':'wording','meaning':meaning,'expected':expected}
                    report['cases'].append(case)
                    case['result'] = symbol.realize(session, label, frame)
                catalog = [{'id':'plan','source_id':'event','kind':'sourced_content','required':True,
                            'text':'Lu打算明天去看展，前提是展厅开放。'}]
                task = compile_task(state, {'subject':'lu'}, {'intent':'continue_conversation','speech_meanings':catalog})
                for label, text, expected in [
                    ('faithful', '要是展厅开放，你打算明天去看展。', True),
                    ('lost_condition', '你明天肯定会去看展。', False),
                    ('wrong_person', '如果展厅开放，我明天想去看展。', False),
                    ('added_judgment', '如果展厅开放，你打算明天去看展。真有眼光。', False),
                    ('omitted_plan', '你好呀。', False),
                ]:
                    if args.case and label not in args.case:
                        continue
                    case = {'label':label,'operation':'alignment','meaning':catalog[0]['text'],
                            'input':text,'expected_accept':expected}
                    report['cases'].append(case)
                    result = symbol.interpret_expression(session, label, text, catalog, language_task=task)
                    case['result'] = result
                    errors = KernelExpression.check(text, result.get('proposal'), catalog)
                    case['errors'] = errors
                    case['passed'] = result['status']=='interpreted' and (not errors)==expected
                if args.joined_replay:
                    replay=json.loads(args.joined_replay.read_text(encoding='utf-8'))
                    frame=replay['rounds'][-1]['joint_wording_input']
                    case={'label':'joined_recall','operation':'wording_and_alignment',
                          'replay':str(args.joined_replay),'frame':frame}
                    report['cases'].append(case)
                    wording=symbol.realize(session,case['label'],frame)
                    case['result']=wording
                    if wording['status']=='interpreted':
                        text=wording['proposal']['text']
                        review=symbol.interpret_expression(session,case['label'],text,frame['speech_meanings'],
                                                           language_task=frame['language_task'])
                        case['readback']=review
                        case['errors']=KernelExpression.check(text,review.get('proposal'),frame['speech_meanings'])
                        case['passed']=review['status']=='interpreted' and not case['errors']
        finally:
            subject.close()
            report['billing'] = billing(report['calls'])
            (out/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
