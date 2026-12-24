import unittest
from unittest.mock import patch
from tests import test_kernel_requests as fixtures


class KernelContactTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.KernelRequestTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.session=self.f.session;self.k.prepare_session(self.session)

    def request(self):return self.k.contact.request(self.session,'请自行选择话题，与已有联系人聊聊。','owner-request')

    def test_local_selection_no_fake_peer_input_then_language_and_persistent_delivery(self):
        with self.k.db._get_connection() as c:before=c.execute('SELECT COUNT(*) FROM inbound_events').fetchone()[0]
        self.request();self.f.orch.ego.config.remote_calls_enabled=False
        step=self.k.tick();self.assertEqual(step['action'],'consider_contact');self.assertEqual(step['decision'],'express')
        need=next(n for n in self.k.state(self.session)['needs'] if n['source_id']=='owner-request')
        self.assertEqual(need['origin'],'owner_authorized_contact');self.assertNotIn('draft',need)
        self.assertFalse(self.f.f.messages())
        self.f.restart();self.k=self.f.k;self.f.orch.ego.config.remote_calls_enabled=False
        with patch.object(self.k.symbolizer,'realize',side_effect=AssertionError('Complete core question needs no LLM')):
            self.f.f.advance()
        self.assertEqual(len(self.f.f.messages()),1)
        self.request();self.f.f.advance();self.assertEqual(len(self.f.f.messages()),1)
        with self.k.db._get_connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM inbound_events').fetchone()[0],before)

    def test_topic_is_chosen_from_this_contact_sourced_interest(self):
        self.k.adopt(self.session,'old-peer','我喜欢音乐。',{'entities':[
            {'id':'p','role':'interlocutor','kind':'person','name':'小麦'},{'id':'m','kind':'concept','name':'音乐'}],
            'relations':[{'subject':'p','predicate':'interested_in','value':'m','mode':'reported','quote':'我喜欢音乐。'}]},'fixture')
        self.request();step=self.k.tick();self.assertEqual(step['decision'],'express')
        need=next(n for n in self.k.state(self.session)['needs'] if n['source_id']=='owner-request')
        self.assertIn('音乐',need['contact_question']);self.assertEqual(need['contact_evidence'][0]['source_id'],'old-peer')

    def test_no_own_orientation_means_no_automatic_send(self):
        state=self.k.state(self.session);state['relations']=[];self.k.save(self.session,state,'fixture',{})
        self.request();self.assertEqual(self.k.tick()['decision'],'wait');self.assertFalse(self.f.f.messages())

    def test_reused_request_id_cannot_silently_change_the_instruction(self):
        self.request()
        with self.assertRaises(ValueError):self.k.contact.request(self.session,'另一条指令','owner-request')


if __name__=='__main__':unittest.main()
