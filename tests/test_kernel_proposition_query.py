"""Evidence answers preserve the roles and scope of the original report."""

from contextlib import contextmanager
import json
import sqlite3
from types import SimpleNamespace
import unittest

from psyche.grounded_reasoning import ident
from psyche.kernel_proposition_query import PropositionQuery
from psyche.kernel_relation_query import IdentityQuery, witnesses


class PropositionQueryTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.addCleanup(self.conn.close)
        self.conn.execute('CREATE TABLE reasoning_inbox(session,source,world,speaker,origin,received,status,text)')
        self.conn.execute('CREATE TABLE information_intake_v1(session_id,source_id,material,origin,speaker,world,graph_json)')

        @contextmanager
        def connection():
            yield self.conn

        self.kernel = SimpleNamespace(db=SimpleNamespace(_get_connection=connection),
                                      reasoning=SimpleNamespace(state=lambda _: {}))
        self.state = {'entities': {'self': {'id': 'self', 'role': 'self', 'name': 'Phi'},
                                   'lan': {'id': 'lan', 'name': '小岚'},
                                   'shell': {'id': 'shell', 'name': '贝壳'}}, 'self_id': 'self'}

    def entry(self, source, material, nodes, units, *, bindings=None, speaker='说话人'):
        spans = {node: [material.index(label), material.index(label) + len(label)]
                 for node, (_, label) in nodes.items()}
        graph_units = {}
        for uid, unit in enumerate(units):
            act, form, polarity, predicate, roles, linked, quote = unit
            spans[str(uid)] = [material.index(quote), material.index(quote) + len(quote)]
            graph_units[str(uid)] = {'act': act, 'form': form, 'mode': 'plain', 'polarity': polarity,
                                     'predicate': predicate, 'roles': roles, 'links': linked}
        graph = {'nodes': {node: kind for node, (kind, _) in nodes.items()}, 'spans': spans,
                 'units': graph_units, 'bindings': bindings or {}}
        self.conn.execute("INSERT INTO reasoning_inbox VALUES('s',?,'会话',?,'external',?,'integrated',?)",
                          (source, speaker, self.conn.execute('select count(*) from reasoning_inbox').fetchone()[0], material))
        self.conn.execute("INSERT INTO information_intake_v1 VALUES('s',?,?,'external',?,'会话',?)",
                          (source, material, speaker, json.dumps(graph, ensure_ascii=False)))

    def answer(self, source, predicate, subject, quote):
        need = {'source_id': source, 'predicate': predicate, 'subject': subject, 'quote': quote}
        return PropositionQuery(self.kernel, 's', self.state, need).answer()

    def test_reported_conjecture_requires_a_prior_first_person_assertion(self):
        for source, speaker, actor, act, polarity in [
                ('said', '说话人', '@speaker', 'tell', 'positive'),
                ('other-actor', '说话人', '@addressee', 'tell', 'positive'),
                ('denied', '说话人', '@speaker', 'tell', 'negative'),
                ('foreign', '另一个人', '@speaker', 'tell', 'positive'),
                ('question', '说话人', '@speaker', 'ask', 'open'),
                ('later', '说话人', '@speaker', 'tell', 'positive')]:
            material = '我猜想贝壳的来历' if source != 'question' else '你记得我猜想过贝壳的来历吗？'
            nodes = {'v':('concept','猜想'), 'topic':('concept','贝壳的来历')}
            self.entry(source, material, nodes, [(act,'event',polarity,'v',{'agent':actor,'patient':'topic'},
                                                  {},material)], speaker=speaker)
        query = dict(source_id='question', subject='interlocutor', quote='你记得我猜想过贝壳的来历吗？',
                     recall=dict(terms=['贝壳'],view='history',activity='hypothesis'))
        evidence = PropositionQuery(self.kernel, 's', self.state, query).reported_hypotheses()
        self.assertEqual([r['source_id'] for r in evidence], ['said'])

    def test_reported_conjecture_keeps_unresolved_nested_wording_and_actual_speaker(self):
        from psyche.information_intake import compile_graph
        own = '我猜门后是空的。'
        quoted = '小林说：“我猜门后是空的。”'
        question = '你记得我以前猜过什么吗？'
        nodes = [dict(id='v', kind='concept', quote='猜'), dict(id='door', kind='object', quote='门'),
                 dict(id='behind', kind='place', quote='门后', relative_to='door'),
                 dict(id='empty', kind='concept', quote='空的')]
        units = [
            dict(id='guess', act='tell', form='event', mode='plain', polarity='positive',
                 predicate='v', roles={'agent': '@speaker'}, links={'content': ['detail']}, quote='我猜门后是空的'),
            dict(id='detail', act='embedded', form='state', mode='possible', polarity='positive',
                 predicate='empty', roles={'patient': 'behind'}, links={}, quote='门后是空的'),
        ]
        for source, text in [('direct', own), ('quotation', quoted), ('asked', question), ('future', own)]:
            self.entry(source, text, {'v': ('concept', '猜')},
                [('tell', 'event', 'positive', 'v', {'agent': '@speaker'}, {}, text)])
            if source != 'asked':
                packet = {'nodes': nodes, 'units': units}
                if source == 'quotation':
                    packet = {'nodes': [*nodes, dict(id='says', kind='concept', quote='说'),
                                        dict(id='narrator', kind='person', quote='小林')],
                              'units': [*units, dict(id='frame', act='tell', form='event', mode='plain',
                                        polarity='positive', predicate='says', roles={'agent': 'narrator'},
                                        links={}, quote='小林说')]}
                graph = compile_graph(text, packet)
                self.conn.execute('UPDATE information_intake_v1 SET graph_json=? WHERE source_id=?',
                                  (json.dumps(graph, ensure_ascii=False), source))
        # A broader source-recheck flag must not admit a later turn arriving
        # at the same wall-clock timestamp as the question.
        self.conn.execute("UPDATE reasoning_inbox SET received=3 WHERE source IN ('asked','future')")
        query = dict(source_id='asked', subject='interlocutor', quote=question, allow_later_source_recheck=True,
                     recall=dict(terms=[], view='history', activity='hypothesis'))
        evidence, = PropositionQuery(self.kernel, 's', self.state, query).reported_hypotheses()
        self.assertEqual((evidence['source_id'], evidence['quote']), ('direct', own))

    def test_seeded_experience_accepts_only_an_attested_binding_for_a_new_name(self):
        from psyche.information_intake import compile_graph
        from psyche.predicate_concepts import concept_ref, seed

        self.assertTrue(seed(self.state))
        self.assertFalse(seed(self.state))
        visual = concept_ref(self.state,'see')
        self.assertEqual(self.state['entities'][visual]['name'],'看到')
        self.assertFalse(self.state['predicate_concepts']['see']['content_is_independent_fact'])
        visible = '小岚看到贝壳。'
        report_nodes = {'person':('person','小岚'),'v':('concept','看到'),'shell':('object','贝壳')}
        roles = {'experiencer':'person','patient':'shell'}
        self.entry('visual',visible,report_nodes,[('tell','event','positive','v',roles,{},visible)])
        prior_predicate = 'term_'+ident(['visual','v'])
        named = '把看到称作目遇。'
        names = {'base':('concept','看到'),'name':('concept','目遇'),'v':('concept','称作')}
        self.entry('name', named, names,
                   [('tell','relation','positive','v',{'patient':'base','value':'name'},{},named)])
        naming_graph = compile_graph(named, {
            'nodes':[dict(id=ref,kind=kind,quote=label,**({'ref':prior_predicate} if ref=='base' else {}))
                     for ref,(kind,label) in names.items()],
            'units':[dict(id='p',act='tell',form='relation',mode='plain',polarity='positive',
                          predicate='v',roles={'patient':'base','value':'name'},links={},quote=named)]},
            catalog={prior_predicate:dict(kind='concept',label='看到')})
        self.conn.execute("UPDATE information_intake_v1 SET graph_json=? WHERE source_id='name'",
                          (json.dumps(naming_graph),))
        alias_node = next(ref for ref in naming_graph['nodes'] if named[slice(*naming_graph['spans'][ref])]=='目遇')
        alias_ref = 'term_'+ident(['name',alias_node])
        visible_refs = {ref:'term_'+ident(['visual',ref]) for ref in ('person','shell')}
        for source, word, bindings, expected in (
                ('bound','目遇',{**visible_refs,'v':alias_ref},'supported'),
                ('homonym','目遇',{**visible_refs,'v':'unrelated-operator'},'unknown'),
                ('similar','目见',visible_refs,'unknown'),
                ('first-person','目遇',{**visible_refs,'v':alias_ref},'unknown')):
            question = ('你' if source=='first-person' else '小岚')+word+'贝壳吗？'
            nodes = {**report_nodes,'v':('concept',word)}
            args = roles if source!='first-person' else {**roles,'experiencer':'@addressee'}
            if source=='first-person':
                del nodes['person']
            self.entry(source,question,nodes,[('ask','event','open','v',args,{},question)],bindings=bindings)
            if source=='bound':
                question_graph = compile_graph(question, {
                    'nodes':[dict(id=ref,kind=kind,quote=label,ref=bindings[ref]) for ref,(kind,label) in nodes.items()],
                    'units':[dict(id='p',act='ask',form='event',mode='plain',polarity='open',
                                  predicate='v',roles=args,links={},quote=question)]},
                    catalog={bindings[ref]:dict(kind=kind,label=label) for ref,(kind,label) in nodes.items()})
                self.conn.execute("UPDATE information_intake_v1 SET graph_json=? WHERE source_id=?",
                                  (json.dumps(question_graph),source))
            answer = self.answer(source,'seeing','lan',question)
            self.assertEqual(answer['stance'],expected,source)
            if expected=='supported':
                self.assertEqual(answer['evidence'][0]['source_id'],'visual')
                self.assertEqual(answer['operator_sources'],[dict(operation='see',source_id='name',quote=named)])
        different = '小岚想象贝壳。'
        self.entry('ambiguous-prior',different,{**report_nodes,'v':('concept','想象')},
                   [('tell','event','positive','v',roles,{},different)],
                   bindings={**visible_refs,'v':prior_predicate})
        renamed = '把看到称作目识。'
        self.entry('ambiguous-name',renamed,{**names,'name':('concept','目识')},
                   [('tell','relation','positive','v',{'patient':'base','value':'name'},{},renamed)],
                   bindings={'base':prior_predicate})
        question = '小岚目识贝壳吗？'
        self.entry('ambiguous-query',question,{**report_nodes,'v':('concept','目识')},
                   [('ask','event','open','v',roles,{},question)],
                   bindings={**visible_refs,'v':'term_'+ident(['ambiguous-name','name'])})
        self.assertEqual(self.answer('ambiguous-query','seeing','lan',question)['stance'],'unknown')

    def test_seed_preserves_conflicting_legacy_predicate_and_entity_records(self):
        from psyche.predicate_concepts import concept_ref, seed

        prior = dict(id='native_proposition:see',kind='concept',name='旧对象')
        self.state['entities'][prior['id']] = prior
        self.state['predicate_concepts'] = {'know': {'ref': 'unattributed-legacy'}}
        seed(self.state)
        self.assertIs(self.state['entities'][prior['id']],prior)
        self.assertEqual(self.state['predicate_concepts']['know'],{'ref':'unattributed-legacy'})
        self.assertIsNone(concept_ref(self.state,'know'))
        visual = concept_ref(self.state,'see')
        self.assertNotEqual(visual,prior['id'])
        self.assertEqual(self.state['entities'][visual]['name'],'看到')
        self.assertFalse(seed(self.state))

    def test_scoped_naming_accepts_explicit_dialogue_and_retains_place_ambiguity(self):
        from psyche.kernel_proposition_query import graph_reports
        from psyche.predicate_concepts import seed

        seed(self.state)
        observed = '小岚看到贝壳。'
        nodes = {'a':('person','小岚'),'v':('concept','看到'),'o':('object','贝壳')}
        self.entry('observed',observed,nodes,
                   [('tell','event','positive','v',{'agent':'a','patient':'o'},{},observed)])
        refs = {ref:'term_'+ident(['observed',ref]) for ref in nodes}
        for source,where,alias,scope_role,expected in (
                ('talk','本次谈话中','目遇','location','supported'),
                ('talk-time','本次谈话中','目感','time','supported'),
                ('unresolved','这里','目接','location','unknown'),
                ('literal','实验室里','目触','location','unknown'),
                ('calendar','昨天','目知','time','unknown')):
            text = f'在{where}把看到这个动作称作{alias}。'
            name_nodes = {'location':('place' if scope_role=='location' else 'time',where),'base':('concept','看到'),
                          'v':('concept','称作'),'name':('concept',alias)}
            self.entry(source,text,name_nodes,
                       [('tell','definition','positive','v',
                         {'agent':'@unknown',scope_role:'location','patient':'base','value':'name'},{},text)],
                       bindings={'base':refs['v']})
            self.conn.execute("""UPDATE information_intake_v1 SET graph_json=json_set(
                graph_json,'$.relative_to',json('{"location":"@unknown"}')) WHERE source_id=?""",(source,))
            if expected=='supported':
                raw, = self.conn.execute("SELECT graph_json FROM information_intake_v1 WHERE source_id=?",(source,)).fetchone()
                projected, = graph_reports(json.loads(raw),text,source,'说话人','会话',state=self.state)
                self.assertEqual(set(projected['roles']),{'patient','value'})
            question = '小岚'+alias+'贝壳了吗？'
            ask_nodes = {**nodes,'v':('concept',alias)}
            self.entry(source+'-query',question,ask_nodes,
                       [('ask','event','positive','v',{'agent':'a','patient':'o'},{},question)],
                       bindings={**refs,'v':'term_'+ident([source,'name'])})
            answer = self.answer(source+'-query','seeing','lan',question)
            self.assertEqual(answer['stance'],expected,source)
            if expected=='supported':
                self.assertEqual(answer['operator_sources'][0]['scope'],'conversation')
                self.assertEqual(answer['evidence'][0]['quote'],observed)

    def test_naming_reported_as_another_persons_action_does_not_define_current_usage(self):
        from psyche.predicate_concepts import seed

        seed(self.state)
        observed = '小岚看到贝壳。'
        nodes = {'a':('person','小岚'),'v':('concept','看到'),'o':('object','贝壳')}
        roles = {'agent':'a','patient':'o'}
        self.entry('observed',observed,nodes,[('tell','event','positive','v',roles,{},observed)])
        refs = {ref:'term_'+ident(['observed',ref]) for ref in nodes}
        text = '小赵把看到称作目遇。'
        name_nodes = {'namer':('person','小赵'),'base':('concept','看到'),
                      'v':('concept','称作'),'name':('concept','目遇')}
        self.entry('reported',text,name_nodes,[('tell','definition','positive','v',
                   {'agent':'namer','patient':'base','value':'name'},{},text)],bindings={'base':refs['v']})
        question = '小岚目遇贝壳了吗？'
        self.entry('query',question,{**nodes,'v':('concept','目遇')},
                   [('ask','event','positive','v',roles,{},question)],
                   bindings={**refs,'v':'term_'+ident(['reported','name'])})
        self.assertEqual(self.answer('query','seeing','lan',question)['stance'],'unknown')

    def test_hypothetical_or_foreign_naming_never_teaches_the_operator(self):
        from psyche.predicate_concepts import seed

        seed(self.state)
        named = '把想象称作构景。'
        nodes = {'base':('concept','想象'),'name':('concept','构景'),'v':('concept','称作')}
        self.entry('foreign-name',named,nodes,
                   [('tell','relation','positive','v',{'patient':'base','value':'name'},{},named)],speaker='外人')
        self.entry('denied-name',named,nodes,
                   [('tell','relation','negative','v',{'patient':'base','value':'name'},{},named)])
        self.entry('speculation',named,nodes,
                   [('tell','relation','positive','v',{'patient':'base','value':'name'},{},named)])
        self.conn.execute("""UPDATE information_intake_v1
            SET graph_json=json_set(graph_json,'$.units."0".mode','possible') WHERE source_id='speculation'""")
        report = '小岚想象贝壳漂浮。'
        nodes = {'person':('person','小岚'),'v':('concept','想象'),'shell':('object','贝壳'),
                 'float':('concept','漂浮')}
        child = ('embedded','event','positive','float',{'patient':'shell'},{},'贝壳漂浮')
        self.entry('imagined',report,nodes,
                   [('tell','event','positive','v',{'experiencer':'person'},{'content':['1']},report),child])
        for name in ('foreign-name','denied-name','speculation'):
            question = '小岚构景贝壳漂浮吗？'
            refs = {ref:'term_'+ident(['imagined',ref]) for ref in ('person','shell')}
            refs['v'] = 'term_'+ident([name,'name'])
            self.entry(name+'-query',question,{**nodes,'v':('concept','构景')},
                       [('ask','event','open','v',{'experiencer':'person'},{'content':['1']},question),child],
                       bindings=refs)
            self.assertEqual(self.answer(name+'-query','imagination','lan',question)['stance'],'unknown')
        question = '贝壳漂浮吗？'
        self.entry('is-fact',question,{key:nodes[key] for key in ('shell','float')},
                   [('ask','event','positive','float',{'patient':'shell'},{},question)],
                   bindings={'shell':'term_'+ident(['imagined','shell'])})
        self.assertEqual(self.answer('is-fact','verification','shell',question)['stance'],'unknown')

    def test_possibility_keeps_its_scope_and_copula_preserves_negation(self):
        from psyche.predicate_concepts import seed

        seed(self.state)
        material = '也许贝壳漂浮。'
        nodes = {'p':('concept','也许'),'shell':('object','贝壳'),'v':('concept','漂浮')}
        nested = ('embedded','event','positive','v',{'patient':'shell'},{},'贝壳漂浮')
        self.entry('possible',material,nodes,[('tell','utterance','positive','p',{}, {'content':['1']},material),nested])
        question = '也许贝壳漂浮吗？'
        refs = {'shell':'term_'+ident(['possible','shell'])}
        self.entry('possible-query',question,nodes,[('ask','utterance','positive','p',{}, {'content':['1']},question),nested],
                   bindings=refs)
        scoped = self.answer('possible-query','verification','shell',question)
        self.assertEqual(scoped['stance'],'partial')
        self.assertEqual(scoped['evidence'][0]['operator_concept'],'native_proposition:possible')
        question = '贝壳漂浮吗？'
        self.entry('bare-query',question,{key:nodes[key] for key in ('shell','v')},
                   [('ask','event','positive','v',{'patient':'shell'},{},question)],bindings=refs)
        self.assertEqual(self.answer('bare-query','verification','shell',question)['stance'],'unknown')
        material = '贝壳也许漂浮。'
        self.entry('modal-form',material,{key:nodes[key] for key in ('shell','v')},
                   [('tell','event','positive','v',{'patient':'shell'},{},material)],bindings=refs)
        question = '贝壳也许漂浮吗？'
        self.entry('modal-query',question,{key:nodes[key] for key in ('shell','v')},
                   [('ask','event','positive','v',{'patient':'shell'},{},question)],bindings=refs)
        self.conn.execute("""UPDATE information_intake_v1 SET graph_json=json_set(graph_json,'$.units."0".mode','possible')
                          WHERE source_id IN ('modal-form','modal-query')""")
        answer = self.answer('modal-query','verification','shell',question)
        self.assertEqual(answer['stance'],'partial')
        self.assertEqual(answer['evidence'][0]['scope_concept'],'native_proposition:possible')
        question = '贝壳漂浮吗？'
        self.entry('plain-query',question,{key:nodes[key] for key in ('shell','v')},
                   [('ask','event','positive','v',{'patient':'shell'},{},question)],bindings=refs)
        self.assertEqual(self.answer('plain-query','verification','shell',question)['stance'],'unknown')

        material = '贝壳不是玻璃。'
        nodes = {'shell':('object','贝壳'),'v':('concept','不是'),'value':('concept','玻璃')}
        roles = {'patient':'shell','value':'value'}
        self.entry('not-glass',material,nodes,[('tell','relation','positive','v',roles,{},material)],bindings=refs)
        question = '贝壳是玻璃吗？'
        self.entry('glass-query',question,{**nodes,'v':('concept','是')},
                   [('ask','relation','positive','v',roles,{},question)],
                   bindings={**refs,'value':'term_'+ident(['not-glass','value'])})
        answer = self.answer('glass-query','verification','shell',question)
        self.assertEqual(answer['stance'],'contradicted')
        self.assertEqual(answer['evidence'][0]['operator_concept'],'native_proposition:copula')

    def test_event_is_partial_definition_from_either_end(self):
        material = '小岚收藏贝壳。'
        nodes = {'a': ('person', '小岚'), 'b': ('object', '贝壳'), 'v': ('concept', '收藏')}
        self.entry('report', material, nodes,
                   [('tell', 'event', 'positive', 'v', {'agent': 'a', 'patient': 'b'}, {}, material)])
        for source, target, key, role in (('who', '小岚', 'lan', 'agent'), ('what', '贝壳', 'shell', 'patient')):
            quote = target + '是什么？'
            self.entry(source, quote, {'a': (nodes['a' if key == 'lan' else 'b'][0], target), 'v': ('concept', '是')},
                       [('ask', 'definition', 'open', 'v', {'patient': 'a', 'value': '@unknown'}, {}, quote)],
                       bindings={'a': 'term_' + ident(['report', 'a' if key == 'lan' else 'b'])})
            answer = self.answer(source, 'definition', key, quote)
            self.assertEqual(answer['stance'], 'partial')
            self.assertEqual(answer['evidence'][0]['matched_role'], role)
            self.assertEqual(answer['evidence'][0]['source_id'], 'report')
            self.assertIn(material, answer['content'])

    def test_imagination_and_hearsay_do_not_confirm_embedded_fact(self):
        nodes = {'a': ('person', '小岚'), 'm': ('concept', '想象'), 'w': ('object', '贝壳'),
                 'v': ('concept', '漂浮')}
        material = '小岚想象贝壳漂浮。'
        self.entry('imagination', material, nodes, [
            ('tell', 'event', 'positive', 'm', {'experiencer': 'a'}, {'content': ['1']}, material),
            ('embedded', 'event', 'positive', 'v', {'patient': 'w'}, {}, '贝壳漂浮')])
        sources = {node: 'term_' + ident(['imagination', node]) for node in ('a', 'w')}
        for source, verb, predicate in (('match', '想象', 'imagination'), ('hearsay', '听说', 'hearsay'),
                                         ('seeing', '看见', 'seeing')):
            question = '小岚' + verb + '贝壳漂浮吗？'
            self.entry(source, question, {**nodes, 'm': ('concept', verb)}, [
                ('ask', 'event', 'positive', 'm', {'experiencer': 'a'}, {'content': ['1']}, question),
                ('embedded', 'event', 'positive', 'v', {'patient': 'w'}, {}, '贝壳漂浮')],
                bindings=sources)
            answer = self.answer(source, predicate, 'lan', question)
            self.assertEqual(answer['stance'], 'supported' if source == 'match' else 'unknown')
        question = '贝壳漂浮吗？'
        self.entry('fact', question, {k: nodes[k] for k in ('w', 'v')},
                   [('ask', 'event', 'positive', 'v', {'patient': 'w'}, {}, question)], bindings={'w': sources['w']})
        self.assertEqual(self.answer('fact', 'verification', 'shell', question)['stance'], 'unknown')

    def test_recognizing_an_object_and_knowing_a_report_keep_their_source(self):
        fact='贝壳漂浮。'
        nodes={'s':('object','贝壳'),'v':('concept','漂浮')}
        self.entry('report',fact,nodes,[('tell','event','positive','v',{'patient':'s'},{},fact)])
        binding={'s':'term_'+ident(['report','s'])}
        quote='你认识贝壳吗？'
        self.entry('recognize',quote,{'s':nodes['s'],'m':('concept','认识')},
                   [('ask','event','positive','m',{'experiencer':'@addressee','patient':'s'},{},quote)],bindings=binding)
        recognized=self.answer('recognize','recognition','self',quote)
        self.assertIn('认得这个称呼',recognized['content'])
        quote='你知道贝壳漂浮吗？'
        self.entry('know',quote,{**nodes,'m':('concept','知道')},
                   [('ask','event','positive','m',{'experiencer':'@addressee'},{'content':['1']},quote),
                    ('embedded','event','positive','v',{'patient':'s'},{},'贝壳漂浮')],bindings=binding)
        known=self.answer('know','knowledge','self',quote)
        self.assertIn('记得这个说法',known['content'])
        for projection in (recognized,known):
            self.assertEqual([row['source_id'] for row in projection['evidence']],['report'])

    def test_reported_seeing_has_a_witness_without_proving_what_was_seen(self):
        material='小岚看见贝壳漂浮。'
        nodes={'a':('person','小岚'),'s':('object','贝壳'),'m':('concept','看见'),'v':('concept','漂浮')}
        nested=('embedded','event','positive','v',{'patient':'s'},{},'贝壳漂浮')
        self.entry('seen',material,nodes,[('tell','event','positive','m',{'experiencer':'a'},{'content':['1']},material),nested])
        binding={k:'term_'+ident(['seen',k]) for k in ('a','s')}
        question='小岚看见贝壳漂浮吗？'
        self.entry('seen-question',question,nodes,[('ask','event','positive','m',{'experiencer':'a'},
                   {'content':['1']},question),nested],bindings=binding)
        answer=self.answer('seen-question','seeing','lan',question)
        self.assertEqual(answer['stance'],'supported')
        self.assertEqual(answer['evidence'][0]['source_id'],'seen')
        question='贝壳漂浮吗？'
        self.entry('floating',question,{'s':nodes['s'],'v':nodes['v']},
                   [('ask','event','positive','v',{'patient':'s'},{},question)],bindings={'s':binding['s']})
        self.assertEqual(self.answer('floating','verification','shell',question)['stance'],'unknown')

    def test_negative_keeps_original_roles_and_does_not_cross_speakers(self):
        nodes = {'a': ('person', '小岚'), 'b': ('person', '小晨'), 'v': ('concept', '是')}
        material = '小岚不是小晨。'
        roles = {'patient': 'a', 'value': 'b'}
        self.entry('negative', material, nodes, [('tell', 'relation', 'negative', 'v', roles, {}, material)])
        bindings = {role: 'term_' + ident(['negative', role]) for role in ('a', 'b')}
        for source, quote, direction, speaker, stance in (
                ('direct', '小岚是小晨吗？', roles, '说话人', 'contradicted'),
                ('reverse', '小晨是小岚吗？', {'patient': 'b', 'value': 'a'}, '说话人', 'unknown'),
                ('foreign', '小岚是小晨吗？', roles, '另一个人', 'unknown')):
            self.entry(source, quote, nodes, [('ask', 'relation', 'positive', 'v', direction, {}, quote)],
                       bindings=bindings, speaker=speaker)
            self.assertEqual(self.answer(source, 'verification', 'lan', quote)['stance'], stance)

    def test_name_and_identity_do_not_use_the_same_property(self):
        description = '一个练习绘图的心智体'
        self.state['persona_source'] = {'digest': 'card', 'card': {'self_concept': '我是Phi，' + description}}
        self.state['relations'] = [{'subject': 'self', 'predicate': 'self_description', 'value': description,
                                    'source_id': 'persona_card', 'source': 'personality_card',
                                    'mode': 'reported', 'quote': description}]
        service = IdentityQuery(self.kernel)
        need = {'subject': 'self', 'source_id': 'q', 'quote': '你是谁？'}
        identity = service.answer('s', self.state, {**need, 'predicate': 'identity'})
        name = service.answer('s', self.state, {**need, 'predicate': 'name'})
        self.assertEqual(identity['content'], '我是' + description + '。')
        self.assertEqual(name['content'], '我叫Phi。')

        self.state['entities']['alias'] = {'id': 'alias', 'name': 'phi'}
        need = {'subject': 'alias', 'source_id': 'q', 'quote': 'phi是谁？', 'predicate': 'identity'}
        self.assertEqual(service.answer('s', self.state, need)['content'], 'Phi是我。我是' + description + '。')
        self.state['assertions'] = [{'id': 'other', 'subject': 'alias', 'predicate': 'identity',
                                     'value': '另一个人', 'mode': 'reported', 'status': 'active',
                                     'source_id': 'named_elsewhere', 'quote': '另一个人也叫phi'}]
        self.assertEqual(service.answer('s', self.state, need)['stance'], 'clarification')

    def test_relation_endpoint_can_be_unnamed_but_orientation_is_preserved(self):
        self.state['entities']['unnamed'] = {'id': 'unnamed'}
        self.state['relations'] = [{'subject': 'lan', 'predicate': 'relationship', 'value': 'unnamed',
                                    'source_id': 'report', 'mode': 'reported', 'label': '徒弟',
                                    'quote': '和小岚说话的那位是小岚的徒弟。'}]
        outgoing, = witnesses(self.state, 'lan', 'relationship')
        incoming, = witnesses(self.state, 'unnamed', 'relationship')
        self.assertEqual(outgoing['roles'], incoming['roles'])
        self.assertEqual((outgoing['matched_role'], incoming['matched_role']), ('subject', 'object'))
        self.assertEqual((incoming['other'], incoming['source_id']), ('lan', 'report'))

    def test_prompted_association_uses_current_link_instead_of_claiming_prior_thought(self):
        material = '小岚收藏贝壳。'
        self.entry('report', material, {'a': ('person', '小岚'), 'b': ('object', '贝壳'), 'v': ('concept', '收藏')},
                   [('tell', 'event', 'positive', 'v', {'agent': 'a', 'patient': 'b'}, {}, material)])
        question = '小岚让你想到了什么？'
        self.entry('cue', question, {'a': ('person', '小岚'), 'prompt': ('concept', '让'), 'v': ('concept', '想到')}, [
            ('ask', 'event', 'open', 'prompt', {'agent': 'a', 'patient': '@addressee'}, {'content': ['1']}, question),
            ('embedded', 'event', 'open', 'v', {'experiencer': '@addressee', 'patient': '@unknown'}, {}, '想到了什么')],
            bindings={'a': 'term_' + ident(['report', 'a'])})
        answer = self.answer('cue', 'memory', 'lan', question)
        self.assertIn(material, answer['content'])
        self.assertEqual(answer['evidence'][0]['retrieval'], 'prompted_association')
