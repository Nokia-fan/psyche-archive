"""Causal task projection, actual module requests and persisted cache reuse."""
import copy
import json
import unittest
from unittest.mock import patch
from psyche.kernel_language_task import compile_task,readback_context
from psyche.kernel_meaning import KernelMeaning
from psyche.local_symbolization import LocalSymbolization
from tests import test_local_cognitive_kernel as local

REALIZE=LocalSymbolization.realize
READBACK=LocalSymbolization.interpret_expression


def fixture():
    state={'self_id':'self','entities':{
        'self':{'id':'self','name':'Phi','role':'self'},'peer':{'id':'peer','name':'小麦','role':'interlocutor'},
        'plant':{'id':'plant','name':'植物'},'unrelated':{'id':'unrelated','name':'无关旧经历'}},
        'relations':[{'subject':'self','predicate':'relationship','value':'peer','label':'熟人','source_id':'rel','status':'active'}],
        'ongoing_attention':{'a':{'associations':{'assoc':{'thought':{'path':['黄瓜','植物','生长']},'evidence_refs':['experience']}}}},
        'primary':{'receptors':['understood_question_observations'],'episodes':{
            'episode':{'kind':'share','before':[.4],'predicted_change':[.2],'topic':'plant','receipt_id':'experience'}}},
        'needs':[{'id':'explore','mode':'inquiry','status':'open','phase':'observe','attention_concern':'a','subject':'plant'}]}
    need={'id':'speak','subject':'self','source_id':'experience','motivation':'share_new_understanding',
          'expression_origin':'kernel_encounter_decision','attention_concern':'a','topic_ids':['plant'],
          'association_refs':['assoc'],'primary_episode':'episode'}
    content=[{'id':'m','kind':'sourced_content','text':'对方今天吃了凉拌黄瓜，觉得开胃。','source_id':'experience',
              'propositions':[{'subject_id':'peer','subject_role':'interlocutor','speaker_id':'peer','value':'觉得开胃'}]}]
    frame={'question':'我今天吃了凉拌黄瓜，酸酸的特别开胃','intent':'acknowledge_experience','stance':'supported',
           'speech_meanings':content,'evidence':[{'source_id':'experience'}],'context':[],
           'relationship_to_interlocutor':['熟人']}
    return state,need,frame


