"""Persistent concern -> episodic rehearsal -> means -> actual feedback.

Rehearsal is a small operational counterfactual, not human imagination. Neither
tool descriptions nor imagined futures are admitted as lived experience.
"""
import copy
import json
import time
from pathlib import Path


class KernelConcernProcess:
    def __init__(self,kernel):
        self.k=kernel
        from psyche.practical_imagination import PracticalImagination
        self.imagination=PracticalImagination(kernel)

    @staticmethod
    def root(need):
        return (need.get('driving_concern') or need.get('origin_concern') or need.get('origin_inquiry') or need.get('contact_basis',{}).get('inquiry_id')
                or need.get('parent_need') or need['id'])

    def attach(self,state,need,choice):
        root=self.root(need)
        concerns=state.setdefault('concerns',{})
        concern=concerns.setdefault(root,{'id':root,'members':[],'sources':[],
            'episodes':[], 'status':'open','created_at':time.time()})
        if need['id'] not in concern['members']:concern['members'].append(need['id'])
        concern['sources']=list(dict.fromkeys(concern['sources']+need.get('evidence_refs',[])
                                             +[s for s in [need.get('source_id')] if s]))
        concern['topic']=need.get('topic') or need.get('contact_basis',{}).get('topic') or concern.get('topic')
        concern['question']=need.get('question',concern.get('question'))
        root_need=next((n for n in state['needs'] if n['id']==root),need)
        concern['status']=root_need['status']
        # Preserve the real association paths and memories used by selection.
        rehearsal={'need_id':need['id'],'operation':choice['operation'],
            'epistemic_status':'hypothetical','owner':'kernel','model_calls':0,
            'association_sources':copy.deepcopy(choice.get('selected',{}).get('association_sources',[])),
            'experience_receipts':copy.deepcopy(choice.get('selected',{}).get('experience_receipts',[])),
            'investment':{k:copy.deepcopy(v) for k,v in choice.get('preverbal',{}).items() if k!='alternatives'},
            'methods':copy.deepcopy(choice.get('method_rehearsal',[])),
            'constructed_plans':copy.deepcopy(choice.get('constructed_plans',[])),
            'sources':list(concern['sources'])}
        concern['rehearsal']=rehearsal
        choice['concern_id']=root
        return concern

    def resolve(self,state,need,choice):
        return self.imagination.choose(state,need,choice)

    def retire_preparations(self,state,root,revision):
        """Old verified work is history, not a competing perpetual write goal."""
        retired=[];busy=False
        for need in state['needs']:
            if (need.get('response_kind')!='prepare_material' or self.root(need)!=root
                    or need.get('revision')==revision or need['status']=='superseded'):continue
            if state.get('pending_operation',{}).get('need_id')==need['id']:
                busy=True;continue
            need['completed_before_revision']=need['status']=='satisfied'
            self.k.supersede(need,root+':'+revision);retired.append(need['id'])
        return retired,busy

    def feedback(self,session,pending,receipt):
        choice=pending['choice'];spec=choice.get('method')
        if not spec:return receipt
        state=self.k.state(session)
        history=state.setdefault('means_experiences',[])
        need=next(n for n in state['needs'] if n['id']==pending['need_id'])
        result=receipt.get('result',{})
        payload=result
        if spec.get('decode')=='json' and isinstance(result.get('body'),str):
            try:
                payload=json.loads(result['body'])
                if not isinstance(payload,dict):raise ValueError('object required')
            except (ValueError,TypeError):
                result={**result,'error':'uninterpretable_tool_representation'};payload={}
                receipt=copy.deepcopy(receipt);receipt.update(success=False,status='failed',result=result)
        if result.get('total_lines') is not None and spec.get('predicate')=='content':
            receipt=copy.deepcopy(receipt);result=receipt['result']
            result['truncated']=bool(result.get('truncated') or result.get('end_line',0)<result['total_lines'] or result.get('start_line',1)>1)
        ok=bool(receipt.get('success')) and not result.get('error') and result.get('status') not in ('failed','error')
        field=spec.get('result_field')
        absent=bool(spec.get('absence_field') and result.get(spec['absence_field']) is False)
        if ok and field and field not in payload and not absent:
            receipt=copy.deepcopy(receipt);receipt.update(success=False,status='failed')
            receipt['result']['error']='declared_observation_missing';ok=False
        observed=absent or bool(ok and field and field in payload and not result.get('truncated'))
        effect=observed and (choice['operation']!='change' or (None if absent else payload[field])==choice.get('value'))
        # A write ACK is not verification. Readback below resolves its episode.
        if not any(e['receipt_id']==pending['action_id'] for e in history):
            history.append({'method_id':spec['id'],'receipt_id':pending['action_id'],
                'entity_kind':spec['kind'],'subject':choice['subject'],'predicate':choice['predicate'],
                'need_id':pending['need_id'],'operation':choice['operation'],
                'attempt_generation':need.get('attempt_generation',0),
                'condition_receipts':choice.get('method_conditions',[]),
                'expected':choice.get('value'),'effect_observed':effect,
                'status':'await_observation' if ok and spec.get('verify') else 'observed' if effect else 'failed',
                'predicted_probability':next(m['hypothesis']['probability'] for m in choice['method_rehearsal'] if m['spec']['id']==spec['id'])})
        if observed:
            for e in history:
                if e['status']=='await_observation' and e['need_id']==pending['need_id'] and e['subject']==choice['subject'] and e['predicate']==choice['predicate']:
                    e['effect_observed']=(None if absent else payload[field])==e['expected']
                    e['status']='verified' if e['effect_observed'] else 'contradicted'
                    e['verification_receipt']=pending['action_id']
        root=choice.get('concern_id')
        if root in state.get('concerns',{}):
            concern=state['concerns'][root]
            if pending['action_id'] not in concern['episodes']:concern['episodes'].append(pending['action_id'])
            concern['last_feedback']={'receipt_id':pending['action_id'],'observed':observed,
                'acknowledged':ok,'no_relational_reward':True}
        self.k.save(session,state,'concern_actual_feedback',{'concern_id':root,'receipt_id':pending['action_id'],
            'method_id':spec['id'],'effect_observed':observed,'acknowledged':ok,'model_calls':0})
        if field and ok and field in payload:
            receipt=copy.deepcopy(receipt)
            receipt['result']['observed_value']=payload[field]
            if isinstance(payload[field],str):receipt['result']['content']=payload[field]
        return receipt

    def reconsider(self,session):
        """A retained gap is reconsidered when a viable path exists, not a timer."""
        state=self.k.state(session);changed=[]
        for need in state['needs']:
            if need['status']!='blocked' or need.get('gap',{}).get('kind') not in ('missing_grounded_operation','incomplete_observation'):continue
            choice=self.k.evaluate(state,need)
            if self.imagination.plans(state,need,choice):
                need.update(status='open');need.pop('gap',None);changed.append(need['id'])
        if changed:self.k.save(session,state,'concern_gap_reopened',{'needs':changed,'owner':'kernel','model_calls':0})

    def reconcile(self,session):
        """Retain newly understood work for later use, independent of expression.

        This is an affordance to preserve sourced material, not a diary/gift
        script, and does not assert that preservation satisfies another person.
        """
        from psyche.local_cognitive_kernel import key
        state=self.k.state(session);created=[];withdrawn=[]
        if not state.get('primary',{}).get('binding')=='production_opportunities_v1':return
        root=getattr(self.k.orch.tools,'workspace_root',None)
        if not root:return
        inquiries={n['id']:n for n in state['needs'] if n.get('mode')=='inquiry'}
        for n in state['needs']:
            if n.get('response_kind')!='prepare_material' or n['status'] in ('satisfied','superseded'):continue
            if n.get('origin_concern'):continue
            inquiry=inquiries.get(n['origin_inquiry'])
            if not inquiry or inquiry['status']=='superseded' or inquiry.get('wait_reason')=='interest_no_longer_supported':
                n.update(status='superseded',resolution='concern_support_withdrawn');withdrawn.append(n['id'])
        for inquiry in list(state['needs']):
            if inquiry.get('mode')!='inquiry' or inquiry['status'] in ('superseded','blocked'):continue
            if inquiry.get('wait_reason')=='interest_no_longer_supported':continue
            material=self.k.referents.knowledge(state,inquiry)
            if not material:
                for n in state['needs']:
                    if n.get('response_kind')=='prepare_material' and n.get('origin_inquiry')==inquiry['id'] and n['status'] not in ('satisfied','superseded'):
                        n.update(status='superseded',resolution='understanding_basis_revised');withdrawn.append(n['id'])
                continue
            content=json.dumps({'question':inquiry['question'],'topic':inquiry['topic'],
                'epistemic_status':'sourced_observations_not_verified_world_facts',
                'material':{f:{'quote':v['quote'],'receipt_id':v['receipt_id'],
                    'interpretation_source':v['understanding']['request_id'],
                    'referent':v['understanding']['referent'],'relation':v['understanding']['relation'],
                    'facts':v['understanding']['facts']} for f,v in sorted(material.items())}},ensure_ascii=False,indent=2)
            revision=key(content);nid='preparation_'+key([inquiry['id'],revision])
            retired,busy=self.retire_preparations(state,inquiry['id'],revision)
            withdrawn.extend(retired)
            if busy:continue
            if any(n['id']==nid for n in state['needs']):continue
            entity='work_'+key(inquiry['id'])
            path=str(Path(root)/('concern-'+key([session,inquiry['id']])+'.json'))
            state['entities'][entity]={'id':entity,'kind':'file','path':path,'name':inquiry['question'],
                'source_id':inquiry['source_id'],'role':'own_work_material'}
            # New evidence revises the active preparation, preserving old receipts.
            for n in state['needs']:
                if n.get('origin_inquiry')==inquiry['id'] and n.get('response_kind')=='prepare_material' and n['status'] not in ('satisfied','superseded'):
                    if state.get('pending_operation',{}).get('need_id')==n['id']:break
                    n.update(status='superseded',superseded_by=nid)
            else:
                state['needs'].append({'id':nid,'mode':'achieve','status':'open','subject':entity,
                    'predicate':'content','expected':content,'source_id':inquiry['source_id'],'quote':inquiry.get('quote',''),
                    'origin_inquiry':inquiry['id'],'response_kind':'prepare_material','internal':True,
                    'evidence_refs':[v['receipt_id'] for v in material.values()],
                    'depends_on':[],'last_selected':0,'failures':[],'revision':revision})
                created.append(nid)
        if created or withdrawn:self.k.save(session,state,'concern_preparation_formed',{'needs':created,'withdrawn':withdrawn,'owner':'kernel','model_calls':0})
