"""A listening episode and a durable preference cause different later choices."""
import json
import time
import unittest
from unittest.mock import patch
from tests import test_kernel_requests as fixtures
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class PreferenceScopeTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.KernelRequestTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.session;self.orch=self.f.orch
        self.orch.dyn_params.enable_kernel_web_discovery=False

    def preference(self,source,scope=None,value='silence'):
        text='那我说点别的，你听着就行。'
        r={'subject':'p','predicate':'expression_preference','value':value,'mode':'reported','quote':text,'unit':0}
        if scope:r['scope']=scope
        self.f.f.accept(source,text,{'entities':[{'id':'p','role':'interlocutor','kind':'person','name':'Lu'}],
            'relations':[r],'coverage':[{'unit':0,'kind':'preference'}]})

    def question(self):
        text='你怎么看？'
        self.f.f.accept('later-question',text,self.f.request(text,mode='answer',predicate='opinion'))

    def ordinary(self,source='ordinary', *, interpreted=False):
        text='我今天去散步了。'
        proposal={'entities':[{'id':'p','role':'interlocutor','kind':'person','name':'Lu'}],
            'assertions':[{'subject':'p','predicate':'recent_activity','value':'散步','quote':text,'mode':'reported','unit':0}],
            'coverage':[{'unit':0,'kind':'statement'}]}
        if interpreted:
            self.k.ingest(self.s,source,text,origin='external')
            self.k.adopt(self.s,source,text,proposal,'fixture-interpretation-'+source)
        else:
            self.f.f.accept(source,text,proposal)

    def current(self):
        state=self.k.state(self.s);person=next(e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor')
        return self.k.social.preference(state,person)

    def test_temporary_listening_ends_on_question_and_later_experience_can_express_after_restart(self):
        self.preference('listen','encounter');self.ordinary();self.k.social.reconcile(self.s)
        self.assertEqual(self.current(),'silence')
        self.question();self.k.social.reconcile(self.s)
        self.assertEqual(self.current(),'unspecified')
        self.f.restart()
        self.k=self.f.k
        self.orch.ego.config.remote_calls_enabled=False
        # Supply the same interpreted experience while the translator is off.
        # Integration, preference recall and the choice all run offline.
        self.ordinary('later-experience', interpreted=True)
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n.get('source_id')=='later-experience')
        result=self.k.attention.advance(self.s,state,need)
        self.assertEqual(result['decision'],'express');self.assertEqual(result['model_calls'],0)
        old=next(r for r in self.k.state(self.s)['relations'] if r.get('source_id')=='listen')
        self.assertEqual(old['scope_ended_by'],'later-question')

    def test_persistent_silence_survives_same_question_and_ordinary_message(self):
        self.preference('listen','persistent');self.question();self.k.social.reconcile(self.s)
        self.ordinary('later-experience');self.k.social.reconcile(self.s)
        self.assertEqual(self.current(),'silence')
        self.assertFalse(any(n.get('source_id')=='later-experience' for n in self.k.state(self.s)['needs']))

    def test_temporary_override_does_not_erase_persistent_preference(self):
        self.preference('durable','persistent',value='ask_first');self.preference('listen','encounter')
        self.assertEqual(self.current(),'silence');self.question();self.k.social.reconcile(self.s)
        self.assertEqual(self.current(),'ask_first')

    def test_legacy_scope_review_is_sourced_once_and_creates_no_synthetic_encounter(self):
        self.preference('legacy');self.question()
        state=self.k.state(self.s);r=next(r for r in state['relations'] if r.get('source_id')=='legacy')
        with self.k.db._get_connection() as c:
            c.execute('INSERT OR REPLACE INTO local_symbolization_calls VALUES(?,?,?,?,?,?,?,?)',
                (r['call_id'],self.s,'legacy','symbolize','{}','{}',None,time.time()))
        self.k.social.reconcile(self.s);self.k.social.reconcile(self.s)
        state=self.k.state(self.s);records=state['preference_scope_requests'];self.assertEqual(len(records),1)
        source=next(iter(records));before=len(state['needs'])
        # Exercise the ordinary pending-input dispatcher, not only adoption.
        result={'status':'interpreted','proposal':{'scope':'encounter','quote':r['quote']},'call_id':'local-scope-result'}
        with patch.object(self.k.social,'interpret_preference_scope',return_value=result) as language:
            for _ in range(10):
                self.k.tick()
                if self.k.state(self.s)['preference_scope_requests'][source]['status']=='interpreted':break
        language.assert_called_once()
        self.k.social.reconcile(self.s)
        self.assertEqual(self.current(),'unspecified');self.assertEqual(len(self.k.state(self.s)['needs']),before)
        self.assertEqual(len(self.k.state(self.s)['preference_scope_requests']),1)
        with self.k.db._get_connection() as c:
            self.assertEqual(c.execute('SELECT status FROM kernel_inputs WHERE source_id=?',(source,)).fetchone()[0],'integrated')

    def test_equal_timestamps_preserve_encounter_order_after_restart(self):
        self.preference('durable','persistent',value='ask_first');self.preference('listen','encounter');self.question()
        with self.k.db._get_connection() as c:
            c.execute('UPDATE kernel_inputs SET created_at=123 WHERE session_id=?',(self.s,))
            c.execute("UPDATE inbound_events SET timestamp=123 WHERE event_id IN ('durable','listen','later-question')")
        state=self.k.state(self.s)
        for r in state['relations']:
            if r.get('source_id')=='listen':r['status']='active';r.pop('scope_ended_by',None)
        self.k.save(self.s,state,'equal_timestamp_fixture',{})
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        self.k.social.reconcile(self.s)
        self.assertEqual(self.current(),'ask_first')
        old=next(r for r in self.k.state(self.s)['relations'] if r.get('source_id')=='listen')
        self.assertEqual(old['scope_ended_by'],'later-question')
