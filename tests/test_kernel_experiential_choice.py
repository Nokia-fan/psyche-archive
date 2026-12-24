import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from psyche.kernel_experiential_choice import execute, rank
from psyche.primary_process import PrimaryProcess


class MaterialChoiceTests(unittest.TestCase):
    def setUp(self):
        tool = {'id':'press','tool':'press','resource_parameter':'pages','resource_pool':['a','b']}
        self.frame = {'available':['press'],'sensed':[0.2],'cue':[1]}
        self.primary = {'frame':self.frame,'setpoints':[1], 'traces':[], 'actions':[tool],
                        'retention':.85,'sequence':1,'bandwidth':.35}
        self.need = {'id':'job','subject':'work','execute_choice':True,'status':'open'}
        self.state = {'entities':{},'primary':self.primary,'needs':[self.need]}
        self.plans = [{'beneficiary':'reader','resources':[r],'claim_ids':[r],'source_ids':['s'+r]}
                      for r in ['a','b']]

    def test_generic_tool_cannot_act_unbound_and_equal_materials_remain_unresolved(self):
        self.assertEqual(PrimaryProcess.appraise(self.primary,self.frame,self.primary['actions'])['operation'],'primary_wait')
        for order in (self.plans,self.plans[::-1]):
            self.assertEqual(rank(self.state,self.need,order)['status'],'tie')

    def test_one_materials_receipt_does_not_become_a_uniform_preference_for_tool(self):
        self.primary['traces']=[{'trace_id':'seen-a','actuator_id':'press','receipt_id':'receipt-a',
                                 'context':{'beneficiary':'reader','choice_need_id':'yesterday'},
                                 'bound_resources':['a'],'cue':[1],'sequence':1,'change':[.6]}]
        for order in (self.plans,self.plans[::-1]):
            selected=rank(self.state,self.need,order)
            self.assertEqual(selected['resources'],['a'])
            self.assertEqual([x['trace_id'] for x in selected['experience_basis']],['seen-a'])
            self.assertEqual(sorted(len(x['recalled']) for x in selected['forecast']['candidates']),[0,1])

    def test_changed_argument_on_same_tool_requires_new_decision(self):
        self.primary['pending']=None
        kernel=SimpleNamespace(state=lambda _:self.state,primary=Mock())
        current={'status':'selected_experiential','action_id':'press','resources':['b']}
        with patch('psyche.kernel_relational_choice.decide',return_value=current):
            result=execute(kernel,'s','job',{**current,'resources':['a']})
        self.assertEqual(result['action'],'experiential_choice_changed')
        kernel.primary.advance.assert_not_called()
