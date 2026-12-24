import unittest
from psyche.kernel_relational_choice import decide

class ChoiceTests(unittest.TestCase):
    def setUp(self):
        self.state={'entities':{k:{'id':k,'name':k} for k in ('books','reader','book-a','book-b','history','music','other')},'assertions':[]}
        self.need={'subject':'books','context':{'condition':'library visit'}}
        for sub,pred,obj in [('books','beneficiary','reader'),('book-a','option_for','books'),('book-b','option_for','books'),('book-a','content','music'),('book-b','content','history')]:self.fact(sub,pred,obj)
    def fact(self,sub,pred,obj,**kw):
        rows=self.state['assertions'];rows.append(dict({'id':str(len(rows)),'source_id':'test'+str(len(rows)),'subject':sub,'predicate':pred,'object_refs':[obj],'status':'active','mode':'reported','state_scope':'current','context':{}},**kw))
    def test_choice_uses_eligible_recipient_and_evidence_only(self):
        self.fact('reader','preferred_outcome','history',status='superseded');self.fact('other','preferred_outcome','history')
        self.fact('reader','preferred_outcome','history',context={'condition':'other visit'});self.fact('reader','preferred_outcome','history',mode='hypothesis')
        self.assertEqual(decide(self.state,self.need)['status'],'preference_unresolved')
        self.fact('reader','preferred_outcome','music');self.assertEqual(decide(self.state,self.need)['selected'],'book-a')
        self.state['assertions'].reverse();self.assertEqual(decide(self.state,self.need)['selected'],'book-a')
    def test_tied_and_unresolved_candidates_do_not_win_by_insertion_order(self):
        self.fact('reader','preferred_outcome','music');self.state['assertions'][4]['object_refs']=['music']
        self.assertEqual(decide(self.state,self.need)['status'],'tie');self.state['assertions'][4]['object_refs']=[]
        self.assertEqual(decide(self.state,self.need)['status'],'alternatives_unresolved')