class LanguageTaskTests(unittest.TestCase):
    def test_card_cadence_keeps_endings_without_transferring_events(self):
        state,need,frame=fixture()
        state['persona_source']={'card':{'emotional_style':'亲切'},'voice_example':'票找到啦，车要开喽。\n朋友替我取过票。'}
        frame['language_task']=compile_task(state,need,frame)
        prompt=LocalSymbolization.realization_prompt(frame)
        self.assertIn('〔意群〕啦，〔意群〕喽。',prompt)
        for fact in ('票找到','车要开','朋友替我取过票'):
            self.assertNotIn(fact,prompt)
        material=LocalSymbolization.realization_frame(frame)
        self.assertNotIn('〔意群〕',json.dumps(material,ensure_ascii=False))

    def test_compiled_sample_is_only_a_system_style_example(self):
        state,need,frame=fixture()
        example='找到了。现在能开门。'
        state['persona_source']={'card':{'emotional_style':'直接利落'},'voice_example':example}
        frame['language_task']=compile_task(state,need,frame)
        self.assertNotIn(example,LocalSymbolization.realization_prompt(frame))
        self.assertIn('语体节奏',LocalSymbolization.realization_prompt(frame))
        material=LocalSymbolization.realization_frame(frame)
        self.assertNotIn(example,json.dumps(material,ensure_ascii=False))
        nodes=material['language_task']['referents']['nodes']
        self.assertEqual({n['role']:n['utterance_person'] for n in nodes if 'role' in n},
                         {'self':'我','interlocutor':'你／您'})
        self.assertNotIn(example,json.dumps(readback_context(frame['language_task']),ensure_ascii=False))

    def test_dated_facts_share_the_utterance_calendar_with_the_reader(self):
        state,need,frame=fixture()
        frame['speech_meanings'][0]['propositions'][0]['context']={'time':'2026-12-01'}
        task=compile_task(state,need,frame)
        date=task['scene']['utterance_date']
        self.assertRegex(date,r'^\d{4}-\d{2}-\d{2}$')
        self.assertEqual(date,readback_context(task)['scene']['utterance_date'])
        self.assertEqual(date,LocalSymbolization.realization_frame({'language_task':task})['language_task']['scene']['utterance_date'])

    def test_acknowledgment_review_binds_outgoing_roles_and_keeps_original_in_kernel(self):
        state,need,frame=fixture()
        task=compile_task(state,need,frame)
        self.assertEqual(task['scene']['task_context'],frame['question'])
        scene=readback_context(task)['scene']
        self.assertNotIn('task_context',scene)
        self.assertEqual(scene['outgoing_persons'],{'我':'Phi','你／您':'小麦'})

    def test_explicit_guard_keeps_the_plan_contingent_and_retains_its_source(self):
        state,need,frame=fixture()
        state['persona_source']={'card':{'emotional_style':'自然'},'voice_example':'天亮了。'}
        m=frame['speech_meanings'][0];m.pop('propositions')
        m['text']='小麦打算在潮水退去的条件下，回到小岛。'
        frame['language_task']=compile_task(state,need,frame)
        self.assertEqual(frame['language_task']['expression']['conditional_plan']['premise'],'潮水退去')
        symbol=object.__new__(LocalSymbolization)
        def request(*args):
            value={'conditional':{'link':'要是','premise':'潮水退去','plan':'你打算回到小岛。'}}
            args[-1](value)
            return value
        with patch.object(symbol,'_request',side_effect=request):
            self.assertEqual(symbol.realize('s','r',frame),{'text':'要是潮水退去，你打算回到小岛。','evidence_ids':['experience']})
        for text in ('小麦不打算在潮水退去的条件下，回到小岛。','小麦打算在海边过夜。'):
            m['text']=text
            self.assertNotIn('conditional_plan',compile_task(state,need,frame)['expression'])

    def test_fused_wording_carries_both_the_fact_and_its_selected_appraisal(self):
        state,need,frame=fixture()
        state['persona_source']={'card':{'emotional_style':'直接'},'voice_example':'到了。门开了。'}
        state['persona_source']['voice_lexicon']={'欣喜':['痛快']}
        frame['speech_meanings'][0]['required']=True
        frame['speech_meanings'].append({'id':'a','kind':'self_appraisal','text':'为小麦高兴。','source_id':'appraisal','required':True})
        frame['language_task']=compile_task(state,need,frame)
        self.assertIn('同时引用两项',LocalSymbolization.realization_prompt(frame))
        self.assertIn('痛快',LocalSymbolization.realization_prompt(frame))
        self.assertNotIn('痛快',json.dumps(LocalSymbolization.realization_frame(frame),ensure_ascii=False))
        parts={'utterance':[{'meanings':['a','m'],'say':'你吃得开胃，我也高兴。'}]}
        def request(*args):
            value=copy.deepcopy(parts)
            args[-1](value)
            return value
        symbol=object.__new__(LocalSymbolization)
        with patch.object(symbol,'_request',side_effect=request):
            self.assertEqual(symbol.realize('s','r',frame),{'text':'你吃得开胃，我也高兴。','evidence_ids':['appraisal','experience']})
            parts.clear();parts['voiced_event']='你吃得开胃，我也高兴。'
            self.assertEqual(symbol.realize('s','r',frame)['evidence_ids'],['experience','appraisal'])
            parts.clear();parts['utterance']=[{'meanings':['a','m'],'say':'你吃得开胃，我也高兴。'}]
            parts['utterance'][0]['meanings']=['m']
            with self.assertRaisesRegex(ValueError,'missing_required'):symbol.realize('s','r',frame)
        frame['speech_meanings'].pop()
        frame['language_task']=compile_task(state,need,frame)
        self.assertNotIn('同时引用两项',LocalSymbolization.realization_prompt(frame))
        self.assertNotIn('痛快',LocalSymbolization.realization_prompt(frame))

    def test_styled_units_require_coverage_and_use_original_evidence_ids(self):
        state,need,frame=fixture()
        state['persona_source']={'card':{'emotional_style':'直接'},'voice_example':'钥匙找到了。门开了。'}
        frame['speech_meanings']=[{'id':key,'source_id':'event'+key,'text':key,'kind':'sourced_content','required':True} for key in ('a','b')]
        frame['language_task']=compile_task(state,need,frame)
        parts=[{'meanings':['a'],'say':'到了。'},{'meanings':['b'],'say':'门开了。'}]
        symbol=object.__new__(LocalSymbolization)
        def request(*args):
            value={'type':'json_object','utterance':copy.deepcopy(parts)}
            args[-1](value)
            return value
        with patch.object(symbol,'_request',side_effect=request):
            self.assertEqual(symbol.realize('s','r',frame),{'text':'到了。\n门开了。','evidence_ids':['eventa','eventb']})
            parts.pop()
            with self.assertRaisesRegex(ValueError,'missing_required'):symbol.realize('s','r',frame)

    def test_recipient_slot_uses_the_card_without_rewriting_someone_elses_quote(self):
        state,need,frame=fixture()
        state['persona_source']={'card':{'emotional_style':'用敬称'},'voice_example':'门开了。','recipient_form':'您'}
        frame['language_task']=compile_task(state,need,frame)
        symbol=object.__new__(LocalSymbolization)
        def request(*args):
            value={'utterance':[{'meanings':['m'],'beats':['〔听者〕说过，原话是“你来吧”。']}]}
            args[-1](value)
            return value
        with patch.object(symbol,'_request',side_effect=request):
            self.assertEqual(symbol.realize('s','r',frame)['text'],'您说过，原话是“你来吧”。')
        self.assertNotIn('recipient_form',LocalSymbolization.realization_frame(frame)['language_task']['expression'])

    def test_shared_quote_facets_keep_actors_and_evidence_in_one_wording_unit(self):
        from psyche.kernel_language_task import group_quoted_facets
        def meaning(key,quote,speaker='peer',source='event'):
            return {'id':key,'kind':'sourced_content','source_id':source,'text':quote,'required':key=='leaf',
                    'propositions':[{'quote':quote,'speaker_id':speaker}]}
        items=[meaning('leaf','阳台'),meaning('act','我把花放到阳台。'),meaning('other','阳台','friend'),
               meaning('later','阳台',source='next'),meaning('separate','还没有浇水。')]
        units=group_quoted_facets(copy.deepcopy(items),items)
        self.assertEqual([u['id'] for u in units],['act','other','later','separate'])
        self.assertEqual(units[0]['facets'][0]['id'],'leaf')
        self.assertTrue(units[0]['required'])
        self.assertFalse(items[1]['required'])

    def test_realizer_accepts_valid_group_and_facet_references(self):
        state,need,frame=fixture()
        state['persona_source']={'card':{'emotional_style':'直接'},'voice_example':'到了。门开了。'}
        first=frame['speech_meanings'][0]
        first['propositions'][0]['quote']='今天吃了凉拌黄瓜。'
        leaf=copy.deepcopy(first)
        leaf.update(id='leaf',text='凉拌黄瓜',required=True)
        leaf['propositions'][0]['quote']='凉拌黄瓜'
        frame['speech_meanings'].append(leaf)
        frame['language_task']=compile_task(state,need,frame)
        symbol=object.__new__(LocalSymbolization)
        ids=['m','leaf']
        def request(*args):
            value={'utterance':[{'meanings':ids[:],'beats':['你今天吃了凉拌黄瓜。']}]}
            args[-1](value)
            return value
        with patch.object(symbol,'_request',side_effect=request):
            for refs in (['m','leaf'],['m'],['leaf']):
                ids[:]=refs
                self.assertEqual(symbol.realize('s','r',frame)['evidence_ids'],['experience'])
            ids[:]=['another-source']
            with self.assertRaisesRegex(ValueError,'unresolved_wording_unit'):symbol.realize('s','r',frame)

    def test_only_configured_voice_changes_the_wording_system_message(self):
        state,need,frame=fixture()
        frame.update(emotional_style='过时的快照',expression_feedback=['刚收到的反馈'])
        views=[]
        for style in ('活泼亲切','沉静克制',''):
            state['persona_source']={'card':{'emotional_style':style,'self_concept':'私人的身份依据'}}
            frame['language_task']=compile_task(state,need,frame)
            prompt=LocalSymbolization.realization_prompt(frame)
            self.assertEqual(bool(style),'语言风格卡=' in prompt)
            if style:self.assertIn(style,prompt)
            for other in ('过时的快照','私人的身份依据','刚收到的反馈',frame['question']):
                self.assertNotIn(other,prompt)
            views.append(LocalSymbolization.realization_frame(frame))
            self.assertNotIn('emotional_style',views[-1]['language_task']['expression'])
            self.assertEqual(style,frame['language_task']['expression']['emotional_style'])
        self.assertEqual(views[0],views[1])
        self.assertEqual(views[1],views[2])

    def test_legacy_wording_uses_style_once_without_modifying_snapshot(self):
        for frame in ({'evidence':[]},fixture()[2]):
            frame['emotional_style']='平实亲切'
            self.assertIn('平实亲切',LocalSymbolization.realization_prompt(frame))
            self.assertNotIn('emotional_style',LocalSymbolization.realization_frame(frame))
            self.assertEqual('平实亲切',frame['emotional_style'])

    def test_wording_and_review_share_the_unambiguous_current_name(self):
        state,need,frame=fixture()
        name={'subject':'plant','predicate':'name','status':'active','state_scope':'current','mode':'reported',
              'value':'斑点','context':{}}
        state['assertions']=[name,{**name,'value':'旧称','status':'superseded'},
                            {**name,'value':'故事里的名字','context':{'world':'作品'}}]
        def labels(task):
            return {node['id']:node['name'] for node in task['referents']['nodes']}
        task=compile_task(state,need,frame)
        self.assertEqual(labels(LocalSymbolization.realization_frame({**frame,'language_task':task})['language_task'])['plant'],'斑点')
        self.assertEqual(labels(readback_context(task))['plant'],'斑点')
        state['assertions'].append({**name,'value':'另一个名字'})
        self.assertEqual(labels(compile_task(state,need,frame))['plant'],'植物')
        self.assertEqual(state['entities']['plant']['name'],'植物')

    def test_compound_recall_keeps_local_focus_and_one_whole_question(self):
        from psyche.local_symbolization import validate_coverage
        units=['杯子在哪，我打算做什么？','谁来取？']
        needs=[{'subject':subject,'quote':quote,'unit':unit,'mode':'answer','predicate':'memory'}
               for subject,quote,unit in [('cup','杯子在哪',0),('person','我打算做什么',0),('person','谁来取',1)]]
        proposal={'needs':needs,'coverage':[{'kind':'question','unit':i} for i in range(2)]}
        validate_coverage(proposal,units,require_questions=True)
        self.assertEqual([n['quote'] for n in needs],[units[0],units[0],'谁来取'])
        self.assertEqual([n['focus_quote'] for n in needs[:2]],['杯子在哪','我打算做什么'])

    def test_same_event_cannot_silently_establish_a_reciprocal_status(self):
        event = {'subject':'lu','state_scope':'event','unit':0,'quote':'我接过了那把钥匙'}
        status = {'subject':'key','state_scope':'current','unit':0,'mode':'reported',
                  'predicate':'owner','value':'Lu','quote':event['quote']}
        proposal = {'entities':[{'id':'lu','kind':'person','name':'Lu'}], 'assertions':[event,status]}
        result = {'status':'interpreted','proposal':proposal}
        language = object.__new__(LocalSymbolization)
        for direct in (False, True):
            review = {'status':'interpreted','call_id':'audit','proposal':{'decisions':[{'index':1,'direct':direct}]}}
            with patch.object(language,'_request',return_value=review):
                checked = language.check_reported_roles('session','source',None,{'fragment':event['quote']},result)
            self.assertEqual(checked['proposal']['assertions'], [event,status] if direct else [event])
        with patch.object(language,'_request',return_value={'status':'language_pending'}):
            self.assertEqual(language.check_reported_roles('session','source',None,{'fragment':event['quote']},result),
                             {'status':'language_pending'})
        separate = {**status,'quote':'我是钥匙的所有人'}
        result['proposal'] = {**proposal,'assertions':[event,separate]}
        with patch.object(language,'_request',side_effect=AssertionError('unexpected call')):
            self.assertIs(language.check_reported_roles('session','source',None,{'fragment':event['quote']},result),result)
        from psyche.kernel_current_understanding import role_claims_to_check
        inverse_event = {**event,'subject':'key','value':'Lu','predicate':'received_by'}
        self.assertEqual(role_claims_to_check({**proposal,'assertions':[inverse_event,status]}),[1])

    def test_interpretation_resolves_wire_recipient_without_changing_literal_names(self):
        from psyche.local_language_wire import decode_interpretation
        target = 'object_123456789abcdef'
        material = {'participants':[{'id':target,'name':'Lu'}]}
        raw = {'assertions':[{'predicate':'told','value':'ref_0','quote':'小宁告诉我'},
                             {'predicate':'name','value':'ref_0','quote':'标签叫ref_0'}]}
        result = decode_interpretation(raw, {'ref_0':target}, material)
        self.assertEqual(result['assertions'][0]['value'], 'Lu')
        self.assertEqual(result['assertions'][0]['object_refs'], [target])
        self.assertEqual(result['assertions'][1], raw['assertions'][1])
        with self.assertRaisesRegex(ValueError, 'unresolved_assertion_value_reference'):
            decode_interpretation(raw, {'ref_0':target}, {})

    def test_wording_preserves_certainty_and_scope_of_selected_propositions(self):
        state, need, frame = fixture()
        proposition = frame['speech_meanings'][0]['propositions'][0]
        proposition.update(epistemic_status='hypothesis', state_scope='plan', context={'condition':'展厅开放'})
        frame['language_task'] = compile_task(state, need, frame)
        wire = LocalSymbolization.realization_frame(frame)['language_task']['expression']['content']
        for key in ('epistemic_status', 'state_scope', 'context', 'subject_id', 'speaker_id'):
            self.assertEqual(wire[0]['propositions'][0][key], proposition[key])

    def test_rich_association_and_investment_are_preserved_without_inventing_a_feeling(self):
        state,need,frame=fixture();before=copy.deepcopy(state);task=compile_task(state,need,frame)
        self.assertEqual(task['prelanguage']['associations'][0]['thought']['path'],['黄瓜','植物','生长'])
        self.assertEqual(task['prelanguage']['investment']['episode']['before'],[.4])
        self.assertEqual(task['expression']['content'],frame['speech_meanings'])
        self.assertFalse(any(m['kind']=='self_appraisal' for m in task['expression']['content']))
        self.assertEqual(task['parallel_activity']['intents'][0]['id'],'explore')
        self.assertFalse(task['parallel_activity']['selected_for_speech'])
        self.assertNotIn('无关旧经历',json.dumps(task,ensure_ascii=False));self.assertEqual(state,before)
        task['prelanguage']['investment']['episode']['before'][0]=9
        self.assertEqual(state,before)

    def test_incoming_first_person_and_expression_speaker_have_separate_bindings(self):
        state,need,frame=fixture()
        frame['speech_meanings'][0]['propositions'][0]['quote']='我今天吃了凉拌黄瓜'
        task=compile_task(state,need,frame)
        self.assertEqual(task['scene']['expression_speaker_id'],'self')
        self.assertEqual(task['scene']['source_utterances'],[
            {'source_id':'experience','speaker_id':'peer','text':'我今天吃了凉拌黄瓜'}])
        self.assertNotIn('speaker_id',task['scene'])
        self.assertNotIn('occasion',task['scene'])
        self.assertIn('source_utterances',LocalSymbolization.expression_prompt(task))

    def test_structured_relation_values_do_not_break_context_compilation(self):
        state,need,frame=fixture()
        state['relations'].append({'subject':'self','predicate':'condition','value':{'if':'rain'}})
        task=compile_task(state,need,frame)
        self.assertEqual(len(task['referents']['relations']),1)

    def test_expression_resolves_the_selected_investment_from_its_actual_home(self):
        from psyche.kernel_expression import KernelExpression
        from types import SimpleNamespace
        state,need,frame=fixture();home=copy.deepcopy(state)
        state.pop('primary');need['primary_home']='individual-home'
        home['primary']['episodes']['episode']['investment']={'recalled':[{'receipt_id':'experienced-outcome'}]}
        home['primary']['episodes']['episode']['investment']['replay']={'unrelated_environment':'do not copy into language'}
        kernel=SimpleNamespace(state=lambda session:home,social=SimpleNamespace(active=lambda *args:[]))
        expression=KernelExpression(kernel)
        # Keep this test on the real planner/projection while declaring exactly
        # which meanings were selected. Selection itself has separate IO tests.
        with patch.object(expression,'meanings',return_value=frame['speech_meanings']), \
                patch.object(expression,'communicated',return_value=set()):
            planned=expression.plan(state,need,frame)
        investment=planned['language_task']['prelanguage']['investment']
        self.assertTrue(investment['available']);self.assertEqual(investment['owner_session'],'individual-home')
        self.assertEqual(investment['episode']['investment']['recalled'][0]['receipt_id'],'experienced-outcome')
        self.assertNotIn('replay',investment['episode']['investment'])
        self.assertNotIn('primary',state)

    def test_parallel_progress_does_not_invalidate_selected_act_but_referent_change_does(self):
        state,need,frame=fixture();task=compile_task(state,need,frame)
        state['needs'][0]['status']='waiting';state['version']=999
        state['entities']['unrelated']['name']='其他变化'
        next_task=compile_task(state,need,frame)
        self.assertEqual(task['basis_id'],next_task['basis_id'])
        self.assertNotEqual(task['parallel_activity'],next_task['parallel_activity'])
        state['entities']['peer']['name']='另一个称呼'
        revised=compile_task(state,need,frame)
        self.assertNotEqual(task['basis_id'],revised['basis_id'])
        self.assertNotEqual(KernelMeaning.language_signature({**frame,'language_task':task}),
                            KernelMeaning.language_signature({**frame,'language_task':revised}))
        self.assertEqual(KernelMeaning.signature({**frame,'language_task':task}),
                         KernelMeaning.signature({**frame,'language_task':revised}))

    def test_actual_realizer_request_is_one_kernel_task_not_a_chat_history(self):
        state,need,frame=fixture();frame['language_task']=compile_task(state,need,frame)
        symbol=object.__new__(LocalSymbolization);seen={}
        def request(session,source,payload,prompt,purpose,*args):
            seen.update(payload=json.loads(payload),prompt=prompt,purpose=purpose)
            proposed={'text':'你觉得这道黄瓜很开胃。','evidence_ids':['experience']};args[-1](proposed)
            return {'status':'interpreted','proposal':proposed}
        with patch.object(symbol,'_request',side_effect=request):
            self.assertEqual(REALIZE(symbol,'session','experience',frame)['status'],'interpreted')
        wire=seen['payload']['language_task'];full=frame['language_task']
        self.assertEqual(wire['act']['purpose'],full['act']['purpose'])
        self.assertNotIn('task_context',wire['scene'])
        self.assertEqual(frame['question'],full['scene']['task_context'])
        self.assertEqual([(m['id'],m['text']) for m in wire['expression']['content']],
                         [(m['id'],m['text']) for m in full['expression']['content']])
        self.assertNotIn('parallel_activity',wire)
        self.assertIn('parallel_activity',full)
        self.assertNotIn('messages',seen['payload']);self.assertNotIn('question',seen['payload'])
        self.assertIn('局部自然语言符号化',seen['prompt'])
        read=json.loads(symbol.expression_payload('你觉得这道黄瓜很开胃。',frame['speech_meanings'],frame['language_task']))
        self.assertEqual(read['kernel_context'],readback_context(frame['language_task']))
        self.assertNotIn('prelanguage',read['kernel_context'])

    def test_expression_can_originate_without_an_external_message(self):
        state,need,frame=fixture();need.update(source_id='internal_observation',expression_origin='kernel_self_continuation')
        frame['question']='把后来形成的新认识与对方交流'
        task=compile_task(state,need,frame)
        self.assertEqual(task['act']['source_id'],'internal_observation')
        self.assertEqual(task['act']['expression_origin'],'kernel_self_continuation')

    def test_restart_reuses_exact_task_results_without_llm_and_rejects_changed_context(self):
        f=local.LocalKernelTests();f.setUp();self.addCleanup(f.doCleanups)
        f.orch.ego.config.remote_calls_enabled=True
        state,need,frame=fixture();frame['language_task']=compile_task(state,need,frame)
        symbol=LocalSymbolization(f.orch,background=True);seen=[]
        text='你觉得黄瓜很开胃。'
        from psyche.kernel_semantic_alignment import DIMENSIONS
        projection={'verdict':'preserved','used_meaning_ids':['m'],'preserves':dict.fromkeys(DIMENSIONS,True)}
        def provider(_,payload,params):
            seen.append(json.loads(payload))
            result=projection if 'text' in seen[-1] else {'text':text,'evidence_ids':['experience']}
            return (json.dumps(result),20,80),[]
        def run(call):
            for _ in range(4):
                result=call()
                if result['status']=='interpreted':return result
                if symbol.jobs.thread:symbol.jobs.thread.join(2)
            self.fail(result)
        with patch.object(f.orch.ego,'_try_model',side_effect=provider):
            run(lambda:REALIZE(symbol,f.session,'source',frame))
            run(lambda:READBACK(symbol,f.session,'source',text,frame['speech_meanings'],language_task=frame['language_task']))
            self.assertEqual(len(seen),2)
            persisted=f.kernel.state(f.session);persisted['language_task_fixture']=frame
            f.kernel.save(f.session,persisted,'test_task_persisted',{})
            restored=f.kernel.state(f.session)['language_task_fixture']
            f.orch.ego.config.remote_calls_enabled=False;symbol=LocalSymbolization(f.orch,background=True)
            self.assertEqual(REALIZE(symbol,f.session,'source',restored)['status'],'interpreted')
            self.assertEqual(READBACK(symbol,f.session,'source',text,restored['speech_meanings'],language_task=restored['language_task'])['status'],'interpreted')
            task_need={'source_id':'source','draft':text}
            self.assertTrue(symbol.cached_expression(f.session,task_need,restored,review=False))
            self.assertTrue(symbol.cached_expression(f.session,task_need,restored,review=True))
            f.kernel.symbolizer=symbol
            selected_need={**task_need,'mode':'answer','phase':'interpret_expression','expression_frame':restored}
            with patch.object(f.kernel,'can_advance_locally',return_value=True):
                self.assertTrue(f.kernel.ready_expression({},selected_need,f.session))
            state['entities']['peer']['name']='新的对象信息';revised={**frame,'language_task':compile_task(state,need,frame)}
            self.assertFalse(symbol.cached_expression(f.session,task_need,revised,review=True))
            self.assertEqual(len(seen),2)


if __name__=='__main__':unittest.main()
