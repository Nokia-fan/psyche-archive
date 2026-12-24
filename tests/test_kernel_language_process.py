"""Actual local IO and kernel continuation; input understanding is declared.

The language provider is disabled throughout. These tests do not prove natural
language understanding: they test what the kernel does with adopted experience.
"""
import copy
import unittest
from tests import test_kernel_initiative as initiative_fixture
from tests.test_contact_understanding import finish_reference
from psyche.local_cognitive_kernel import LocalCognitiveKernel


def continuation_run(fixture):
    f=fixture;k=f.k;session=f.session
    f.orch.dyn_params.enable_kernel_web_discovery=False
    with k.db._get_connection() as c:
        c.execute("UPDATE session_bindings SET channel='web' WHERE internal_session_id=?",(session,))
    f.encounter()
    resource=f.f.offer('kernel-continuation.txt','植物叶片通过光合作用利用光能。')
    first=k.tick()
    if first.get('action')!='inquiry_contact':raise AssertionError(first)
    finish_reference(k,session,first['receipt_id'])
    k.attention.reconcile(session)
    state=k.state(session)
    need=next(n for n in state['needs'] if n.get('response_kind')=='share_learning')
    frame=k.meaning.frame(state,need)
    report={'first_action':first,'resource':resource,'selected_need':copy.deepcopy(need),
            'frame':copy.deepcopy(frame),'source_ids_before_restart':[n.get('source_id') for n in state['needs']],
            'scope':'input/entity interpretation fixtures; real local file read and kernel-derived continuation; no LLM or sending'}
    f.k=f.orch.local_kernel=LocalCognitiveKernel(f.orch);k=f.k
    k.attention.reconcile(session)
    restored=k.state(session);resumed=next(n for n in restored['needs'] if n['id']==need['id'])
    report['restored_frame']=k.meaning.frame(restored,resumed)
    report['followup_count_after_restart']=len([n for n in restored['needs'] if n.get('response_kind')=='share_learning'])
    report['knowledge_after_restart']=copy.deepcopy(next(n for n in restored['needs'] if n.get('mode')=='inquiry')['knowledge'])
    return report


class LanguageProcessTests(unittest.TestCase):
    def setUp(self):
        self.f=initiative_fixture.InitiativeTests();self.f.setUp();self.addCleanup(self.f.doCleanups)

    def test_actual_reading_without_new_message_forms_a_language_task_and_survives_restart(self):
        report=continuation_run(self.f)
        need=report['selected_need'];frame=report['frame'];task=frame['language_task']
        self.assertEqual(need['expression_origin'],'kernel_self_continuation')
        self.assertEqual(need['source_id'],report['first_action']['receipt_id'])
        self.assertEqual(task['act']['source_id'],need['source_id'])
        self.assertEqual(task['act']['expression_origin'],'kernel_self_continuation')
        self.assertTrue(any(m['kind']=='self_action' for m in task['expression']['content']))
        self.assertTrue(any(m['kind']=='sourced_content' for m in task['expression']['content']))
        self.assertFalse(any(m['kind']=='self_appraisal' for m in task['expression']['content']))
        self.assertFalse(any(m['kind'] in ('question','self_description') for m in task['expression']['content']))
        self.assertTrue(any(n['mode']=='inquiry' for n in task['parallel_activity']['intents']))
        self.assertEqual(report['followup_count_after_restart'],1)
        self.assertEqual(task['basis_id'],report['restored_frame']['language_task']['basis_id'])
        self.assertTrue(report['knowledge_after_restart'])

    def test_later_topic_withdrawal_revises_choice_without_deleting_the_experience(self):
        report=continuation_run(self.f);f=self.f;k=f.k
        text='先不要主动找我。'
        k.adopt(f.session,'pause-contact',text,{'entities':[{'id':'p','role':'interlocutor','kind':'person','name':'Lu'}],
            'relations':[{'subject':'p','predicate':'expression_preference','value':'silence',
                          'mode':'reported','quote':text}]},'declared-feedback')
        k.attention.reconcile(f.session)
        state=k.state(f.session);need=next(n for n in state['needs'] if n['id']==report['selected_need']['id'])
        choice=k.meaning.advance(f.session,state,need)
        self.assertEqual(choice['action'],'wait_for_preference')
        self.assertEqual(next(n for n in state['needs'] if n.get('mode')=='inquiry')['knowledge'],report['knowledge_after_restart'])


if __name__=='__main__':unittest.main()
