"""A person's changing lived account can remain an aim without a web inquiry.

Reappraisal compares sourced meanings; it does not infer a hidden emotion.
Retention and expression are competing means, not mandatory follow-up scripts.
"""
import copy
import json
import time
from pathlib import Path


class RelationalConcern:
    def __init__(self,kernel):self.k=kernel

    def frame(self,state,root,p):
        from psyche.relational_feedback import counts
        episodes=[e for e in p['episodes'].values() if e.get('concern_id')==root['id']]
        r,d=counts(episodes)
        children=[n for n in state['needs'] if n.get('origin_concern')==root['id']
            and n.get('revision')==root['revision'] and n['status']!='superseded']
        preparations=[n for n in children if n.get('response_kind')=='prepare_material']
        retained=not preparations or any((v:=state['observations'].get(self.k.slot(n['subject'],n['predicate'])))
            and v.get('complete') and v['value']==n['expected'] for n in preparations)
        retained=retained or any(n.get('mode')=='work' and n.get('verified_receipt') for n in children)
        # Having a possible utterance does not create an obligation to send it.
        # A relationship aim learns communication's interpersonal consequences;
        # transport success alone must not make repeated approach rewarding.
        return [1.,float(root.get('review',{}).get('revision')==root['revision']),r/(1+r+d),1.,float(retained)]

    def material(self,session,state,person):
        from psyche.local_cognitive_kernel import key
        with self.k.db._get_connection() as c:
            sources={r[0]:r[1] for r in c.execute("SELECT source_id,text FROM kernel_inputs WHERE session_id=? AND origin='external' AND status='integrated'",(session,))}
        result={}
        for claim in state.get('assertions',[]):
            if (claim.get('subject')!=person or claim.get('status')!='active' or claim.get('mode')!='reported'
                    or not claim.get('quote') or claim['quote'] not in sources.get(claim.get('source_id'),'')
                    or claim.get('attribution') not in (None,person)):continue
            slot=key([claim['subject'],claim['predicate'],claim.get('attribution')])
            result[slot]={k:claim.get(k) for k in ('id','subject','predicate','value','quote','source_id')}
        for relation in self.k.social.active(state,'interested_in'):
            if (relation['subject']!=person or relation.get('mode')!='reported' or not relation.get('quote')
                    or relation['quote'] not in sources.get(relation.get('source_id'),'')):continue
            slot=key([person,'interested_in',relation['value']])
            result[slot]={k:relation.get(k) for k in ('subject','predicate','value','quote','source_id')}
        return result

    def connections(self,state,material,prior_anchors):
        """Reawaken existing object relations; a path is not a causal fact."""
        from psyche.local_cognitive_kernel import key
        sources={v['source_id'] for v in material.values()}
        anchors={eid:sorted(set(refs)&sources) for eid,refs in prior_anchors.items()
            if eid in state['entities'] and set(refs)&sources}
        for v in material.values():
            if v.get('value') in state['entities'] and state['entities'][v['value']].get('kind')=='concept':
                anchors.setdefault(v['value'],[]).append(v['source_id'])
        for e in state['entities'].values():
            if e.get('kind')=='concept' and e.get('source_id') in sources:anchors.setdefault(e['id'],[]).append(e['source_id'])
        anchors={eid:sorted(set(refs)) for eid,refs in anchors.items()}
        targets={r['value'] for r in self.k.social.active(state,'interested_in') if r['subject']==state.get('self_id')}
        targets.update(anchors)
        edges=[r for r in self.k.social.active(state,'associated_with') if r.get('mode')=='reported' and r.get('source_id') and r.get('quote')]
        result={}
        for anchor in sorted(anchors):
            for target in sorted(targets-{anchor}):
                if target not in state['entities']:continue
                path=self.k.social.path(edges,anchor,target)
                if not path:continue
                signature=key([anchor,target,[(r['subject'],r['predicate'],r['value']) for r in path]])
                result[signature]={'from':anchor,'to':target,'path':copy.deepcopy(path),
                    'source_ids':list(dict.fromkeys(r['source_id'] for r in path)),
                    'epistemic_status':'association_not_observed_causation'}
        return result,anchors

    def reconcile(self,session):
        from psyche.local_cognitive_kernel import key
        k=self.k;state=k.state(session)
        if not k.desire.substrate(session)[2]:return
        person=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
        orientations=[r for r in k.social.active(state,'values') if r['subject']==state.get('self_id')
            and r['value'] in ('understanding','connection')]
        if not person:return
        roots=[n for n in state['needs'] if n.get('mode')=='relational']
        changed=False
        if not orientations:
            for n in state['needs']:
                if n in roots or n.get('origin_concern') in {r['id'] for r in roots}:
                    if n['status'] not in ('satisfied','superseded'):
                        k.supersede(n,'orientation_withdrawn');changed=True
            if changed:k.save(session,state,'relational_orientation_withdrawn',{'owner':'kernel'})
            return
        material=self.material(session,state,person)
        if not material:return
        root=next(iter(roots),None)
        connections,anchors=self.connections(state,material,(root or {}).get('anchor_sources',{}))
        revision=key([ {slot:item['value'] for slot,item in sorted(material.items())}, sorted(connections)])
        if root is None:
            root={'id':'relationship_'+key([session,person]),'mode':'relational','status':'open',
                'subject':state['self_id'],'topic':person,'person':person,'predicate':'understanding',
                'origin':'lived_relationship','depends_on':[],'last_selected':0,'failures':[]}
            state['needs'].append(root)
        if root.get('anchor_sources')!=anchors:root['anchor_sources']=anchors;changed=True
        retired,_=k.concerns.retire_preparations(state,root['id'],revision)
        changed=changed or bool(retired)
        resuming=root.get('superseded_by')=='orientation_withdrawn'
        if root.get('revision')!=revision or resuming:
            root.update(revision=revision,material=material,connections=connections,
                status='waiting' if resuming and root.get('review',{}).get('revision')==revision else 'open',
                source_id=list(material.values())[-1]['source_id'],quote=list(material.values())[-1]['quote'],
                evidence_refs=list(dict.fromkeys(v['source_id'] for v in material.values())),
                orientation_sources=[r['source_id'] for r in orientations])
            root.pop('superseded_by',None);changed=True
            # An unfinished expression is revised, not sent alongside its successor.
            for n in state['needs']:
                if (resuming and n.get('origin_concern')==root['id'] and n.get('revision')==revision
                        and n.get('superseded_by')=='orientation_withdrawn' and not n.get('expression_receipt')):
                    n.update(status='open');n.pop('superseded_by',None)
                if (n.get('origin_concern')==root['id'] and n.get('revision')!=revision
                        and n['status'] not in ('satisfied','superseded') and not n.get('expression_receipt')
                        and state.get('pending_operation',{}).get('need_id')!=n['id']):
                    k.supersede(n,root['id']+':'+revision)
        review=root.get('review',{})
        if review.get('revision')==revision:
            allowed=not state.get('dialogue',{}).get('closed') and k.social.preference(state,person) not in ('silence','ask_first')
            for n in state['needs']:
                if n.get('origin_concern')!=root['id'] or n.get('response_kind')!='relational_expression' or n.get('expression_receipt'):continue
                if n['status']=='open' and not allowed:
                    n.update(status='waiting',wait_reason='relational_context');changed=True
                elif n['status']=='waiting' and n.get('wait_reason')=='relational_context' and allowed:
                    n.update(status='open');n.pop('wait_reason');changed=True
        if changed:k.save(session,state,'relational_concern_revisited',{'concern_id':root['id'],'revision':revision,
            'source_ids':root['evidence_refs'],'new_external_message_required':False,'owner':'kernel','model_calls':0})

    def advance(self,session,state,need):
        from psyche.local_cognitive_kernel import key
        k=self.k;previous=need.get('review',{});current=need['material'];delta=[]
        for slot,item in current.items():
            prior=previous.get('material',{}).get(slot)
            if prior and prior['value']!=item['value']:
                delta.append({'kind':'changed_account','before':prior,'after':item})
            elif previous and not prior:
                delta.append({'kind':'new_account','after':item})
        if previous:
            delta.extend({'kind':'new_connection','connection':v} for signature,v in need.get('connections',{}).items()
                if signature not in previous.get('connections',{}))
        # First review establishes context; imported history is not a fresh
        # interpersonal event demanding a backlog of unsolicited messages.
        receipt='relational_review_'+key([need['id'],need['revision']])
        review={'receipt_id':receipt,'revision':need['revision'],'material':copy.deepcopy(current),
            'delta':delta,'connections':copy.deepcopy(need.get('connections',{})),
            'previous_receipt':previous.get('receipt_id'),'at':time.time(),
            'epistemic_status':'comparison_of_reported_accounts','model_calls':0}
        need.setdefault('reviews',[]).append(review);need['review']=review
        need.update(status='waiting',wait_reason='retained_relationship_concern')
        self.form_means(session,state,need,review)
        k.save(session,state,'relational_experience_reappraised',{'concern_id':need['id'],**review,'owner':'kernel'})
        return {'handled':True,'action':'reappraise_relationship','concern_id':need['id'],
            'receipt_id':receipt,'changes':len(delta),'baseline':not bool(previous),'model_calls':0}

    def form_means(self,session,state,root,review):
        from psyche.local_cognitive_kernel import key
        k=self.k;rid=root['id'];revision=root['revision']
        base={'origin_concern':rid,'revision':revision,'source_id':root['source_id'],'quote':root['quote'],
            'status':'open','last_selected':0,'depends_on':[],'failures':[],
            'evidence_refs':root['evidence_refs'],'autonomous_revision':True}
        workspace=getattr(k.orch.tools,'workspace_root',None)
        if workspace:
            entity='work_'+key(rid);nid='retention_'+key([rid,revision])
            state['entities'][entity]={'id':entity,'kind':'file','path':str(Path(workspace)/('concern-'+key([session,rid])+'.json')),
                'name':'关系经历材料','role':'own_work_material','source_id':root['source_id']}
            if not any(n['id']==nid for n in state['needs']):
                content=json.dumps({'concern_id':rid,'person':root['person'],'review':review,
                    'epistemic_status':'reported_accounts_and_local_comparison_not_other_persons_response'},ensure_ascii=False,indent=2)
                state['needs'].append({**base,'id':nid,'mode':'achieve','subject':entity,'predicate':'content',
                    'expected':content,'response_kind':'prepare_material','internal':True})
        if not review['delta']:return
        # A newly noticed relation between old and new accounts is a possible
        # expression. Ordinary already-communicated additions are not new again.
        used=k.expression.communicated(state)
        spoken={m.get('source_id') for n in state['needs'] for m in n.get('expression_frame',{}).get('speech_meanings',[])
            if m.get('id') in used}
        delta=[d for d in review['delta'] if d['kind'] in ('changed_account','new_connection') or d['after']['source_id'] not in spoken]
        if not delta:return
        evidence=[]
        for d in delta:
            if d['kind']=='new_connection':
                connection=d['connection'];names=[]
                for r in connection['path']:
                    for eid in (r['subject'],r['value']):
                        name=state['entities'][eid].get('name',eid)
                        if name not in names:names.append(name)
                evidence.append({'source_id':review['receipt_id'],'text':'我把这些已有线索联系起来：'+'—'.join(names)+'。这只是联想，不证明因果关系。',
                    'epistemic_status':'kernel_association','evidence_refs':connection['source_ids']})
                continue
            if d.get('before'):
                v=d['before'];evidence.append({'source_id':v['source_id'],'text':'对方此前说过：'+v['quote'],
                    'quote':v['quote'],'epistemic_status':'recorded_interlocutor_message'})
            v=d['after'];evidence.append({'source_id':v['source_id'],'text':v['quote'],'quote':v['quote'],'epistemic_status':'reported'})
        evidence.append({'source_id':review['receipt_id'],'text':'我已经比较了对方先前与后来的叙述，并更新了保存的理解；变化的原因仍未确认。',
            'epistemic_status':'kernel_observed_action'})
        nid='relational_expression_'+key([rid,revision])
        if not any(n['id']==nid for n in state['needs']):
            state['needs'].append({**base,'id':nid,'mode':'answer','subject':state['self_id'],
                'predicate':'relational_understanding','response_kind':'relational_expression','phase':'consider',
                'expression_origin':'kernel_relationship_reappraisal','relationship_evidence':evidence,
                'appraisal':{'own_intention':'把重新形成的理解与对方交流，尚不清楚的部分保持为未知。',
                    'source_ids':[review['receipt_id']], 'epistemic_status':'kernel_selected_intention'}})
