"""Questions continue through actual observation, revision and expression."""
import json
import unittest
from unittest.mock import patch
from tests import test_local_cognitive_kernel as fixtures
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class KernelMeaningTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.LocalKernelTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.kernel;self.orch=self.f.orch;self.session=self.orch.cognition.web_session()
        self.frames=[]
        self.addCleanup(patch.stopall)
        patch('urllib.request.urlopen',side_effect=AssertionError('No remote calls')).start()
        patch.object(self.k.social,'local_persona',return_value=None).start()
        patch.object(self.k.symbolizer,'realize',side_effect=self.realize).start()

    def realize(self,session,source,frame,**kwargs):
        self.frames.append(frame)
        return {'status':'interpreted','call_id':'fixture-realization','proposal':{
            'text':'；'.join(e['text'] for e in frame['evidence']) or '尚无可靠资料，问题仍保留。',
            'evidence_ids':[e['source_id'] for e in frame['evidence']]}}

    def accept(self,event,text,proposal,origin='external'):
        self.k.ingest(self.session,event,text,origin=origin)
        with patch.object(self.k.symbolizer,'interpret',return_value={'status':'interpreted','proposal':proposal,'call_id':event}):
            result=self.k.tick()
        self.assertEqual(result['action'],'symbolize_local_material')

    def advance(self):
        steps=[]
        for _ in range(14):
            step=self.k.tick();steps.append(step)
            if not step['handled']:break
        return steps

    def messages(self):
        with self.orch.db._get_connection() as conn:
            return [r[0] for r in conn.execute("SELECT content FROM messages WHERE role='assistant' AND session_id=? ORDER BY timestamp",(self.session,))]

    def material(self,text,value=None,question=False):
        result={'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}]}
        if value is not None:result['assertions']=[{'subject':'p','predicate':'preferred_drink','value':value,'mode':'reported','quote':text}]
        if question:result['needs']=[{'subject':'p','predicate':'preferred_drink','mode':'answer','quote':text}]
        return result

    def test_being_addressed_does_not_make_biography_the_subject(self):
        self.k.adopt(self.session,'self-card','我是 phi。',{'entities':[
            {'id':'me','role':'self','kind':'person','name':'phi'}]},'test-card')
        state=self.k.state(self.session)
        state['persona_source']={'digest':'fixture','card':{'self_concept':'我戴耳机。','emotional_style':'温和而好奇。'}}
        def frame(predicate,quote):
            return self.k.meaning.frame(state,{'id':'test-need','mode':'answer','subject':state['self_id'],
                'predicate':predicate,'quote':quote,'source_id':'current-event','status':'open','failures':[]})
        outside=frame('request','这两样东西先看哪一个？')
        about_self=frame('appearance','你设定中的形象是什么样的？')
        for f in (outside,about_self):
            self.assertEqual(f['emotional_style'],'温和而好奇。')
        def descriptions(f):
            return [m['text'] for m in f['language_task']['expression']['content'] if m['kind']=='self_description']
        self.assertEqual(descriptions(outside),[])
        self.assertEqual(descriptions(about_self),['我戴耳机。'])

    def test_unsupported_rename_cannot_overwrite_current_name_but_explicit_rename_can(self):
        state={'entities':{'x':{'id':'x','kind':'concept','name':'晨星'}},'assertions':[]}
        def adopt(event,quote,value):
            self.k.meaning.adopt(state,{'item':'x'},{'assertions':[{'subject':'item','predicate':'name',
                'value':value,'mode':'reported','quote':quote,'state_scope':'current'}]},quote,event,event,'external')
        adopt('original','它叫晨星。','晨星')
        adopt('ambiguous','上次是我叫错了。','晚星')
        self.assertEqual([(a['value'],a['status']) for a in state['assertions']],[('晨星','active'),('晚星','hypothesis')])
        adopt('explicit','它现在叫晚星。','晚星')
        self.assertEqual([a['value'] for a in state['assertions'] if a['status']=='active'],['晚星'])

    def test_plain_question_uses_sourced_memory_and_later_correction_changes_expression(self):
        self.accept('experience','我喜欢茶。',self.material('我喜欢茶。','茶'))
        self.accept('question','我喜欢喝什么？',self.material('我喜欢喝什么？',question=True))
        self.advance();self.assertEqual(self.messages(),['茶'])
        self.accept('correction','现在更喜欢咖啡。',self.material('现在更喜欢咖啡。','咖啡'))
        self.advance();self.assertEqual(self.messages(),['茶','咖啡'])
        self.assertEqual(self.frames[-1]['continuity'],'revise_previous_answer')
        self.assertEqual(self.frames[-1]['evidence'][0]['source_id'],'correction')
        self.assertEqual([a['status'] for a in self.k.state(self.session)['assertions']],['superseded','active'])
        self.assertFalse(self.k.tick()['handled'])

    def test_unrelated_praise_and_speculation_cannot_become_evidence_of_mastery(self):
        state={**self.k.state(self.session),'entities':{'p':{'id':'p','role':'interlocutor'}},'assertions':[]}
        for i,(text,quote) in enumerate((
            ('你很棒！','你很棒！'),
            ('我可能已经掌握了。','掌握了'),
            ('我没有掌握了这项技能的证据。','掌握了'),
            ('你掌握了吗？','掌握了'),
            ('传闻说我掌握了。','掌握了'),
        )):
            item={'subject':'p','predicate':'skill','mode':'reported','value':'掌握了','quote':quote}
            self.k.meaning.adopt(state,{'p':'p'},{'assertions':[item]},text,str(i),'read','external')
        self.assertEqual([c['status'] for c in state['assertions']],['hypothesis']*5)
        self.assertFalse(self.k.meaning.evidence(state,{'subject':'p','predicate':'skill'}))
        text='我可能已经掌握了。'
        self.k.meaning.adopt(state,{'p':'p'},{'assertions':[dict(item,value=text,quote=text)]},
                             text,'qualified','read','external')
        self.assertEqual(state['assertions'][-1]['value'], text)
        self.assertEqual(state['assertions'][-1]['epistemic_status'],'reported')

    def test_unknown_question_survives_restart_then_new_evidence_reopens_it(self):
        self.accept('question','我喜欢喝什么？',self.material('我喜欢喝什么？',question=True))
        self.advance();self.assertEqual(self.k.state(self.session)['needs'][0]['status'],'waiting')
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        patch.object(self.k.social,'local_persona',return_value=None).start()
        patch.object(self.k.symbolizer,'realize',side_effect=self.realize).start()
        self.accept('experience','我喜欢茶。',self.material('我喜欢茶。','茶'))
        self.advance();self.assertEqual(self.messages()[-1],'茶')
        self.assertEqual(len(self.k.state(self.session)['needs']),1)

    def test_saved_legacy_report_is_checked_against_the_original_input(self):
        text='我也许已经学会了。'
        self.accept('old-report',text,self.material(text,text))
        state=self.k.state(self.session)
        claim=state['assertions'][0]
        claim.pop('report_grounding_version')
        claim.update(value='学会了',quote='学会了')
        self.k.save(self.session,state,'legacy_fixture',{})
        state=self.k.state(self.session)
        self.assertEqual(state['assertions'][0]['adoption_gap'],'qualification_not_in_value')
        self.assertEqual(state['assertions'][0]['status'],'hypothesis')
        self.assertFalse(self.k.meaning.evidence(state,{'subject':claim['subject'],'predicate':claim['predicate']}))

    def test_forged_preservation_cannot_turn_unknown_into_an_answer(self):
        question='我喜欢喝什么？'
        self.accept('question',question,self.material(question,question=True))

        def readback(session,source,text,catalog,**kwargs):
            meaning=next(item for item in catalog if item['kind']=='self_knowledge' and item.get('required'))
            return {'status':'interpreted','call_id':'forged-reader','proposal':{
                'verdict':'preserved','segments':[{'text':text,'act':'statement','claims':[
                    {'kind':'self_knowledge','meaning_id':meaning['id'],'match':'entailed'}]}]}}

        with patch.object(self.k.symbolizer,'realize',return_value={'status':'interpreted','call_id':'forged-candidate',
                'proposal':{'text':'答案是七。','evidence_ids':[]}}), \
                patch.object(self.k.symbolizer,'interpret_expression',side_effect=readback):
            self.advance()
        self.assertEqual(self.messages(),['我目前还不确定。'])
        need=self.k.state(self.session)['needs'][0]
        self.assertEqual(need['status'],'waiting')
        self.assertIn('draft_wording_not_locally_supported',need['unadopted_expressions'][-1]['reason'])

    def test_forged_preservation_cannot_append_a_completed_action_to_evidence(self):
        self.accept('experience','我喜欢茶。',self.material('我喜欢茶。','茶'))
        question='我喜欢喝什么？'
        self.accept('question',question,self.material(question,question=True))

        with patch.object(self.k.symbolizer,'realize',return_value={'status':'interpreted','call_id':'forged-candidate',
                'proposal':{'text':'茶。我已替你下单了。','evidence_ids':['experience']}}):
            self.advance()
        self.assertEqual(self.messages(),['茶'])

    def test_question_selects_real_file_observation_before_language(self):
        source=self.f.root/'plant.txt';source.write_text('植物需要光照。',encoding='utf-8')
        question='植物需要什么？'
        self.accept('question',question,{'entities':[{'id':'p','kind':'concept','name':'植物'},
            {'id':'f','kind':'file','path':str(source),'topics':['p']}],
            'needs':[{'subject':'p','predicate':'requirement','mode':'answer','quote':question}]})
        self.assertEqual(self.k.tick()['action'],'seek_question_evidence')
        self.assertEqual(self.k.tick()['action'],'read_file')
        self.assertEqual(self.frames,[])
        parsed={'entities':[{'id':'p','kind':'concept','name':'植物'}],
            'assertions':[{'subject':'p','predicate':'requirement','value':'光照','quote':'植物需要光照。','mode':'reported'}]}
        with patch.object(self.k.symbolizer,'interpret',return_value={'status':'interpreted','proposal':parsed,'call_id':'local-reading'}):
            self.assertEqual(self.k.tick()['action'],'symbolize_local_material')
        self.advance();self.assertEqual(self.messages(),['记录中的文字是"植物需要光照。"。这段记录尚未独立核实。'])
        evidence=self.frames[-1]['evidence'][0]
        self.assertEqual(evidence['epistemic_status'],'observed_text')
        self.assertTrue(evidence['source_id'].startswith('kernel_action_'))

    def test_hypothetical_assertion_does_not_answer_a_real_question(self):
        p=self.material('假如我喜欢咖啡。','咖啡');p['assertions'][0]['mode']='hypothesis'
        self.accept('hypothesis','假如我喜欢咖啡。',p)
        self.accept('question','我喜欢喝什么？',self.material('我喜欢喝什么？',question=True))
        self.advance();self.assertEqual(self.frames[-1]['stance'],'unknown')

    def test_failed_verbalization_keeps_question_and_does_not_send(self):
        self.accept('experience','我喜欢茶。',self.material('我喜欢茶。','茶'))
        self.accept('question','我喜欢喝什么？',self.material('我喜欢喝什么？',question=True))
        with patch.object(self.k.symbolizer,'realize',return_value={'status':'failed','error':'503'}):
            self.assertEqual(self.k.tick()['action'],'meaning_language_deferred')
        self.assertEqual(self.messages(),[])
        self.assertFalse(self.k.tick()['handled'])
        state=self.k.state(self.session);state['needs'][0]['retry_after']=0
        self.k.save(self.session,state,'fixture_clock_due',{})
        self.advance();self.assertEqual(self.messages(),['茶'])

    def test_no_cross_session_memory_is_retrieved(self):
        self.accept('experience','我喜欢茶。',self.material('我喜欢茶。','茶'))
        state=self.k.state('another-person')
        self.assertEqual(self.k.meaning.evidence(state,{'subject':next(iter(self.k.state(self.session)['entities'])),'predicate':'preferred_drink'}),[])

    def test_new_question_supersedes_old_query_without_duplicate_expression(self):
        self.accept('experience','我喜欢茶。',self.material('我喜欢茶。','茶'))
        for i in range(2):
            self.accept('question'+str(i),'我喜欢喝什么？',self.material('我喜欢喝什么？',question=True))
        self.advance();self.assertEqual(self.messages(),['茶'])
        self.assertEqual([n['status'] for n in self.k.state(self.session)['needs']],['superseded','satisfied'])

    def test_style_feedback_enters_next_expression_frame(self):
        text='请温和一点，少用生硬术语。'
        style=self.material(text,'温和、少术语');style['assertions'][0].update(predicate='expression_style',unit=0)
        style['coverage']=[{'unit':0,'kind':'preference'}]
        self.accept('style',text,style)
        self.accept('experience','我喜欢茶。',self.material('我喜欢茶。','茶'))
        self.accept('question','我喜欢喝什么？',self.material('我喜欢喝什么？',question=True))
        self.advance();self.assertEqual(self.frames[-1]['expression_preferences'],[text])

    def test_style_observation_does_not_become_a_preference_or_erase_one(self):
        for source,text,value,kind in [('wanted','请说得自然点。','自然','preference'),
                ('observed','你说得像汇报工作。','像汇报工作','statement')]:
            proposal=self.material(text,value);proposal['assertions'][0].update(predicate='expression_style',unit=0)
            proposal['coverage']=[{'unit':0,'kind':kind}]
            self.accept(source,text,proposal)
        self.accept('experience','我喜欢茶。',self.material('我喜欢茶。','茶'))
        self.accept('question','我喜欢喝什么？',self.material('我喜欢喝什么？',question=True))
        self.advance();frame=self.frames[-1]
        self.assertEqual(frame['expression_preferences'],['自然'])
        self.assertEqual([a['text'] for a in frame['expression_feedback']],['像汇报工作'])
        self.assertEqual(frame['expression_feedback'][0]['source_id'],'observed')

    def test_superseded_answer_does_not_revive_after_new_evidence(self):
        self.accept('experience','我喜欢茶。',self.material('我喜欢茶。','茶'))
        self.accept('q1','我喜欢喝什么？',self.material('我喜欢喝什么？',question=True));self.advance()
        self.accept('q2','我喜欢喝什么？',self.material('我喜欢喝什么？',question=True));self.advance()
        self.accept('new','现在喜欢咖啡。',self.material('现在喜欢咖啡。','咖啡'));self.advance()
        self.assertEqual(self.messages(),['茶','茶','咖啡'])
        self.assertEqual(self.k.state(self.session)['needs'][0]['status'],'superseded')

    def test_late_import_of_old_experience_does_not_erase_current_correction(self):
        self.accept('current','我现在喝咖啡。',self.material('我现在喝咖啡。','咖啡'))
        self.accept('old','我喜欢茶。',self.material('我喜欢茶。','茶'),origin='historical_external')
        self.accept('q','我喜欢喝什么？',self.material('我喜欢喝什么？',question=True));self.advance()
        self.assertEqual(self.messages(),['咖啡'])
        claims=self.k.state(self.session)['assertions']
        self.assertEqual(next(a for a in claims if a['source_id']=='old')['status'],'superseded')

    def test_old_request_does_not_replay_or_trigger_acknowledgment(self):
        text='我喜欢喝什么？'
        self.accept('historical-question',text,self.material(text,question=True),origin='historical_external')
        self.advance();self.assertFalse(self.k.state(self.session)['needs']);self.assertFalse(self.messages())

    def test_background_history_does_not_block_a_current_answer(self):
        self.accept('experience','我喜欢茶。',self.material('我喜欢茶。','茶'))
        self.accept('question','我喜欢喝什么？',self.material('我喜欢喝什么？',question=True))
        self.k.ingest(self.session,'old-history','过去的另一段经历。',origin='historical_external')
        self.assertEqual(self.k.tick()['action'],'realize_meaning')

    def test_reported_feeling_generates_acknowledgment_when_persona_values_connection(self):
        text='我今天考试失利，心里很难过。'
        self.orch.ego.self_concept='我是 phi，我珍惜联系。'
        self.k.adopt(self.session,'persona_fixture','我是 phi，我珍惜联系。',
            {'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
             'relations':[{'subject':'s','predicate':'values','value':'connection','quote':'我珍惜联系',
                           'source':'personality_card','mode':'reported'}]},'fixture')
        material=self.material(text,'考试失利后难过');material['assertions'][0]['predicate']='feeling'
        self.accept('feeling',text,material);self.advance()
        self.assertEqual(self.frames[-1]['intent'],'acknowledge_experience')
        self.assertEqual(self.frames[-1]['evidence'][0]['quote'],text)
        self.assertEqual(self.messages(),['你说你今天考试失利，心里很难过。'])
        corrected='更正一下，考试通过了，我现在开心了。'
        material=self.material(corrected,'考试通过后开心');material['assertions'][0]['predicate']='feeling'
        self.accept('feeling-corrected',corrected,material);self.advance()
        self.assertEqual(len(self.messages()),2)
        self.assertIn(corrected,self.messages()[-1])
        self.assertEqual(self.k.state(self.session)['needs'][0]['status'],'superseded')

    def test_web_observation_is_integrated_without_repeated_fetch(self):
        text='植物需要什么？'
        self.accept('question',text,{'entities':[{'id':'p','kind':'concept','name':'植物'},
            {'id':'w','kind':'web','url':'https://fixture.invalid/plant','topics':['p']}],
            'needs':[{'subject':'p','predicate':'requirement','mode':'answer','quote':text}]})
        self.assertEqual(self.k.tick()['action'],'seek_question_evidence')
        with patch.object(self.orch.tools,'execute',return_value={'success':True,'result':{'body':'<nav>无关导航</nav><main>植物需要光照。</main>'}}) as fetch:
            self.assertEqual(self.k.tick()['action'],'web_fetch');fetch.assert_called_once()
        with self.orch.db._get_connection() as conn:
            pending=conn.execute("SELECT text FROM kernel_inputs WHERE origin='tool_observation'").fetchone()
        self.assertEqual(pending['text'],'植物需要光照。')


if __name__=='__main__':unittest.main()
