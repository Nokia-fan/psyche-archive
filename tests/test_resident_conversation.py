"""Threaded HTTP and restart tests using the native conversation kernel."""

from http.client import HTTPConnection
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from psyche.conversation_kernel import encode
from psyche.conversation_runtime import ConversationRuntime
from tests.test_calibration_session import MATERIAL, OTHER, relation
from tests.test_conversation_reference import observation
from tools.blackbox_cognition import Subject
from tools.calibration_session import CalibrationSession
from tools.calibration_workbench import WorkbenchServer
from tools.kernel_function_monitor import KernelFunctionMonitor
from tools.live_conversation import LiveConversation
from tools.conversation_kernel_host import load_persona
from tools import calibration_input


QUESTION = '陆绘制地图吗？'
OTHER_QUESTION = '陆展开地图吗？'


def unexpected_social(text, **_):
    raise AssertionError(f'Unexpected social translation: {text}')


class ResidentConversationTests(unittest.TestCase):
    def test_visible_musical_followup_explains_actual_activity_without_more_translation(self):
        subject, runtime, live = self.open_runtime(unexpected_social, unexpected_social)
        first, second = str(uuid4()), str(uuid4())
        prior_thought = 'typed-motif-receipt'
        motif = [{'beats': 2, 'harmonic': 1}, {'beats': 3, 'harmonic': 2}]
        variation = [{'beats': 3, 'harmonic': 1}, {'beats': 2, 'harmonic': 2}]
        trace = {'operation': 'compose_phrase', 'result': {'motif': motif, 'variation': variation}}
        with runtime.mail.connection() as conn:
            conn.execute('INSERT INTO kernel_transitions VALUES (?,?,?,?,?)',
                         (prior_thought, subject.session, 'private_study_advanced',
                          encode({'text': '把两段相同拍数的节奏连起来。', 'operation_trace': trace,
                                  'kind': 'compose_phrase'}), time.time() - 1))
        question = '你刚才在想什么？'
        live.receive(question, first)
        runtime._change(first, 'social_ready', social=encode({
            'entities': [{'id': 'self', 'kind': 'person', 'role': 'self', 'name': '接收者'}],
            'needs': [{'subject': 'self', 'predicate': 'current_thought', 'mode': 'answer', 'quote': question, 'unit': 0}],
            'coverage': [{'kind': 'question', 'unit': 0}],
        }))
        self.start_runtime(runtime)
        earlier = self.await_turns(live, {first: 'done'})
        message = next(e for e in earlier['events'] if e['source_id'] == first)
        live.receive('那是什么意思？', second)
        latest = self.await_turns(live, {second: 'done'})
        turn = next(row for row in latest['turns'] if row['id'] == second)
        self.assertEqual(turn['input_mode'], 'local_explanation_followup')
        result = next(row for row in latest['events'] if row['source_id'] == second)
        self.assertIn('5拍作为开头', result['text'])
        self.assertIn('同样长的旋律', result['text'])
        self.assertIn(message['id'], result['metadata']['evidence_refs'])
        self.assertIn(prior_thought, result['metadata']['evidence_refs'])

    def test_native_intent_keeps_the_original_result_and_skips_sentence_generation(self):
        subject, runtime, live = self.open_runtime(unexpected_social, unexpected_social, intent_only=True)
        source, receipt = str(uuid4()), 'retained-native-activity'
        event = {'text': '这句话只给旧的文字输出用。', 'kind': 'compose_phrase',
                 'operation_trace': {'operation': 'compose_phrase',
                                     'result': {'motif': [{'beats': 3, 'harmonic': 2}]} }}
        with runtime.mail.connection() as conn:
            conn.execute('INSERT INTO kernel_transitions VALUES (?,?,?,?,?)',
                         (receipt, subject.session, 'private_study_advanced', encode(event), time.time() - 1))
        quote = '刚才在想什么？'
        live.receive(quote, source)
        runtime._change(source, 'social_ready', social=encode({
            'entities': [{'id': 'self', 'kind': 'person', 'role': 'self', 'name': '接收者'}],
            'needs': [{'subject': 'self', 'predicate': 'current_thought', 'mode': 'answer', 'quote': quote, 'unit': 0}],
            'coverage': [{'kind': 'question', 'unit': 0}],
        }))
        with patch.object(subject.k.native_dialogue, '_wording', side_effect=AssertionError('wording invoked')):
            for _ in range(10):
                runtime.tick()
                events = live.snapshot('SVO')['events']
                if events:
                    break
        answer, = events
        self.assertEqual(answer['text'], '')
        payload = answer['intent_output']
        self.assertEqual(payload['predicate'], 'current_thought')
        self.assertIn(receipt, payload['sources'])
        self.assertTrue(any(item.get('result') == event['operation_trace']['result']
                            for item in payload['observations']))
        self.assertNotIn(event['text'], encode(payload))

    def test_grounded_intent_contains_role_based_proof(self):
        _, runtime, live = self.open_runtime(intent_only=True)
        premise, question = str(uuid4()), str(uuid4())
        for source, fragment in ((premise, MATERIAL), (question, QUESTION)):
            live.receive(fragment, source)
            for _ in range(12):
                runtime.language_step()
                runtime.tick()
                state = live.snapshot('SVO')
                if next(row for row in state['turns'] if row['id'] == source)['status'] == 'done':
                    break
        grounded = [e for e in state['events'] if e['metadata']['expression_origin'] == 'kernel_grounded_inference']
        self.assertTrue(grounded)
        event = grounded[-1]
        self.assertEqual(event['text'], '')
        data = event['intent_output']
        self.assertIn(premise, data['sources'])
        self.assertTrue(data['proof_relations'])
        self.assertTrue(any(atom.get('roles') for atom in data['relations'].values()))

    def test_supervision_reads_resident_numbers_without_advancing_cognition(self):
        subject, runtime, live = self.open_runtime()
        load_persona(subject.k, subject.session)
        now = time.time()
        with runtime.mail.connection() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS subject_drive_state (session TEXT PRIMARY KEY, state_json TEXT)')
            conn.execute('INSERT OR REPLACE INTO subject_drive_state VALUES (?,?)',
                         (subject.session, encode({'drives': {'eros_curiosity': .7},
                          'base_drives': {'eros_curiosity': .4}, 'last_update_ts': now, 'total_tension': .3})))
            conn.execute("""INSERT OR REPLACE INTO affect_state_records
                         (id,valence,arousal,social_caution,last_updated_at) VALUES (1,.6,.7,.4,?)""", (now,))
        revision = live.revision()
        with WorkbenchServer(0, live) as server:
            reader = Thread(target=server.serve_forever, daemon=True)
            reader.start()
            try:
                code, result = self.http(server.server_port, path='/api/supervision')
            finally:
                server.shutdown()
                reader.join()
        self.assertEqual(code, 200)
        self.assertEqual(result['drives']['eros_curiosity'], .7)
        self.assertEqual(result['drive_updated_at'], now)
        self.assertAlmostEqual(result['affect']['valence'], .6, places=3)
        self.assertIn({'label': '刺耳', 'value': -.24, 'kind': 'baseline'}, result['preferences'])
        self.assertEqual(live.revision(), revision)
        with runtime.mail.connection() as conn:
            self.assertEqual(conn.execute('SELECT valence,last_updated_at FROM affect_state_records WHERE id=1')
                             .fetchone()[:], (.6, now))

    def test_retry_reads_only_the_prior_scoped_published_judgment(self):
        from psyche.conversation_kernel import SPEAKER, WORLD
        from psyche.experienced_reasons import judgment_basis, judgment_target
        from psyche.grounded_reasoning import ident
        from psyche.information_intake import compile_graph

        material = '你根据什么判断铜环发生振动？'
        packet = dict(nodes=[dict(id=node, kind=kind, quote=quote) for node, kind, quote in (
            ('object', 'object', '铜环'), ('judgment', 'concept', '判断'), ('event', 'concept', '振动'))],
            units=[dict(id='question', act='ask', form='event', mode='plain', polarity='positive',
                        predicate='judgment', roles={'agent':'@addressee'}, links={'content':['claim']},
                        quote=material, ask_for='reason'),
                   dict(id='claim', act='embedded', form='event', mode='plain', polarity='positive',
                        predicate='event', roles={'agent':'object'}, links={}, quote='铜环发生振动')])
        graph = compile_graph(material, packet, 'external', {})
        graph['bindings'] = {'n1':'bound-object', 'n3':'bound-event'}
        head = '+' + ident([WORLD, 'event', 'bound-event', {'agent':'bound-object'}])
        self.assertEqual(judgment_target(graph, material, 'history', SPEAKER, WORLD)['head'], head, graph)
        target = graph['units']['p2']
        target['polarity'] = 'negative'
        self.assertEqual(judgment_target(graph, material, 'history', SPEAKER, WORLD)['head'], '-' + head[1:])
        target['polarity'] = 'positive'
        question = graph['units']['p1']
        question['roles']['agent'] = '@speaker'
        self.assertIsNone(judgment_target(graph, material, 'history', SPEAKER, WORLD))
        question['roles']['agent'] = '@addressee'
        question['links'] = {}
        self.assertIsNone(judgment_target(graph, material, 'history', SPEAKER, WORLD))
        question['links'] = {'content':['p2']}

        def no_model(*_, **__):
            self.fail('a saved, validated judgment question was translated again')
        subject, runtime, _ = self.open_runtime(no_model, no_model)
        load_persona(subject.k, subject.session)
        proof = '先前测量显示铜环位置按周期变化。'
        other = '另一个说话人的材料。'
        source = str(uuid4())
        runtime.mail.receive(material, source)
        with runtime.mail.connection() as conn:
            session = subject.session
            at = time.time()
            conn.execute("UPDATE conversation_mail SET status='social_pending',received=? WHERE source=?", (at,source))
            conn.execute("INSERT INTO calibration_turns(source,material,prepared,raw) VALUES (?,?,?,?)",
                         (source,material,'{}',encode(dict(graph=graph,handled_units=[],speaker=SPEAKER,world=WORLD))))
            conn.execute("""CREATE TABLE IF NOT EXISTS information_intake_v1 (
                session_id TEXT,source_id TEXT,material TEXT,origin TEXT,speaker TEXT,world TEXT,graph_json TEXT)""")
            conn.execute("""INSERT INTO information_intake_v1
                (session_id,source_id,material,origin,speaker,world,graph_json) VALUES (?,?,?,'external',?,?,?)""",
                (session,source,material,SPEAKER,WORLD,encode(graph)))
            for sid, speaker, text in [('premise', SPEAKER, proof), ('other', '他人', other)]:
                conn.execute("""INSERT INTO reasoning_inbox(session,source,world,speaker,origin,received,status,text)
                    VALUES (?,?,?,?,'external',?,'integrated',?)""", (session,sid,WORLD,speaker,at-5,text))
            def publish(mid, at, seq, speaker=SPEAKER, sid='premise', quote=proof, signed_head=head):
                meta = dict(expression_origin='kernel_grounded_inference', head=signed_head,
                            general_scope=[speaker,WORLD], sources=[sid], proof=['w'],
                            proof_witnesses={'w':dict(source_id=sid,quote=quote)})
                conn.execute("""INSERT INTO messages(message_id,session_id,seq,role,content,timestamp,metadata_json)
                    VALUES (?,?,?,'assistant',?,?,?)""", (mid,session,seq,'铜环发生振动。',at,encode(meta)))
            publish('too-late',at+2,1)
            publish('opposite',at-1,2,signed_head='-'+head[1:])
            publish('other-scope',at-1,3,speaker='他人',sid='other',quote=other)
            self.assertEqual(judgment_basis(conn,session,source)['stance'],'unknown')
            publish('published',at-2,4)
        self.assertTrue(runtime.language_step())
        for _ in range(12):
            runtime.tick()
            with runtime.mail.connection() as conn:
                row=conn.execute("SELECT status FROM conversation_mail WHERE source=?", (source,)).fetchone()
            if row['status']=='done':
                break
        self.assertEqual(row['status'],'done')
        with runtime.mail.connection() as conn:
            row = conn.execute("""SELECT content, metadata_json FROM messages WHERE session_id=?
                AND json_extract(metadata_json,'$.source_id')=?""", (session,source)).fetchone()
        self.assertIn(proof,row['content'])
        self.assertEqual(set(json.loads(row['metadata_json'])['evidence_refs']),{'published','premise'})

    def test_named_question_reads_the_native_name_ledger_without_cross_turn_graph_binding(self):
        text = '名字叫 phi 的是谁？'
        def graph(material, catalog, **_):
            self.fail('an explicit, validated name question used the general graph translator')
        def social(material, **_):
            return dict(entities=[dict(id='named',kind='person',name='phi')],
                        needs=[dict(subject='named',predicate='identity',mode='answer',quote=material,unit=0)],
                        coverage=[dict(unit=0,kind='question')])
        subject, runtime, live = self.open_runtime(graph, social)
        load_persona(subject.k, subject.session)
        source = str(uuid4())
        live.receive(text,source)
        for _ in range(12):
            runtime.language_step()
            runtime.tick()
            with runtime.mail.connection() as conn:
                status, raw = conn.execute('SELECT status,packet FROM conversation_mail WHERE source=?',(source,)).fetchone()
            if status == 'done':
                break
        self.assertEqual(status,'done')
        saved = json.loads(raw)
        self.assertEqual(saved['input_mode'],'native_name_query')
        self.assertEqual(saved['input_model_calls'],1)
        response, = [e for e in live.snapshot('SVO')['events'] if e['source_id'] == source]
        self.assertIn('phi是我', response['text'])
        self.assertTrue({'phi_foundation_v1:name','phi_foundation_v1:identity'}.issubset(
            response['metadata']['evidence_refs']))
        self.assertIsNone(runtime._known_name_question('名字叫别人的是谁？'))
        self.assertIsNone(runtime._known_name_question('名字叫 phi 的是谁？他看见了什么？'))
        with runtime.mail.connection() as conn:
            self.assertFalse(conn.execute('SELECT 1 FROM reasoning_inbox WHERE source=?',(source,)).fetchone())

    def test_named_predicate_runs_through_resident_rule_after_restart_and_tracks_correction(self):
        self.check_named_predicate(correction_kind='name')

    def test_named_negative_premise_challenges_same_speaker_formal_proof(self):
        self.check_named_predicate(correction_kind='signed_premise')

    def test_named_generic_operation_does_not_align_ambiguous_actor_roles(self):
        self.check_named_predicate(correction_kind='generic_operation')

    def check_named_predicate(self, correction_kind):
        from psyche.conversation_kernel import SPEAKER, WORLD
        from psyche.grounded_reasoning import reference_catalog
        from psyche.information_intake import read_information
        from psyche.experienced_reasons import expression_reason
        from psyche.kernel_proposition_query import PropositionQuery
        from psyche.quiet_memory import review_recalled_premise
        from types import SimpleNamespace

        operation = '移动' if correction_kind=='generic_operation' else '看见'
        rule = f'如果小岚{operation}贝壳，就停步。'
        naming = f'本次谈话中，把{operation}称作目遇。'
        correction = '本次谈话中，并不把看见称作目遇。' if correction_kind=='name' else '小岚没有目遇贝壳。'
        premise = '小岚目遇贝壳。' if correction_kind!='signed_premise' else f'小岚{operation}贝壳。'

        def graph(material, catalog, **_):
            if material.startswith('为什么'):
                stop = next(ref for ref,term in catalog.items() if term['label']=='停步')
                return dict(nodes=[dict(id='stop',kind='concept',quote='停步',ref=stop)],
                            units=[dict(id='why',act='ask',form='event',predicate='stop',roles={},links={},
                                        quote=material,mode='plain',polarity='positive',ask_for='reason')])
            if material==rule:
                labels = {'if':('concept','如果'),'a':('person','小岚'),'see':('concept',operation),
                          'b':('object','贝壳'),'stop':('concept','停步')}
                clauses = [('r','tell','regularity','if',{}, {'condition':['p'],'consequence':['h']},material),
                           ('p','embedded','event','see',{'experiencer':'a','patient':'b'}, {},f'小岚{operation}贝壳'),
                           ('h','embedded','event','stop',{}, {},'停步')]
            elif '称作' in material:
                alias = '目遇' if '目遇' in material else '目识'
                labels = {'see':('concept',operation),'v':('concept','称作'),'alias':('concept',alias)}
                clauses = [('n','tell','definition','v',{'patient':'see','value':'alias'}, {},material)]
            else:
                actor = '小岚' if '小岚' in material else '小赵'
                alias = next(label for label in ('目遇','目识',operation) if label in material)
                labels = {'a':('person',actor),'see':('concept',alias),'b':('object','贝壳')}
                actor_role = 'recipient' if '收到' in material else 'experiencer' if alias==operation else 'agent'
                roles = {actor_role:'a','patient':'b'}
                if '主持' in material:
                    labels['other'] = ('person','小周')
                    roles['experiencer'] = 'other'
                clauses = [('p','tell','event','see',roles,{},material)]
            nodes = []
            for ref,(kind,label) in labels.items():
                previous = [term_id for term_id,term in catalog.items() if term['label']==label and term['kind']==kind]
                node = dict(id=ref,kind=kind,quote=label)
                if len(previous)==1:
                    node['ref'] = previous[0]
                nodes.append(node)
            return dict(nodes=nodes,units=[dict(id=uid,act=act,form=form,mode='possible' if '可能' in material else 'plain',
                polarity='negative' if '并不' in material or '没有' in material else 'positive',
                predicate=predicate,roles=roles,links=links,quote=quote)
                for uid,act,form,predicate,roles,links,quote in clauses])

        def social(material, **_):
            if '称作目遇' in material:
                self.fail('Verified operator declaration should be handled by the formal intake.')
            return dict(entities=[],needs=[],assertions=[],relations=[],coverage=[dict(unit=0,kind='statement')])

        subject,runtime,live = self.open_runtime(graph,social)

        def receive(text):
            source = str(uuid4())
            live.receive(text,source)
            for _ in range(30):
                runtime.language_step()
                runtime.tick()
                with runtime.mail.connection() as conn:
                    status,error = conn.execute('SELECT status,error FROM conversation_mail WHERE source=?',(source,)).fetchone()
                if status=='done':
                    return source
                if status=='error':
                    break
            self.fail(f'{text}: {status} {error}')

        rule_id = receive(rule)
        receive('小岚目识贝壳。')
        receive(f'本次谈话中，把{operation}称作目识。')
        naming_id = receive(naming)
        receive('小岚可能目遇贝壳。')
        receive('小赵目遇贝壳。')
        receive('小岚收到目遇贝壳的报告。')
        receive('小岚主持，小周目遇贝壳。')
        self.assertFalse(subject.messages())

        foreign = str(uuid4())
        cycle = runtime.core.cycle
        foreign_text, foreign_speaker = '小岚目遇贝壳。', '另一个发话者'
        foreign_catalog = reference_catalog(cycle.state(subject.session),WORLD,time.time())
        adapter = SimpleNamespace(orch=subject.orch,_request=lambda *_:dict(status='interpreted',
            proposal=graph(foreign_text,foreign_catalog),call_id=foreign))
        read_information(adapter,subject.session,foreign,foreign_text,'external',foreign_speaker,WORLD,
                         catalog=foreign_catalog)
        cycle.admit(subject.session,foreign,foreign_text,'external',foreign_speaker,WORLD)
        for _ in range(8):
            cycle.step()
        self.assertFalse(subject.messages())
        subject.close()
        subject,runtime,live = self.open_runtime(graph,social)
        load_persona(subject.k, subject.session)
        premise_id = receive(premise)
        if correction_kind=='generic_operation':
            state = runtime.core.cycle.state(subject.session)
            _, scopes = runtime.core.cycle.operator_context(subject.session,state,time.time())
            operation_mapping, = scopes[(SPEAKER,WORLD)][0].values()
            self.assertNotIn('established_actor_role',operation_mapping[1])
            self.assertFalse(subject.messages())
            return
        supported, = runtime.core.cycle.state(subject.session)['expressions'].values()
        self.assertTrue(supported['inferred'])
        self.assertEqual(set(supported.get('factual_sources',supported['sources'])),{rule_id,premise_id})
        if correction_kind=='name':
            self.assertEqual(supported['operator_sources'][0]['source_id'],naming_id)
            self.assertEqual((supported['operator_sources'][0]['speaker'],supported['operator_sources'][0]['world']),
                             (SPEAKER,WORLD))
            self.assertEqual(supported['operator_sources'][0]['aligned_actor_role'],
                             {'from':'agent','to':'experiencer'})
        with runtime.mail.connection() as conn:
            receipt, = conn.execute("""SELECT detail_json FROM kernel_transitions
                WHERE session_id=? AND kind='grounded_inference_considered'""",(subject.session,)).fetchone()
        inputs = json.loads(receipt)['operation_trace']['inputs']
        grounding = {rule_id,premise_id,naming_id} if correction_kind=='name' else {rule_id,premise_id}
        self.assertEqual({x['source_id'] for x in inputs},grounding)
        self.assertNotIn(foreign,supported['sources'])
        if correction_kind=='name':
            self.assertEqual(next(x['quote'] for x in inputs if x['kind']=='predicate_designation'),naming)
            with runtime.mail.connection() as conn:
                reason, reason_refs, metadata = expression_reason(conn,subject.session,
                    dict(predicate='expression_reason',quote='为什么作这个推断？'),time.time())
            self.assertNotIn(naming,reason)
            self.assertNotIn(naming_id,reason_refs)
            self.assertNotIn('proof',metadata)
            why = '为什么停步？'
            why_id = receive(why)
            answer = PropositionQuery(subject.k,subject.session,subject.k.state(subject.session),
                        dict(predicate='reason_for_event',source_id=why_id,quote=why,subject='self')).answer()
            self.assertEqual(answer['stance'],'supported')
            self.assertEqual({item['source_id'] for item in answer['evidence']},{rule_id,naming_id,premise_id})
        memories = runtime.core.cycle.state(subject.session)['memories']
        # The stored statement is still under the originally used predicate.
        st = runtime.core.cycle.state(subject.session)
        mid, latest_premise = next((ref,memory) for ref,memory in memories.items() if premise_id in memory['sources'])
        if correction_kind=='name':
            self.assertEqual(st['atoms'][latest_premise['head']]['predicate'],supported['operator_sources'][0]['alias'])
        focus = dict(quote=premise,quote_source=premise_id,sources=[premise_id])
        at = time.time()
        reviewed = review_recalled_premise(st,focus,[],at,
            operator_context=runtime.core.cycle.operator_context(subject.session,st,at))
        self.assertEqual(reviewed['status'],'supported')
        self.assertEqual(set(reviewed['sources']),grounding)
        correction_id = receive(correction)
        revised = runtime.core.cycle.state(subject.session)
        withdrawal = revised['expressions']['revision:'+supported['head']]
        self.assertEqual(withdrawal['revision_reason'],
                         'operator_scope_changed' if correction_kind=='name' else 'operator_premise_conflict')
        self.assertIn(correction_id,withdrawal['sources'])
        self.assertIn(naming_id,withdrawal['sources'])
        self.assertEqual(revised['expressions'][supported['head']],supported)
        if correction_kind=='name':
            self.assertEqual(revised['memories'],memories)
        else:
            at = time.time()
            reviewed = review_recalled_premise(revised,focus,[reviewed],at,
                operator_context=runtime.core.cycle.operator_context(subject.session,revised,at))
            self.assertEqual(reviewed['status'],'conflict')
            self.assertIn(naming_id,reviewed['sources'])
        self.assertEqual(revised['memories'][mid]['head'],latest_premise['head'])

    def test_later_topic_question_recalls_the_occurred_inference_with_its_original_sources(self):
        from tests.test_grounded_reasoning import packet

        def social(material, **_):
            recall = {'view':'internal_history','terms':['B'],'activity':'inference'}
            if '昨天' in material:
                recall['days_ago'] = 1
            return {'entities':[{'id':'self','kind':'person','role':'self','name':'接收者'}],
                    'needs':[{'subject':'self','predicate':'memory','mode':'answer','unit':0,'quote':material,
                              'recall':recall}],
                    'coverage':[{'kind':'question','unit':0}]}

        def graph(material, catalog, **_):
            if '推断' in material:
                nodes = [dict(id='verb',kind='concept',quote='推断'),dict(id='topic',kind='concept',quote='B')]
                for node in nodes:
                    ref = next((ref for ref, term in catalog.items() if term['label']==node['quote']),None)
                    if ref:
                        node['ref'] = ref
                return {'nodes':nodes,
                        'units':[dict(id='ask',act='ask',form='event',mode='plain',polarity='open',
                                      quote=material,predicate='verb',roles={'patient':'topic'},links={})]}
            return packet(material,catalog)

        subject,runtime,live = self.open_runtime(graph, social)

        def receive(material):
            source = str(uuid4())
            live.receive(material,source)
            for _ in range(20):
                runtime.language_step()
                runtime.tick()
                with runtime.mail.connection() as c:
                    status,error = c.execute('SELECT status,error FROM conversation_mail WHERE source=?',(source,)).fetchone()
                if status=='done':
                    break
            else:
                self.fail(f'{material}: {status} {error}')
            return source

        rule = receive('A>B')
        premise = receive('A')
        with runtime.mail.connection() as c:
            inference, at = c.execute("""SELECT id,created_at FROM kernel_transitions
                WHERE session_id=? AND kind='grounded_inference_considered'""",(subject.session,)).fetchone()
        original_memories = runtime.core.cycle.state(subject.session)['memories']
        first = receive('你先前围绕B推断过什么？')
        subject.close()
        subject,runtime,live = self.open_runtime(graph,social)
        second = receive('你刚才围绕B推断过什么？')
        yesterday = receive('你昨天围绕B推断过什么？')
        for source in (first,second):
            reply, = [row for row in live.snapshot('SVO')['events'] if row['source_id']==source]
            self.assertIn('我当时检查过这个推断',reply['text'])
            need, = [n for n in subject.k.state(subject.session)['needs'] if n['source_id']==source]
            evidence, = need['expression_frame']['evidence']
            self.assertEqual(evidence['source_id'],inference)
            self.assertEqual(evidence['experienced_at'],at)
            self.assertEqual(set(evidence['evidence_refs']),{inference,premise,rule})
            self.assertEqual(evidence['activity_origin'],'internal_inference')
            alternate = {**need, 'recall':{**need['recall'], 'activity':'hypothesis'}}
            self.assertEqual(subject.k.recall.evidence(alternate), [])
        outside, = [n for n in subject.k.state(subject.session)['needs'] if n['source_id']==yesterday]
        self.assertEqual(outside['expression_frame']['stance'],'unknown')
        self.assertEqual(runtime.core.cycle.state(subject.session)['memories'],original_memories)
        with runtime.mail.connection() as c:
            inferred, = c.execute("""SELECT count(*) FROM kernel_transitions
                WHERE session_id=? AND kind='grounded_inference_considered'""",(subject.session,)).fetchone()
        self.assertEqual(inferred,1)
        # Changing which old episode a retrieval policy ranks first does
        # not turn an answered, time-bounded question into a standing request.
        latest = receive('你刚才围绕B推断过什么？')
        state = subject.k.state(subject.session)
        need = next(n for n in state['needs'] if n['source_id'] == latest)
        need['answered_basis_signature'] = 'prior-reader-version'
        need['answered_signature'] = 'prior-reader-version'
        subject.k.save(subject.session,state,'test_old_reader',{})
        subject.k.meaning.reconcile(subject.session)
        state = subject.k.state(subject.session)
        need = next(n for n in state['needs'] if n['source_id'] == latest)
        self.assertEqual(need['status'], 'satisfied')
        # Also recover a decision that an earlier build had already queued.
        need.update(autonomous_revision=True,status='open')
        self.assertEqual(subject.k.native_dialogue._express(subject.session,state,need,None)['action'],
                         'retain_native_revision')
        self.assertEqual(sum(e['source_id']==latest for e in live.snapshot('SVO')['events']),1)

    def test_admitted_question_with_no_reasoning_answer_reaches_self_observation(self):
        text = '你想到了什么'
        def graph(material, *_, **options):
            return {'nodes':[{'id':'n1','kind':'concept','quote':'想到'},
                             {'id':'n2','kind':'person','quote':'你'},
                             {'id':'n3','kind':'concept','quote':'什么'}],
                    'units':[{'id':'p1','act':'ask','form':'event','mode':'plain','polarity':'positive',
                              'predicate':'n1','quote':material,'roles':{'agent':'n2','patient':'n3'},'links':{}}]}
        def social(material, **_):
            return {'entities':[{'id':'self','kind':'person','role':'self','name':'接收者'}],
                    'needs':[{'subject':'self','predicate':'current_thought','mode':'answer','unit':0,'quote':material}],
                    'coverage':[{'kind':'question','unit':0}]}
        subject,runtime,live=self.open_runtime(graph,social)
        with runtime.mail.connection() as c:
            c.execute('INSERT INTO kernel_transitions VALUES (?,?,?,?,?)',('remembered',subject.session,
                      'quiet_memory_shifted',json.dumps({'text':'想起读过的材料','focus':{'sources':['reading']}}),time.time()-5))
        source=str(uuid4())
        live.receive(text,source)
        for _ in range(12):
            runtime.language_step()
            runtime.tick()
            with runtime.mail.connection() as c:
                if c.execute('SELECT status FROM conversation_mail WHERE source=?',(source,)).fetchone()[0]=='done':
                    break
        turn=live.snapshot('SVO')['turns'][-1]
        self.assertEqual(turn['status'],'done',turn.get('error'))
        self.assertIn('p1',turn['raw']['handled_units'])
        reply,=[row for row in live.snapshot('SVO')['events'] if row['source_id']==source]
        self.assertIn('想起读过的材料',reply['text'])

    def test_activity_history_pages_only_saved_events_from_current_session(self):
        subject, runtime, live = self.open_runtime()
        with runtime.mail.connection() as c:
            for i in range(17):
                detail = {'text': '想起读过的材料', 'focus': {'sources': ['original-reading']}}
                c.execute('INSERT INTO kernel_transitions(id,session_id,kind,detail_json,created_at) VALUES(?,?,?,?,?)',
                    (str(i), subject.session, 'quiet_memory_shifted', json.dumps(detail), i))
            c.execute('INSERT INTO kernel_transitions(id,session_id,kind,detail_json,created_at) VALUES(?,?,?,?,?)',
                ('other-turn', 'other-session', 'quiet_memory_shifted', '{}', 17))
        page = live.activity_history()
        self.assertEqual(len(page['entries']), 15)
        self.assertEqual(page['entries'][0]['sources'], ['original-reading'])
        older = live.activity_history(page['before'])
        self.assertEqual([r['id'] for r in older['entries']], ['1', '0'])
        self.assertIsNone(older['before'])

    def test_http_followup_binds_to_antecedent_and_preserves_both_original_quotes(self):
        source, question = (str(uuid4()) for _ in range(2))
        followup = '刚提的那样东西，陆绘制了吗？'
        sent = []

        def provider(prompt, material, *, length_retry):
            self.assertEqual(length_retry[1]["fragment"], material["fragment"])
            sent.append(material)
            if material['fragment'] == MATERIAL:
                return relation(MATERIAL, {})
            catalog = material['catalog']
            target, = [ref for ref, term in catalog.items() if term['label'] == '地图']
            self.assertIn('那样东西', material['fragment'])
            self.assertEqual(catalog[target]['antecedent']['quote'], '地图')
            packet = relation(QUESTION, catalog)
            packet['units'][0]['quote'] = followup
            packet['nodes'][-1].update(quote='那样东西', ref=target,
                                       antecedent=catalog[target]['antecedent'])
            return packet

        _, runtime, live = self.open_runtime(calibration_input.translate)
        port = self.start_server(live)
        with patch.object(calibration_input, 'request_input_packet', side_effect=provider):
            worker = self.start_runtime(runtime)
            self.assertEqual(self.post(port, MATERIAL, source)[0], 202)
            self.assertEqual(self.post(port, followup, question)[0], 202)
            ready = self.await_turns(live, {source:'done', question:'done'})
            self.stop_runtime(runtime, worker)

        self.assertEqual(sent[0], {'fragment': MATERIAL})
        result = ready['turns'][-1]['raw']
        expected = {'source':source, 'span':[MATERIAL.index('地图'), MATERIAL.index('地图')+2], 'quote':'地图'}
        self.assertEqual(result['graph']['antecedents'], {'n3':expected})
        left, right = result['graph']['spans']['n3']
        self.assertEqual(followup[left:right], '那样东西')
        expression, = result['selected_expressions']
        self.assertEqual(expression['sources'], [source])

    def test_http_ambiguous_followup_asks_without_losing_unrelated_question(self):
        self.check_ambiguous_http_followup(recover=False)

    def test_http_repeated_bad_anchor_recovers_to_visible_clarification(self):
        self.check_ambiguous_http_followup(recover=True)

    def check_ambiguous_http_followup(self, recover):
        first, second, question = (str(uuid4()) for _ in range(3))
        mention = '它' if recover else '那个'
        verb = '熄灭' if recover else '亮'
        clause = mention + verb + '了吗？'
        line = clause + '你叫什么？'
        calls = []
        error = ('cross-source reference needs its supplied antecedent' if recover
                 else 'ambiguous bare intake reference')

        def provider(prompt, material, *, length_retry):
            self.assertEqual(length_retry[1]["fragment"], material["fragment"])
            text = material['fragment']
            if text != line:
                noun = text[:2]
                packet = observation(noun)
                packet['units'][0]['quote'] = text
                packet['nodes'][1]['quote'] = verb+'了' if recover else verb
                if material.get('catalog'):
                    packet['nodes'][1]['identity'] = 'new'
                return packet
            catalog = material['catalog']
            feedback = material.get('contract_error')
            if feedback:
                self.assertEqual(feedback, error)
            if recover:
                selected = next(ref for ref,term in catalog.items() if term['label']=='纸灯')
                predicate = next(ref for ref,term in catalog.items() if term['label']==verb+'了')
                packet = observation(mention, ref=selected)
                packet['nodes'][1].update(ref=predicate)
            elif feedback:
                packet = observation(mention, unresolved=True)
            else:
                selected = next(ref for ref,term in catalog.items() if term['label']=='纸灯')
                packet = observation(mention, ref=selected, antecedent=catalog[selected]['antecedent'])
            packet['nodes'][1]['quote'] = verb
            if not recover:
                packet['nodes'][1]['identity'] = 'unresolved'
            packet['units'][0].update(act='ask', polarity='open', quote=clause)
            packet['nodes'].append(dict(id='name', kind='concept', quote='叫什么'))
            packet['units'].append({**packet['units'][0], 'id':'name_question', 'quote':'你叫什么？',
                                    'predicate':'name', 'roles':{'experiencer':'@addressee'}})
            return packet

        def social(text, **_):
            calls.append(text)
            self.assertEqual(text, '你叫什么？')
            return {'entities':[{'id':'self','kind':'person','role':'self','name':'接收者'}],
                    'needs':[{'subject':'self','predicate':'name','mode':'answer','unit':0,'quote':text}],
                    'coverage':[{'kind':'question','unit':0}]}

        subject, runtime, live = self.open_runtime(calibration_input.translate, social)
        load_persona(subject.k, subject.session)
        port = self.start_server(live)
        with patch.object(calibration_input, 'request_input_packet', side_effect=provider):
            worker = self.start_runtime(runtime)
            for source, text in ((first,'铜灯'+verb+'了'),(second,'纸灯'+verb+'了'),(question,line)):
                self.assertEqual(self.post(port, text, source)[0], 202)
            ready = self.await_turns(live, dict.fromkeys((first,second,question), 'done'))
            self.stop_runtime(runtime, worker)

        self.assertEqual(calls, ['你叫什么？'])
        turn = ready['turns'][-1]['raw']
        self.assertEqual(turn['graph']['reference_questions'], {'p1':mention})
        self.assertEqual(turn['input_validation_errors'], [{'attempt':n, 'error':error}
                         for n in ((1,2) if recover else (1,))])
        if recover:
            self.assertEqual(turn['input_mode'], 'live_llm_reference_recovery')
            self.assertEqual([repair['quote'] for repair in turn['reference_repairs']], ['它','熄灭'])
        replies = [event for event in ready['events'] if event['source_id'] == question]
        labels = turn['graph']['reference_options']['p1']
        self.assertCountEqual(labels, ['铜灯', '纸灯'])
        self.assertEqual({event['text'] for event in replies},
                         {f'你说的“{mention}”是指{labels[0]}，还是{labels[1]}？', '我叫phi。'})
        clarify, = [event for event in replies if event['metadata']['intent'] == 'clarify_request']
        self.assertEqual(clarify['metadata']['attribute'], 'reference_clarification')
        self.assertEqual(clarify['metadata']['source_id'], question)

    def setUp(self):
        temp = TemporaryDirectory(prefix='resident-conversation-test-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def open_runtime(self, translator=relation, social=unexpected_social, *, intent_only=False):
        subject = Subject(self.root / 'instance')
        self.addCleanup(subject.close)
        monitor = KernelFunctionMonitor(self.root / 'function-monitor.sqlite')
        runtime = ConversationRuntime(subject.k, subject.session, translator, social, monitor, intent_only=intent_only)
        with runtime.mail.connection() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS conversation_service
                         (id INTEGER PRIMARY KEY, session TEXT, pid INTEGER, heartbeat REAL)""")
            c.execute("INSERT OR REPLACE INTO conversation_service VALUES (1, ?, ?, ?)",
                      (subject.session, os.getpid(), time.time()))
        return subject, runtime, LiveConversation(self.root)

    def start_runtime(self, runtime):
        thread = Thread(target=runtime.run, daemon=True)
        thread.start()
        self.addCleanup(self.stop_runtime, runtime, thread)
        return thread

    def test_contact_pause_counts_receipt_seconds_across_restart(self):
        from psyche.subject_cycle import in_cycle

        subject, runtime, _ = self.open_runtime()
        start = time.time()
        source = str(uuid4())
        with patch('psyche.conversation_runtime.time.time', return_value=start):
            runtime.mail.receive('我先离开一下。', source)
        with runtime.mail.connection() as conn:
            conn.execute("UPDATE conversation_mail SET status='done' WHERE source=?", (source,))
            conn.execute('UPDATE conversation_time_cursor SET seq=1 WHERE session=?', (subject.session,))

        def can_review(host, cycle, at, monotonic):
            with in_cycle(cycle), patch('psyche.conversation_runtime.time.time', return_value=at), \
                    patch('psyche.conversation_runtime.time.monotonic', return_value=monotonic), \
                    patch.object(subject.k.native_dialogue, 'step', return_value=None) as step, \
                    patch.object(host.core.cycle, 'step', return_value=None):
                host.tick()
            return step.call_args.kwargs['allow_initiative']

        self.assertFalse(can_review(runtime, 1_000_000, start + 2, 100))
        restarted = ConversationRuntime(subject.k, subject.session, relation, unexpected_social)
        self.assertTrue(can_review(restarted, 1_000_001, start + 61, 0))
        self.assertFalse(can_review(restarted, 2_000_000, start + 62, 1))

    def test_example_after_learning_prompt_survives_failed_translation(self):
        def offline(*args, **kwargs):
            raise ValueError('offline')
        subject, runtime, live = self.open_runtime(offline)
        source, reply = str(uuid4()), str(uuid4())
        line = '你要学会倾听'
        live.receive(line, source)
        native = subject.k.native_dialogue
        native.admit(subject.session, source, line, proposal={
            'entities':[{'id':'self','kind':'person','name':'phi','role':'self'}],
            'needs':[{'subject':'self','predicate':'learning_goal','mode':'answer','unit':0,'quote':line,'expected':'学会倾听'}],
            'coverage':[{'kind':'request','unit':0}]})
        runtime.tick()
        runtime.tick()
        self.assertEqual(live.snapshot('SVO')['events'][-1]['metadata']['intent'], 'acknowledge_learning_goal')
        example = '比如她还没讲完，就再听一会儿。'
        live.receive(example, reply)
        runtime.tick()
        runtime.language_step()
        runtime.language_step()
        self.assertEqual(live.snapshot('SVO')['turns'][-1]['status'], 'error')
        goal, = [n['learning_goal'] for n in subject.k.state(subject.session)['needs'] if n.get('learning_goal')]
        self.assertEqual(goal['example'], {'source_id':reply, 'quote':example})

    def test_name_correction_uses_the_visible_reply_and_native_identity_without_translation(self):
        def offline(*args, **kwargs):
            raise AssertionError('unexpected graph translation')
        subject, runtime, live = self.open_runtime(offline)
        load_persona(subject.k, subject.session)
        question_id, correction_id = str(uuid4()), str(uuid4())
        question, correction = '你叫什么名字\n', '我问的不是名字\n'
        live.receive(question, question_id)
        subject.k.native_dialogue.admit(subject.session, question_id, question,
            message_id=question_id, speaker_id='校准台输入者', proposal={
                'entities': [{'id': 'self', 'kind': 'person', 'name': '接收者', 'role': 'self'}],
                'needs': [{'subject': 'self', 'predicate': 'name', 'mode': 'answer',
                           'quote': question.strip(), 'unit': 0}],
                'coverage': [{'kind': 'question', 'unit': 0}],
            })
        for _ in range(3):
            runtime.tick()
        first_reply, = live.snapshot('SVO')['events']
        self.assertEqual(first_reply['text'], '我叫phi。')
        runtime._change(question_id, 'done')

        live.receive(correction, correction_id)
        self.assertTrue(runtime.language_step())
        runtime = ConversationRuntime(subject.k, subject.session, offline, unexpected_social)
        for _ in range(8):
            runtime.tick()
        snapshot = live.snapshot('SVO')
        _, second_reply = snapshot['events']
        turn = snapshot['turns'][-1]
        self.assertEqual((turn['text'], turn['status']), (correction, 'done'))
        self.assertEqual((turn['input_mode'], turn['raw']['input_model_calls']), ('local_identity_correction', 0))
        self.assertEqual(second_reply['source_id'], correction_id)
        self.assertEqual(second_reply['text'], '刚才我只回答了称呼。我是一个正在努力向人类学习的少女心智体。')
        meta = second_reply['metadata']
        self.assertIn(question_id, meta['evidence_refs'])
        self.assertIn(first_reply['id'], meta['evidence_refs'])
        self.assertEqual(meta['identity_context']['reply_message'], first_reply['id'])
        identity = subject.k.state(subject.session)['native_foundation']['identity']
        self.assertIn(identity['source_id'], meta['evidence_refs'])

    def test_name_correction_without_an_adjacent_visible_name_reply_uses_normal_input(self):
        subject, runtime, live = self.open_runtime(relation)
        correction_id = str(uuid4())
        live.receive('我问的不是名字\n', correction_id)
        self.assertIsNone(subject.k.native_dialogue.identity_correction(
            subject.session, correction_id, '我问的不是名字\n', '校准台输入者'))

    def test_quiet_scheduler_wakes_on_new_input_and_tracks_a_short_wait(self):
        subject, runtime, live = self.open_runtime()
        for _ in range(6):
            runtime.tick()
        self.assertGreaterEqual(runtime.idle_delay,4.)
        source = str(uuid4())
        live.receive('我十秒后回来。',source)
        runtime.tick()
        wait = subject.k.state(subject.session)['dialogue_time']['wait']
        self.assertEqual(wait['interval'],10)
        self.assertLessEqual(runtime.idle_delay,1.)
        runtime.wake.clear()
        runtime.language_step()
        self.assertTrue(runtime.wake.is_set())

    def test_wait_tracks_mail_receipts_across_restart_before_translation(self):
        subject, runtime, live = self.open_runtime()
        start, reply = str(uuid4()), str(uuid4())
        origin = time.time()
        with patch('time.time', return_value=origin):
            live.receive('我一分钟后回来。', start)
            runtime.tick()
        with patch('time.time', return_value=origin + 61):
            runtime.tick()
        with patch('time.time', return_value=origin + 120):
            runtime.tick()
            runtime.tick()
        state = subject.k.state(subject.session)
        self.assertEqual(state['dialogue_time']['wait']['phase'], 'anxious')
        with runtime.mail.connection() as c:
            changes = c.execute("SELECT count(*) FROM kernel_transitions WHERE kind='waiting_affect_changed'").fetchone()[0]
            self.assertEqual(changes, 2)
        self.assertEqual(live.snapshot('SVO')['events'], [])
        subject.close()
        subject, runtime, live = self.open_runtime()
        with patch('time.time', return_value=origin + 130):
            live.receive('回来啦。', reply)
            live.receive('回来啦。', reply)
        with patch('time.time', return_value=origin + 250):
            runtime.tick()
        ended = subject.k.state(subject.session)['dialogue_time']['last_wait']
        self.assertEqual((ended['elapsed'], ended['receipt'], ended['phase']), (130, reply, 'anxious'))
        self.assertNotIn('wait', subject.k.state(subject.session)['dialogue_time'])
        self.assertEqual(live.snapshot('SVO')['turns'][-1]['status'], 'queued')

    def test_loaded_card_can_open_a_topic_in_a_quiet_local_dialogue(self):
        subject, runtime, live = self.open_runtime()
        load_persona(subject.k, subject.session)
        state = subject.k.state(subject.session)
        self.assertEqual(state['entities'][state['self_id']]['name'], 'phi')
        own_interests = [r for r in subject.k.social.active(state, 'interested_in')
                         if r['subject'] == state['self_id']]
        self.assertTrue(own_interests)
        load_persona(subject.k, subject.session)
        self.assertEqual(subject.k.state(subject.session)['version'], state['version'])
        with patch('psyche.conversation_runtime.CONVERSATION_PAUSE', 0):
            runtime.tick()
            self.assertFalse(live.snapshot('SVO')['events'])
            runtime.mail.receive(MATERIAL, str(uuid4()))
            runtime.tick()
            self.assertFalse(live.snapshot('SVO')['events'])
            runtime.language_step()
            runtime.tick()
        # The normal conversational pause still applies after a real input.
        runtime.tick()
        self.assertFalse(live.snapshot('SVO')['events'])
        with patch('psyche.conversation_runtime.CONVERSATION_PAUSE', 0):
            runtime.next_contact_check = 0
            for _ in range(8):
                runtime.tick()
        result = live.snapshot('SVO')
        self.assertEqual(len(result['turns']), 1)
        event, = result['events']
        self.assertEqual(event['metadata']['intent'], 'initiate_contact')
        self.assertIsNone(event['metadata']['input_message_id'])
        self.assertIn('人类世界', event['text'])

    def stop_runtime(self, runtime, thread):
        runtime.stop.set()
        runtime.wake.set()
        thread.join(timeout=30)
        self.assertFalse(thread.is_alive(), 'resident runtime did not stop')

    def start_server(self, live):
        server = WorkbenchServer(0, live)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 10)
        self.addCleanup(server.shutdown)
        return server.server_port

    def http(self, port, method='GET', path='/api/state', payload=None):
        connection = HTTPConnection('127.0.0.1', port, timeout=8)
        try:
            body = encode(payload).encode('utf-8') if payload is not None else None
            connection.request(method, path, body, {'Content-Type': 'application/json'} if body else {})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def post(self, port, text, source, **kwargs):
        return self.http(port, 'POST', '/api/input', dict(text=text, request_id=source, **kwargs))

    def await_turns(self, live, expected):
        deadline = time.monotonic() + 45
        while True:
            state = live.snapshot('SVO')
            observed = {turn['id']: turn['status'] for turn in state['turns']}
            if all(observed.get(source) == status for source, status in expected.items()):
                return state
            if time.monotonic() >= deadline:
                self.fail(f'Expected {expected}, observed {observed}')
            time.sleep(.08)

    def test_http_receives_during_blocked_translation_and_events_keep_order_and_source(self):
        entered = Event()
        release = Event()
        calls = []

        def translate(text, catalog, *, feedback=None):
            calls.append((text, catalog))
            if text == MATERIAL:
                entered.set()
                if not release.wait(45):
                    raise TimeoutError('test did not release the input adapter')
            return relation(text, catalog, feedback=feedback)

        _, runtime, live = self.open_runtime(translate)
        port = self.start_server(live)
        worker = self.start_runtime(runtime)
        self.addCleanup(release.set)
        sources = [str(uuid4()) for _ in range(4)]
        origin, question, other_origin, other_question = sources
        start_revision = live.revision()
        code, receipt = self.post(port, MATERIAL, origin)
        self.assertEqual((code, receipt['status'], receipt['saved']), (202, 'queued', True))
        self.assertTrue(entered.wait(20), 'translation was not scheduled independently')
        for text, source in zip((QUESTION, OTHER, OTHER_QUESTION), sources[1:]):
            code, queued = self.post(port, text, source)
            self.assertEqual((code, queued['id'], queued['status']), (202, source, 'queued'))
        code, snapshot = self.http(port)
        self.assertEqual(code, 200)
        self.assertEqual([turn['status'] for turn in snapshot['turns']], ['translating', 'queued', 'queued', 'queued'])
        self.assertEqual(snapshot['events'], [])
        self.assertNotEqual(snapshot['revision'], start_revision)
        code, duplicate = self.post(port, MATERIAL, origin)
        self.assertEqual((code, duplicate['created_at']), (202, receipt['created_at']))
        self.assertEqual(self.post(port, OTHER, origin)[0], 409)

        release.set()
        ready = self.await_turns(live, dict.fromkeys(sources, 'done'))
        self.stop_runtime(runtime, worker)
        self.assertEqual([text for text, _ in calls], [MATERIAL, QUESTION, OTHER, OTHER_QUESTION])
        self.assertTrue(calls[1][1])
        self.assertEqual([turn['id'] for turn in ready['turns']], sources)
        self.assertEqual([event['source_id'] for event in ready['events']], [question, other_question])
        self.assertEqual(len({event['id'] for event in ready['events']}), 2)
        self.assertLessEqual(ready['events'][0]['created_at'], ready['events'][1]['created_at'])
        self.assertEqual(ready['turns'][1]['raw']['selected_expressions'][0]['sources'], [origin])
        self.assertEqual(ready['turns'][3]['raw']['selected_expressions'][0]['sources'], [other_origin])
        self.assertEqual(self.post(port, QUESTION, question)[0], 202)
        self.assertEqual(live.snapshot('SVO')['events'], ready['events'])
        self.assertEqual(live.snapshot('SOV')['events'], ready['events'])
        trace = live.monitor.read(0, 500)['events']
        self.assertEqual([event['seq'] for event in trace], sorted({event['seq'] for event in trace}))
        self.assertTrue(any(event['source_id'] == question and event['phase'] == 'return' for event in trace))

    def test_old_calibration_history_is_adopted_with_original_sources(self):
        origin, question = (str(uuid4()) for _ in range(2))
        old = CalibrationSession(self.root, translator=relation)
        try:
            old.submit(MATERIAL, origin)
            answer = old.submit(QUESTION, question)
            message_id = answer['raw']['selected_expressions'][0]['message_id']
        finally:
            old.close()

        calls = []
        _, runtime, live = self.open_runtime(lambda *args, **kwargs: calls.append(args))
        initial = live.snapshot('SVO')
        self.assertEqual([(turn['id'], turn['status']) for turn in initial['turns']],
                         [(origin, 'done'), (question, 'done')])
        self.assertEqual([(event['id'], event['source_id']) for event in initial['events']],
                         [(message_id, question)])
        runtime.mail.initialize(runtime.session)
        self.assertEqual(runtime.mail.receive(QUESTION, question)['status'], 'done')
        self.assertFalse(runtime.language_step())
        self.assertEqual(live.snapshot('SVO'), initial)
        self.assertEqual(calls, [])

    def test_restart_recovers_prepared_input_without_second_translation(self):
        origin, question = (str(uuid4()) for _ in range(2))
        subject, first, _ = self.open_runtime()
        first.mail.receive(MATERIAL, origin)
        self.assertTrue(first.language_step())
        self.assertTrue(first.tick())
        first.mail.receive(QUESTION, question)
        self.assertTrue(first.language_step())
        with first.mail.connection() as c:
            row = c.execute("SELECT packet, status FROM conversation_mail WHERE source=?", (question,)).fetchone()
            self.assertEqual(row['status'], 'graph_ready')
            prepared = json.loads(row['packet'])
            prepared['previous_heads'] = list(first.core.cycle.state(first.session)['expressions'])
            # Recreate the durable boundary after prepare commits and before integrate runs.
            c.execute("INSERT INTO calibration_turns(source,material,prepared) VALUES (?,?,?)",
                      (question, QUESTION, encode(prepared)))
        subject.close()

        calls = []
        _, restored, live = self.open_runtime(lambda *args, **kwargs: calls.append(args))
        restored.tick()
        ready = self.await_turns(live, {origin: 'done', question: 'done'})
        self.assertEqual([event['source_id'] for event in ready['events']], [question])
        self.assertEqual(ready['turns'][1]['raw']['selected_expressions'][0]['sources'], [origin])
        self.assertEqual(live.receive(QUESTION, question)['status'], 'done')
        self.assertFalse(restored.language_step())
        restored.tick()
        self.assertEqual(live.snapshot('SVO')['events'], ready['events'])
        self.assertEqual(calls, [])

    def test_next_mail_waits_for_adoption_of_previous_social_context_after_restart(self):
        from tools.probe_relational_wait import PAUSE, graph, social

        calls = []
        def translate(text, catalog, **kwargs):
            calls.append(text)
            return graph(text, catalog, **kwargs) if text == PAUSE else relation(text, catalog, **kwargs)

        subject, runtime, live = self.open_runtime(translate)
        runtime.translate_social = social
        earlier, later = str(uuid4()), str(uuid4())
        live.receive(PAUSE, earlier)
        live.receive(MATERIAL, later)
        self.assertTrue(runtime.language_step())
        runtime.tick()
        self.assertTrue(runtime.language_step())
        self.assertFalse(runtime.language_step())
        # Recover in the interval between durable native admission and semantic adoption.
        with runtime.mail.connection() as c:
            row = c.execute('SELECT * FROM conversation_mail WHERE source=?', (earlier,)).fetchone()
        self.assertEqual(row['status'], 'social_ready')
        runtime._integrate(row)
        resumed = ConversationRuntime(subject.k, subject.session, translate, social)
        self.assertFalse(resumed.language_step())
        self.assertEqual(calls, [PAUSE])
        resumed.tick()
        self.assertTrue(any(r.get('source_id') == earlier and r.get('value') == 'silence'
                            for r in subject.k.state(subject.session)['relations']))
        self.assertTrue(resumed.language_step())
        self.assertEqual(calls, [PAUSE, MATERIAL])

    def test_failed_translation_requires_explicit_retry_using_same_uuid(self):
        calls = []

        def translate(text, catalog, *, feedback=None):
            calls.append(text)
            if len(calls) == 1:
                raise RuntimeError('provider unavailable in test')
            return relation(text, catalog, feedback=feedback)

        _, runtime, live = self.open_runtime(translate)
        worker = self.start_runtime(runtime)
        source = str(uuid4())
        accepted = live.receive(MATERIAL, source)
        failed = self.await_turns(live, {source: 'error'})
        self.assertEqual(failed['turns'][0]['error'], 'provider unavailable in test')
        self.assertEqual(failed['events'], [])
        self.assertEqual(live.receive(MATERIAL, source)['status'], 'error')
        self.assertEqual(calls, [MATERIAL])
        retried = live.receive(MATERIAL, source, retry=True)
        self.assertEqual((retried['id'], retried['status'], retried['created_at']),
                         (source, 'queued', accepted['created_at']))
        ready = self.await_turns(live, {source: 'done'})
        self.stop_runtime(runtime, worker)
        self.assertEqual(calls, [MATERIAL, MATERIAL])
        self.assertEqual(len(ready['turns']), 1)
        self.assertIsNone(ready['turns'][0]['error'])
        self.assertEqual(ready['events'], [])


if __name__ == '__main__':
    unittest.main()
