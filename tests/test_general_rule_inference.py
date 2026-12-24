"""The normal conversation worker instantiates source-bound universal rules."""

from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from psyche.conversation_runtime import ConversationRuntime
from psyche.information_intake import compile_graph
from tools.blackbox_cognition import Subject


RULE = '任何物体，如果它发光而且它发热，那么它振动。'
WITHDRAWAL = '我撤回这条规则：' + RULE


def packet(material, catalog, **_):
    def node(identifier, label, kind, **extra):
        refs = [ref for ref,t in catalog.items() if (t['label'],t['kind'])==(label,kind)]
        return dict(id=identifier,kind=kind,quote=label,**({'ref':refs[0]} if len(refs)==1 else {}),**extra)

    if material in (RULE,WITHDRAWAL):
        binder = dict(id='object',kind='object',quote='任何物体')
        predicates = [node('if','如果','concept'),node('light','发光','concept'),
                      node('hot','发热','concept'),node('vibrate','振动','concept')]
        links = {'condition':['part_light','part_hot'],'consequence':['part_vibrate']}
        names = ('light','hot','vibrate')
        nodes = [binder,*predicates,*[dict(id='it'+str(i),kind='object',quote='它',occurrence=i,same_as='object')
                                     for i in range(3)]]
        rule = dict(id='rule',act='tell',form='regularity',mode='plain',
                    polarity='negative' if material==WITHDRAWAL else 'positive',
                    predicate='if',roles={},links=links,condition_op='all',variables=['object'],quote=material)
        unit = [dict(id='part_'+slot,act='embedded',form='event' if i==2 else 'state',mode='plain',
                     polarity='positive',predicate=slot,roles={'patient':'it'+str(i)},links={},quote=quote)
                for i,(slot,quote) in enumerate(zip(names,('它发光','它发热','它振动')))]
        return dict(nodes=nodes,units=[rule,*unit])
    why = material.startswith('为什么')
    target = material[3:6] if why else material[:3]
    verb = next(label for label in ('发光','发热','振动') if label in material)
    unit = dict(id='state',act='ask' if why or material.endswith('？') else 'tell',
                form='event' if verb=='振动' else 'state',predicate='verb',roles={'patient':'object'},
                mode='possible' if '也许' in material else 'plain',
                polarity='negative' if '不' in material else 'positive',quote=material,links={})
    if why:
        unit['ask_for'] = 'reason'
    return dict(nodes=[node('object',target,'object'),node('verb',verb,'concept')],
                units=[unit])


