"""Bind primary experiential investment to actual production opportunities.

These are declared operational receptors (available sources, sourced knowledge,
reciprocal contact, delivered expression), not measured feelings or physiology.
Words are interpreted elsewhere; this adapter never asks an LLM what to pursue.
"""
import copy
import json
import time
import uuid
from psyche.primary_process import PrimaryProcess
from psyche.kernel_native_foundation import ready as orientation_ready
from psyche.relational_feedback import RelationalFeedback, counts


def adequacy(count):return max(0,count)/(1+max(0,count))


class ProductionDesire:
    def __init__(self,kernel):
        self.k=kernel;self.relationships=RelationalFeedback(kernel)
        self.empty_agendas={}
        from psyche.production_concern import ProductionConcern
        self.concern_dynamics=ProductionConcern(kernel)

    def home(self,session):
        with self.k.db._get_connection() as c:
            binding=c.execute('SELECT channel FROM session_bindings WHERE internal_session_id=?',(session,)).fetchone()
        return self.k.continuity.home(session) if binding and binding['channel']=='qq' else None

    def ensure(self,session):
        home=self.home(session)
        if not home:return
        state=self.k.state(home)
        if state.get('primary'):
            p=state['primary']
            if p.get('binding')=='production_opportunities_v1' and p.get('cue_dim')==4:
                # Old episodes had no source-context observation. Zero is
                # unknown, not a retroactive judgement of their relevance.
                p['cue_dim']=8
                for e in p['traces']+list(p['episodes'].values()):
                    if len(e.get('cue',[]))==4:e['cue'].extend([0.]*4)
                if p.get('frame') and len(p['frame']['cue'])==4:p['frame']['cue'].extend([0.]*4)
                self.k.save(home,state,'primary_source_context_bound',{'old_context':'unobserved','owner':'kernel'})
            if p.get('binding')=='production_opportunities_v1' and len(p['setpoints'])==4:
                p['setpoints'].append(1.);p['tension'].append(0.)
                p['receptors'].append('verified_recoverable_work')
                for e in p['traces']+list(p['episodes'].values()):
                    for field in ('sensed','before','after','change','predicted_change','prediction_error','tension'):
                        if field in e and len(e[field])==4:e[field].append(1. if field in ('sensed','before','after') else 0.)
                self.k.save(home,state,'primary_work_receptor_bound',{'historical_work_rewards':0})
            if p.get('binding')=='production_opportunities_v1' and p.get('discovery_feedback_version')!=2:
                p['discovery_feedback_version']=2;p['receptors'][0]='question_progress_from_discovery'
                self.k.save(home,state,'primary_discovery_feedback_revised',{'old_episodes_preserved':True,'new_action_binding':'question_progress_v2'})
            if p.get('binding')=='production_opportunities_v1' and p.get('referent_feedback_version')!=1:
                p['referent_feedback_version']=1;p['receptors'][1]='understood_question_observations'
                self.k.save(home,state,'primary_reference_feedback_revised',{'old_episodes_preserved':True,'new_action_binding':'referent_understanding_v1'})
            return
        if not orientation_ready(state):return
        state['primary']={'binding':'production_opportunities_v1','setpoints':[1.,1.,1.,1.,1.],
            'cue_dim':8,'actions':[],'retention':.85,'bandwidth':.35,'traces':[],
            'sequence':0,'frame':None,'pending':None,'tension':[0.]*5,'episodes':{},
            'discovery_feedback_version':2,'referent_feedback_version':1,
            'receptors':['question_progress_from_discovery','understood_question_observations','reciprocal_contact','delivered_expression','verified_recoverable_work']}
        self.k.save(home,state,'primary_production_bound',{'owner':'kernel','dimensions':state['primary']['receptors'],
            'historical_rewards_fabricated':False,'model_calls':0})

    def substrate(self,session):
        home=self.home(session)
        state=self.k.state(home) if home else {}
        p=state.get('primary',{})
        return (home,state,p) if p.get('binding')=='production_opportunities_v1' else (None,None,None)

    def language_sources(self):
        """Language serves pending observations of actual selected investments."""
        with self.k.db._get_connection() as c:
            pending={r[0] for r in c.execute("SELECT source_id FROM kernel_inputs WHERE status='pending' AND origin IN ('contact_observation','contact_reference','source_candidates')")}
            if not pending:return []
            states=[json.loads(r[0]) for r in c.execute("SELECT kernel_json FROM cognitive_sessions WHERE json_extract(kernel_json,'$.primary.binding')='production_opportunities_v1'")]
        # Resolve what an invested act actually did before spending the next
        # language slice on more possible sources. External input scheduling
        # remains owned by the caller; this only orders local representation.
        observed={r['request_id'] for s in states for r in s.get('contact_understandings',{}).values()
            if r['request_id'] in pending and any(e.get('kind')=='read' and e.get('tool_action_id')==r['receipt_id']
                for e in s['primary']['episodes'].values())}
        if observed:return sorted(observed)
        return sorted({source for s in states for e in s['primary']['episodes'].values() if e.get('kind') in ('read','seek_source')
            for source in [e.get('tool_action_id')]+[r['request_id'] for r in list(s.get('contact_understandings',{}).values())+list(s.get('source_catalogs',{}).values()) if r['receipt_id']==e.get('tool_action_id')]
            if source in pending})

    def concern_frame(self,state,inquiry,p):
        """One perceived discrepancy for competing means of the same concern.

        These are operational aims, not innate human drives. Crucially, choosing
        a different activity no longer manufactures a different need deficit.
        """
        if inquiry.get('mode')=='relational':return self.k.relationship_concerns.frame(state,inquiry,p)
        if inquiry.get('mode')=='work':
            episodes=[e for e in p['episodes'].values() if e.get('concern_id')==inquiry['id']]
            replied,declined=counts(episodes)
            return [1.,1.,replied/(1+replied+declined),1.,float(bool(inquiry.get('verified_receipt')))]
        topic=inquiry['topic'];episodes=[e for e in p['episodes'].values() if e['topic']==topic]
        known=len(self.k.referents.knowledge(state,inquiry))
        useful=sum(e.get('outcome')=='question_progress_from_discovery' and e.get('reassessed_gain',e.get('measured_gain',0))>0 for e in episodes)
        replied,declined=counts(episodes)
        expressed=sum(e.get('outcome')=='platform_delivery' for e in episodes)
        preparations=[n for n in state['needs'] if n.get('origin_inquiry')==inquiry['id'] and n.get('response_kind')=='prepare_material'
                      and n['status']!='superseded']
        retained=any((o:=state['observations'].get(self.k.slot(n['subject'],n['predicate'])))
            and o.get('complete') and o['value']==n['expected'] for n in preparations[-1:])
        # No material to retain means no current retention discrepancy.
        return [adequacy(useful),adequacy(known),replied/(1+replied+declined),adequacy(expressed),float(retained or not known)]

    def describe(self,session,state,need,choice,p,own):
        """Project an already grounded opportunity, never invent an action."""
        work=need if need.get('mode')=='work' else next((n for n in state['needs']
            if n['id']==need.get('origin_concern') and n.get('mode')=='work'),None)
        # Accepted explicit work and its prerequisites use the ordinary task
        # scheduler throughout; optional-interest scores must not demote them
        # before their final delivery stage.
        if work and work.get('work_spec',{}).get('kind')=='requested':return None
        if need.get('response_kind')=='share_work' and need.get('sharing_basis',{}).get('explicit_request'):return None
        if choice.get('operation')=='satisfied':return None
        if need.get('mode')=='work':
            kind='compose';inquiry=need;topic=need['topic'];person=session;family='local_authored_work'
        elif need.get('mode')=='relational':
            kind='reflect';inquiry=need;topic=need['topic'];person=session;family='episodic_comparison'
        elif need.get('mode')=='inquiry' and choice['operation'] in ('discover','observe','recall_contact'):
            kind='seek_source' if choice['operation']=='discover' else 'read'
            inquiry=need;topic=need['topic'];person=None
            resource=state['entities'].get(choice.get('subject'),{})
            family='discovery' if kind=='seek_source' else resource.get('family',resource.get('kind','reading'))
        elif need.get('origin')=='kernel_inquiry_gap':
            kind='ask';topic=need.get('contact_basis',{}).get('topic')
            inquiry=next((n for n in own['needs'] if n['id']==need.get('contact_basis',{}).get('inquiry_id')),None)
            if inquiry:topic=inquiry['topic']
            person=session;family='person'
        elif need.get('response_kind') in ('share_learning','prepare_material','relational_expression','share_work'):
            root=need.get('origin_concern') or need.get('origin_inquiry')
            kind='prepare' if need.get('response_kind')=='prepare_material' else 'share'
            inquiry=next((n for n in state['needs']+own['needs'] if n['id']==root),None)
            topic=inquiry['topic'] if inquiry else root;person=session;family='expression'
        else:return None
        if work and work.get('driving_concern'):
            inquiry=next((n for n in state['needs'] if n['id']==work['driving_concern']),None)
            topic=inquiry['topic'] if inquiry else None
        if not topic or not inquiry:return None
        from psyche.local_cognitive_kernel import key
        axis={'seek_source':0,'read':1,'reflect':1,'ask':2,'share':3,'prepare':4,'compose':4}[kind]
        actuator=key([kind+':referent_understanding_v1' if kind in ('seek_source','read') else kind,topic,person,family])
        known=(int(bool(inquiry.get('verified_receipt'))) if inquiry.get('mode')=='work' else int(inquiry.get('review',{}).get('revision')==inquiry['revision']) if inquiry.get('mode')=='relational'
            else len(self.k.referents.knowledge(own if inquiry in own['needs'] else state,inquiry)))
        available=len({r for d in inquiry.get('discoveries',[]) for r in d.get('resources',[])})
        episodes=[e for e in p['episodes'].values() if e.get('person')==person
            and (person is not None or e['topic']==topic)]
        # No timer or successful queue insertion supplies relational feedback.
        reciprocated,declined=counts(episodes)
        delivered=sum(e.get('outcome')=='platform_delivery' for e in episodes)
        useful_sources=sum(e.get('outcome')=='question_progress_from_discovery' and e.get('reassessed_gain',e.get('measured_gain',0))>0 for e in episodes)
        count=[useful_sources,known,reciprocated,delivered,0][axis]
        sensed=self.concern_frame(own if inquiry in own['needs'] else state,inquiry,p)
        cue=[adequacy(known),adequacy(available),adequacy(reciprocated),float(bool(inquiry.get('encounter_bases')))]
        # The same family can offer different evidence. Earlier unsuccessful
        # reading without a snippet is not experience of a newly observed,
        # specifically relevant snippet. This context conditions recall; it
        # supplies neither a reward nor a command to read.
        hint=state['entities'].get(choice.get('subject'),{}).get('search_appraisals',{}).get(inquiry['id'],{}) if kind=='read' else {}
        observed_hint=bool(hint.get('perception_version')==2 and hint.get('basis') and hint.get('source_id'))
        cue.extend(float(observed_hint and hint.get('relation')==r) for r in ('direct','related','unrelated','unclear'))
        concern_episodes=[e for e in p['episodes'].values() if e['topic']==topic]
        experience_ids=list(dict.fromkeys([actuator]+[t['actuator_id'] for t in p['traces']
            if person is not None and t.get('person')==person and t.get('kind')==kind
            and (t.get('relational_scope')!='topic' or t.get('topic')==topic)]))
        return {'actuator_id':actuator,'kind':kind,'topic':topic,'person':person,'axis':axis,'count':count,
            'feedback_basis':'referent_understanding_v1' if kind in ('seek_source','read') else 'actual_social_receipt',
            'experience_ids':experience_ids,
            'experience_trace_ids':[t['trace_id'] for t in p['traces'] if t['actuator_id'] in experience_ids
                and (t.get('relational_scope')!='topic' or t.get('topic')==topic)],
            'sensed':sensed,'cue':cue,'need_id':need['id'],'session':session,'frame_version':2,'concern_id':inquiry['id'],
            'concern_revision':inquiry.get('revision'),
            'reciprocated':reciprocated,'declined':declined,
            'concern_reciprocated':counts(concern_episodes)[0],
            'concern_declined':counts(concern_episodes)[1],
            'source_ids':list(dict.fromkeys(s for s in inquiry.get('evidence_refs',[])+[need.get('source_id')] if s))}

    def rank(self,session,state,candidates):
        home,own,p=self.substrate(session)
        if not p:return candidates
        described=[]
        for stage,last,tendency,nid,need,choice in candidates:
            desc=self.describe(session,state,need,choice,p,own)
            if desc:described.append((nid,desc,choice))
        dynamic_scores=self.concern_dynamics.score(state,p,described)
        ranked=[];compared=[]
        for item in candidates:
            stage,last,tendency,nid,need,choice=item
            desc=self.describe(session,state,need,choice,p,own)
            if not desc:
                ranked.append((stage,-1,last,nid,need,choice));continue
            # Once invested, finish the chosen act; new learning affects the
            # next choice, not every language realization retry.
            episode=p['episodes'].get(need.get('primary_episode'))
            unfinished_contact=next((c for c in need.get('contacts',[]) if episode
                and c['receipt_id']==episode.get('tool_action_id') and c.get('reading_incomplete')),None)
            reading_continuation=bool(unfinished_contact and desc['kind']=='read'
                and state['entities'].get(choice.get('subject'),{}).get('reading_of')==unfinished_contact['resource'])
            if episode and episode['status']=='pending' and (desc['kind'] in ('ask','share','prepare')
                    or need.get('instrumental_plan') or reading_continuation):
                choice['primary_episode']=need['primary_episode']
                ranked.append((stage,-.5,last,nid,need,choice));continue
            action={'id':desc['actuator_id'],'effort_cost':.02,'experience_ids':desc['experience_ids'],
                'experience_trace_ids':desc['experience_trace_ids']}
            appraisal=PrimaryProcess.appraise(p,{'cue':desc['cue'],'sensed':desc['sensed'],
                'available':[action['id']]},[action])
            dynamic=dynamic_scores.get((nid,desc['actuator_id']))
            if dynamic:
                appraisal={**appraisal,'operation':'primary_act' if dynamic['investment']>0 else 'primary_wait',
                           'selected':dynamic,'candidates':[dynamic]}
            # Continuity's resource order is an intermediate computation. Its
            # object term enters the production investment once, independently
            # of the production model's source-family prediction.
            object_term = choice.get('selected', {}).get('object_investment', 0.) if desc['kind'] == 'read' else 0.
            followup_effort = choice.get('selected', {}).get('followup_effort', 0.) if desc['kind'] == 'read' else 0.
            if (object_term or followup_effort) and appraisal.get('candidates'):
                score, = appraisal['candidates']
                # Production scores use a different scale from continuity.
                # A fresh read on its own preserves priority over a similarly
                # useful return without imposing an unrelated fixed minimum.
                effort = min(followup_effort, max(0., score['investment']) * .35)
                score = {**score, 'instrumental_investment': score['investment'],
                         'object_investment': object_term, 'followup_effort': effort,
                         'investment': score['investment'] + object_term - effort}
                appraisal = {**appraisal, 'operation': 'primary_act' if score['investment'] > 0 else 'primary_wait',
                             'selected': score, 'candidates': [score]}
            compared.append({'need_id':nid,'topic':desc['topic'],'person':desc['person'],
                'kind':desc['kind'],'subject':choice.get('subject'),'operation':choice['operation'],
                'cue':desc['cue'],'sensed':desc['sensed'],
                'candidates':appraisal.get('candidates',[]),'decision':appraisal['operation']})
            if appraisal['operation']!='primary_act':continue
            score=appraisal['selected']
            choice={**choice,'preverbal':{**desc,'investment':score,'tension':appraisal['tension'],
                'history_sequence':p['sequence'],'owner':'kernel'}}
            # Preserve completion priority, then let experienced investment
            # choose the topic/person/content; age only resolves equal scores.
            ranked.append((stage,-score['investment'],last,nid,need,choice))
        for item in ranked:
            if item[-1].get('preverbal'):item[-1]['preverbal']['alternatives']=compared
        return ranked

    def order_sessions(self,sessions,**selection):
        """A shared individual compares eligible contacts across QQ sessions."""
        ranked=[];self.empty_agendas={}
        with self.k.db._get_connection() as c:
            last=c.execute('SELECT family FROM kernel_turn_cursor WHERE slot=3').fetchone()
            cursor=c.execute('SELECT family FROM kernel_turn_cursor WHERE slot=4').fetchone()
        served=json.loads(cursor[0]) if cursor and not selection.get('local_only') else {}
        maintenance_yields=bool(last and last[0]=='maintenance')
        for index,session in enumerate(sessions):
            state=self.k.state(session)
            pending=state.get('pending_operation')
            if pending:
                with self.k.db._get_connection() as c:
                    receipt=c.execute('SELECT result_json FROM actions WHERE action_id=?',(pending['action_id'],)).fetchone()
                if (receipt and receipt[0]) or not self.k.tool_jobs.running(pending['action_id']):
                    # Observed consequences are not optional new activities.
                    # Excluding the in-flight need from select() must not let
                    # another conversation starve its completed feedback.
                    self.empty_agendas[session]=False
                    ranked.append((-2,0,index,session));continue
            selected=self.k.select(state,session=session,**selection)
            self.empty_agendas[session]=not bool(selected)
            # Reconcile empty agendas before starting new activities (stage 2),
            # but don't re-scan every historical session before finishing an
            # already selected expression (stages 0/1). Both remain runnable.
            # Reconciliation must run, but repeatedly reconciling an empty
            # agenda cannot starve an eligible retry or a new chosen activity.
            # Alternate maintenance with runnable work across persisted turns.
            if not selected:ranked.append((3 if maintenance_yields else 1.5,0,index,session));continue
            need,choice=selected
            stage=-1 if self.k.ready_expression(state,need,session) else self.k.scheduling_stage(need)
            value=choice.get('preverbal',{}).get('investment',{}).get('investment',1.)
            ranked.append((stage,-value,index,session))
        # Completion priority belongs within a conversation. An indefinitely
        # retried expression in one session must not deny every other session
        # a language-capable turn. Local work while that worker is busy does
        # not consume this cursor. Ready tool receipts retain their priority.
        least=min((served.get(r[-1],0) for r in ranked if not self.empty_agendas.get(r[-1])),default=0)
        def fair_key(row):
            stage,value,index,session=row
            if stage<0:return (-1,0,stage,value,index)
            epoch=least if self.empty_agendas.get(session) else served.get(session,0)
            return (0,epoch,stage,value,index)
        return [r[-1] for r in sorted(ranked,key=fair_key)]

    def contact_priority(self,session,state,inquiry):
        home,own,p=self.substrate(session)
        if not p:return None
        hypothetical={'id':'candidate:'+inquiry['id'],'origin':'kernel_inquiry_gap',
            'contact_basis':{'inquiry_id':inquiry['id']},'source_id':inquiry['source_id']}
        d=self.describe(session,state,hypothetical,{},p,own)
        if not d:return None
        result=PrimaryProcess.appraise(p,{'cue':d['cue'],'sensed':d['sensed'],'available':[d['actuator_id']]},
            [{'id':d['actuator_id'],'effort_cost':.02,'experience_ids':d['experience_ids'],
                'experience_trace_ids':d['experience_trace_ids']}])
        return result.get('selected',{}).get('investment',0.)

    def begin(self,session,state,need,choice):
        decision=choice.get('preverbal')
        if not decision:return state,need
        home,own,p=self.substrate(session)
        if home==session:own=state;p=state['primary']
        eid='investment_'+uuid.uuid4().hex
        episode={**copy.deepcopy(decision),'action_id':eid,'observation_id':eid,
            'before':decision['sensed'],'predicted_change':decision['investment']['predicted_change'],
            'training_exposure':False,'status':'pending','created_at':time.time()}
        if choice.get('operation')=='recall_contact':episode['tool_action_id']=choice['receipt_id'];episode['reused_observation']=True
        p['episodes'][eid]=episode;p['frame']={'cue':decision['cue'],'sensed':decision['sensed'],'observation_id':eid}
        p['tension']=decision['tension'];need['primary_episode']=eid;need['primary_home']=home
        choice['primary_episode']=eid
        self.k.save(home,own,'primary_production_choice',{'episode_id':eid,**decision,'model_calls':0})
        if home!=session:self.k.save(session,state,'primary_investment_attached',{'episode_id':eid,'need_id':need['id'],'home':home})
        return state,need

    def link_operation(self,session,episode_id,action_id):
        home,state,p=self.substrate(session)
        if p and episode_id in p['episodes']:
            p['episodes'][episode_id]['tool_action_id']=action_id
            self.k.save(home,state,'primary_effect_linked',{'episode_id':episode_id,'receipt_expected':action_id})

    def discovery_effect(self,state,need,episode,*,focused=None):
        """A search is assessed through its actual, possibly delayed, effects."""
        from psyche.local_cognitive_kernel import key
        action=episode.get('tool_action_id')
        found=next((d for d in need.get('discoveries',[]) if d['receipt_id']==action),None)
        if found is None:return None
        resources=set(found.get('resources',[]))
        existing=[r for r in need.get('contacts',[]) if not r.get('reading_incomplete') and (
            r['resource'] in resources or state['entities'].get(r['resource'],{}).get('reading_of') in resources)]
        contacts=[r for r in existing if r.get('observed_at',0)>=episode['created_at']]
        if focused is None:focused=set(self.k.referents.knowledge(state,need))
        useful=[r for r in contacts if focused.intersection(r.get('new_observations',[]))]
        material=[v for v in need.get('knowledge',{}).values() if v['receipt_id'] in {r['receipt_id'] for r in contacts}]
        records=[self.k.referents.record(state,need,v) for v in material]
        unresolved=any(not r for r in records)
        completed={state['entities'].get(r['resource'],{}).get('reading_of',r['resource']) for r in existing}
        rejected={r for r in resources if (
            hint:=state['entities'].get(r,{}).get('search_appraisals',{}).get(need['id'],{})).get('relation')=='unrelated'
            and hint.get('perception_version')==2 and hint.get('basis') and hint.get('source_id')==action}
        completed.update(rejected)
        if not (useful or not resources or resources.issubset(completed) and not unresolved):return None
        evidence=[r['request_id'] for r in records if r]
        evidence.extend(state['entities'][r]['search_appraisals'][need['id']].get('request_id') for r in sorted(rejected))
        gain=1 if useful else 0
        return {'gain':gain,'receipt':action,'downstream_receipts':[r['receipt_id'] for r in contacts],
            'disqualified_candidates':sorted(rejected),'feedback_sources':[v for v in evidence if v],
            'signature':key([gain,evidence,[r['receipt_id'] for r in contacts],sorted(rejected)])}

    def reconcile(self,session):
        """Integrate receipts once, including after a process restart."""
        home,state,p=self.substrate(session)
        if not p:return
        changed=[]
        # Reconciliation runs inside the kernel's serialized turn. Load each
        # participating session once, not once per historical episode. The
        # cache is local to this pass, so later feedback sees fresh state.
        states={home:state};knowledge_by_need={}
        def knowledge_for(local,need):
            # All episodes in this serialized pass see the same reference
            # context. Learning below changes investment traces, not the
            # source interpretations. Recompute on the next pass so newly
            # received corrections still change prior outcome assessments.
            identity=(id(local),need['id'])
            if identity not in knowledge_by_need:
                knowledge_by_need[identity]=self.k.referents.knowledge(local,need)
            return knowledge_by_need[identity]
        for eid,e in p['episodes'].items():
            if e['session'] not in states:states[e['session']]=self.k.state(e['session'])
            local=states[e['session']]
            need=next((n for n in local['needs'] if n['id']==e['need_id']),None)
            if not need:continue
            if e.get('kind')=='prepare' and need['status'] in ('open','blocked'):
                viable=self.k.concerns.imagination.plans(local,need,self.k.evaluate(local,need))
                if e['status']=='integrated' and e.get('outcome')=='preparation_unfinished' and need.get('primary_episode')==eid and viable:
                    e.setdefault('intermediate_outcomes',[]).append({'outcome':e['outcome'],'receipt_id':e.get('receipt_id'),'action_id':e['action_id']})
                    e.update(status='pending',outcome='preparation_continued',action_id=e['action_id']+':continued')
                    changed.append({'episode_id':eid,'outcome':'preparation_continued','basis':'active_goal_has_viable_means'})
            if e['status']=='integrated' and e.get('kind')=='seek_source':
                effect=self.discovery_effect(local,need,e,focused=set(knowledge_for(local,need)))
                previous=e.get('reassessed_gain',e.get('measured_gain',0))
                if effect and effect['gain']!=previous:
                    before=list(e['before']);before[e['axis']]=adequacy(e['count']+previous)
                    after=list(before);after[e['axis']]=adequacy(e['count']+effect['gain'])
                    correction={**e,'action_id':eid+':discovery:'+effect['signature'],'before':before,
                        'predicted_change':[0.]*len(before),'created_at':time.time(),
                        'reassessment_of':eid,'feedback_sources':effect['feedback_sources']}
                    trace=PrimaryProcess.learn(p,correction,after,effect['receipt'])
                    e['reassessed_gain']=effect['gain']
                    e.setdefault('reassessments',[]).append({'trace_id':trace['trace_id'],
                        'previous_gain':previous,'gain':effect['gain'],'feedback_sources':effect['feedback_sources']})
                    changed.append({'episode_id':eid,'outcome':'discovery_reassessed','trace_id':trace['trace_id'],
                        'previous_gain':previous,'measured_gain':effect['gain']})
                continue
            if e['status']=='integrated' and e.get('kind')=='read' and e.get('feedback_basis')=='referent_understanding_v1':
                from psyche.local_cognitive_kernel import key
                material=[(f,v) for f,v in need.get('knowledge',{}).items() if v['receipt_id']==e.get('tool_action_id')]
                records=[self.k.referents.record(local,need,v) for _,v in material]
                if material and all(records):
                    reviewed=key([r['request_id'] for r in records])
                    current_gain=sum(f in knowledge_for(local,need) for f,_ in material)
                    previous_gain=e.get('reassessed_gain',e.get('measured_gain',0))
                    if reviewed!=e.get('reviewed_reference') and current_gain!=previous_gain:
                        before=list(e['before']);before[e['axis']]=adequacy(e['count']+previous_gain)
                        after=list(before);after[e['axis']]=adequacy(e['count']+current_gain)
                        correction={**e,'action_id':eid+':reference:'+reviewed,'before':before,
                            'predicted_change':[0.]*len(before),'created_at':time.time(),
                            'reassessment_of':eid,'feedback_sources':[r['request_id'] for r in records]}
                        trace=PrimaryProcess.learn(p,correction,after,records[0]['request_id'])
                        e.setdefault('reassessments',[]).append({'trace_id':trace['trace_id'],'previous_gain':previous_gain,
                            'gain':current_gain,'reference_request':records[0]['request_id']})
                        e['reassessed_gain']=current_gain
                        changed.append({'episode_id':eid,'outcome':'reference_reassessed','trace_id':trace['trace_id'],
                            'previous_gain':previous_gain,'measured_gain':current_gain,'source':records[0]['request_id']})
                    e['reviewed_reference']=reviewed
                continue
            if e['status']!='pending':continue
            receipt=None;gain=0;outcome=None
            if e['kind']=='compose':
                if need.get('verified_receipt'):receipt=need['verified_receipt'];gain=1;outcome='verified_authored_work'
            elif e['kind']=='reflect':
                review=next((r for r in need.get('reviews',[]) if r['revision']==e.get('concern_revision')),None)
                if review:receipt=review['receipt_id'];gain=1;outcome='sourced_experience_comparison'
            elif e['kind']=='prepare':
                observation=local['observations'].get(self.k.slot(need['subject'],need['predicate']))
                if observation and observation.get('complete') and observation['value']==need['expected']:
                    receipt=observation['receipt_id'];gain=1;outcome='verified_recoverable_work'
                elif any(m.get('receipt_id')==e.get('tool_action_id') and m.get('operation')=='change'
                         and m.get('status')=='failed' for m in local.get('means_experiences',[])):
                    # Retain the aim, but settle this failed attempt. Otherwise
                    # the pending-act priority perpetually overrides learning
                    # and prevents an available alternative from being tried.
                    receipt=e['tool_action_id'];gain=0;outcome='preparation_attempt_failed'
                elif need['status']=='superseded' or (need['status']=='blocked' and not viable):
                    receipt=need.get('source_id');gain=0;outcome='preparation_unfinished'
            elif e.get('tool_action_id'):
                action=e['tool_action_id']
                # A tool ACK alone is not knowledge: wait for kernel integration.
                if e['kind']=='seek_source':
                    effect=self.discovery_effect(local,need,e)
                    if effect:
                        gain=effect['gain'];receipt=effect['receipt'];outcome='question_progress_from_discovery'
                        e['downstream_receipts']=effect['downstream_receipts']
                        e['disqualified_candidates']=effect['disqualified_candidates']
                        e['feedback_sources']=effect['feedback_sources']
                else:
                    found=next((c for c in need.get('contacts',[]) if c['receipt_id']==action),None)
                    if found is not None:
                        if found.get('reading_incomplete'):continue
                        material=[v for v in need.get('knowledge',{}).values() if v['receipt_id']==action]
                        if material and any(not self.k.referents.record(local,need,v) for v in material):continue
                        gain=len(set(found.get('new_observations',[])).intersection(knowledge_for(local,need)))
                        receipt=action;outcome='understood_observation'
            elif e['kind'] in ('share','ask'):
                outbound=self.relationships.delivery(e['session'],need)
                if outbound and e['kind']=='share':receipt=str(outbound['platform_id']);gain=1;outcome='platform_delivery'
                if not receipt and (need['status'] in ('blocked','superseded') or need.get('phase')=='retained_without_repetition'):
                    receipt=need.get('source_id');outcome='withdrawn_or_failed';gain=0
            if receipt is None:continue
            after=list(e['before'])
            if e.get('frame_version')==2:
                # Update only the observed channel. Other deficits remain until
                # their own evidence arrives; a means is not a substitute reward.
                if e['kind'] in ('prepare','reflect','compose'):after[e['axis']]=1. if gain else after[e['axis']]
                elif e['kind'] not in ('ask','share'):
                    after[e['axis']]=adequacy(e['count']+gain)
                elif e['kind']=='share' and gain:
                    count=after[e['axis']]/max(1e-12,1-after[e['axis']])
                    after[e['axis']]=adequacy(count+1)
            else:after[e['axis']]=adequacy(e['count']+gain)
            trace=PrimaryProcess.learn(p,e,after,receipt)
            e.update(status='integrated',outcome=outcome,receipt_id=receipt,measured_gain=gain)
            changed.append({'episode_id':eid,'trace_id':trace['trace_id'],'receipt_id':receipt,
                'outcome':outcome,'measured_gain':gain,'relief':trace['relief']})
        changed.extend(self.relationships.reconcile(home,state,p))
        if changed:self.k.save(home,state,'primary_production_feedback',{'episodes':changed,'owner':'kernel','model_calls':0})
