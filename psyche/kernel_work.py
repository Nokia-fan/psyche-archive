"""Local authored work as an opportunity, with independent expression choice.

The kernel selects grounded material and a destination. Language renders that
selected material; ordinary tool goals write and verify it. Completion alone
does not authorize or enqueue a message.
"""
import copy
import json
import time
from pathlib import Path


COMPOSE_PROMPT='''把给定的局部素材写成一篇简短随笔或记事，只返回JSON：{"title":"标题","body":"正文"}。
选题和素材已由内核选择，不选择工具、收件人、是否联系或下一步计划。instruction是写作机会。
evidence保留来源与归属，不把别人的经历说成自己的亲历。appraisal是当前软件活动取向，不是测得的人类情绪。
可以表达对材料的思考；虚构和想象要明确标记，不编造真实共同经历、现实身体感受或隐藏记忆。
不要编造正在想念或爱某人的主观体验；没有依据的感受可用假想创作表达。正文80到250个汉字。'''


class KernelWork:
    def __init__(self,kernel):self.k=kernel

    def consider(self,state):
        """Offer a representational means for an existing unfinished aim.

        No new deficit is created by the presence of a writing capability.
        Current compared experience supplies the material; original retention
        and this alternative compete under the same concern and feedback.
        """
        from psyche.local_cognitive_kernel import key
        changed=[]
        if not getattr(self.k.orch.tools,'workspace_root',None):return changed
        orientations=[r for r in self.k.social.active(state,'values') if
            r['subject']==state.get('self_id') and r['value']=='understanding']
        roots={n['id']:n for n in state['needs'] if n.get('mode')=='relational'}
        p=state.get('primary',{'episodes':{}})
        for work in [n for n in state['needs'] if n.get('mode')=='work' and n.get('driving_concern')]:
            root=roots.get(work['driving_concern'])
            valid=bool(root and orientations and root['status']!='superseded' and root.get('revision')==work['revision'])
            if not valid and work['status']!='superseded':
                self.k.supersede(work,'concern_basis_changed');changed.append(work['id'])
                for child in state['needs']:
                    if child.get('origin_concern')==work['id'] and not child.get('expression_receipt') and child['status'] not in ('satisfied','superseded'):
                        self.k.supersede(child,'concern_basis_changed')
            elif valid and not work.get('primary_episode') and not work.get('draft'):
                met=self.k.relationship_concerns.frame(state,root,p)[4]>=1.
                status='waiting' if met else 'open'
                if work['status']!=status:
                    work.update(status=status,wait_reason='aim_already_met' if met else None);changed.append(work['id'])
        if not orientations:return changed
        for root in roots.values():
            review=root.get('review',{})
            if root['status']=='superseded' or review.get('revision')!=root.get('revision') or not review.get('delta'):continue
            if self.k.relationship_concerns.frame(state,root,p)[4]>=1.:continue
            nid='work_'+key(['reformulate',root['id'],root['revision']])
            if any(n['id']==nid for n in state['needs']):continue
            evidence=[]
            for delta in review['delta']:
                for side in ('before','after'):
                    if delta.get(side):
                        item=delta[side];evidence.append({'source_id':item['source_id'],'text':item['quote'],
                            'attribution':'interlocutor_report','role':side})
                if delta.get('connection'):
                    evidence.append({'source_id':review['receipt_id'],'text':json.dumps(delta['connection'],ensure_ascii=False),
                        'attribution':'kernel_association_not_causal_fact'})
            if not evidence:continue
            instruction='把当前关切中这些有来源的变化整理成一段可恢复的文字，保留前后差异与不确定处。'
            sources=list(dict.fromkeys(e['source_id'] for e in evidence))
            state['needs'].append({'id':nid,'mode':'work','subject':state['self_id'],'predicate':'authored_work',
                'topic':root['topic'],'source_id':'kernel_'+nid,'quote':'','evidence_refs':sources,
                'work_spec':{'instruction':instruction,'kind':'self_generated','literal':None,'deliver':False},
                'revision':root['revision'],'status':'open','depends_on':[],'last_selected':0,'failures':[],
                'internal':True,'origin':'kernel_representational_opportunity','origin_concern':root['id'],
                'driving_concern':root['id'],'created_at':time.time(),
                'work_material':{'concern_id':root['id'],'topic':root['topic'],'evidence':evidence,
                    'appraisal':{'operation':'reformulate_changed_understanding','owner':'kernel',
                        'comparison_receipt':review['receipt_id'],'orientation_sources':[r['source_id'] for r in orientations]},
                    'instruction':instruction}})
            changed.append(nid)
        return changed

    def offer(self,session,instruction,request_id,*,kind='opportunity',literal=None,deliver=False):
        from psyche.local_cognitive_kernel import key
        if kind not in ('opportunity','requested'):raise ValueError('unknown work kind')
        if deliver and kind!='requested':raise ValueError('delivery must be an explicit requested task')
        with self.k.lock:
            with self.k.db._get_connection() as c:
                if not c.execute('SELECT 1 FROM session_bindings WHERE internal_session_id=?',(session,)).fetchone():
                    raise ValueError('existing session required')
            self.k.prepare_session(session);state=self.k.state(session);nid='work_'+key(request_id)
            existing=next((n for n in state['needs'] if n['id']==nid),None)
            spec={'instruction':instruction,'kind':kind,'literal':literal,'deliver':deliver}
            if existing:
                if existing['work_spec']!=spec:raise ValueError('request ID already has different work')
                return {'status':'already_admitted','need_id':nid,'request_id':request_id}
            state['needs'].append({'id':nid,'mode':'work','subject':state.get('self_id'),'predicate':'authored_work',
                'topic':nid,'source_id':request_id,'quote':instruction,'evidence_refs':[request_id],
                'work_spec':spec,'revision':key(spec),'status':'open','depends_on':[],'last_selected':0,
                'failures':[],'internal':True,'origin':'owner_authorized_work','created_at':time.time()})
            self.k.save(session,state,'work_opportunity_admitted',{'need_id':nid,'kind':kind,
                'explicit_delivery':deliver,'instruction':instruction,'peer_message_fabricated':False})
        self.k.orch.cognition.wake.set()
        return {'status':'admitted','need_id':nid,'request_id':request_id,'automatic_send':False}

    def material(self,state,need):
        candidates=[]
        for root in state['needs']:
            if root.get('mode') not in ('inquiry','relational') or root['status']=='superseded':continue
            if root.get('wait_reason')=='interest_no_longer_supported':continue
            if root.get('wait_reason')=='no_supported_investment':continue
            if root['mode']=='relational':
                evidence=[{'source_id':v['source_id'],'text':v['quote'],'attribution':'interlocutor_report'}
                          for v in root.get('material',{}).values()]
            else:
                evidence=[{'source_id':v['receipt_id'],'text':v['quote'],'attribution':'read_material'}
                          for v in self.k.referents.knowledge(state,root).values()]
            if not evidence:continue
            history=state.get('concern_dynamics',{}).get(root['id'],{})
            candidates.append((sum(history.get('activation',[])),root.get('last_selected',0),root,evidence))
        if not candidates:return None
        _,_,root,evidence=max(candidates,key=lambda row:row[:2])
        return {'concern_id':root['id'],'topic':root.get('topic'),'evidence':evidence[-3:],
                'appraisal':{'operation':'considering_existing_experience','owner':'kernel'},
                'instruction':need['work_spec']['instruction']}

    def advance(self,session,state,need):
        from psyche.local_cognitive_kernel import key
        spec=need['work_spec']
        if spec['literal'] is not None:
            draft={'title':'任务记录','body':spec['literal']};call_id=None
        else:
            if not need.get('work_material'):
                material=self.material(state,need)
                if not material:
                    need.update(status='waiting',wait_reason='work_has_no_grounded_material')
                    self.k.save(session,state,'work_retained_without_material',{'need_id':need['id']})
                    return {'handled':True,'action':'retain_work_opportunity','model_calls':0}
                need['work_material']=material;need['topic']=material['topic']
                need['evidence_refs']=list(dict.fromkeys(need['evidence_refs']+[e['source_id'] for e in material['evidence']]))
                self.k.save(session,state,'work_material_selected',{'need_id':need['id'],**material,'model_calls':0})
            def validate(value):
                if not isinstance(value,dict) or not {'title','body'}.issubset(value):raise ValueError('work_shape')
                if not all(isinstance(value[x],str) and value[x].strip() for x in ('title','body')):raise ValueError('empty_work')
                if len(value['title'])>100 or len(value['body'])>1500:raise ValueError('work_too_large')
            response=self.k.symbolizer._request(session,need['source_id'],json.dumps(need['work_material'],ensure_ascii=False),
                COMPOSE_PROMPT,'compose_local_work','background',None,600,validate)
            if response['status']=='language_pending':return {'handled':True,'action':'await_work_language',**response}
            if response['status']!='interpreted':
                need['retry_after']=time.time()+30
                self.k.save(session,state,'work_language_deferred',{'need_id':need['id'],'status':response['status']})
                return {'handled':False,'reason':'work_language_unavailable'}
            draft={field:response['proposal'][field] for field in ('title','body')};call_id=response['call_id']
        directory=Path(self.k.orch.tools.workspace_root)/'own-work'
        # Destination follows the existing tool workspace; the title cannot
        # turn into a path or choose a file outside it.
        path=directory/(need['id']+'.md')
        entity='artifact_'+key(need['id']);child='retain_'+need['id']
        content='# '+draft['title']+'\n\n'+draft['body']+'\n'
        state['entities'][entity]={'id':entity,'kind':'file','path':str(path),'name':draft['title'],
            'role':'own_work_material','source_id':need['source_id']}
        if not any(n['id']==child for n in state['needs']):
            state['needs'].append({'id':child,'mode':'achieve','subject':entity,'predicate':'content','expected':content,
                'source_id':need['source_id'],'quote':need['quote'],'status':'open','depends_on':[],
                'last_selected':0,'failures':[],'origin_concern':need['id'],'revision':need['revision'],
                'driving_concern':need.get('driving_concern'),
                'response_kind':'prepare_material','internal':True,'evidence_refs':need['evidence_refs']})
        need.update(status='waiting',wait_reason='work_awaiting_readback',artifact=entity,retention_need=child,
            draft=draft,composition_call=call_id)
        self.k.save(session,state,'work_text_composed',{'need_id':need['id'],'call_id':call_id,'path':str(path),
            'epistemic_status':'authored_text_not_lived_experience','share_decided':False})
        return {'handled':True,'action':'compose_work','need_id':need['id'],'path':str(path),'model_calls':int(bool(call_id))}

    def reconcile(self,session):
        from psyche.local_cognitive_kernel import key
        state=self.k.state(session);changed=self.consider(state)
        for root in [n for n in state['needs'] if n.get('mode')=='work']:
            if root['status']=='superseded':continue
            if root.get('wait_reason')=='work_has_no_grounded_material' and self.material(state,root):
                root.update(status='open',wait_reason=None);changed.append(root['id'])
            child=next((n for n in state['needs'] if n['id']==root.get('retention_need')),None)
            if not child:continue
            observation=state['observations'].get(self.k.slot(child['subject'],child['predicate']))
            if not observation or not observation.get('complete') or observation['value']!=child['expected']:continue
            if not root.get('verified_receipt'):
                root.update(verified_receipt=observation['receipt_id'],status='waiting',wait_reason='retained_authored_work')
                changed.append(root['id'])
            if root.get('driving_concern'):
                for alternative in state['needs']:
                    if (alternative.get('origin_concern')==root['driving_concern'] and alternative.get('response_kind')=='prepare_material'
                            and alternative.get('revision')==root['revision'] and alternative.get('internal')
                            and alternative['status'] not in ('satisfied','superseded')
                            and state.get('pending_operation',{}).get('need_id')!=alternative['id']):
                        self.k.supersede(alternative,root['id'])
                        alternative['resolution']='aim_met_by_verified_alternative'
                        alternative['alternative_receipt']=observation['receipt_id'];changed.append(alternative['id'])
            sid='share_'+root['id']
            if any(n['id']==sid for n in state['needs']):continue
            person=next((e for e in state['entities'].values() if e.get('role')=='interlocutor'),{})
            orientation=[r for r in self.k.social.active(state,'values') if r['subject']==state.get('self_id') and r['value']=='connection']
            material=root.get('work_material',{})
            related=any(n['id']==material.get('concern_id') and n.get('mode')=='relational' and n.get('person')==person.get('id') for n in state['needs'])
            related|=any(r['subject']==person.get('id') and r['value']==material.get('topic') for r in self.k.social.active(state,'interested_in'))
            explicit=root['work_spec']['deliver']
            if not explicit and (not orientation or not related):continue
            if self.k.social.preference(state,person.get('id')) in ('silence','ask_first') or state.get('dialogue',{}).get('closed'):continue
            path=state['entities'][root['artifact']]['path']
            evidence=[{'source_id':observation['receipt_id'],'text':'我写下并读回核对了一篇文字，保存在 '+path+'。',
                       'epistemic_status':'kernel_observed_action'},
                      {'source_id':observation['receipt_id'],'text':'这篇文字题为《'+root['draft']['title']+'》，内容是：'+root['draft']['body'],
                       'epistemic_status':'authored_work_quote'}]
            state['needs'].append({'id':sid,'mode':'answer','subject':state['self_id'],'predicate':'authored_work',
                'source_id':root['source_id'],'quote':root['quote'],'status':'open','phase':'consider','depends_on':[],
                'last_selected':0,'failures':[],'origin_concern':root['id'],'revision':root['revision'],
                'response_kind':'share_work','work_evidence':evidence,'autonomous_revision':True,
                'driving_concern':root.get('driving_concern'),
                'evidence_refs':[observation['receipt_id']],'expression_origin':'requested_work_delivery' if explicit else 'kernel_work_relationship_opportunity',
                'sharing_basis':{'explicit_request':explicit,'orientation_sources':[r['source_id'] for r in orientation],
                    'related_concern':material.get('concern_id'),'verified_receipt':observation['receipt_id']}})
            changed.append(root['id'])
        if changed:self.k.save(session,state,'work_reality_reconciled',{'needs':sorted(set(changed)),
            'owner':'kernel','automatic_send':False,'model_calls':0})
