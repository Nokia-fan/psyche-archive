import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from psyche.grounded_reasoning import initial, incorporate, strength, think
from psyche.information_intake import compile_graph
from tools.blackbox_cognition import Subject


def packet(text,catalog):
    """Transport fixture. The only model substitution is a ground proposition parser."""
    letters = list(dict.fromkeys(c for c in text if c.isalpha()))
    refs = {v['label']:k for k,v in catalog.items()}
    nodes = [{'id':c,'kind':'concept','quote':c,**({'ref':refs[c]} if c in refs else {})} for c in letters]
    def unit(key,c,act,polarity='positive'):
        return dict(id=key,predicate=c,form='state',mode='plain',polarity=polarity,
                    act=act,roles={},links={},quote=c)
    if '>' in text:
        body,head = text.split('>')
        conjunction='|' not in body
        parts = [unit('u'+str(i),c,'embedded') for i,c in enumerate(body.split('&' if conjunction else '|'))]
        nodes.append(dict(id='rule',kind='concept',quote='>'))
        parent = dict(id='r',form='regularity',act='tell',mode='plain',polarity='positive',quote=text,
                      predicate='rule',roles={},condition_op='all' if conjunction else 'any',
                      links={'condition':[p['id'] for p in parts],'consequence':['h']})
        units = [parent,*parts,unit('h',head,'embedded')]
    else:
        u = unit('u',letters[0],'ask' if '?' in text else 'tell','negative' if '~' in text else 'positive')
        u['quote'] = text
        if '?' in text:u['polarity']='open'
        if text.startswith('!'):
            u.update(form='intention',mode='intended')
        units = [u]
    return {'nodes':nodes,'units':units}


def present(st,text,source,at=0,world='real'):
    catalog = {k:v for k,v in st['terms'].items() if v['world']==world}
    graph = compile_graph(text,packet(text,catalog),'external',catalog)
    incorporate(st,graph,text,source,world,'peer',at)


