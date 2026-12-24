"""Expression variation, identity, scope and correction in the existing kernel."""
import unittest
from tests import test_local_cognitive_kernel as fixtures
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class ConceptReferenceTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.LocalKernelTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.kernel;self.s=self.f.session
        self.f.orch.ego.config.remote_calls_enabled=False

    def adopt(self,source,text,entity,*,value=None,context=None,question=False):
        p={'entities':[entity]}
        if value is not None:p['assertions']=[{'subject':entity['id'],'predicate':'process','value':value,'quote':text,'mode':'reported','context':context or {}}]
        if question:p['needs']=[{'subject':entity['id'],'predicate':'process','mode':'answer','quote':text,'context':context or {}}]
        self.k.adopt(self.s,source,text,p,'declared-local-language-fixture')
        return self.k.state(self.s)

    def seed(self):
        state=self.adopt('first','光合作用利用光能合成有机物。',{'id':'p','kind':'concept','name':'光合作用'},value='利用光能合成有机物')
        return next(e['id'] for e in state['entities'].values() if e.get('name')=='光合作用')

    def frame(self,state,subject,context=None):
        return self.k.meaning.frame(state,{'id':'q','subject':subject,'predicate':'process','mode':'answer','internal':True,
            'source_id':'q','quote':'它是怎么工作的？','context':context or {}})

    def test_new_expression_reaches_same_knowledge_and_goal_after_restart(self):
        eid=self.seed()
        self.adopt('alias','这里说的光能转食物，是指刚才的那个过程。',
            {'id':eid,'kind':'concept','name':'光能转食物','surface':'光能转食物','quote':'这里说的光能转食物，是指刚才的那个过程。'})
        self.k=self.f.orch.local_kernel=LocalCognitiveKernel(self.f.orch)
        state=self.adopt('question','光能转食物是怎么回事？',{'id':'fresh-model-id','kind':'concept','name':'光能转食物'},question=True)
        need=next(n for n in state['needs'] if n['source_id']=='question')
        self.assertEqual(need['subject'],eid)
        self.assertEqual(self.k.meaning.frame(state,need)['evidence'][0]['text'],'利用光能合成有机物')
        self.assertEqual(state['entities'][eid]['name'],'光合作用')
        self.assertEqual(len(state['entities']),1)

    def test_description_retrieves_without_canonical_name_and_does_not_merge(self):
        eid=self.seed();before=self.k.state(self.s)
        result=self.k.relevant_symbols(self.s,'那个利用光能合成有机物的过程是什么？')
        candidate=next(e for e in result['entities'] if e['id']==eid)
        self.assertEqual(candidate['retrieval_basis']['kind'],'description_or_concern')
        self.assertEqual(self.k.state(self.s),before)

    def test_unsourced_name_is_not_learned_as_an_expression(self):
        eid=self.seed();self.adopt('bad','讨论刚才的过程。',{'id':eid,'kind':'concept','name':'不存在的别名'})
        self.assertNotIn('不存在的别名',self.k.concepts.forms(self.k.state(self.s)['entities'][eid]))

    def test_unseen_wording_can_receive_small_recent_meaning_shortlist(self):
        eid=self.seed()
        result=self.k.relevant_symbols(self.s,'把太阳变成吃的那个东西呢？')
        self.assertIn(eid,{e['id'] for e in result['entities']})
        self.assertLessEqual(len(result['entities']),8)

    def test_proven_same_referent_edges_do_not_create_false_name_ambiguity(self):
        eid=self.seed();state=self.k.state(self.s)
        state['entities']['source-ref']={'id':'source-ref','kind':'concept','name':'光合作用','identity_basis':'source_scoped_reference'}
        state['relations'].append({'subject':eid,'predicate':'same_referent','value':'source-ref','status':'active'})
        self.k.save(self.s,state,'declared_reference_fixture',{})
        state=self.adopt('q','光合作用的作用？',{'id':'fresh','kind':'concept','name':'光合作用'},question=True)
        need=next(n for n in state['needs'] if n['source_id']=='q')
        self.assertEqual(need['subject'],eid)
        self.assertNotEqual(need.get('response_kind'),'clarify_request')

    def test_shared_correspondence_correction_survives_older_copy(self):
        eid=self.seed();self.adopt('alias','把这个叫做供能过程。',{'id':eid,'kind':'concept','name':'供能过程'})
        home=self.s+'-home';self.k.continuity.share(self.s,home)
        older=self.k.state(self.s)['entities'][eid]
        state=self.k.state(self.s)
        state['entities'][eid]['designations'][-1].update(status='superseded',revised_at=123,superseded_by='correction')
        self.k.save(self.s,state,'declared_correction_fixture',{});self.k.continuity.share(self.s,home)
        shared=self.k.state(home)['entities'][eid]
        self.k.concepts.merge_forms(shared,older)
        self.assertNotIn('供能过程',self.k.concepts.forms(shared))

    def test_persona_name_can_replace_initial_role_placeholder(self):
        self.adopt('placeholder','正在启动。',{'id':'self','kind':'person','role':'self','name':'self'})
        state=self.adopt('persona_fixture','我是 phi。',{'id':'self','kind':'person','role':'self','name':'phi'})
        self.assertEqual(state['entities'][state['self_id']]['name'],'phi')

    def test_same_name_in_two_worlds_remains_two_referents(self):
        first=self.adopt('real','阿青是园艺师。',{'id':'a','kind':'person','name':'阿青'},value='园艺师')
        real=next(iter(first['entities']))
        state=self.adopt('fiction','《星园》中的阿青能制造恒星。',{'id':real,'kind':'person','name':'阿青','context':{'world':'小说《星园》'}},value='制造恒星')
        fictional=next(e['id'] for e in state['entities'].values() if e.get('context'))
        self.assertNotEqual(real,fictional)
        self.assertEqual(self.frame(state,real)['evidence'][0]['text'],'园艺师')
        self.assertEqual(self.frame(state,fictional)['evidence'][0]['text'],'制造恒星')
        meanings=self.frame(state,fictional)['speech_meanings']
        self.assertTrue(any('小说《星园》' in m['text'] for m in meanings))

    def test_conditions_and_times_coexist_and_only_matching_scope_is_revised(self):
        eid=self.seed()
        self.adopt('night','夜间这个过程主要受限于光照。',{'id':eid,'kind':'concept','name':'光合作用'},value='受限',context={'time':'夜间'})
        self.adopt('day','白天这个过程进行。',{'id':eid,'kind':'concept','name':'光合作用'},value='进行',context={'time':'白天'})
        state=self.adopt('revised','夜间在补光条件下这个过程可以进行。',{'id':eid,'kind':'concept','name':'光合作用'},value='可以进行',context={'time':'夜间','condition':'补光'})
        self.assertEqual(len([a for a in state['assertions'] if a['status']=='active']),4)
        frame=self.frame(state,eid,{'time':'夜间','condition':'补光'})
        self.assertTrue(any('补光' in m['text'] for m in frame['speech_meanings']))
        unqualified=self.frame(state,eid)
        self.assertEqual([e['text'] for e in unqualified['evidence']],['利用光能合成有机物'])
        state=self.adopt('day-correction','白天过热时也会受抑制，这是对白天判断的纠正。',{'id':eid,'kind':'concept','name':'光合作用'},value='受抑制',context={'time':'白天'})
        self.assertEqual(next(a['status'] for a in state['assertions'] if a['source_id']=='day'),'superseded')
        self.assertEqual(next(a['status'] for a in state['assertions'] if a['source_id']=='night'),'active')

    def test_scoped_statement_cannot_escape_through_unscoped_entity(self):
        eid=self.seed()
        entity={'id':eid,'kind':'concept','name':'光合作用'}
        world={'world':'假设世界'}
        self.adopt('story','在这个假设世界里光合作用不需要光。',entity,value='不需要光',context=world)
        self.adopt('unsupported-conditional','在这个假设世界里，如果有红光，光合作用可以进行。',
                   entity,value='可以进行',context=world)
        state=self.adopt('invented-world','假设明天有红光，光合作用可以进行。',
                         entity,value='可以进行',context={'world':'假设明天'})
        self.assertNotIn('不需要光',[e['text'] for e in self.frame(state,eid)['evidence']])
        self.assertEqual([e['text'] for e in self.frame(state,eid,world)['evidence']],['不需要光'])
        claim=next(a for a in state['assertions'] if a['source_id']=='unsupported-conditional')
        self.assertEqual(claim['adoption_gap'],'qualification_not_in_value')
        claim=next(a for a in state['assertions'] if a['source_id']=='invented-world')
        self.assertEqual(claim['adoption_gap'],'qualification_not_in_value')

    def test_condition_wording_uses_same_referent_then_recalls_without_language(self):
        eid=self.seed()
        state=self.adopt('blue','在蓝光照射条件下，这个过程会释放氧气。',{'id':eid,'kind':'concept','name':'光合作用'},value='释放氧气',context={'condition':'在蓝光照射条件下'})
        symbol=next(c for c in self.k.concepts.context_catalog(state).values() if c['dimension']=='condition')
        text='开着蓝灯时会怎样？'
        self.k.adopt(self.s,'bind-condition',text,{'entities':[{'id':eid,'kind':'concept','name':'光合作用'}],
            'needs':[{'subject':eid,'predicate':'process','mode':'answer','quote':text,
                'context':{'condition':'开着蓝灯时'},'context_refs':{'condition':symbol['id']}}]},'declared-local-context-fixture')
        self.k=self.f.orch.local_kernel=LocalCognitiveKernel(self.f.orch)
        state=self.adopt('query-condition','开着蓝灯时会怎样？',{'id':eid,'kind':'concept','name':'光合作用'},question=True,context={'condition':'开着蓝灯时'})
        need=next(n for n in state['needs'] if n['source_id']=='query-condition')
        self.assertEqual(need['context']['condition'],'在蓝光照射条件下')
        self.assertEqual(need['context_refs']['condition'],symbol['id'])
        self.assertIn('释放氧气',[e['text'] for e in self.k.meaning.frame(state,need)['evidence']])

    def test_same_relative_time_word_on_different_days_preserves_two_experiences(self):
        from models.schemas import InboundEventRecord
        eid=self.seed()
        for source,stamp,value in [('day-one',1794787200,'运行'),('day-two',1794873600,'停止')]:
            text='昨天这个过程'+value+'。'
            self.k.db.save_inbound_event(InboundEventRecord(event_id=source,channel='qq',bot_account='10000',sender_id='20000',
                session_type='private',platform_message_id=source,content=text,timestamp=stamp,raw_data={}))
            self.k.adopt(self.s,source,text,{'entities':[{'id':eid,'kind':'concept','name':'光合作用'}],
                'assertions':[{'subject':eid,'predicate':'state','value':value,'quote':text,'mode':'reported','time_ref':{'days_ago':1}}]},'declared-time-fixture')
        claims=[a for a in self.k.state(self.s)['assertions'] if a['predicate']=='state']
        self.assertEqual(len({a['context']['time'] for a in claims}),2)
        self.assertTrue(all(a['status']=='active' for a in claims))

    def test_undated_document_yesterday_is_not_the_readers_yesterday(self):
        eid=self.seed();text='材料中说昨天停止了。'
        self.k.adopt(self.s,'document',text,{'entities':[{'id':eid,'kind':'concept','name':'光合作用'}],
            'assertions':[{'subject':eid,'predicate':'state','value':'停止','quote':text,'mode':'reported','time_ref':{'days_ago':1}}]},
            'declared-document-fixture',source_kind='tool_observation')
        claim=next(a for a in self.k.state(self.s)['assertions'] if a['source_id']=='document')
        self.assertEqual(claim['time_basis']['status'],'unresolved_document_time')
        self.assertNotIn('experienced_at',claim['time_basis'])

    def test_ambiguous_expression_selects_clarification_not_arbitrary_memory(self):
        first=self.seed()
        state=self.adopt('other','化学合成是另一个过程。',{'id':'other','kind':'concept','name':'化学合成'},value='另一种供能方式')
        second=next(e['id'] for e in state['entities'].values() if e.get('name')=='化学合成')
        for eid,source in [(first,'one'),(second,'two')]:
            self.adopt(source,'这个过程也叫供能过程。',{'id':eid,'kind':'concept','name':'供能过程'})
        state=self.adopt('ambiguous','供能过程是什么？',{'id':'fresh','kind':'concept','name':'供能过程'},question=True)
        need=next(n for n in state['needs'] if n['source_id']=='ambiguous')
        self.assertEqual(need['response_kind'],'clarify_request')
        self.assertCountEqual(state['entities'][need['subject']]['reference_candidates'],[first,second])

    def test_feedback_corrects_correspondence_without_erasing_prior_experience(self):
        first=self.seed()
        state=self.adopt('other','化学合成是另一种供能方式。',{'id':'other','kind':'concept','name':'化学合成'},value='另一种供能方式')
        second=next(e['id'] for e in state['entities'].values() if e.get('name')=='化学合成')
        self.adopt('ungrounded','化学合成是另一个过程。',{'id':second,'kind':'concept','name':'化学合成'},value='需要光照')
        self.adopt('wrong','我把刚才那个叫做供能过程。',{'id':first,'kind':'concept','name':'供能过程'})
        self.adopt('correction','刚才的供能过程指化学合成，不是光合作用。',{'id':second,'kind':'concept','name':'供能过程','revises_reference':'wrong'})
        self.k=self.f.orch.local_kernel=LocalCognitiveKernel(self.f.orch)
        state=self.adopt('again','供能过程是什么？',{'id':'fresh','kind':'concept','name':'供能过程'},question=True)
        need=next(n for n in state['needs'] if n['source_id']=='again')
        self.assertEqual(need['subject'],second)
        self.assertTrue(any(b['source_id']=='wrong' and b['status']=='superseded' for b in state['entities'][first]['designations']))
        self.assertEqual([e['text'] for e in self.k.meaning.frame(state,need)['evidence']],['另一种供能方式'])
        claim=next(a for a in state['assertions'] if a['source_id']=='ungrounded')
        self.assertEqual(claim['adoption_gap'],'value_not_grounded_in_quote')

    def test_learned_expression_recalls_older_episode_without_crossing_speakers(self):
        from models.schemas import InboundEventRecord
        eid=self.seed();self.adopt('alias','这个也叫吃阳光的过程。',{'id':eid,'kind':'concept','name':'吃阳光的过程'})
        for event,text,stamp,sender in [('old','昨天讨论过光合作用。',1,'20000'),('other','光合作用属于另一个人的经历。',2,'30000')]+[
            (f'filler-{i}','当天在散步。',i+3,'20000') for i in range(9)]+[('now','还记得吃阳光的过程吗？',30,'20000')]:
            self.k.db.save_inbound_event(InboundEventRecord(event_id=event,channel='qq',bot_account='10000',sender_id=sender,
                session_type='private',platform_message_id=event,content=text,timestamp=stamp,raw_data={}))
        self.k=self.f.orch.local_kernel=LocalCognitiveKernel(self.f.orch)
        evidence=self.k.recall.evidence({'source_id':'now','predicate':'memory','recall':{'terms':['吃阳光的过程']}})
        self.assertEqual([e['source_id'] for e in evidence],['old'])
        self.assertEqual(evidence[0]['retrieval_match'],'learned_designation_candidate')
        self.assertEqual(evidence[0]['reference_basis']['吃阳光的过程']['referent'],eid)


if __name__=='__main__':unittest.main()
