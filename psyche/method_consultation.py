"""Local method candidates before wording, with explicit epistemic ownership."""
import json
import time


PROMPT='''只解释这一个问题是否在请求一般方法，并为内核提供局部方法候选；不要写对话回复，不选择全局行动或工具。
输出JSON {"scope":"general_method|personal_experience|self_state|other","question_quote":"原问题逐字文本","methods":["一个简短、可尝试的方法"]}。
只有不依赖本体亲历的一般做法、建议、技巧请求用general_method，methods最多两条；其余scope的methods必须为空。询问本体过去做过什么、感受、身份、记忆、承诺不能用一般知识代答。每条方法只含可尝试的做法，不声称有效性已被验证，不附编造引用，不声称本体试过，不作保证。只提供有把握的一般方法，不能确定时留空。这些是待内核采用的模型知识候选，不是已核验事实。'''


class MethodConsultation:
    def __init__(self,kernel):self.k=kernel

    def eligible(self,state,need,frame):
        if (frame.get('stance')!='unknown' or need.get('internal') or need.get('mode')!='answer'
                or need.get('domain')=='embodied_experience' or need.get('communication_adjustment')
                or need.get('predicate') in ('memory','interaction','name','identity','relationship','feeling',
                    'current_state','motivation','activity','current_activity','interested_in','presence','greeting')
                or need.get('response_kind') in ('clarify_request','explain_action_gap')):return False
        if (self.k.meaning.can_observe(state,need) or any(n.get('parent_need')==need['id']
                and n.get('status')=='open' for n in state['needs'])):return False
        return any(r['subject']==state.get('self_id') and r['value']=='understanding'
            for r in self.k.social.active(state,'values'))

    def prepare(self,session,state,need,frame):
        if need.get('method_consultation') or not self.eligible(state,need,frame):return None
        # The same unresolved question retains the same consultation material
        # through transport retries; background history cannot change it.
        payload={'question':need['quote'],'operation':'propose_local_methods_not_speak_or_act'}
        def validate(p):
            if (not isinstance(p,dict) or p.get('scope') not in ('general_method','personal_experience','self_state','other')
                    or p.get('question_quote')!=need['quote'] or not isinstance(p.get('methods'),list)
                    or len(p['methods'])>2 or any(not isinstance(m,str) or not m.strip() or len(m)>500 for m in p['methods'])
                    or p['scope']!='general_method' and p['methods']
                    or any(field in p for field in ('action','tool_request','reply','plan'))):
                raise ValueError('invalid_local_method_proposal')
        result=self.k.symbolizer._request(session,'method:'+need['source_id'],
            json.dumps(payload,ensure_ascii=False,separators=(',',':')),PROMPT,'propose_local_method','external',need['source_id'],1600,validate)
        if result['status']=='language_pending':return {'handled':True,'action':'await_method_consultation',**result}
        if result['status']!='interpreted':
            need.update(retry_after=time.time()+2,method_consultation_error=result.get('error',result['status']))
            self.k.save(session,state,'method_consultation_deferred',{'need_id':need['id'],'error':need['method_consultation_error']})
            return {'handled':True,'action':'method_consultation_deferred',**result}
        p=result['proposal']
        selected=p['methods'][:1] if p['scope']=='general_method' else []
        record={'scope':p['scope'],'candidates':p['methods'],'selected':selected,'call_id':result['call_id'],
            'provenance':'model_general_knowledge_proposal','certainty':'unverified_method',
            'decision':'offer_method_for_consideration' if selected else 'retain_original_question_scope',
            'question_source':need['source_id'],'owner':'kernel','created_at':time.time()}
        need['method_consultation']=record;need.pop('method_consultation_error',None)
        if selected:
            if need.get('draft'):need.setdefault('unadopted_expressions',[]).append({'text':need['draft'],
                'reason':['method_candidate_integrated_before_wording']})
            for field in ('draft','draft_signature','expression_frame','reviewed_expression','expression_mismatch',
                    'expression_review_error','language_error'):
                need.pop(field,None)
            need.update(phase='consider',retry_after=0,response_kind='offer_considered_method')
        self.k.save(session,state,'method_proposal_considered',{'need_id':need['id'],**record})
        return {'handled':True,'action':'consider_method_proposal','selected':bool(selected),'model_calls':1}

    def cached(self,session,state,need,frame):
        symbolizer=self.k.symbolizer
        if not session or not symbolizer.jobs or need.get('method_consultation') or not self.eligible(state,need,frame):return False
        text=json.dumps({'question':need['quote'],'operation':'propose_local_methods_not_speak_or_act'},ensure_ascii=False,separators=(',',':'))
        capacity=symbolizer.output_capacity(session,'method:'+need['source_id'],text,'propose_local_method',
            max(1600,symbolizer.measured_capacity('propose_local_method')))
        return symbolizer.jobs.has_ready(symbolizer.request_material(session,'method:'+need['source_id'],text,
            PROMPT,'propose_local_method','external',need['source_id'],capacity))

    @staticmethod
    def evidence(need):
        record=need.get('method_consultation',{})
        return [{'source_id':'model_proposal:'+record['call_id'],'text':method,
            'epistemic_status':'considered_method_proposal','certainty':'unverified_method',
            'performed_by':'not_performed','proposal_owner':'kernel_selection_from_local_language_candidate'}
            for method in record.get('selected',[])]
