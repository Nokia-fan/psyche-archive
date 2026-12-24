import json
from contextlib import closing, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
import sqlite3
from unittest.mock import patch

from psyche import private_study as study
from psyche.conversation_runtime import ConversationRuntime
from psyche.resident_personal_activity import ResidentPersonalActivity
from psyche.subject_cycle import in_cycle, install
from tools.blackbox_cognition import Subject
from tools.conversation_kernel_host import load_persona


class PrivateStudyTests(unittest.TestCase):
    def test_recovery_binds_two_clocks_by_action_and_preserves_close_distinct_reads(self):
        cid, card = next(iter(study.shelf().items()))
        raw_read = dict(kind='study_reading', card=cid, source='original', previously_read=True)
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('create table kernel_transitions(id,session_id,kind,detail_json,created_at)')
            db.execute('create table reasoning_inbox(session,source,text,status,origin)')
            db.execute('insert into reasoning_inbox values (?,?,?,?,?)',
                       ('s','original',study.material(card),'integrated','private_reading'))
            for action, start, commit in [('one',100.,101.),('two',100.1,101.1)]:
                choice = dict(action_id=action, choice=dict(kind='study_reading', offer=dict(card_id=cid)))
                db.execute('insert into kernel_transitions values (?,?,?,?,?)',
                           ('select-'+action,'s','subject_behavior_selected',json.dumps(choice),start))
                db.execute('insert into kernel_transitions values (?,?,?,?,?)',
                           ('read-'+action,'s','private_study_advanced',json.dumps(dict(raw_read,shared_action_id=action)),commit))
            book = dict(reading={cid:dict(source='original')}, reading_activity={cid:[85.,100.,100.1,101.,101.1]},
                        reading_activity_restored=True, reread_access_restored=True)
            kernel = SimpleNamespace(db=SimpleNamespace(_get_connection=lambda: nullcontext(db)))
            state = dict(private_study=book)
            restored = study.restore_reading_activity(kernel,'s',state,103.)
            self.assertEqual(restored['bound_commit_entries'],2)
            self.assertEqual(book['reading_activity'][cid],[85.,100.,100.1])
            self.assertEqual({x['reading_receipt_id'] for x in restored['reading_receipts']},{'read-one','read-two'})
            self.assertIsNone(study.restore_reading_activity(kernel,'s',state,104.))

    def test_real_reread_restores_only_encoded_source_wording_and_fades(self):
        from psyche.grounded_reasoning import incorporate, initial
        from psyche.information_intake import compile_graph
        from tests.test_information_intake import PACKET, TEXT

        state = initial()
        incorporate(state, compile_graph(TEXT, PACKET), TEXT, 'original', 'world', None, 100.)
        left, right = TEXT.split('木盒')
        later = 40 * 86400.
        def answer(at, source, when, cue=left):
            return study.recall_excerpt(state, 'original', 'world', cue, right, when, 0.,
                                        rereading=dict(source=source, at=at))
        self.assertIsNone(answer(later, 'elsewhere', later))
        self.assertIsNone(answer(later + 1, 'original', later))
        self.assertEqual(answer(later, 'original', later), '木盒')
        self.assertIsNone(answer(later, 'original', later, '陌生开头'))
        self.assertIsNone(answer(later, 'original', later + 40 * 86400.))

    def test_exploration_separates_game_context_route_and_shared_recovery(self):
        traces = [dict(activity='solve_game', topic='game', activity_context='A', at=at)
                  for at in (0., 10., 20., 30.)]
        state = {'private_study': {'exploration_attention': traces}}
        drives = SimpleNamespace(eros_curiosity=.6, thanatos_nirvana=.2)

        def assess(method, context, at=180.):
            return study.exploration_appraisal(state, drives, .7, at, candidate={
                'kind': method, 'world': 'game', 'activity_context': context, 'compare_method_effort': True})

        repeated = assess('solve_game', 'A')
        new_route = assess('compare_game_openings', 'A')
        new_game = assess('solve_game', 'B')
        self.assertLess(repeated['curiosity'], new_route['curiosity'])
        self.assertLess(new_route['curiosity'], new_game['curiosity'])
        self.assertEqual(repeated['method_load'], new_game['method_load'])
        self.assertEqual(new_route['method_load'], 0.)
        self.assertEqual(new_route['recent_method_effort'], 0.)
        self.assertEqual(repeated['recent_method_effort'], new_game['recent_method_effort'])
        self.assertGreater(assess('solve_game', 'B', 30.)['recent_method_effort'],
                           new_game['recent_method_effort'])
        self.assertGreater(assess('solve_game', 'B', 30.)['holding'], new_game['holding'])
        self.assertEqual(new_game['holding'], drives.thanatos_nirvana)

    def test_game_with_no_certificate_cannot_borrow_previous_game_openings(self):
        book = {}
        study.investigate(book)
        with patch.object(study, 'solve_game', return_value=None):
            self.assertEqual(study.investigate(book)['kind'], 'game_unresolved')
        self.assertIsNone(study.compare_game_openings(book))

    def test_resident_restores_legacy_attention_before_first_opportunity(self):
        now = 500.
        drives = SimpleNamespace(eros_curiosity=.4,thanatos_nirvana=.2)
        candidate = dict(kind='study_reading',topic='旧主题')
        with TemporaryDirectory() as temp:
            path = Path(temp)
            with closing(Subject(path)) as subject:
                kernel, session = subject.k, subject.session
                state = kernel.state(session)
                book = state['private_study'] = {}
                for at, topic in [(10.,'旧主题'),*((30.+i,'别的工作') for i in range(10))]:
                    activity = dict(kind='study_reading',topic=topic,source=f'original-{at}')
                    study.note_work(book,activity,at)
                    with patch('time.time',return_value=at):
                        kernel.save(session,state,'private_study_advanced',activity)
                with patch('time.time',return_value=10.):
                    kernel.save('other-session',kernel.state('other-session'),
                                'private_study_advanced',dict(candidate,source='other-person'))
                self.assertTrue(study.wants_exploration(state,drives,.7,now,candidate=candidate))

            with closing(Subject(path)) as resumed, patch('time.time',return_value=now):
                kernel, session = resumed.k, resumed.session
                with patch.object(study,'advance') as perform:
                    load_persona(kernel,session)
                    load_persona(kernel,session)
                    perform.assert_not_called()
                state = kernel.state(session)
                first = study.exploration_appraisal(state,drives,.7,now,candidate=candidate)
                self.assertFalse(first['eligible'])
                self.assertEqual([source['source'] for source in first['repetition_sources']],['original-10.0'])
                self.assertEqual(len(state['private_study']['attention_history']),10)
                with kernel.db._get_connection() as db:
                    receipts = db.execute("""SELECT kind,COUNT(*) FROM kernel_transitions WHERE session_id=?
                        AND kind IN ('private_study_advanced','private_exploration_attention_restored')
                        GROUP BY kind""",(session,)).fetchall()
                self.assertEqual(dict(receipts),dict(private_study_advanced=11,private_exploration_attention_restored=1))

    def test_short_history_boundary_does_not_clear_live_exploration_pressure(self):
        book = {'exploration_attention':[]}
        state = {'private_study':book}
        drives = SimpleNamespace(eros_curiosity=.4,thanatos_nirvana=.2)
        candidate = dict(kind='study_reading',topic='圆周')
        study._remember_study_attention(None,'s',book,dict(kind='study_reading',topic='圆周',source='first'),1.)
        for slot in range(9):
            study._remember_study_attention(None,'s',book,dict(kind='study_reading',topic='别处'),100.+slot)
        before = study.exploration_appraisal(state,drives,.7,1120.,candidate=candidate)
        study._remember_study_attention(None,'s',book,dict(kind='study_reading',topic='第三处'),1120.)
        after = study.exploration_appraisal(state,drives,.7,1120.,candidate=candidate)
        self.assertEqual(len(book['attention_history']),10)
        self.assertNotIn('圆周',[item['topic'] for item in book['attention_history']])
        self.assertAlmostEqual(after['repetition'],.349,places=3)
        self.assertEqual(before['repetition'],after['repetition'])

    def test_same_source_repetition_is_diminished_and_legacy_receipts_restore_without_duplication(self):
        with TemporaryDirectory() as temp, closing(Subject(Path(temp))) as subject:
            kernel,session = subject.k,subject.session
            state = kernel.state(session)
            book = {'attention_history':[]}
            state['private_study'] = book
            for at,source in ((5.,'old-article'),(110.,'old-article'),(130.,'different-article')):
                event = dict(kind='test_reading',topic='不规则图形',source=source)
                study.note_work(book,event,at)
                with patch('time.time',return_value=at):
                    kernel.save(session,state,'private_study_advanced',event)
            study._remember_study_attention(kernel,session,book,dict(kind='study_reading',topic='另一处'),300.)
            reads = book['exploration_attention']
            self.assertEqual([item.get('source') for item in reads],['old-article','old-article','different-article',None])
            appraisal = study.exploration_appraisal(state,SimpleNamespace(eros_curiosity=.4,thanatos_nirvana=.1),
                .7,300.,candidate=dict(kind='study_reading',topic='不规则图形'))
            named = {item['source']:item for item in appraisal['repetition_sources']}
            full = study._attention_weight(300.,110.) + study._attention_weight(300.,5.)
            self.assertLess(named['old-article']['weight'],full)
            self.assertGreater(named['old-article']['weight'],study._attention_weight(300.,110.))
            self.assertEqual(named['old-article']['episodes'],2)
            self.assertEqual(named['different-article']['weight'],study._attention_weight(300.,130.))

    def test_old_topic_eventually_requalifies_at_the_same_multi_topic_work_cadence(self):
        book = {'exploration_attention':[]}
        state = dict(private_study=book,entities={},relations=[])
        drives = SimpleNamespace(eros_curiosity=.4,thanatos_nirvana=.2)
        old = dict(kind='study_reading',topic='旧主题')
        recent = dict(kind='study_reading',topic='尚未接触的主题')
        study._remember_study_attention(None,'s',book,dict(old,source='old'),0.)
        before_cutoff = None
        for at in range(452,int(study._ATTENTION_WINDOW)+453,452):
            older = study.exploration_appraisal(state,drives,.7,at,candidate=old)
            newcomer = study.exploration_appraisal(state,drives,.7,at,candidate=recent)
            self.assertTrue(newcomer['eligible'])
            if at==452:
                self.assertFalse(older['eligible'])
            if at<study._ATTENTION_WINDOW:
                before_cutoff = older
            study._remember_study_attention(None,'s',book,
                dict(kind='study_reading',topic='别的工作'+str(at),source='receipt-'+str(at)),float(at))
        self.assertGreater(before_cutoff['repetition'],0.)
        self.assertTrue(older['eligible'])
        self.assertEqual(older['repetition'],0.)
        self.assertLess(study._attention_weight(study._ATTENTION_WINDOW-.01,0.),1e-7)

    @staticmethod
    def tie_cards(*, count=2):
        return {str(i):dict(id=str(i),topic='内容'+str(i),batch=0,title='短文'+str(i),
                            url='https://example.invalid/'+str(i),
                            units=[dict(subject='文字',text='一段文字。')]) for i in range(count)}

    def test_exact_reread_tie_is_bound_to_real_experience_across_restart_and_polls(self):
        from psyche.grounded_reasoning import ident

        cards = self.tie_cards()
        now = 1_000_000.
        reading = {cid:dict(source='receipt-'+cid,trials=[]) for cid in cards}
        episode = dict(kind='external_contact',at=21.,source_id='incoming')
        with TemporaryDirectory() as temp, patch.object(study,'shelf',return_value=cards):
            with closing(Subject(Path(temp))) as subject:
                state = subject.k.state(subject.session)
                state['private_study'] = {'reading':reading,'reading_activity':{cid:[1.] for cid in cards}}
                state['dialogue_time'] = {'last_contact':{'source':'incoming','received':21.}}
                subject.k.save(subject.session,state,'test_retained_reading_tie',{})
                ranked = study.reading_options(state,state['private_study'],now)
            expected = sorted(reading,key=lambda cid:ident(['reading_revisit_tie_v1',episode,reading[cid]['source']]))
            self.assertEqual([row['card']['id'] for row in ranked],expected)
            self.assertEqual(ranked[0]['tie_break']['episode'],episode)
            with closing(Subject(Path(temp))) as subject:
                kernel,session = subject.k,subject.session
                state = kernel.state(session)
                book = state['private_study']
                for cycle in (2,9000):
                    with in_cycle(cycle):
                        self.assertEqual(study.reading_options(state,book,now),ranked)
                        later = study.reading_options(state,book,now+cycle)
                        self.assertEqual([row['tie_break'] for row in later],[row['tie_break'] for row in ranked])
                book['attention_history'] = [dict(activity='private_why_hypothesis',topic='猜想',at=now)]
                self.assertEqual(study.reading_options(state,book,now),ranked)
                drives = SimpleNamespace(eros_curiosity=.8,thanatos_nirvana=.1)
                appraisal = study.exploration_appraisal(state,drives,.2,now)
                self.assertEqual(appraisal['reading_tie_break']['finalist_count'],2)
                with patch.object(study,'read_card',return_value=(reading[expected[0]]['source'],True)):
                    event = study.work_on_readings(kernel,session,state,book,now,choice_appraisal=appraisal)
                self.assertEqual(event['card'],expected[0])
                self.assertEqual(event['voluntary_choice']['tie_break'],appraisal['reading_tie_break'])

    def test_first_reads_and_real_strength_keep_precedence_over_equal_rounding(self):
        cards = self.tie_cards()
        book = {'reading':{},'reading_activity':{'0':[1.],'1':[2.]}}
        state = dict(entities={},relations=[],private_study=book)
        with patch.object(study,'shelf',return_value=cards):
            options = study.reading_options(state,book,120000.)
            self.assertEqual([row['card']['id'] for row in options],['0','1'])
            self.assertFalse(any('tie_break' in row for row in options))
            book['reading'] = {cid:dict(source='receipt-'+cid,trials=[]) for cid in cards}
            options = study.reading_options(state,book,120000.)
            self.assertEqual([row['card']['id'] for row in options],['0','1'])
            self.assertGreater(options[0]['investment'],options[1]['investment'])
            self.assertEqual(round(options[0]['investment'],6),round(options[1]['investment'],6))
            self.assertFalse(any('tie_break' in row for row in options))

    def test_ineligible_old_sources_keep_their_actual_bounded_appraisal(self):
        cards = self.tie_cards(count=17)
        now = 1_000_000.
        book = dict(reading={cid:dict(source='source-'+cid,trials=[]) for cid in cards},
                    reading_activity={cid:[1.] for cid in cards},
                    attention_history=[dict(activity='study_reading',topic=cards['0']['topic'],at=now-10)])
        state = dict(entities={},relations=[],private_study=book)
        with patch.object(study,'shelf',return_value=cards):
            drives = SimpleNamespace(eros_curiosity=.6,thanatos_nirvana=.5)
            appraisal = study.exploration_appraisal(state,drives,.2,now)
            denied, = appraisal['reading_appraisals']['ineligible_rereads']
            self.assertEqual((denied['source'],denied['eligible']),('source-0',False))
            self.assertLess(denied['curiosity'],denied['holding'])
            self.assertEqual(appraisal['reading_appraisals']['eligible_count'],16)
            self.assertNotIn('0',appraisal['eligible_readings'])
            self.assertIn('reading_tie_break',appraisal)
            drives.eros_curiosity = .2
            no_choice = study.exploration_appraisal(state,drives,.2,now)
            ledger = no_choice['reading_appraisals']
            self.assertFalse(no_choice['eligible'])
            self.assertEqual((ledger['evaluated_count'],ledger['ineligible_reread_count']), (17,17))
            self.assertEqual(len(ledger['ineligible_rereads']),study._READING_APPRAISAL_LIMIT)
            self.assertTrue(all(item['holding']==.5 and not item['eligible'] for item in ledger['ineligible_rereads']))
            with TemporaryDirectory() as path, closing(Subject(Path(path))) as subject:
                selected = appraisal['selected_card']
                with patch.object(study,'read_card',return_value=('source-'+selected,True)):
                    event = study.work_on_readings(subject.k, subject.session, state, book, now,
                                                   choice_appraisal=appraisal)
            offered = event['voluntary_choice']['options']
            self.assertEqual({row['card'] for row in offered},set(appraisal['eligible_readings']))
            self.assertEqual(sum('investment' in row for row in offered),study._READING_APPRAISAL_LIMIT)
            self.assertTrue(all(row['original_source']=='source-'+row['card'] and row['revisit'] for row in offered))

    def test_legacy_exposure_migration_uses_completed_original_receipts_once(self):
        with TemporaryDirectory(prefix='phi-legacy-reread-') as raw:
            subject = Subject(Path(raw))
            base = time.time()
            try:
                kernel, session = subject.k, subject.session
                load_persona(kernel, session)
                runtime = ConversationRuntime(kernel, session, None, None)
                state = kernel.state(session)
                with patch('time.time', return_value=base):
                    first = study.advance(kernel, session, state, base)
                    for _ in range(8):
                        runtime.core.cycle.step()
                cid, source = first['card'], first['source']
                book = state['private_study']
                with patch('time.time', return_value=base + 50):
                    second = study.work_on_readings(kernel, session, state, book, base + 50,
                                                    check_card=study.shelf()[cid])
                    self.assertTrue(second['previously_read'])
                    kernel.save(session, state, 'private_study_advanced', second)
                missing = next(key for key in study.shelf() if key != cid)
                book['reading'][missing] = {'source': 'unbound-source', 'trials': [
                    {'at': base + 20, 'due': base + 1200, 'correct': 0}]}
                book.pop('reading_activity')
                book['reading'][cid].pop('last_rereading')
                book['reading_choices'][cid].pop('at')
                book.pop('reading_activity_restored', None)
                kernel.save(session, state, 'retained_legacy_fixture', {})
            finally:
                subject.close()

            subject = Subject(Path(raw))
            try:
                kernel, session = subject.k, subject.session
                state = kernel.state(session)
                rest = SimpleNamespace(eros_curiosity=.1, thanatos_nirvana=.9)
                for cycle in (1, 100000):
                    with in_cycle(cycle):
                        self.assertIsNone(study.advance(kernel, session, state, base + 60, drives=rest))
                restored = kernel.state(session)['private_study']
                self.assertEqual(restored['reading_activity'], {cid: [base, base + 50]})
                self.assertEqual(restored['reading_choices'][cid]['at'], base)
                self.assertEqual(restored['reading'][cid]['source'], source)
                self.assertEqual(restored['reading'][cid]['last_rereading'], dict(source=source, at=base + 50))
                self.assertNotIn('last_rereading', restored['reading'][missing])
                with kernel.db._get_connection() as db:
                    kinds = dict(db.execute('SELECT kind,COUNT(*) FROM kernel_transitions WHERE session_id=? GROUP BY kind',
                                            (session,)))
                self.assertEqual(kinds['private_study_advanced'], 2)
                self.assertEqual(kinds['private_reading_history_restored'], 1)
            finally:
                subject.close()

    def test_restart_and_real_time_reopen_same_last_source_as_repeat_pressure_decays(self):
        with TemporaryDirectory(prefix='phi-reread-recency-') as raw:
            subject = Subject(Path(raw))
            try:
                kernel, session = subject.k, subject.session
                state = kernel.state(session)
                first = study.advance(kernel, session, state, 100)
                card, source = first['card'], first['source']
                book = state['private_study']
                self.assertNotIn(card, {row['card']['id'] for row in study.reading_options(state, book, 101)})
                same_book = json.loads(json.dumps(book))
                for cycle in (10, 100000):
                    with in_cycle(cycle):
                        self.assertNotIn(card, {row['card']['id'] for row in study.reading_options(state, book, 101)})
                self.assertEqual(book, same_book)
            finally:
                subject.close()

            reopened = Subject(Path(raw))
            try:
                state = reopened.k.state(reopened.session)
                book = state['private_study']
                self.assertEqual(book['reading_choices'][card]['sequence'], book['reading_choice_sequence'])
                later = next(row for row in study.reading_options(state, book, 12000) if row['card']['id'] == card)
                self.assertEqual(later['basis']['last_read_at'], 100)
                self.assertEqual(book['reading'][card]['source'], source)
                self.assertTrue(later['revisit'])
                self.assertFalse(later['review_gap'])
            finally:
                reopened.close()

    def test_exhaustion_and_repeated_polls_preserve_a_source_bound_choice(self):
        cards = study.shelf()
        card = next(iter(cards))
        now = 8000.
        reading = {key: dict(source='source-' + key, trials=[dict(at=100., due=9000., correct=1)])
                   for key in cards}
        book = dict(reading=reading, reading_choice_sequence=2, reading_choices={
            card: dict(sequence=2, revisit=True, reconsideration={'review_at': 25.})})
        state = dict(entities={}, relations=[], private_study=book)
        reading[card]['trials'][0].update(at=now - 10, misses=1, recall_access='below_access_threshold')
        before = study.reading_options(state, book, now)
        self.assertEqual(before[0]['card']['id'], card)
        self.assertTrue(before[0]['review_gap'])
        self.assertEqual(before[0]['reconsideration']['review_at'], now - 10)
        self.assertGreater(len(before), 1)
        # Seeing a private hypothesis or repeatedly running the scheduler is
        # insufficient to create another physical read or strengthen its cue.
        state['quiet_memory'] = {'active': ['hypothesis'], 'history': [
            dict(id='hypothesis', at=now, score=1., quote='自己猜想', sources=[reading[card]['source']],
                 internal_experience_origin='internal_hypothesis')]}
        book['exploration'] = {'hypotheses': {'hypothesis': {'test': {'original_source': reading[card]['source']}}}}
        self.assertEqual(study.reading_options(state, book, now), before)
        resting = SimpleNamespace(eros_curiosity=.1, thanatos_nirvana=.9)
        self.assertFalse(study.exploration_appraisal(state, resting, .6, now)['eligible'])

    def test_exploration_competes_against_candidate_specific_recent_activity(self):
        drives = SimpleNamespace(eros_curiosity=.8, thanatos_nirvana=.1)
        state = {'private_study': {'attention_history': [
            {'topic': 'music', 'activity': 'compose_phrase', 'at': 100, 'at_cycle': 10},
            {'topic': 'music', 'activity': 'compose_phrase', 'at': 101, 'at_cycle': 11},
        ]}}
        repeat = dict(kind='compose_phrase', topic='music')
        different = dict(kind='investigate_game', topic='game')
        with in_cycle(12):
            self.assertFalse(study.wants_exploration(state, drives, .6, 102, candidate=repeat))
            self.assertTrue(study.wants_exploration(state, drives, .6, 102, candidate=different))
            self.assertFalse(study.wants_exploration(state, drives, .6, 350, candidate=repeat))
        with in_cycle(10000):
            self.assertFalse(study.wants_exploration(state, drives, .6, 102, candidate=repeat))
        with in_cycle(12):
            self.assertTrue(study.wants_exploration(state, drives, .6, 710, candidate=repeat))
            drives.eros_curiosity = .15
            self.assertFalse(study.wants_exploration(state, drives, .6, 710, candidate=repeat))

    def test_private_reading_schedule_uses_real_deadline_after_restart(self):
        with TemporaryDirectory(prefix='phi-cycle-study-') as raw:
            root = Path(raw)
            subject = Subject(root)
            try:
                kernel, session = subject.k, subject.session
                state = kernel.state(session)
                with in_cycle(20):
                    step = study.advance(kernel, session, state, 100)
                self.assertEqual(step['kind'], 'study_reading')
                with kernel.db._get_connection() as conn:
                    install(conn)
                    conn.execute('INSERT INTO resident_subject_clock(session,cycle,started_at) VALUES(?,21,101)', (session,))
                    # A legacy deadline can also have a scheduling-cycle estimate.
                    old = kernel.state(session)
                    for record in old['private_study']['reading'].values():
                        for trial in record['trials']:
                            trial['due_cycle'] = 920
                    conn.execute('UPDATE cognitive_sessions SET kernel_json=? WHERE session_id=?',
                                 (json.dumps(old), session))
            finally:
                subject.close()
            reopened = Subject(root)
            try:
                kernel, session = reopened.k, reopened.session
                state = kernel.state(session)
                observer = ResidentPersonalActivity(kernel.db, session)
                with in_cycle(950):
                    self.assertFalse(observer.latest_goal(now=101)['available'])
                    self.assertIsNone(study.advance(kernel, session, state, 101))
                with in_cycle(21):
                    self.assertTrue(observer.latest_goal(now=100000)['available'])
                    reviewed = study.advance(kernel, session, state, 100000)
                    self.assertEqual(reviewed['kind'], 'test_reading')
                    self.assertEqual(reviewed['review_interval'], 99900)
            finally:
                reopened.close()

    def test_source_bound_recall_can_abstain(self):
        m=dict(sources=['r1'],world='test',body=[],head='+a',quote='甲收藏乙。',traces=[(100,1.)])
        st=dict(memories={'a':m})
        def answer():
            return study.recall_excerpt(st,'r1','test','甲收藏','。',101,0.)
        self.assertEqual(answer(),'乙')
        st['memories']['b']=dict(m,quote='甲收藏丙。',head='+b')
        self.assertIsNone(answer())
        st['memories']['b']['sources']=['r2']
        self.assertEqual(answer(),'乙')
        st['disputed']={'a':['a']}
        self.assertIsNone(answer())
        del st['disputed']
        m['body']=['+condition']
        self.assertIsNone(answer())

    def test_rule_quote_requires_visible_condition_and_source_without_asserting_consequent(self):
        from psyche.grounded_reasoning import incorporate, initial, prove
        from psyche.information_intake import compile_graph
        from tests.test_information_intake import PACKET, TEXT

        st = initial()
        incorporate(st,compile_graph(TEXT,PACKET),TEXT,'receipt','world',None,100)
        left,right = TEXT.split('木盒')
        def recall(before=left, after=right, source='receipt', now=100, **kwargs):
            return study.recall_excerpt(st,source,'world',before,after,now,0.,**kwargs)
        access = {}
        self.assertEqual(recall(access=access),'木盒')
        self.assertEqual((access['format_match'],access['prompt_kind']),(True,'conditional_quote'))
        self.assertIsNone(recall('',right))
        self.assertIsNone(recall('如果', '，木盒就会变湿。'))
        self.assertIsNone(recall(source='another'))
        self.assertIsNone(recall(now=365*86400,access=access))
        self.assertEqual(access['reason'],'below_access_threshold')
        self.assertFalse(prove(st['memories'])[0])
        rule, = st['memories'].values()
        rule['rule_source_quotes']['receipt'].append([left+'纸盒'+right,len(left),len(left)+2])
        self.assertIsNone(recall(access=access))
        self.assertEqual(access['reason'],'ambiguous')

    def test_legacy_rule_restores_only_the_original_integrated_reading_and_keeps_its_age(self):
        from psyche.grounded_reasoning import prove
        from tests.test_information_intake import PACKET, TEXT

        card = dict(id='condition',title='条件讲义',topic='world',url='https://example.invalid',
                    units=[dict(text=TEXT,object='木盒')],packet=PACKET)
        with TemporaryDirectory() as root, closing(Subject(Path(root))) as subject:
            kernel,session = subject.k,subject.session
            book = {}
            start = time.time()
            kernel.reasoning.enable(session)
            with patch.object(study,'shelf',return_value={card['id']:card}):
                intake = study.work_on_readings(kernel,session,{},book,start,check_card=card)
                self.assertEqual(intake['kind'],'study_reading')
                for _ in range(8):
                    kernel.reasoning.step()
                snapshot = kernel.reasoning.state(session)
                rule, = snapshot['memories'].values()
                for field in ('rule_source_quotes','rule_quote','rule_quote_source'):
                    del rule[field]
                with kernel.db._get_connection() as conn:
                    kernel.reasoning.save(conn,session,snapshot,'rest')
                before = kernel.reasoning.state(session)
                # Change the grading text without changing the visible cue.
                # The response still comes from the original stored receipt.
                card['units'][0] = dict(text=TEXT.replace('木盒','纸盒'),object='纸盒')
                trial = study.work_on_readings(kernel,session,{},book,start+1000)
                self.assertEqual((trial['answer'],trial['expected'],trial['correct']),('木盒','纸盒',False))
                self.assertEqual(trial['prompt_kind'],'conditional_quote')
                self.assertTrue(trial['recall_access']['format_match'])
                self.assertFalse(trial['operation_trace']['result']['new_evidence'])
                self.assertEqual(kernel.reasoning.state(session),before)
                self.assertFalse(prove(before['memories'])[0])
                with kernel.db._get_connection() as conn:
                    conn.execute('DELETE FROM information_intake_v1 WHERE session_id=? AND source_id=?',
                                 (session,intake['source']))
                trial = study.work_on_readings(kernel,session,{},book,start+4000)
                self.assertIsNone(trial['answer'])
                self.assertFalse(trial['recall_access']['format_match'])

    def test_game_certificates_predict_independently_enumerated_positions(self):
        rules=study.game_rules()
        self.assertEqual(len(rules),len(set(rules)))
        for moves in [*rules[:25],*rules[-12:]]:
            solution=study.solve_game(moves)
            self.assertIsNotNone(solution)
            losing={0}
            for n in range(1,1501):
                if not any(n-m in losing for m in moves if m<=n):
                    losing.add(n)
                self.assertEqual(study.prediction(solution,n),n not in losing)
        b={}
        study.investigate(b)
        second=study.investigate(json.loads(json.dumps(b)))
        self.assertEqual(second['first_difference'],2)

    def test_reading_comparison_reports_exact_excerpts_and_only_changes_the_index(self):
        sources = {'geo1': 'receipt-first', 'geo2': 'receipt-second'}
        book = {'reading': {card: {'source': source} for card,source in sources.items()}}
        activity = study.compare_readings(book)
        trace = activity['operation_trace']
        self.assertEqual(trace['operation'], 'compare_readings')
        self.assertEqual(trace['result'], {'status':'source_index_added', 'index_changed':True, 'new_evidence':False})
        for item in trace['inputs']:
            card = study.shelf()[item['id']]
            self.assertEqual((item['source_id'], item['url']), (sources[item['id']], card['url']))
            self.assertIn((item['term'], item['quote']), {(unit['subject'], unit['text']) for unit in card['units']})
        self.assertEqual(book['source_index']['geo1/geo2'],
                         [(item['term'], item['source_id']) for item in trace['inputs']])
        self.assertIsNone(study.compare_readings(book))

    def test_study_enters_normal_memory_once_and_survives_restart(self):
        with TemporaryDirectory(prefix='phi-private-study-') as raw:
            root=Path(raw)
            person=Subject(root)
            try:
                k,s=person.k,person.session
                load_persona(k,s)
                rt=ConversationRuntime(k,s,None,None)
                at=time.time()
                st=k.state(s)
                step=study.advance(k,s,st,at)
                while step['kind']=='revisit_question':
                    at+=100
                    step=study.advance(k,s,st,at)
                self.assertEqual(step['kind'],'study_reading')
                self.assertFalse(step['previously_read'])
                for _ in range(10):
                    rt.core.cycle.step()
                card=study.shelf()[step['card']]
                source=step['source']
                self.assertIn(source,{sid for m in k.reasoning.state(s)['memories'].values() for sid in m['sources']})
                self.assertEqual(study.read_card(k,s,card,k.reasoning.state(s),at),(source,True))
                with k.db._get_connection() as c:
                    self.assertEqual(c.execute("select count(*) from reasoning_inbox where source=?",(source,)).fetchone()[0],1)
                    c.execute("insert into kernel_inputs(session_id,source_id,text,status,created_at,origin) values(?,?,?,'integrated',?,'external')",
                              (s,'question-after-reading','刚才在做什么？',time.time()+1))
                evidence=k.recall.activity(st,dict(subject=st['self_id'],source_id='question-after-reading'))
                self.assertIn(card['title'],evidence[0]['text'])
                self.assertFalse(person.messages())
            finally:
                person.close()
            reopened=Subject(root)
            try:
                st=reopened.k.state(reopened.session)
                self.assertIsNone(study.advance(reopened.k,reopened.session,st,at+20))
                self.assertEqual(st['private_study']['reading'][step['card']]['source'],source)
            finally:
                reopened.close()

    def test_created_music_is_scoped_invented_and_preserves_duration(self):
        book={'reading':{'music-string-2':{'source':'read-receipt'}}}
        patterns=set()
        for _ in range(300):
            result=study.compose(book)
            self.assertEqual(result['domain'],'invented_music')
            self.assertEqual(result['source'],'read-receipt')
            for phrase in [result['motif'],result['variation']]:
                self.assertEqual(sum(n['beats'] for n in phrase),8)
                self.assertTrue(all(n['beats']>0 for n in phrase))
            self.assertEqual(result['variation'][-1]['harmonic'],1)
            self.assertNotEqual(result['variation'],result['motif'])
            patterns.add(json.dumps(result['motif']))
        self.assertEqual(len(patterns),300)

    def test_retained_recall_tracks_the_next_native_scheduler_receipt(self):
        from contextlib import closing
        import sqlite3
        from tools.phi_experiment_record import RESIDENT

        database = RESIDENT / 'db/psyche_history.db'
        if not database.is_file():
            self.skipTest('Requires an existing resident work session')
        with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='resident_inventory_observations'").fetchone():
                self.skipTest('No resident work observations have been recorded')
            row = conn.execute("""
                SELECT a.session, a.goal FROM resident_inventory_agenda a
                JOIN resident_inventory_observations o ON a.id=o.order_id
                WHERE o.kind='native_progress' AND json_extract(o.body,'$.preceding_action')='personal'
                  AND json_extract(a.goal,'$.objective') IN ('recall_excerpt','spaced_review')
                ORDER BY o.at DESC LIMIT 1
            """).fetchone()
            if row is None:
                self.skipTest('No resident recall episode in the retained history')
            session, goal = row[0], json.loads(row[1])
            progress = ResidentPersonalActivity(database,session).observe(goal)
            self.assertTrue(progress['advanced'])
            native = conn.execute("SELECT detail_json FROM kernel_transitions WHERE id=? AND session_id=?",
                                  (progress['progress_transition_id'],session)).fetchone()
            self.assertIsNotNone(native)
            receipt = json.loads(native[0])
            self.assertEqual((receipt['kind'],receipt['source'],receipt['prompt']),
                             ('test_reading',goal['source_id'],goal['prompt']))
            self.assertGreater(receipt['version'],goal['baseline_version'])
            self.assertEqual(progress['last_result'],receipt['operation_trace']['result'])
