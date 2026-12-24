import copy
import json
import sqlite3
import unittest
from types import SimpleNamespace

from psyche.quiet_memory import CAPACITY, _competition_episode, advance, episodes, perspective, review_recalled_premise, select


def item(name, times, cues=()):
    return dict(quote=name, sources=[name], traces=[(t,1.) for t in times],
                cues=set(cues), world='example', peer_topic=None)


class QuietMemoryTests(unittest.TestCase):
    def test_private_review_needs_accessible_grounded_premises_and_can_revise(self):
        fact = dict(head='+A',body=[],quote='看到 A',sources=['receipt-a'],world='w',traces=[(100,1.)])
        other = dict(fact,head='+B',quote='看到 B',sources=['receipt-b'])
        rule = dict(fact,head='+C',body=['+A','+B'],quote='得出 C',sources=['instruction'])
        state = dict(memories=dict(a=fact,r=rule),disputed={})
        focus = dict(quote='看到 A',sources=['receipt-a'])
        original = copy.deepcopy(state)
        gap = review_recalled_premise(state,focus,[],100)
        self.assertEqual((gap['status'],gap['missing']),('missing_premise',['+B']))
        self.assertEqual(state,original)
        self.assertIsNone(review_recalled_premise(state,focus,[gap],100))
        repeat = review_recalled_premise(state,focus,[gap],100,include_unchanged=True)['operation_trace']
        self.assertFalse(repeat['result']['assessment_changed'])
        self.assertFalse(repeat['result']['new_evidence'])
        self.assertFalse(repeat['result']['proof_published'])
        self.assertEqual(repeat['result']['missing_atoms'], ['+B'])
        state['memories']['b'] = other
        found = review_recalled_premise(state,focus,[gap],100)
        self.assertEqual((found['status'],found['evidence']),('supported',['a','b','r']))
        trace = found['operation_trace']
        self.assertEqual(trace['result']['before_status'], 'missing_premise')
        self.assertTrue(trace['result']['assessment_changed'])
        self.assertEqual([(i['id'],i['source_id'],i['quote']) for i in trace['inputs']],
                         [('r','instruction','得出 C'),('a','receipt-a','看到 A'),('b','receipt-b','看到 B')])
        state['memories']['neg'] = dict(other,head='-B',sources=['counter'])
        state['disputed'] = {'B':['neg','b']}
        conflict = review_recalled_premise(state,focus,[found],100)
        self.assertEqual(conflict['status'],'conflict')
        self.assertIn('counter',conflict['sources'])
        self.assertIsNone(review_recalled_premise(state,dict(focus,sources=['invented']),[],100))
        self.assertIsNone(review_recalled_premise(state,focus,[],100+365*86400))

    def test_old_repeated_can_displace_something_just_seen_and_archive_is_intact(self):
        items = {str(i):item(str(i), [0, 1800, 3600]) for i in range(CAPACITY)}
        items['just now'] = item('just now', [7200])
        archive = copy.deepcopy(items)
        active, _ = select(items, {}, 7200)
        self.assertEqual(len(active), CAPACITY)
        self.assertNotIn('just now', active)
        self.assertEqual(items, archive)
        self.assertEqual(select(items, {}, 365*86400), ([], None))

    def test_one_utterance_does_not_take_a_slot_per_role_or_escape_recent_inhibition(self):
        variants = {str(i):dict(item('同一份陈述', [100]), sources=['one'], cues={str(i)})
                    for i in range(CAPACITY+2)}
        independent = dict(item('同一份陈述',[100]),sources=['another'])
        items = {**variants, 'independent':independent, 'elsewhere':item('别的经历',[100])}
        active, first = select(items,{},100.)
        self.assertEqual(len(active),3)
        self.assertIn('independent',active)
        self.assertIn('elsewhere',active)
        self.assertEqual(first['id'],'0')
        prior = dict(history=[first], active=active, practice={'0':[100.]})
        active, recalled = select(items,prior,101.,persistence=0.,adopt=lambda event,_: event['id']!='0')
        self.assertIn(recalled['id'],('independent','elsewhere'))
        self.assertFalse(set(variants).intersection(active)-{'0'})
        self.assertEqual(len(items),CAPACITY+4)

    def test_review_tracks_original_quote_sources_and_the_latest_assessment(self):
        trigger = dict(head='+A',body=[],quote='见到甲',quote_source='first-a',
                       sources=['first-a','later-a'],world='w',traces=[(100,1.)])
        rule = dict(head='+C',body=['+A','+B'],quote='记录丙',quote_source='first-rule',
                    rule_quote='如果见到甲且机器通电，就记录丙。',rule_quote_source='complete-rule',
                    sources=['first-rule','complete-rule','latest-rule'],world='w',traces=[(100,1.)])
        state = dict(memories={'a':trigger,'r':rule},disputed={},
                     atoms={'+B':{'roles':{'patient':'machine'},'predicate':'on'}},
                     terms={'machine':{'label':'机器'},'on':{'label':'通电'}})
        focus = dict(quote=trigger['quote'],sources=['first-a'])
        gap = review_recalled_premise(state,focus,[],100)
        trace = gap['operation_trace']
        self.assertEqual(trace['inputs'], [
            {'kind':'conditional_rule','id':'r','source_id':'complete-rule','quote':rule['rule_quote']},
            {'kind':'review_evidence','id':'a','source_id':'first-a','quote':trigger['quote']},
        ])
        self.assertEqual(trace['result']['missing_terms'], ['机器 · 通电'])
        state['memories']['b'] = dict(head='+B',body=[],quote='机器通电',sources=['old-b','later-b'],
                                      world='w',traces=[(100,1.)])
        resolved = review_recalled_premise(state,focus,[gap],100)
        legacy = resolved['operation_trace']['inputs'][-1]
        self.assertEqual(legacy['source_refs'], ['old-b','later-b'])
        self.assertNotIn('source_id', legacy)
        del state['memories']['b']
        again = review_recalled_premise(state,focus,[gap,resolved],100)
        self.assertEqual(again['operation_trace']['result']['before_status'], 'supported')
        self.assertTrue(again['operation_trace']['result']['assessment_changed'])

    def test_practice_and_concern_change_later_selection_without_new_evidence(self):
        items = {'a':item('other', [0]), 'b':item('important topic', [0])}
        now = 48*3600
        # Same archive in both branches. At this interval one isolated exposure
        # has fallen below spontaneous access. Use repeated real exposures.
        for memory in items.values():
            memory['traces'] *= 2
        self.assertEqual(select(items, {}, now)[1]['id'], 'a')
        self.assertEqual(select(items, {}, now, ['important'])[1]['id'], 'b')
        practised = {'practice':{'b':[0, 3600, 7200]}}
        event = select(items, practised, now)[1]
        self.assertEqual(event['id'], 'b')
        self.assertGreater(event['practice_gain'], event['recent_inhibition'])
        self.assertEqual(items['b']['sources'], ['important topic'])

    def test_cue_revives_a_background_item_then_immediate_repeat_competes(self):
        items = {'a':item('first', [10], ['cue']), 'b':item('second', [0], ['cue']),
                 'c':item('other', [10])}
        attention = {'history':[{'id':'a','at':10}], 'practice':{'a':[10]}, 'active':['a']}
        event = select(items, attention, 45)[1]
        self.assertEqual(event['id'], 'b')
        self.assertEqual(event['from_id'], 'a')
        items['b']['sources'] = items['a']['sources']
        self.assertEqual(select(items, attention, 45)[1]['id'], 'c')

    def test_actual_episode_changes_competing_grounded_associations_without_resampling_on_poll(self):
        items = {'anchor':item('held', [100], ['anchor-cue']), 'a':item('A', [100], ['anchor-cue']),
                 'b':item('B', [100], ['anchor-cue']), 'off':item('unrelated', [100], ['off-cue'])}
        attention = {'history':[{'id':'anchor','at':100}], 'active':['anchor'], 'practice':{'anchor':[100]}}
        state = {'dialogue_time': {'last_contact': {'source':'contact-a', 'received':100.}}}
        one = select(items, attention, 100., episode=_competition_episode(state))[1]
        self.assertEqual(one['id'], 'b')
        restored = json.loads(json.dumps(state))
        replay = select(items, attention, 100., episode=_competition_episode(restored))[1]
        self.assertEqual(one, replay)
        restored['dialogue_time']['last_contact']['source'] = 'contact-d'
        two = select(items, attention, 100., episode=_competition_episode(restored))[1]
        self.assertEqual(two['id'], 'a')
        self.assertEqual(two['cue_sources'], ['held'])
        self.assertEqual(two['sources'], ['A'])
        self.assertLessEqual(abs(two['association_variation']['contribution']), .1 * two['exposure_strength'])
        items['off']['traces'] *= 3
        off = select(items, attention, 100., episode=_competition_episode(restored))[1]
        self.assertEqual(off['id'], 'off')
        self.assertNotIn('association_variation', off)

    def test_same_input_is_one_episode_and_disputed_or_conditional_records_stay_out(self):
        # A social assertion and its input graph share one source.
        fact = dict(head='+H', body=[], sources=['input'], quote='one', traces=[(10,1.)], cues=[], world='w')
        reasoning = {'memories':{'fact':fact,'conditional':dict(fact,body=['+A']),
                                 'disputed':dict(fact,head='-D')},'disputed':{'D':[]}}
        claim = dict(id='claim', status='active', mode='reported', source_kind='external',attribution='peer',
                     subject='topic', experienced_at=10, quote='one', source_id='input')
        state = dict(entities={'topic':{'name':'topic'}},assertions=[claim])
        result = episodes(reasoning,state,'peer')
        self.assertEqual(list(result), ['claim'])
        self.assertEqual(result['claim']['sources'], ['input'])

    def test_actual_time_releases_focus_without_another_input_or_cycle(self):
        from psyche.subject_cycle import in_cycle
        items = {'a':item('first', [0], ['object']), 'b':item('second', [0, 1], ['object'])}
        attention = {'history':[{'id':'a', 'at':1, 'at_cycle':52}], 'active':['a'],
                     'practice':{'a':[1]}, 'practice_cycles':{'a':[52]}}
        with in_cycle(52):
            self.assertIsNone(select(items, attention, 1, persistence=2.)[1])
            event = select(items, attention, 1801, persistence=2.)[1]
        self.assertEqual(event['id'], 'b')
        self.assertEqual((event['shared_cues'], event['cue_sources']), (['object'], ['first']))
        self.assertEqual(event['sources'], ['second'])
        self.assertEqual(len(attention['practice']['a']), 1)

    def test_released_memory_can_return_after_quiet_time_without_external_feedback(self):
        from psyche.subject_cycle import in_cycle

        c = sqlite3.connect(':memory:')
        self.addCleanup(c.close)
        c.execute('CREATE TABLE kernel_transitions(id,session_id,kind,detail_json,created_at)')
        c.execute('CREATE TABLE reasoning_inbox(session,source,origin,status)')
        c.execute("INSERT INTO reasoning_inbox VALUES('s','source','external','integrated')")
        c.execute("INSERT INTO reasoning_inbox VALUES('s','read','private_reading','integrated')")
        reason = {'memories': {}, 'disputed': {}}
        snapshots = []
        kernel = SimpleNamespace(reasoning=SimpleNamespace(state=lambda _: reason),
            social=SimpleNamespace(active=lambda *_: []), db=SimpleNamespace(_get_connection=lambda: c),
            save=lambda _, state, kind, detail: snapshots.append(json.dumps(state)))
        state = {'entities': {'bird': {'name':'青鸟'}}, 'needs': [], 'assertions': [
            dict(id='bird-shell', subject='bird', status='active', mode='reported', source_kind='external',
                 attribution='peer', experienced_at=100., source_id='source', quote='青鸟收藏贝壳。'),
        ]}
        state['quiet_memory'] = {'next_at':100., 'next_at_cycle':9999}
        with in_cycle(12):
            self.assertIsNone(advance(kernel,'s',state,'peer',99.))
            first = advance(kernel,'s',state,'peer',100.)
        self.assertEqual(first['focus']['at_cycle'], 12)
        self.assertEqual(first['focus']['retention_basis']['reason'], 'memory_basis_changed')
        self.assertIsNone(advance(kernel,'s',state,'peer',100.,persistence=.2))
        # A private reading draws focus away. There is no fresh peer message.
        reason['memories']['read'] = dict(head='+read',body=[],quote='弦的二倍频',world='音乐',sources=['read'],
                                          cues=[],traces=[(500.,1.)]*4)
        redirected = advance(kernel,'s',state,'peer',500.,persistence=0.)
        self.assertEqual(redirected['operation_trace']['inputs'][0]['source_kind'], 'private_reading')
        released = advance(kernel,'s',state,'peer',501.,persistence=0.)
        self.assertEqual(released['operation_trace']['result']['deactivated'], ['bird-shell'])
        state = json.loads(snapshots[-1])
        recovered = advance(kernel,'s',state,'peer',4100.,persistence=0.)
        self.assertEqual(recovered['focus']['retention_basis']['reason'], 'accessibility_renewed')
        trace = recovered['operation_trace']
        self.assertEqual(trace['inputs'][0]['source_kind'], 'external')
        self.assertEqual(trace['result']['activity_origin'], 'internal_recollection')
        self.assertFalse(trace['result']['new_evidence'])
        self.assertFalse(trace['result']['expression_selected'])

    def test_old_inference_surfaces_from_a_shared_cue_without_becoming_evidence(self):
        from psyche.conversation_recollection import internal_episodes
        from psyche.kernel_reasoning_cycle import record_inferences

        c = sqlite3.connect(':memory:')
        self.addCleanup(c.close)
        c.executescript("""CREATE TABLE kernel_transitions(id PRIMARY KEY,session_id,kind,detail_json,created_at);
            CREATE TABLE reasoning_inbox(session,source,origin,status,speaker,world,received);
            INSERT INTO reasoning_inbox VALUES
                ('s','a','external','integrated','peer','w',20),
                ('s','r','external','integrated','peer','w',30),
                ('s','cue','external','integrated','peer','w',95);""")
        premise = dict(head='+A',body=[],quote='它在动',sources=['a'],world='w',traces=[(20,1.)],cues=[])
        rule = dict(head='+B',body=['+A'],quote='纸鹤越过门槛',sources=['r'],world='w',traces=[(30,1.)],
                    cues=['crane'],term_refs=['crane'])
        cue = dict(head='+C',body=[],quote='看见纸鹤',sources=['cue'],world='w',traces=[(95,1.)],cues=['crane'])
        reason = dict(memories={'a':premise,'r':rule,'cue':cue},terms={'crane':dict(label='纸鹤',world='w')})
        proposal = dict(head='+B',proof=['a','r'],sources=['a','r'],quote=rule['quote'],inferred=True)
        record_inferences(c,'s',reason,{'p':proposal},40)
        record_inferences(c,'s',reason,{'p':proposal},41)
        inspiration, = c.execute("SELECT id,created_at FROM kernel_transitions").fetchall()
        self.assertEqual(inspiration[1], 40)

        def save(_, _state, kind, detail):
            c.execute('INSERT INTO kernel_transitions VALUES (?,?,?,?,?)', ('recalled','s',kind,json.dumps(detail),100))

        kernel = SimpleNamespace(reasoning=SimpleNamespace(state=lambda _: reason),
            social=SimpleNamespace(active=lambda *_: []), db=SimpleNamespace(_get_connection=lambda: c), save=save)
        state = {'entities': {}, 'needs': [], 'quiet_memory': {
            'history': [{'id':'cue','at':95}], 'active': ['cue'], 'practice': {'cue':[95]}}}
        original = copy.deepcopy(reason)
        result = advance(kernel,'s',state,'peer',100.,persistence=0.)
        focus = result['focus']
        self.assertEqual(focus['internal_experience_origin'], 'internal_inference')
        self.assertEqual(focus['experience_sources'], [inspiration[0],'a','r'])
        self.assertEqual(focus['shared_cues'], ['crane'])
        self.assertFalse(result['operation_trace']['result']['new_evidence'])
        self.assertEqual(reason, original)
        recalled, = internal_episodes(kernel,'s',101,speaker='peer',world='w')
        self.assertEqual(recalled['source_id'], inspiration[0])
        self.assertEqual(list(internal_episodes(kernel,'s',40,speaker='peer',world='w')), [])
        self.assertEqual(list(internal_episodes(kernel,'s',101,speaker='peer',world='elsewhere')), [])
        self.assertEqual(list(internal_episodes(kernel,'s',101,speaker='someone_else',world='w')), [])

    def test_drift_can_stay_private_even_with_an_association(self):
        items={'p':item('peer quote',[10]),'m':item('material',[20],['topic'])}
        items['p'].update(peer_topic='topic',world=None)
        state={'needs':[dict(id='q',mode='inquiry',status='waiting',contacts=[
            dict(success=False,receipt_id='material')])]}
        history=[{'id':'p'}]
        event={'id':'m','shared_cue':True,'at':80}
        self.assertIsNone(perspective(state,items,history,event))
        state['needs'][0]['contacts'][0]['success']=True
        result=perspective(state,items,history,event)
        self.assertEqual((result['read_source'],result['peer_source']),('material','peer quote'))
        trace = result['operation_trace']
        self.assertEqual([(i['id'], i['quote']) for i in trace['inputs']], [('p','peer quote'),('m','material')])
        self.assertFalse(trace['result']['question_sent'])
        state['needs'][0]['status']='satisfied'
        self.assertIsNone(perspective(state,items,history,event))

    def test_a_supported_older_trace_outlasts_an_isolated_newer_one(self):
        records = {}
        for mid, ts, cues in [('used', 0, ['seed']), ('again', 60, ['seed']), ('isolated', 3600, [])]:
            records[mid] = dict(head='+'+mid, body=[], sources=[mid], quote=mid, traces=[(ts,1.)], cues=cues, world='w')
        state = {'entities':{}, 'assertions':[]}
        items = episodes({'memories':records, 'expressions':{'x':{'proof':['used','again']}}},state,'p')
        active, _ = select(items, {}, 4*3600)
        self.assertIn('used',active)
        self.assertNotIn('isolated',active)
        self.assertIn('isolated',records)

    def test_private_card_can_prompt_a_question_using_the_actual_peer_quote_source(self):
        items = {'report': item('两张地图画法不同', [20]), 'reading': item('地图投影', [10], ['maps'])}
        items['report'].update(peer_topic='maps', sources=['older-mention', 'peer-turn'], peer_source='peer-turn')
        items['reading']['sources'] = ['shelf-receipt']
        state = {'needs': [], 'private_study': {'reading': {'geo1': {'source': 'shelf-receipt'}}}}
        event = dict(id='report', shared_cue=True, at=60)
        basis = perspective(state, items, [{'id':'reading'}], event)
        self.assertEqual((basis['study_card'], basis['peer_source'], basis['read_source']),
                         ('geo1','peer-turn','shelf-receipt'))
        self.assertNotIn('inquiry_id', basis)
        self.assertFalse(basis['operation_trace']['result']['question_sent'])
        state['needs'].append(dict(id='closed', mode='inquiry', status='superseded',
                                   contacts=[dict(receipt_id='shelf-receipt', success=True)]))
        self.assertIsNone(perspective(state, items, [{'id':'reading'}], event))
