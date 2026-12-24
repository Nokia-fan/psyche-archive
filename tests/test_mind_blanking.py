from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from psyche import mind_blanking
from psyche.conversation_runtime import ConversationRuntime
from psyche.kernel_native_dialogue import NativeDialogue
from psyche.subject_cycle import in_cycle
from tools.blackbox_cognition import Subject


class MindBlankingTests(unittest.TestCase):
    def test_open_pause_ends_on_observation_and_has_no_predetermined_deadline(self):
        from unittest.mock import Mock
        k = Mock()
        state = {'mind_blanking': {'active': {'id': 'open', 'started': 100, 'started_cycle': 15}}}
        with in_cycle(40):
            ended = mind_blanking.finish(k, 'session', state, 10000, 'work_ready')
        self.assertEqual((ended['reason'], ended['ended'], ended['ended_cycle']), ('work_ready', 10000, 40))

    def test_only_new_same_session_work_receipts_interrupt_a_pause(self):
        with sqlite3.connect(':memory:') as conn:
            conn.execute('CREATE TABLE resident_inventory_resource(order_id, charge, observed_cycle)')
            conn.execute('CREATE TABLE resident_inventory_agenda(id, session)')
            conn.executemany('INSERT INTO resident_inventory_agenda VALUES (?, ?)', [('a', 'first'), ('b', 'other')])
            conn.executemany('INSERT INTO resident_inventory_resource VALUES (?, ?, ?)', [('a', .1, 12), ('b', .1, 20), ('a', 0, 19)])
            active = {'started_cycle': 15}
            self.assertFalse(NativeDialogue._work_since_blank(conn, 'first', active))
            conn.execute('INSERT INTO resident_inventory_resource VALUES (?, ?, ?)', ('a', .1, 15))
            self.assertTrue(NativeDialogue._work_since_blank(conn, 'first', active))

    def test_same_session_effort_interrupts_a_pause_even_without_resource_charge(self):
        with sqlite3.connect(':memory:') as conn:
            conn.execute('CREATE TABLE resident_effort_receipts(session, order_id, step_id, body)')
            conn.execute("INSERT INTO resident_effort_receipts VALUES ('first', 'a', 2, ?)",
                         ('{"order_id":"a","step_id":1,"subject_cycle":20}',))
            self.assertFalse(NativeDialogue._work_since_blank(conn, 'first', {'started_cycle': 15}))
            conn.execute("INSERT INTO resident_effort_receipts VALUES ('first', 'a', 3, ?)",
                         ('{"order_id":"a","step_id":3,"subject_cycle":20}',))
            self.assertTrue(NativeDialogue._work_since_blank(conn, 'first', {'started_cycle': 15}))

    def test_history_not_frame_count_and_low_engagement_is_contextual(self):
        state={'private_study':{}}
        book=state['private_study']
        for i in range(10):
            mind_blanking.note_work(book,{'kind':'solve','domain':'same'},1000+100*i)
        def candidates(p):
            return {s for s in map(str,range(80)) if mind_blanking.opportunity(s,state,p,2000)}
        low,high=candidates(.1),candidates(.9)
        self.assertTrue(high and high<low)
        self.assertEqual(high,candidates(.9))
        state['dialogue_time']={'last_contact':{'received':1950}}
        self.assertFalse(candidates(.1))
        state['dialogue_time']={'wait':{'phase':'anxious'}}
        self.assertFalse(candidates(.1))
        del state['dialogue_time']
        for i,e in enumerate(book['attention_history']):
            e['topic']=str(i)
        self.assertFalse(candidates(.1))
        self.assertIsNone(mind_blanking.opportunity('x',state,.1,20000))

    def test_restart_interrupt_and_no_background_thought_during_episode(self):
        with TemporaryDirectory(prefix='phi-blank-') as folder:
            root=Path(folder)
            started=time.time()
            first=Subject(root)
            try:
                k,s=first.k,first.session
                st=k.state(s)
                st['mind_blanking']={'active':dict(id='blank_test',started=started,until=started+25)}
                k.save(s,st,'mind_blank_started',st['mind_blanking']['active'])
            finally:
                first.close()
            person=Subject(root)
            try:
                k,s=person.k,person.session
                rt=ConversationRuntime(k,s,None,None)
                rt.core.cycle.clock=lambda:started+5
                with k.db._get_connection() as c:
                    c.execute('UPDATE reasoning_sessions SET review_at=? WHERE session=?',(started,s))
                with patch('time.time',return_value=started+5), patch('psyche.kernel_reasoning_cycle.think') as infer:
                    self.assertFalse(rt.tick())
                    infer.assert_not_called()
                rt.core.cycle.enable('second-session')
                with k.db._get_connection() as c:
                    c.execute('UPDATE reasoning_sessions SET review_at=? WHERE session=?',(started,'second-session'))
                self.assertEqual(rt.core.cycle.step(skip_session=s)['session'],'second-session')
                source=str(uuid4())
                with patch('time.time',return_value=started+9):
                    rt.mail.receive('你在想什么？',source)
                    rt.tick()
                st=k.state(s)
                last=st['mind_blanking']['last']
                self.assertEqual((last['source'],last['reason'],last['ended']-started),(source,'contact',9))
                self.assertNotIn('active',st['mind_blanking'])
                with k.db._get_connection() as c:
                    self.assertEqual(c.execute("select count(*) from kernel_transitions where kind='mind_blank_ended'").fetchone()[0],1)
            finally:
                person.close()

    def test_expiry_records_bounded_duration_even_when_next_frame_is_late(self):
        from unittest.mock import Mock
        k=Mock()
        state={'mind_blanking':{'active':{'id':'x','started':100,'until':129}}}
        last=mind_blanking.finish(k,'s',state,170,'contact','late-message')
        self.assertEqual(last,dict(id='x',started=100,ended=129,observed_at=170,reason='elapsed'))
        self.assertIsNone(mind_blanking.finish(k,'s',state,171,'contact','another'))
        k.save.assert_called_once()
