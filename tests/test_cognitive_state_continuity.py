"""Common continuity mechanisms with real isolated SQLite and scripted choices."""
import json
import unittest

from api import PsycheAgentAPI
from tests import test_continuous_cognition as fixtures


class CognitiveStateContinuityTests(unittest.TestCase):
    setUp=fixtures.ContinuousCognitionTests.setUp
    admit=fixtures.ContinuousCognitionTests.admit
    current=fixtures.ContinuousCognitionTests.current

    def decide(self,decision):
        return self.engine.step_deliberation_turn(self.current().task_id,
            script_decision_fn=lambda _:decision)

    def two_concerns(self):
        self.admit('original-question','你在等我回复时，也可以接着研究之前没弄懂的问题。')
        self.cog.schedule()
        first=self.current()
        cid=self.cog.state.read(self.session)['focus_id']
        result=self.decide({'action':'wait','judgment':'这段谈话尚待回应；另一个问题仍值得理解。',
            'review_after_sec':3600,'concern_updates':[
                {'id':cid,'question':'等待谈话的后续','status':'waiting','wait_for':'external_input',
                 'understanding':'还没有获得对方的答复，表达不代表已经解决。'},
                {'question':'为什么夜行与自由会产生关联？','status':'active',
                 'wish':'理解这种关联，而不是机械重复词语。','internal_demands':'不能把自己的推测冒充对方的真实经历。',
                 'reality':'现在只有一段谈话，解释仍需更多证据。',
                 'investment_reason':'这个问题还没有被解释清楚。','next_step':'先分辨现有依据与尚未验证的解释。'}]})
        self.assertEqual(result['status'],'waiting')
        return first,cid

    def test_waiting_one_concern_does_not_freeze_another(self):
        first,cid=self.two_concerns()
        self.cog.schedule()
        second=self.current()
        self.assertNotEqual(first.task_id,second.task_id)
        self.assertIn('分辨现有依据',second.question)
        state=self.cog.state.read(self.session)
        waiting=next(c for c in state['concerns'] if c['id']==cid)
        self.assertEqual(waiting['wait_for'],'external_input')
        self.assertEqual(waiting['task_id'],first.task_id)
        self.assertEqual(self.orch.db.get_deliberation_task(first.task_id).status,'waiting')
        self.assertIn('没有被解释清楚',self.cog.context(self.session)['psychodynamic_state']['focus']['investment_reason'])

    def test_restart_recovers_both_understandings_and_their_independent_conditions(self):
        first,cid=self.two_concerns()
        before=self.cog.state.read(self.session)
        self.api.close()
        reopened=PsycheAgentAPI(run_root=str(self.root),instance_id='concern-restart')
        self.addCleanup(reopened.close)
        orch=reopened.orchestrator
        orch.deliberation_engine.host_session_id=self.session
        self.assertEqual(orch.cognition.state.read(self.session),before)
        orch.cognition.schedule()
        with orch.db._get_connection() as conn:
            task_id=conn.execute('SELECT active_task_id FROM cognitive_sessions WHERE session_id=?',(self.session,)).fetchone()[0]
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM model_calls').fetchone()[0],0)
        self.assertNotEqual(task_id,first.task_id)
        self.assertIn('分辨现有依据',orch.db.get_deliberation_task(task_id).question)
        self.assertIn('还没有获得对方的答复',next(c for c in before['concerns'] if c['id']==cid)['understanding'])

    def test_all_external_waits_remain_quiet_then_actual_input_reactivates_them(self):
        first,cid=self.two_concerns()
        self.cog.schedule()
        second=self.current()
        second_cid=self.cog.state.read(self.session)['focus_id']
        self.decide({'action':'wait','judgment':'需要新的实际经历，保持未确定。','concern_updates':[
            {'id':second_cid,'status':'waiting','wait_for':'external_input'}]})
        self.cog.schedule()
        self.assertEqual(self.current().task_id,second.task_id)
        self.assertEqual(self.current().status,'waiting')
        self.admit('new-actual-input','那次散步时我刚结束了一项长期负担。')
        self.cog.schedule()
        self.assertEqual(self.current().task_id,second.task_id)
        self.assertEqual(self.current().status,'ready')
        self.decide({'action':'wait','judgment':'先保留新资料，等待进一步说明。','concern_updates':[
            {'id':second_cid,'status':'waiting','wait_for':'external_input'}]})
        self.cog.schedule()
        self.assertEqual(self.current().task_id,first.task_id)
        self.assertTrue(any(r.get('event_id')=='new-actual-input' for r in
            next(c for c in self.cog.state.read(self.session)['concerns'] if c['id']==cid)['source_refs']))

    def test_revision_keeps_prior_interpretation_and_actual_decision_source(self):
        self.admit()
        self.cog.schedule()
        task=self.current()
        self.decide({'action':'continue','judgment':'原解释还没有经过检验。',
                     'next_question':'找出反例再判断。'})
        self.decide({'action':'finish','judgment':'反例提示原解释过于宽泛，应保留不确定性。',
                     'next_question':'在新情境中检验修订解释。','review_after_sec':0})
        state=self.cog.state.read(self.session)
        concern=state['concerns'][0]
        self.assertNotEqual(concern['status'],'resolved')
        self.assertIn('过于宽泛',concern['understanding'])
        self.assertEqual(concern['last_revision_source']['task_id'],task.task_id)
        with self.orch.db._get_connection() as conn:
            versions=[json.loads(r[0]) for r in conn.execute('SELECT state_json FROM cognitive_state_revisions WHERE session_id=? ORDER BY version',(self.session,))]
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM expression_intents').fetchone()[0],0)
        self.assertTrue(any('没有经过检验' in c['understanding'] for s in versions for c in s))
        full=self.cog.recall(self.session,concern['id'])
        self.assertIn('过于宽泛',next(r for r in full if r['mem_id']==concern['id'])['raw_content'])

    def test_unselected_old_segment_is_not_claimed_after_resource_recovery(self):
        first,_=self.two_concerns()
        self.cog.schedule()
        second=self.current()
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE deliberation_tasks SET status='ready',updated_at=1 WHERE task_id=?",(first.task_id,))
        claimed=self.orch.db.claim_next_deliberation_task('isolated-claim',session_id=self.session)
        self.assertEqual(claimed.task_id,second.task_id)

    def test_duplicate_delivery_does_not_wake_a_handled_external_wait(self):
        _,cid=self.two_concerns()
        self.cog.schedule()
        second=self.current()
        second_cid=self.cog.state.read(self.session)['focus_id']
        self.decide({'action':'wait','judgment':'等待进一步经历。','concern_updates':[
            {'id':second_cid,'status':'waiting','wait_for':'external_input'}]})
        version=self.cog.state.read(self.session)['version']
        self.cog.accept_inbound({'self_id':'10000','user_id':'20000'},'original-question')
        self.cog.schedule()
        self.assertEqual(self.current().status,'waiting')
        self.assertEqual(self.cog.state.read(self.session)['version'],version)

    def test_new_input_after_resolution_does_not_resurrect_the_resolved_task(self):
        self.admit('first-input','第一件事。')
        self.cog.schedule()
        first=self.current()
        cid=self.cog.state.read(self.session)['focus_id']
        self.decide({'action':'wait','judgment':'这项问题的讨论已结束。','concern_updates':[
            {'id':cid,'status':'resolved'}]})
        self.admit('second-input','现在有另一件事。')
        self.cog.schedule()
        self.assertNotEqual(self.current().task_id,first.task_id)
        state=self.cog.state.read(self.session)
        self.assertEqual(next(c for c in state['concerns'] if c['id']==cid)['status'],'resolved')
        self.assertEqual(len(state['concerns']),2)