class ReasoningTests(unittest.TestCase):
    def test_language_in_flight_holds_only_the_uncommitted_delivery(self):
        with tempfile.TemporaryDirectory() as folder:
            s=Subject(Path(folder))
            try:
                cycle=s.k.reasoning
                cycle.enable(s.session)
                clock=[10000.]
                cycle.clock=lambda:clock[0]
                hold=[True]
                def parser(session,source,payload,prompt,purpose,origin,stim,cap,validate):
                    m=json.loads(payload)
                    if m['fragment']=='~A' and hold[0]:
                        return dict(status='language_pending',submitted=True)
                    raw=packet(m['fragment'],m.get('catalog',{}))
                    validate(raw)
                    return dict(status='interpreted',proposal=raw,call_id='read_'+source)
                def steps(n):
                    for _ in range(n):cycle.step()
                with patch.object(s.k.symbolizer,'_request',side_effect=parser):
                    for t in ['A>B','A']:
                        s.orch.cognition.accept_web(t)
                        steps(4)
                    self.assertFalse(s.messages())
                    s.orch.cognition.accept_web('~A')
                    steps(6)
                    self.assertTrue(cycle.state(s.session)['delivery_barrier'])
                    self.assertFalse(s.messages())
                    hold[0]=False
                    clock[0]+=1
                    steps(8)
                    st=cycle.state(s.session)
                    self.assertNotIn('delivery_barrier',st)
                    self.assertFalse(s.messages())
                    self.assertEqual([i['status'] for i in st['inquiries'].values()],['open'])
            finally:s.close()

    def test_clock_revisits_a_concern_without_a_message(self):
        with tempfile.TemporaryDirectory() as folder:
            s=Subject(Path(folder))
            try:
                cycle=s.k.reasoning
                cycle.enable(s.session)
                now=[1000.]
                cycle.clock=lambda:now[0]
                def parser(session,source,payload,prompt,purpose,origin,stim,cap,validate):
                    m=json.loads(payload)
                    raw=packet(m['fragment'],m.get('catalog',{}))
                    validate(raw)
                    return dict(status='interpreted',proposal=raw,call_id='read_'+source)
                with patch.object(s.k.symbolizer,'_request',side_effect=parser):
                    for t in ['A>B','A']:
                        s.orch.cognition.accept_web(t)
                        for _ in range(10):cycle.step()
                    st=cycle.state(s.session)
                    self.assertEqual([i['status'] for i in st['inquiries'].values()],['supported'])
                    now[0]+=86400*4
                    for _ in range(5):cycle.step()
                    later=cycle.state(s.session)
                    self.assertEqual([i['status'] for i in later['inquiries'].values()],['open'])
                    self.assertEqual(later['memories'],st['memories'])
                    self.assertFalse(s.messages())
            finally:s.close()

    def test_one_supported_inference_can_be_retained_answered_or_shared_then_corrected(self):
        from tools.conversation_kernel_host import initialize_resident

        for posture in ('reserve', 'approach', 'boundary'):
            with self.subTest(posture=posture), tempfile.TemporaryDirectory() as folder:
                s=Subject(Path(folder))
                try:
                    initialize_resident(s.k,s.session)
                    cycle=s.k.reasoning
                    cycle.enable(s.session)
                    drives=s.orch.id_engine.state.drives
                    drives.eros_connection=.8
                    drives.eros_curiosity=.6
                    drives.thanatos_nirvana=.98 if posture == 'reserve' else .05
                    if posture == 'reserve':
                        drives.eros_connection=.25
                    if posture == 'boundary':
                        phrase='现在先不用说。'
                        s.k.adopt(s.session,'kept-boundary',phrase,{'entities':[
                            {'id':'p','kind':'person','name':'对话者','role':'interlocutor'}], 'relations':[
                            {'subject':'p','predicate':'expression_preference','value':'silence',
                             'quote':phrase,'mode':'reported'}]},'fixture')
                    def parser(session,source,payload,prompt,purpose,origin,stim,cap,validate):
                        m=json.loads(payload)
                        raw=packet(m['fragment'],m.get('catalog',{}))
                        validate(raw)
                        return dict(status='interpreted',proposal=raw,call_id='read_'+source)
                    def receive(text):
                        s.orch.cognition.accept_web(text)
                        for _ in range(16):
                            cycle.step()
                    with patch.object(s.k.symbolizer,'_request',side_effect=parser):
                        receive('A>B')
                        receive('A')
                        with s.k.db._get_connection() as conn:
                            rows=dict((row[0],json.loads(row[1])) for row in conn.execute("""
                                SELECT kind,detail_json FROM kernel_transitions WHERE session_id=?
                                AND kind IN ('grounded_inference_considered','grounded_expression_considered') ORDER BY rowid""",
                                (s.session,)))
                        proof=rows['grounded_inference_considered']
                        choice=rows['grounded_expression_considered']
                        self.assertEqual(choice['proof'],proof['operation_trace']['result']['proof'])
                        self.assertEqual(choice['mode'],'offer_new_connection')
                        self.assertEqual(choice['should_express'],posture=='approach')
                        self.assertEqual(len(s.messages()),int(posture=='approach'))
                        if posture=='reserve':
                            self.assertGreater(choice['alternatives']['leave_space'],choice['alternatives']['speak'])
                            receive('B?')
                            delivered,=cycle.state(s.session)['expressions'].values()
                            self.assertEqual(delivered['expression_choice']['mode'],'answer_current_question')
                        elif posture=='approach':
                            drives.thanatos_nirvana=.99
                            receive('~A')
                            delivered=next(row for row in cycle.state(s.session)['expressions'].values() if row.get('revision'))
                            self.assertEqual(delivered['expression_choice']['mode'],'correct_public_conclusion')
                            self.assertIn('previous_expression',delivered['expression_choice'])
                        else:
                            self.assertEqual(choice['reason'],'explicit_contact_boundary')
                finally:
                    s.close()

    def test_same_web_label_rebound_does_not_inherit_old_question_or_public_correction(self):
        import time

        with tempfile.TemporaryDirectory() as folder:
            s=Subject(Path(folder))
            try:
                cycle=s.k.reasoning
                cycle.enable(s.session)
                def parser(session,source,payload,prompt,purpose,origin,stim,cap,validate):
                    m=json.loads(payload)
                    raw=packet(m['fragment'],m.get('catalog',{}))
                    validate(raw)
                    return dict(status='interpreted',proposal=raw,call_id='read_'+source)
                def receive(text):
                    s.orch.cognition.accept_web(text)
                    for _ in range(16):
                        cycle.step()
                with patch.object(s.k.symbolizer,'_request',side_effect=parser):
                    for text in ('A>B','A','B?','C?'):
                        receive(text)
                    sent,=s.messages()
                    with s.k.db._get_connection() as conn:
                        conn.execute('UPDATE session_bindings SET created_at=? WHERE internal_session_id=?',
                                     (time.time(),s.session))
                    receive('~A')
                    receive('C')
                    self.assertEqual(s.messages(),[sent])
                    receive('C?')
                    previous,current=s.messages()
                    self.assertEqual(previous,sent)
                    self.assertIn('C',current['content'])
                    state=cycle.state(s.session)
                    answer=next(row for row in state['expressions'].values() if row['quote']=='C')
                    self.assertEqual(answer['expression_choice']['mode'],'answer_current_question')
                    self.assertTrue(any(q.get('earlier_sources') for q in state['questions'].values()))
            finally:
                s.close()

    def test_old_statement_is_revised_only_for_evidence_not_for_elapsed_time(self):
        st=initial()
        for i,t in enumerate(['A>B','A']):present(st,t,str(i))
        candidates=think(st,0)
        head,proposal=next(iter(candidates.items()))
        st['expressions'][head]=proposal
        self.assertFalse(think(st,86400*5))
        present(st,'~A','opposed',10)
        revision=think(st,10)['revision:'+head]
        self.assertTrue(revision['revision'])
        self.assertEqual(set(revision['sources']),{'0','1','opposed'})

    def test_previous_real_rule_and_fact_replay_without_language(self):
        for run,expected in [('03','乙灯就会亮着'),('05','乙灯就会亮着'),('06','乙灯就会亮着'),('window','门帘就会晃动')]:
            path=Path(__file__).resolve().parents[1]/f'docs/verification/continuous_reasoning_live_{run}.json'
            report=json.loads(path.read_text(encoding='utf8'))
            st=initial()
            for item,call in zip(report['materials'],report['calls']):
                graph=compile_graph(item['text'],json.loads(call['output_text']),catalog=st['terms'])
                incorporate(st,graph,item['text'],item['source'],'unspecified','local_user',0)
            conclusion,=think(st,0).values()
            self.assertEqual(conclusion['quote'],expected)
            self.assertEqual(len(conclusion['sources']),2)
            if run=='03':
                rule=next(m for m in st['memories'].values() if m['body'])
                premise,=rule['body']
                atom=st['atoms'][premise]
                labels={st['terms'][ref]['label'] for ref in atom['roles'].values()}
                self.assertEqual(labels,{'甲灯'})
                self.assertEqual(st['terms'][atom['predicate']]['label'],'亮着')

    def test_shared_predicate_requires_each_mention_to_be_anchored(self):
        path=Path(__file__).resolve().parents[1]/'docs/verification/continuous_reasoning_live_02.json'
        report=json.loads(path.read_text(encoding='utf8'))
        raw=json.loads(report['calls'][0]['output_text'])
        graph=compile_graph(report['materials'][0]['text'],raw)
        spans,=graph['mentions'].values()
        self.assertEqual(len(spans),2)
        self.assertNotEqual(spans[0],spans[1])
    def test_chaining_and_counterfactual_controls(self):
        for facts,expected in [(['A','B'],'supported'),(['A'],'unknown'),(['~C'],'unknown'),
                               (['~A','B'],'unknown'),(['A','~A','B'],'unknown')]:
            with self.subTest(facts=facts):
                st=initial()
                for i,text in enumerate(['A&B>C','C>D','D?',*facts]):
                    present(st,text,str(i))
                candidates=think(st,0)
                self.assertEqual(list(st['assessments'].values()),[expected])
                if expected=='supported':
                    proof=next(c for c in candidates.values() if c['asked'])
                    self.assertEqual(set(proof['sources']),{'0','1','3','4'})
        st=initial()
        for i,t in enumerate(['A>B','A?','B','!A']):present(st,t,str(i))
        present(st,'A','novel',world='fiction')
        self.assertEqual(think(st,0),{})
        self.assertEqual(list(st['assessments'].values()),['unknown'])
        st=initial()
        for i,t in enumerate(['A|B>C','C?','B']):present(st,t,str(i))
        self.assertTrue(think(st,0))
        self.assertEqual(list(st['assessments'].values()),['supported'])

    def test_limited_retrieval_changes_verdict_without_deleting_evidence(self):
        st=initial()
        for i,t in enumerate(['A','A>B','B?']):present(st,t,str(i))
        self.assertTrue(think(st,0))
        self.assertFalse(think(st,0,limit=1))
        self.assertFalse(think(st,86400*4))
        self.assertEqual(len(st['memories']),2)
        for i,t in enumerate(['A','A>B']):present(st,t,'repeat'+str(i),86400*3)
        self.assertTrue(think(st,86400*4))

    def test_trace_operands_preserve_signed_premises_and_attributed_rule_quote(self):
        st=initial()
        del st['atoms']  # Existing sessions have only hashes for their atoms.
        present(st,'A&B>C','rule-source')
        present(st,'~A','negative-source')
        present(st,'C?','question-source')
        rule=next(m for m in st['memories'].values() if m['body'])
        self.assertEqual((rule['rule_quote'],rule['rule_quote_source']),('A&B>C','rule-source'))
        self.assertEqual((rule['quote'],rule['quote_source']),('C','rule-source'))
        atoms=st['atoms']
        labels={atom:st['terms'][info['predicate']]['label'] for atom,info in atoms.items()}
        self.assertEqual({labels[p] for p in rule['body']},{'A','B'})
        self.assertEqual(labels[rule['head']],'C')
        negative=next(key for key in atoms if key.startswith('-'))
        self.assertEqual(atoms[negative]['polarity'],'negative')
        self.assertEqual(atoms[negative]['world'],'real')
        self.assertEqual(st['questions'][rule['head']]['polarity'],'open')
        self.assertFalse(think(st,0))
        self.assertEqual(st['inquiries'][rule['head']]['status'],'open')

    def test_frequency_cannot_vote_away_a_known_contradiction(self):
        st=initial()
        for i,t in enumerate(['A?','~A','A','A','A']):present(st,t,str(i))
        self.assertFalse(think(st,0,limit=1))
        self.assertEqual(list(st['assessments'].values()),['conflict'])

    def test_repeated_experiences_remain_accessible_after_a_month(self):
        for count,expected in [(1,'unknown'),(10,'supported')]:
            st=initial()
            present(st,'A?','question')
            for i in range(count):
                present(st,'A','observation'+str(i),2*i*86400)
            think(st,30*86400)
            self.assertEqual(list(st['assessments'].values()),[expected])

    def test_associated_reactivation_changes_later_inference(self):
        def cue(st,pred,source,at,thing,act='tell'):
            text=thing+pred
            catalog=st['terms']
            refs={v['label']:k for k,v in catalog.items()}
            nodes=[dict(id=n,kind=kind,quote=word,**({'ref':refs[word]} if word in refs else {}))
                   for n,kind,word in [('x','object',thing),('v','concept',pred)]]
            units=[dict(id='u',act=act,form='state',mode='plain',polarity='positive',
                        predicate='v',roles={'patient':'x'},links={},quote=text)]
            g=compile_graph(text,dict(nodes=nodes,units=units),catalog=catalog)
            incorporate(st,g,text,source,'real','peer',at)
        counts={}
        for history,obj in [('related','甲'),('unrelated','乙')]:
            st=initial()
            cue(st,'亮','first',0,'甲')
            cue(st,'亮','question',0,'甲','ask')
            original=next(iter(st['memories']))
            before=strength(st['memories'][original],3*86400)
            cue(st,'暖','new',3*86400,obj)
            result=think(st,3*86400)
            counts[history]=(before,strength(st['memories'][original],3*86400),bool(result))
        self.assertLess(counts['related'][0],.20)
        self.assertTrue(counts['related'][2])
        self.assertFalse(counts['unrelated'][2])
        self.assertEqual(counts['unrelated'][0],counts['unrelated'][1])

    def test_worker_insertion_restart_and_delivery(self):
        for inserted,expected in [('Z',1),('~A',0)]:
            with self.subTest(inserted=inserted),tempfile.TemporaryDirectory() as folder:
                subject=Subject(Path(folder),full_config={'dynamics':{'enable_web_grounded_reasoning':True}})
                def install(s):
                    def mock(session,source,payload,prompt,purpose,origin,stim,cap,validate):
                        self.assertEqual(purpose,'information_intake_v1')
                        m=json.loads(payload)
                        raw=packet(m['fragment'],m.get('catalog',{}))
                        validate(raw)
                        return dict(status='interpreted',proposal=raw,call_id='read_'+source)
                    return patch.object(s.k.symbolizer,'_request',side_effect=mock)
                def until(s,predicate,limit=40):
                    steps=[]
                    for i in range(limit):
                        step=s.turn()
                        steps.append(step.get('action'))
                        if predicate(step):return steps
                    self.fail(str(steps))
                try:
                    with install(subject):
                        for t in ['A>B','A']:
                            subject.orch.cognition.accept_web(t)
                            until(subject,lambda r:r.get('action')=='integrate_reasoning_memory')
                        until(subject,lambda r:r.get('action')=='consider_accessible_evidence')
                        self.assertFalse(subject.messages())
                        receipt=subject.orch.cognition.accept_web(inserted)
                        self.assertFalse(subject.messages())
                        until(subject,lambda r:r.get('action')=='integrate_reasoning_memory')
                finally:subject.close()
                subject=Subject(Path(folder))
                try:
                    with install(subject):
                        for _ in range(7):subject.turn()
                        self.assertFalse(subject.messages())
                        state=subject.k.reasoning.state(subject.session)
                        self.assertEqual(len(state['memories']),3)
                        self.assertFalse(state['expressions'])
                        subject.k.ingest(subject.session,receipt['inbound_event_id'],inserted)
                        for _ in range(3):subject.turn()
                        self.assertEqual(subject.k.reasoning.state(subject.session),state)
                        if expected:
                            subject.orch.cognition.accept_web('B?')
                            until(subject,lambda r:r.get('action')=='express_reasoned_conclusion')
                            self.assertIn('B',subject.messages()[-1]['content'])
                            subject.orch.cognition.accept_web('~A')
                            until(subject,lambda r:r.get('action')=='express_reasoned_conclusion')
                            self.assertEqual(len(subject.messages()),2)
                            self.assertIn('不能确定',subject.messages()[-1]['content'])
                finally:subject.close()