class GeneralRuleInferenceTests(unittest.TestCase):
    def test_scoped_perception_name_supports_two_objects_and_withdraws_only_dependent_conclusion(self):
        from psyche.conversation_kernel import SPEAKER,WORLD
        from psyche.grounded_reasoning import reference_catalog
        from psyche.information_intake import read_information
        from types import SimpleNamespace
        import time

        rule = '任何物体，如果小岚看见它而且它发热，那么它振动。'
        name = '本次谈话中，把看见称作目遇。'
        withdrawal = '本次谈话中，不把看见称作目遇。'

        def input_packet(text,catalog,**_):
            if text==rule:
                value = packet(RULE,catalog)
                value['units'][0]['quote']=text
                value['nodes'] = [
                    dict(node,quote='看见')
                    if node['id']=='light' else node for node in value['nodes']]
                value['nodes'].append(dict(id='actor',kind='person',quote='小岚'))
                value['units'][1].update(quote='小岚看见它',form='event',roles={'experiencer':'actor','patient':'it0'})
                return value
            if '称作' in text:
                nodes = [('base','concept','看见'),('name','concept','目遇'),('declare','concept','称作')]
                unit = dict(id='p',act='tell',form='definition',mode='plain',quote=text,predicate='declare',
                            polarity='negative' if text==withdrawal else 'positive',roles={'patient':'base','value':'name'},links={})
            elif '看见' in text or '目遇' in text:
                label = '目遇' if '目遇' in text else '看见'
                actor = '小岚' if '小岚' in text else '小周'
                target = text.rstrip('。')[-3:]
                nodes = [('actor','person',actor),('object','object',target),('view','concept',label)]
                unit = dict(id='p',act='tell',form='event',mode='plain',polarity='positive',predicate='view',
                            quote=text,roles={'agent' if label=='目遇' else 'experiencer':'actor','patient':'object'},links={})
            else:
                return packet(text,catalog)
            found = {item['label']:ref for ref,item in catalog.items()}
            return dict(nodes=[dict(id=key,kind=kind,quote=label,
                                    **({'ref':found[label]} if label in found else {})) for key,kind,label in nodes],
                        units=[unit])

        def social(text,**_):
            return dict(entities=[],relations=[],assertions=[],needs=[],coverage=[dict(unit=0,kind='statement')])

        with TemporaryDirectory() as temp:
            subject = Subject(Path(temp))
            from tools.conversation_kernel_host import initialize_resident
            initialize_resident(subject.k, subject.session)
            runtime = ConversationRuntime(subject.k,subject.session,input_packet,social)
            try:
                def receive(text):
                    source = str(uuid4())
                    runtime.mail.receive(text,source)
                    for _ in range(36):
                        runtime.language_step()
                        runtime.tick()
                        with runtime.mail.connection() as conn:
                            row = conn.execute('SELECT status,error FROM conversation_mail WHERE source=?',(source,)).fetchone()
                        if row['status']=='done':
                            return source
                        if row['status']=='error':
                            break
                    self.fail(f'{text}: {row["status"]} {row["error"]}')

                rule_id = receive(rule)
                designation = receive(name)
                receive('小岚目遇红方块。')
                receive('蓝方块发热。')
                receive('小周目遇蓝方块。')
                world_cases = (('另一说话人',WORLD), (SPEAKER,'另一个世界'))
                for foreign_speaker,foreign_world in world_cases:
                    foreign = str(uuid4())
                    cycle = runtime.core.cycle
                    text = '小岚目遇蓝方块。'
                    catalog = reference_catalog(cycle.state(subject.session),foreign_world,time.time())
                    adapter = SimpleNamespace(orch=subject.orch,_request=lambda *_:dict(
                        status='interpreted',proposal=input_packet(text,catalog),call_id=foreign))
                    read_information(adapter,subject.session,foreign,text,'external',foreign_speaker,foreign_world,
                                     catalog=catalog)
                    cycle.admit(subject.session,foreign,text,'external',foreign_speaker,foreign_world)
                    for _ in range(8):
                        cycle.step()
                self.assertFalse(subject.messages())
                red_hot = receive('红方块发热。')
                self.assertEqual(len(subject.messages()),1)
                subject.close()
                subject = Subject(Path(temp))
                initialize_resident(subject.k, subject.session)
                runtime = ConversationRuntime(subject.k,subject.session,input_packet,social)
                receive('小岚目遇蓝方块。')
                state = runtime.core.cycle.state(subject.session)
                outputs = {state['terms'][next(iter(row['general_instances'][0]['bindings'].values()))]['label']:row
                           for row in state['expressions'].values()}
                self.assertEqual(set(outputs),{'红方块','蓝方块'})
                for output in outputs.values():
                    self.assertIn(rule_id,output['factual_sources'])
                    self.assertNotIn(designation,output['factual_sources'])
                    witness, = output['operator_sources']
                    self.assertEqual(witness['source_id'],designation)
                    self.assertEqual(witness['aligned_actor_role'],{'from':'agent','to':'experiencer'})
                self.assertIn(red_hot,outputs['红方块']['factual_sources'])
                from psyche.kernel_proposition_query import PropositionQuery
                question = '为什么红方块振动？'
                qid = receive(question)
                answer = PropositionQuery(subject.k,subject.session,subject.k.state(subject.session),
                    dict(source_id=qid,quote=question,predicate='reason_for_event',subject='self')).answer()
                self.assertEqual(answer['stance'],'supported')
                self.assertEqual({item['source_id'] for item in answer['evidence']},set(outputs['红方块']['sources']))
                receive('小岚看见蓝方块。')
                correction = receive(withdrawal)
                state = runtime.core.cycle.state(subject.session)
                red, blue = outputs['红方块'],outputs['蓝方块']
                self.assertNotIn('revision:'+blue['head'],state['expressions'])
                revised = state['expressions']['revision:'+red['head']]
                self.assertEqual(revised['revision_reason'],'operator_scope_changed')
                self.assertIn(correction,revised['sources'])
                self.assertEqual(state['expressions'][red['head']],red)
                self.assertEqual(state['expressions'][blue['head']],blue)
            finally:
                subject.close()

    def test_budget_is_rule_local_and_never_hides_a_witnessed_counterexample(self):
        from psyche.general_rule_inference import _head, augment_general
        from psyche.grounded_reasoning import initial

        state = initial()
        scope = ('peer','world')
        receipts = {}

        def atom(predicate, roles, polarity='positive'):
            descriptor = dict(world=scope[1],form='state',predicate=predicate,roles=roles,polarity=polarity)
            key = _head(descriptor)
            state['atoms'][key] = descriptor
            return key

        def store(mid, head, body=(), variables=None):
            quote = 'record '+mid
            state['memories'][mid] = dict(world=scope[1],head=head,body=list(body),quote=quote,quote_source=mid,
                                          traces=[[100,1.]],sources=[mid])
            if variables:
                state['memories'][mid].update(variables=variables,rule_speaker=scope[0],
                                              rule_quote=quote,rule_quote_source=mid)
            receipts[mid] = (scope,(100,len(receipts)),quote)

        x,y = '@rule_var_0','@rule_var_1'
        pair = atom('linked',{'agent':x,'patient':y})
        left = atom('lit',{'patient':x})
        right = atom('warm',{'patient':y})
        store('broad',pair,[left,right],{x:'object',y:'object'})
        store('independent',atom('visible',{'patient':x}),[left],{x:'object'})
        for i in range(8):
            a,b = f'a{i}',f'b{i}'
            state['terms'].update({a:dict(kind='object'),b:dict(kind='object')})
            store(a,atom('lit',{'patient':a}))
            store(b,atom('warm',{'patient':b}))
        prior, crowded = {}, {}
        initial_receipts = {key:receipts[key] for key in ('broad','independent','a0','b0')}
        augment_general(state,100,initial_receipts,prior,limit=24,threshold=.2)
        supported = atom('linked',{'agent':'a0','patient':'b0'})
        independent = atom('visible',{'patient':'a0'})
        state['expressions'][supported] = prior[supported]
        augment_general(state,100,receipts,crowded,limit=24,threshold=.2)
        self.assertIn(independent,crowded)
        self.assertNotIn(supported,crowded)
        self.assertNotIn('revision:'+supported,crowded)
        store('contrary',atom('linked',{'agent':'a7','patient':'b7'},'negative'))
        revised = {}
        augment_general(state,100,receipts,revised,limit=24,threshold=.2)
        self.assertIn(independent,revised)
        proof = revised['revision:'+supported]
        self.assertEqual(proof['revision_reason'],'general_counterexample')
        self.assertTrue({'a7','b7','contrary'} <= set(proof['sources']))

    def test_quantifier_must_be_explicit_and_cannot_be_a_specific_object_or_narrow_class(self):
        for replacement in ('某个物体','这个物体','任何匣子'):
            material = RULE.replace('任何物体',replacement)
            proposal = packet(RULE,{})
            proposal['nodes'][0]['quote'] = replacement
            proposal['units'][0]['quote'] = material
            with self.subTest(replacement=replacement), self.assertRaisesRegex(ValueError,'explicit universal'):
                compile_graph(material,proposal,'external',{})

    def test_unseen_objects_bind_all_conditions_to_one_object_and_retract_only_supported_claims(self):
        self.check_objects(False)

    def test_observed_counterexample_blocks_reapplication_beyond_its_object(self):
        self.check_objects(True)

    def check_objects(self, counterexample):
        from psyche.conversation_kernel import SPEAKER, WORLD

        def social(material, **_):
            return dict(entities=[],needs=[],assertions=[],relations=[],coverage=[dict(unit=0,kind='statement')])

        with TemporaryDirectory() as temp:
            subject = Subject(Path(temp))
            from tools.conversation_kernel_host import initialize_resident
            initialize_resident(subject.k, subject.session)
            runtime = ConversationRuntime(subject.k,subject.session,packet,social)
            try:
                def receive(text):
                    source = str(uuid4())
                    runtime.mail.receive(text,source)
                    for _ in range(36):
                        runtime.language_step()
                        runtime.tick()
                        with runtime.mail.connection() as conn:
                            row = conn.execute('SELECT status,error FROM conversation_mail WHERE source=?',(source,)).fetchone()
                        if row['status']=='done':
                            return source
                        if row['status']=='error':
                            break
                    self.fail(f'{text}: {row["status"]} {row["error"]}')

                rule_id = receive(RULE)
                red_glow = receive('红方块发光。')
                blue_hot = receive('蓝方块发热。')
                receive('紫方块也许发光。')
                receive('紫方块发热。')
                self.assertFalse(subject.messages())
                red_hot = receive('红方块发热。')
                self.assertEqual(len(subject.messages()),1)
                subject.close()
                subject = Subject(Path(temp))
                initialize_resident(subject.k, subject.session)
                runtime = ConversationRuntime(subject.k,subject.session,packet,social)
                blue_glow = receive('蓝方块发光。')
                reason = runtime.core.cycle.state(subject.session)
                original = list(reason['expressions'].values())
                self.assertEqual(len(original),2)
                expected = {'红方块':{rule_id,red_glow,red_hot},'蓝方块':{rule_id,blue_hot,blue_glow}}
                by_object = {}
                for row in original:
                    obj, = row['general_instances'][0]['bindings'].values()
                    label = reason['terms'][obj]['label']
                    self.assertEqual(set(row['sources']),expected[label])
                    self.assertEqual(row['general_scope'],[SPEAKER,WORLD])
                    self.assertNotIn(row['head'], reason['atoms'])
                    by_object[label] = row
                if not counterexample:
                    from psyche.kernel_proposition_query import PropositionQuery
                    for text,kind in (('蓝方块振动吗？','verification'),('为什么蓝方块振动？','reason_for_event')):
                        source = receive(text)
                        answer = PropositionQuery(subject.k,subject.session,subject.k.state(subject.session),
                            dict(source_id=source,quote=text,predicate=kind,subject='self')).answer()
                        self.assertEqual(answer['stance'],'supported')
                        self.assertEqual({row['source_id'] for row in answer['evidence']},expected['蓝方块'])
                        self.assertIn('条件规则',answer['content'])
                if counterexample:
                    contrary = receive('红方块不振动。')
                    current = runtime.core.cycle.state(subject.session)
                    for row in by_object.values():
                        revision = current['expressions']['revision:'+row['head']]
                        self.assertEqual(revision['revision_reason'],'general_counterexample')
                        self.assertIn(contrary,revision['sources'])
                        self.assertEqual(current['expressions'][row['head']],row)
                    receive('绿方块发光。')
                    receive('绿方块发热。')
                    self.assertEqual(len(subject.messages()),4)
                    return
                negative = receive('红方块不发光。')
                current = runtime.core.cycle.state(subject.session)
                self.assertIn(negative,current['expressions']['revision:'+by_object['红方块']['head']]['sources'])
                self.assertNotIn('revision:'+by_object['蓝方块']['head'],current['expressions'])
                revoke = receive(WITHDRAWAL)
                current = runtime.core.cycle.state(subject.session)
                with runtime.mail.connection() as conn:
                    revoke_graph, = conn.execute("SELECT graph_json FROM information_intake_v1 WHERE source_id=?",(revoke,)).fetchone()
                    supplied, = conn.execute("SELECT packet FROM conversation_mail WHERE source=?",(revoke,)).fetchone()
                self.assertTrue(current.get('rule_withdrawals'),revoke_graph)
                self.assertEqual(json.loads(supplied)['input_mode'],'local_exact_rule_withdrawal')
                self.assertEqual(json.loads(supplied)['withdrawal_rule_source'],rule_id)
                revision = current['expressions']['revision:'+by_object['蓝方块']['head']]
                self.assertEqual(revision['revision_reason'],'general_rule_withdrawn')
                self.assertIn(revoke,revision['sources'])
                self.assertEqual(current['expressions'][by_object['蓝方块']['head']],by_object['蓝方块'])
                templates = [m for m in current['memories'].values() if m.get('variables')]
                self.assertEqual([m['sources'] for m in templates],[[rule_id]])
                with runtime.mail.connection() as conn:
                    traces = [json.loads(row[0]) for row in conn.execute(
                        "SELECT detail_json FROM kernel_transitions WHERE kind='grounded_inference_considered'")]
                self.assertTrue(any(item.get('source_id')==revoke and item['kind']=='general_rule_withdrawal'
                                    for trace in traces for item in trace['operation_trace']['inputs']))
            finally:
                subject.close()
