import json
import time
import unittest
import uuid
from unittest.mock import patch

from psyche.conversation_runtime import ConversationRuntime
from psyche.information_intake import compile_graph
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from tests import test_local_cognitive_kernel as fixtures


class NativeDialogueTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.LocalKernelTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.orch = fixture.orch
        self.kernel = fixture.kernel
        self.session = fixture.session
        self.root = fixture.root
        for method in ('interpret','realize','interpret_expression'):
            guard = patch.object(self.kernel.symbolizer,method,side_effect=AssertionError('unexpected language operation'))
            guard.start()
            self.addCleanup(guard.stop)

    def admit(self, source, text, predicate=None, *, mode='answer', speaker=None):
        entities = [{'id':'self','name':'接收者','role':'self','kind':'person'}]
        needs = [{'subject':'self','predicate':predicate,'mode':mode,'quote':text,'unit':0}] if predicate else []
        proposal = {'entities':entities,'needs':needs,'coverage':[{'unit':0,'kind':'question' if predicate else 'statement'}]}
        return self.kernel.native_dialogue.admit(self.session,source,text,message_id='msg_'+source,
                                                 speaker_id=speaker,proposal=proposal)

    def outputs(self):
        with self.orch.db._get_connection() as conn:
            return [(row['content'],json.loads(row['metadata_json'])) for row in conn.execute(
                "SELECT content,metadata_json FROM messages WHERE session_id=? AND role='assistant' ORDER BY seq",(self.session,))]

    def test_measured_wait_and_clock_are_available_to_native_expression(self):
        import time

        origin = time.time()
        native = self.kernel.native_dialogue
        with patch('time.time', return_value=origin):
            self.admit('promise', '我一分钟后回来。')
            native.step(self.session)
        with patch('time.time', return_value=origin + 130):
            self.admit('measure', '你等我多久了？', 'elapsed_wait')
            native.step(self.session)
            native.step(self.session)
            self.assertIn('2 分钟', self.outputs()[-1][0])
            self.assertIn('松了口气', self.outputs()[-1][0])
            self.admit('now', '现在几点了？', 'local_time')
            native.step(self.session)
            native.step(self.session)
            self.assertIn('星期', self.outputs()[-1][0])

    def test_learning_directive_survives_answer_and_restart(self):
        native = self.kernel.native_dialogue
        def submit(source, quote, predicate, expected, coverage):
            packet = {'entities':[{'id':'self','role':'self','kind':'person','name':'phi'},
                                  {'id':'skill','kind':'concept','name':'倾听'}],
                      'needs':[{'subject':'self','mode':'answer','predicate':predicate,'expected':expected,
                                'unit':0,'quote':quote}], 'coverage':[{'unit':0,'kind':coverage}]}
            native.admit(self.session, source, quote, proposal=packet)
            native.step(self.session)
            native.step(self.session)
            return packet

        packet = submit('directive','你要学会倾听','requested_action','学会倾听','request')
        line, meta = self.outputs()[-1]
        self.assertIn('学会倾听', line)
        self.assertIn('举个具体的例子', line)
        self.assertEqual(meta['intent'], 'acknowledge_learning_goal')
        self.assertIn('directive', meta['evidence_refs'])
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        native = self.kernel.native_dialogue
        self.kernel.requests.revisit_learning_request(self.session, 'directive', packet)
        self.assertIsNone(native.step(self.session))
        state = self.kernel.state(self.session)
        request, = state['requests'].values()
        self.assertEqual(self.kernel.requests.outcome(state, request)['state'], 'learning_pending')
        self.kernel.requests.receive_learning_example(state, 'directive', 'example', '比如先听对方把话讲完。')
        self.kernel.save(self.session,state,'example_fixture',{})
        submit('progress','你学会倾听了吗？','learning_progress','倾听','question')
        self.assertIn('目前没有验证', self.outputs()[-1][0])
        self.assertIn('比如先听对方把话讲完', self.outputs()[-1][0])
        submit('definition','倾听是什么？','definition',None,'question')
        self.assertNotIn('待学习的目标', self.outputs()[-1][0])

    def test_adopt_then_resume_one_expression_after_restart(self):
        self.assertTrue(self.admit('native-capability','此刻还能答我吗？','response_capability'))
        self.assertEqual(self.kernel.native_dialogue.step(self.session)['action'],'adopt_native_dialogue')
        self.assertEqual(self.outputs(),[])
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        native = self.kernel.native_dialogue
        self.assertTrue(native.admitted(self.session,'native-capability'))
        original_save = self.kernel.save
        def interrupted_save(session, state, kind, detail, **kwargs):
            if kind == 'native_expression_stored':
                raise RuntimeError('interrupted after inserting expression')
            return original_save(session,state,kind,detail,**kwargs)
        with patch.object(self.kernel,'save',side_effect=interrupted_save), self.assertRaises(RuntimeError):
            native.step(self.session)
        self.assertEqual(self.outputs(),[])
        self.assertEqual(native.step(self.session)['action'],'store_native_expression')
        self.assertFalse(self.admit('native-capability','此刻还能答我吗？','response_capability'))
        self.assertIsNone(native.step(self.session))
        (text, metadata), = self.outputs()
        self.assertIn('文字回应',text)
        self.assertEqual(metadata['input_message_id'],'msg_native-capability')
        self.assertEqual(metadata['evidence_refs'],['runtime:response'])
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute("SELECT status FROM kernel_inputs WHERE source_id='native-capability'").fetchone()[0], 'integrated')
            self.assertTrue(conn.execute('SELECT 1 FROM events WHERE raw_reference_id LIKE ?',('msg_native_%',)).fetchone())

    def test_autonomous_revision_checks_evidence_and_public_meaning_across_restart(self):
        source = 'native-capability'
        self.assertTrue(self.admit(source, '此刻还能答我吗？', 'response_capability'))
        native = self.kernel.native_dialogue
        native.step(self.session)
        native.step(self.session)
        state = self.kernel.state(self.session)
        need = next(n for n in state['needs'] if n['source_id'] == source and n.get('expression_receipt'))
        need_id = need['id']
        original = need['expression_receipt']['message_id']
        frame = need['expression_frame']
        frame['evidence'][0]['indirect_candidates'] = [{'source_id':'clue', 'score':.0903}]
        need.pop('answered_basis_signature')
        need['answered_signature'] = self.kernel.meaning.signature(frame)
        self.kernel.save(self.session, state, 'legacy_answer_fixture', {})

        changed_rank = json.loads(json.dumps(frame))
        changed_rank['evidence'][0]['indirect_candidates'][0]['score'] = .0902
        self.assertNotEqual(self.kernel.meaning.signature(frame), self.kernel.meaning.signature(changed_rank))
        with patch.object(self.kernel.meaning, 'frame', return_value=changed_rank):
            self.kernel.meaning.reconcile(self.session)
        self.assertEqual(self.kernel.state(self.session)['version'], state['version'])
        self.assertEqual(len(self.outputs()), 1)

        # Recovery also handles a revision already selected by an older runtime.
        need.update(status='open',phase='consider',autonomous_revision=True)
        self.kernel.save(self.session, state, 'legacy_queued_revision_fixture', {})
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        native = self.kernel.native_dialogue
        self.assertEqual(native.step(self.session)['action'], 'retain_native_revision')
        state = self.kernel.state(self.session)
        need = next(n for n in state['needs'] if n['id'] == need_id)
        self.assertEqual(need['expression_receipt']['message_id'], original)
        self.assertEqual(len(self.outputs()), 1)
        self.assertIsNone(native.step(self.session))
        different_meaning = {
            'intent':'answer_from_evidence', 'stance':'supported',
            'evidence':[{'source_id':'corrected-observation','text':'更正后的依据'}],
            'speech_meanings':[],
        }
        with patch.object(self.kernel.meaning, 'frame', return_value=different_meaning):
            self.kernel.meaning.reconcile(self.session)
        state = self.kernel.state(self.session)
        need = next(n for n in state['needs'] if n['id'] == need_id)
        self.assertEqual(need['phase'], 'consider')
        part = {'kind':'observation', 'source_id':'corrected-observation', 'meaning_id':'change', 'text':'更正后的依据。'}
        with patch.object(native, '_wording', return_value=(part['text'], [part['source_id']], [part], different_meaning)):
            result = native._express(self.session,state,need, None)
        self.assertEqual(result['action'], 'store_native_expression')
        self.assertEqual(self.outputs()[-1][1]['revision_of'], original)
        self.assertTrue(self.admit('explicit-repeat', '此刻还能答我吗？', 'response_capability'))
        native.step(self.session)
        self.assertEqual(native.step(self.session)['action'], 'store_native_expression')
        replies = self.outputs()
        self.assertEqual(replies[0][0], replies[-1][0])
        self.assertIsNone(replies[-1][1]['revision_of'])

    def test_proposition_answer_uses_its_original_reader_when_reconsidered(self):
        native = self.kernel.native_dialogue
        known = '青鸟是一种鸟。'
        entity = {'id':'bird', 'kind':'concept', 'name':'青鸟'}
        proposal = {'entities':[entity], 'coverage':[{'unit':0,'kind':'statement'}], 'assertions':[
            {'subject':'bird','predicate':'category','value':'鸟','mode':'reported','quote':known,'unit':0},
        ]}
        native.admit(self.session, 'bird-definition', known, proposal=proposal)
        native.step(self.session)
        question = '青鸟是什么？'
        native.admit(self.session, 'bird-question', question, proposal={'entities':[entity], 'needs':[
            {'subject':'bird','predicate':'definition','mode':'answer','quote':question,'unit':0},
        ], 'coverage':[{'unit':0,'kind':'question'}]})
        native.step(self.session)
        for _ in range(6):
            step = native.step(self.session)
            if step and step['action'] == 'store_native_expression' and step['source_id'] == 'bird-question':
                break
        else:
            self.fail('The adopted question did not produce a native expression')
        state = self.kernel.state(self.session)
        need = next(n for n in state['needs'] if n['source_id'] == 'bird-question')
        self.assertEqual(need['expression_frame']['answer_reader'], 'scoped_proposition')
        self.assertEqual(self.outputs()[-1][1]['evidence_refs'], ['bird-definition'])
        with patch.object(self.kernel.meaning, 'frame', side_effect=AssertionError('unrelated reader')):
            self.kernel.meaning.reconcile(self.session)
        self.assertEqual(self.kernel.state(self.session)['version'], state['version'])
        self.assertEqual(sum(m['source_id']=='bird-question' for _, m in self.outputs()), 1)
        correction = '青鸟是故事里的鸟。'
        native.admit(self.session, 'bird-correction', correction, proposal={**proposal, 'assertions':[
            {**proposal['assertions'][0], 'quote':correction, 'value':'故事里的鸟'},
        ]})
        native.step(self.session)
        with patch.object(self.kernel.meaning, 'frame', side_effect=AssertionError('unrelated reader')):
            self.kernel.meaning.reconcile(self.session)
        state = self.kernel.state(self.session)
        reconsidered = next(n for n in state['needs'] if n['id'] == need['id'])
        self.assertEqual(reconsidered['phase'], 'consider')
        with self.orch.db._get_connection() as conn:
            detail, = conn.execute("SELECT detail_json FROM kernel_transitions WHERE kind='meaning_reconsidered'").fetchone()
        self.assertIn('bird-correction', json.loads(detail)['reviews'][0]['source_refs'])

    def test_word_retention_binds_neighboring_sources_and_keeps_learning_pending(self):
        runtime = ConversationRuntime(self.kernel, self.session, None, None)
        native = self.kernel.native_dialogue
        self_entity = {'id':'self','role':'self','kind':'person','name':'phi'}
        concept = {'id':'love','kind':'concept','name':'爱'}

        def submit(text, packet):
            source = str(uuid.uuid4())
            runtime.mail.receive(text,source)
            native.admit(self.session,source,text,proposal=packet)
            self.assertEqual(native.step(self.session)['action'],'adopt_native_dialogue')
            native.step(self.session)
            return source

        definition = submit('爱是什么\n', {'entities':[self_entity,concept], 'coverage':[{'unit':0,'kind':'question'}],
            'needs':[{'subject':'love','predicate':'definition','mode':'answer','quote':'爱是什么','unit':0}]})
        learning = submit('你要学会爱', {'entities':[self_entity,concept], 'coverage':[{'unit':0,'kind':'request'}],
            'needs':[{'subject':'self','predicate':'requested_action','mode':'answer',
                      'expected':'学会爱','quote':'你要学会爱','unit':0}]})
        text = '你先记住这个词吧，以后你会慢慢理解的\n'
        source = submit(text,self.kernel.requests.word_retention_packet(text))
        output, meta = self.outputs()[-1]
        self.assertIn('“爱”', output)
        self.assertIn('慢慢理解', output)
        self.assertEqual(set(meta['evidence_refs']), {source,learning,definition})
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        state = self.kernel.state(self.session)
        requests = {r['source_id']:r for r in state['requests'].values()}
        retained = next(n['word_retention'] for n in state['needs'] if n['id'] in requests[source]['need_ids'])
        self.assertEqual(retained['future_understanding'],
                         {'state':'pending','expectation_quote':'以后你会慢慢理解的'})
        self.assertEqual(self.kernel.requests.outcome(state,requests[source])['effect'],'word_retained')
        self.assertEqual(self.kernel.requests.outcome(state,requests[learning])['state'],'learning_pending')
        self.assertIsNone(self.kernel.native_dialogue.step(self.session))

    def test_word_retention_clarifies_without_antecedent_and_preserves_other_question(self):
        runtime = ConversationRuntime(self.kernel, self.session, None, None)
        source = str(uuid.uuid4())
        text = '请记住这个词。现在几点了？'
        packet = {'entities':[{'id':'self','role':'self','kind':'person','name':'phi'}],
            'coverage':[{'unit':0,'kind':'request'},{'unit':1,'kind':'question'}],
            'needs':[{'subject':'self','predicate':'memory','mode':'clarify',
                      'quote':'请记住这个词','unit':0},
                     {'subject':'self','predicate':'local_time','mode':'answer',
                      'quote':'现在几点了','unit':1}]}
        self.assertIsNone(self.kernel.requests.word_retention_packet(text))
        runtime.mail.receive(text,source)
        self.kernel.native_dialogue.admit(self.session,source,text,proposal=packet)
        for _ in range(3):
            self.kernel.native_dialogue.step(self.session)
        self.assertEqual(len(self.outputs()), 2)
        self.assertTrue(any('你说的这个词是哪一个？' in line for line,_ in self.outputs()))
        state = self.kernel.state(self.session)
        self.assertEqual(self.kernel.requests.summary(state), {'awaiting_clarification':1,'completed':1})
        self.assertFalse(any(n.get('word_retention') for n in state['needs']))

    def test_word_retention_keeps_competing_grounded_concepts_unresolved(self):
        runtime = ConversationRuntime(self.kernel, self.session, None, None)
        native = self.kernel.native_dialogue
        for word in ('爱','耐心'):
            text = word+'是什么意思？'
            source = str(uuid.uuid4())
            packet = {'entities':[{'id':'topic','kind':'concept','name':word}],
                      'coverage':[{'unit':0,'kind':'question'}],
                      'needs':[{'subject':'topic','predicate':'definition','mode':'answer','quote':text,'unit':0}]}
            runtime.mail.receive(text,source)
            native.admit(self.session,source,text,proposal=packet)
            native.step(self.session)
            native.step(self.session)
        text = '请先记住这个词。'
        source = str(uuid.uuid4())
        runtime.mail.receive(text,source)
        native.admit(self.session,source,text,proposal=self.kernel.requests.word_retention_packet(text))
        native.step(self.session)
        native.step(self.session)
        state = self.kernel.state(self.session)
        records = [n for n in state['needs'] if n.get('source_id') == source]
        (need,) = records
        self.assertEqual(need['word_reference']['state'],'ambiguous')
        self.assertEqual({state['entities'][tid]['name'] for tid in need['word_reference']['candidates']}, {'爱','耐心'})
        self.assertEqual(self.outputs()[-1][0],'你说的这个词是哪一个？')

    def test_word_retention_local_graph_preserves_anchors_and_future_modality(self):
        fragment = '你先记住这个词吧，以后你会慢慢理解的。你先记住这个词吧，以后你会慢慢理解的。'
        catalog = {'known': {'label':'理解','kind':'concept','roles_seen':['experiencer']}}
        packet = self.kernel.requests.word_retention_graph(fragment,catalog)
        graph = compile_graph(fragment,packet,'external',catalog)
        units = list(graph['units'].items())
        self.assertEqual([(u['act'],u['mode']) for _,u in units],
                         [('request','plain'),('tell','possible')]*2)
        self.assertEqual(units[0][1]['links']['before'],[units[1][0]])
        self.assertLess(graph['spans'][units[0][0]][0],graph['spans'][units[2][0]][0])
        self.assertTrue(all(graph['identity'][u['roles']['patient']]=='unresolved'
                            for _,u in units if u['act']=='request'))
        self.assertIsNone(self.kernel.requests.word_retention_graph('请记住这个词。现在几点了？',{}))

    def test_unknown_feeling_and_ambiguous_idea_are_separate_from_unsupported_claim(self):
        self.admit('native-feeling','今天心里是什么滋味？','feeling')
        self.admit('native-ambiguous','那件事你能说说吗？','clarification',mode='clarify')
        self.admit('native-declines','我没有请你解释。')
        for _ in range(6):
            self.kernel.native_dialogue.step(self.session)
        output = dict((meta['source_id'], (text,meta['stance'])) for text,meta in self.outputs())
        self.assertEqual(set(output),{'native-feeling','native-ambiguous'})
        self.assertEqual(output['native-feeling'][1],'unknown')
        self.assertEqual(output['native-ambiguous'][1],'clarification')
        self.assertIsNone(self.kernel.native_dialogue.step(self.session))

    def test_existing_input_uses_same_source_and_is_never_double_admitted(self):
        self.kernel.ingest(self.session,'already-queued','还在吗？')
        self.assertTrue(self.admit('already-queued','还在吗？','presence'))
        self.assertFalse(self.admit('already-queued','还在吗？','presence'))
        self.assertEqual(self.kernel.native_dialogue.step(self.session)['action'],'adopt_native_dialogue')
        self.assertEqual(self.kernel.native_dialogue.step(self.session)['action'],'store_native_expression')
        self.assertEqual(len(self.outputs()),1)

    def test_new_retained_observation_can_reopen_an_answer_without_new_input(self):
        source, question = 'known-from-later-reading', '檀木样件是什么颜色？'
        entity = {'id':'sample','name':'檀木样件','kind':'concept'}
        self.kernel.native_dialogue.admit(self.session,source,question,proposal={
            'entities':[entity],'needs':[{'mode':'answer','subject':'sample','predicate':'color','quote':question,'unit':0}],
            'coverage':[{'unit':0,'kind':'question'}]})
        native = self.kernel.native_dialogue
        self.assertEqual(native.step(self.session)['action'],'adopt_native_dialogue')
        first = native.step(self.session)
        self.assertEqual(self.outputs()[0][1]['stance'],'unknown')
        material = self.root/'sample-note.txt'
        material.write_text('檀木样件是褐色。',encoding='utf-8')
        text = material.read_text(encoding='utf-8')
        self.kernel.adopt(self.session,'sample-note-reading',text,{'entities':[entity],'assertions':[
            {'subject':'sample','predicate':'color','value':'褐色','quote':text,'mode':'reported'}]},
            'sample-note-interpretation',source_kind='tool_observation')
        self.assertEqual(native.step(self.session)['action'],'store_native_expression')
        reply, provenance = self.outputs()[1]
        self.assertIn('褐色',reply)
        self.assertTrue(provenance['autonomous_revision'])
        self.assertEqual(provenance['revision_of'],first['message_id'])
        self.assertEqual(provenance['evidence_refs'],['sample-note-reading'])
        self.assertIsNone(native.step(self.session))

    def bind_local_contact_persona(self, sender='native-contact-test'):
        from psyche.kernel_social import digest

        binding = self.orch.db.get_or_create_session_binding(channel='web',bot_account='local_bot',sender_id=sender)
        self.session = binding.internal_session_id
        self.orch.ego.self_concept = '我是 phi。我重视理解。我喜欢观察雾和苔藓。'
        card = self.kernel.social.persona()
        source = 'persona_'+digest(card)
        self.kernel.adopt(self.session,source,json.dumps(card,ensure_ascii=False),{
            'entities':[{'id':'self','role':'self','kind':'person','name':'phi'},
                        {'id':'fog','kind':'concept','name':'雾'}, {'id':'moss','kind':'concept','name':'苔藓'}],
            'relations':[{'subject':'self','predicate':'values','value':'understanding','source':'personality_card',
                          'mode':'reported','quote':'我重视理解'},
                         {'subject':'self','predicate':'interested_in','value':'fog','source':'personality_card',
                          'mode':'reported','quote':'我喜欢观察雾和苔藓'},
                         {'subject':'self','predicate':'interested_in','value':'moss','source':'personality_card',
                          'mode':'reported','quote':'我喜欢观察雾和苔藓'}]},'trusted-persona-test',configured_card=True)
        return source

    def test_local_contact_requires_real_encounter_and_permission_and_survives_restart(self):
        source = self.bind_local_contact_persona()
        native = self.kernel.native_dialogue
        self.assertIsNone(native.step(self.session,allow_initiative=True))
        self.assertTrue(self.admit('genuine-peer-turn','你好。','greeting',speaker='native-contact-test'))
        self.orch.db.add_message(self.session,'user','你好。',message_id='msg_genuine-peer-turn')
        self.assertEqual(native.step(self.session,allow_initiative=True)['action'],'adopt_native_dialogue')
        self.assertEqual(native.step(self.session,allow_initiative=True)['action'],'store_native_expression')
        self.assertIsNone(native.step(self.session))
        self.assertEqual(native.step(self.session,allow_initiative=True)['action'],'select_native_interest_contact')
        self.assertEqual(native.step(self.session,allow_initiative=True)['action'],'consider_contact')
        self.assertEqual(len(self.outputs()),1)

        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        native = self.kernel.native_dialogue
        state = self.kernel.state(self.session)
        person = next(e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor')
        state['relations'].append({'subject':person,'predicate':'expression_preference','value':'ask_first','source_id':'fixture-preference'})
        self.kernel.save(self.session,state,'test_preference',{})
        self.assertIsNone(native.step(self.session,allow_initiative=True))
        self.assertEqual(len(self.outputs()),1)
        state['relations'].pop()
        self.kernel.save(self.session,state,'test_preference_released',{})
        with self.orch.db._get_connection() as conn:
            conn.execute('CREATE TABLE conversation_mail (status TEXT NOT NULL)')
            conn.execute("INSERT INTO conversation_mail VALUES ('queued')")
        self.assertIsNone(native.step(self.session,allow_initiative=True))
        self.assertEqual(len(self.outputs()),1)
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE conversation_mail SET status='done'")
        self.assertEqual(native.step(self.session,allow_initiative=True)['action'],'store_native_expression')
        reply, metadata = self.outputs()[-1]
        self.assertIn('雾',reply)
        self.assertEqual(metadata['contact_origin'],'kernel_native_interest')
        self.assertIsNone(metadata['input_message_id'])
        self.assertIn('genuine-peer-turn',metadata['evidence_refs'])
        self.assertIn(source,metadata['evidence_refs'])
        self.assertIsNone(native.step(self.session,allow_initiative=True))
        self.assertEqual(len(self.outputs()),2)

    def retained_inquiry(self, persona_source, receipt, content='苔藓能够在降雨后吸收水分。'):
        self.kernel.prepare_session(self.session)
        state = self.kernel.state(self.session)
        topic = next(e['id'] for e in state['entities'].values() if e.get('name')=='苔藓')
        path = self.root / (receipt+'.txt')
        path.write_text(content,encoding='utf-8')
        params = {'path':str(path)}
        resource = 'resource_'+receipt
        state['entities'][resource] = {'id':resource,'kind':'file','path':str(path),'name':'苔藓观察'}
        state['needs'].append({'id':'retained-inquiry','mode':'inquiry','topic':topic,'status':'waiting',
            'wait_reason':'no_untried_contact','source_id':persona_source,'question':'苔藓如何适应间歇干燥？',
            'knowledge':{},'contacts':[{'receipt_id':receipt,'resource':resource,'success':True}], 'last_selected':0})
        self.kernel.save(self.session,state,'retained_inquiry_fixture',{})
        actual = self.orch.tools.execute('read_file',params,action_id=receipt,
                                         execution_context={'session_id':self.session})
        self.assertTrue(actual['success'])
        with self.orch.db._get_connection() as conn:
            conn.execute("""INSERT INTO actions(action_id,session_id,round_number,tool_name,params_json,status,timestamp,result_json)
                VALUES (?,?,0,'read_file',?,'success',?,?)""",(receipt,self.session,json.dumps(params),time.time(),json.dumps(actual)))
        return topic, actual

    def graph_turn(self, source, speaker, text='早晨有露水。'):
        with self.orch.db._get_connection() as conn:
            conn.execute("""INSERT INTO reasoning_inbox(session,source,text,origin,speaker,received,status)
                VALUES (?,?,?,'external',?,?,'integrated')""",(self.session,source,text,speaker,time.time()))

    def peer_preference(self, source, speaker, value):
        text = {'silence':'我希望先保持安静。','welcome':'我现在愿意继续聊。'}[value]
        proposal = {'entities':[{'id':'interlocutor','kind':'person','role':'interlocutor','name':'Lu'}],
                    'relations':[{'subject':'interlocutor','predicate':'expression_preference',
                                  'value':value,'scope':'persistent','mode':'reported','quote':text,'unit':0}],
                    'coverage':[{'unit':0,'kind':'preference'}]}
        self.kernel.native_dialogue.admit(self.session,source,text,message_id='msg_'+source,
                                         speaker_id=speaker,proposal=proposal)
        self.orch.db.add_message(self.session,'user',text,message_id='msg_'+source)
        self.assertEqual(self.kernel.native_dialogue.step(self.session)['action'],'adopt_native_dialogue')

    def test_real_retained_inquiry_wins_with_only_graph_conversation_history(self):
        persona_source = self.bind_local_contact_persona()
        self.retained_inquiry(persona_source,'real-read')
        self.graph_turn('graph-exchange','native-contact-test')
        native = self.kernel.native_dialogue
        self.assertEqual(native.step(self.session,allow_initiative=True)['action'],'select_inquiry_contact')
        self.assertEqual(native.step(self.session,allow_initiative=True)['action'],'consider_contact')
        self.assertEqual(native.step(self.session,allow_initiative=True)['action'],'store_native_expression')
        reply, metadata = self.outputs()[-1]
        self.assertIn('苔藓',reply)
        self.assertEqual(metadata['contact_origin'],'kernel_inquiry_gap')
        self.assertIsNone(metadata['input_message_id'])
        self.assertTrue({'real-read','graph-exchange',persona_source}.issubset(metadata['evidence_refs']))
        self.assertIsNone(native.step(self.session,allow_initiative=True))

    def test_native_contact_rejects_nonreads_and_rechecks_selected_receipt(self):
        persona_source = self.bind_local_contact_persona()
        _, actual = self.retained_inquiry(persona_source,'ambiguous-read')
        self.graph_turn('trustworthy-encounter','native-contact-test')
        state = self.kernel.state(self.session)
        person = next(e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor')
        turns, values = self.kernel.contact._native_context(self.session,state,person)
        for tool, receipt in [('write_file',actual),
                              ('read_file',{**actual,'result':{**actual['result'],'truncated':True}}),
                              ('read_file',{**actual,'result':{**actual['result'],'content':''}})]:
            with self.subTest(tool=tool,result=receipt['result']):
                with self.orch.db._get_connection() as conn:
                    conn.execute("UPDATE actions SET tool_name=?,result_json=? WHERE action_id='ambiguous-read'",
                                 (tool,json.dumps(receipt)))
                self.assertIsNone(self.kernel.contact.consider_inquiry_contact(
                    self.session,state,person,native_context=(turns[-1],values)))
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE actions SET result_json=? WHERE action_id='ambiguous-read'",(json.dumps(actual),))
        self.assertIsNotNone(self.kernel.contact.consider_inquiry_contact(
            self.session,state,person,native_context=(turns[-1],values)))
        native = self.kernel.native_dialogue
        self.assertEqual(native.step(self.session,allow_initiative=True)['action'],'consider_contact')
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE actions SET status='failed' WHERE action_id='ambiguous-read'")
        self.assertEqual(native.step(self.session,allow_initiative=True)['action'],'retire_native_contact')
        self.assertEqual(self.outputs(),[])

    def test_same_named_bound_peers_keep_reading_basis_and_boundaries_separate_across_restart(self):
        sessions = {}
        for peer in ('peer-a','peer-b'):
            source = self.bind_local_contact_persona(peer)
            sessions[peer] = self.session
            self.kernel.bind_interlocutor(self.session,'Lu','session_binding:'+self.session)
            self.retained_inquiry(source,'read-'+peer)
            self.graph_turn('foreign-'+peer,'peer-b' if peer == 'peer-a' else 'peer-a')
            state = self.kernel.state(self.session)
            person = next(e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor')
            self.assertIsNone(self.kernel.contact._native_context(self.session,state,person))
            with self.assertRaisesRegex(ValueError,'native_speaker_binding_mismatch'):
                self.admit('rejected-'+peer,'这些材料不能讨论。',speaker='foreign')
            self.graph_turn('encounter-'+peer,peer)

        self.session = sessions['peer-a']
        self.peer_preference('silence-a','peer-a','silence')
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        native = self.kernel.native_dialogue
        for _ in range(4):
            self.assertIsNone(native.step(self.session,allow_initiative=True))
        self.assertEqual(self.outputs(),[])

        self.session = sessions['peer-b']
        self.assertEqual(native.step(self.session,allow_initiative=True)['action'],'select_inquiry_contact')
        self.assertEqual(native.step(self.session,allow_initiative=True)['action'],'consider_contact')
        self.assertEqual(native.step(self.session,allow_initiative=True)['action'],'store_native_expression')
        [(_, b)] = self.outputs()
        self.assertEqual(b['contact_basis']['encounter_source'],'encounter-peer-b')
        self.assertEqual(b['source_id'],'read-peer-b')

        self.session = sessions['peer-a']
        self.peer_preference('welcome-a','peer-a','welcome')
        for _ in range(6):
            native.step(self.session,allow_initiative=True)
        [(_, a)] = self.outputs()
        self.assertEqual(a['source_id'],'read-peer-a')
        self.assertNotEqual(a['contact_basis']['person'], b['contact_basis']['person'])
        self.kernel = self.orch.local_kernel = LocalCognitiveKernel(self.orch)
        for peer in sessions.values():
            self.session = peer
            for _ in range(4):
                self.kernel.native_dialogue.step(self.session,allow_initiative=True)
            self.assertEqual(len(self.outputs()),1)

        self.session = sessions['peer-b']
        report = '我在石头上观察过苔藓。'
        proposal = {'entities':[{'id':'moss','kind':'concept','name':'苔藓'}],
                    'assertions':[{'subject':'moss','predicate':'location','value':'石头上',
                                   'quote':report,'mode':'reported','unit':0}]}
        for event, speaker in [('foreign-feedback','peer-a'),('own-feedback','peer-b')]:
            self.graph_turn(event,speaker,report)
            self.kernel.adopt(self.session,event,report,proposal,'feedback-'+event,native_dialogue=True)
            result = self.kernel.contact.reconcile(self.session,local_native=True)
            if speaker == 'peer-a':
                self.assertIsNone(result)
            else:
                self.assertEqual(result['action'],'integrate_native_contact_feedback')
        stored = next(n for n in self.kernel.state(self.session)['needs'] if n['id']==b['need_id'])
        self.assertEqual(stored['contact_feedback']['source_id'],'own-feedback')
        self.assertFalse(stored['contact_feedback']['question_fulfilled'])

    def test_resident_finishes_an_old_pending_turn_with_a_wrong_speaker(self):
        from psyche.conversation_kernel import SPEAKER

        self.bind_local_contact_persona('local_user')
        runtime = ConversationRuntime(self.kernel,self.session,None,None)
        text = '我希望先保持安静。'
        source = str(uuid.uuid4())
        runtime.mail.receive(text,source)
        self.admit(source,text,speaker=SPEAKER)
        runtime._change(source,'thinking')
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE kernel_native_turns SET speaker_id='foreign' WHERE source_id=?",(source,))
        for _ in range(4):
            runtime.tick()
        with runtime.mail.connection() as conn:
            row = conn.execute("SELECT status,error,retry_stage FROM conversation_mail WHERE source=?",(source,)).fetchone()
        self.assertEqual(tuple(row),('error','native_speaker_binding_mismatch',None))
        self.assertEqual(self.outputs(),[])


if __name__ == '__main__':
    unittest.main()
