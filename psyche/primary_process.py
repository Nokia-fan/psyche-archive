"""Preverbal experiential regulation inside the persistent cognitive kernel.

Numerical receptor patterns and measured need deficits are sufficient. No text
embedding, semantic label, language model or emotion-name lookup participates.
The equations are an engineering hypothesis, not Freud's clinical theory.
"""
import math
import time
import uuid
import json
from types import SimpleNamespace

from psyche import object_preference


def vector(values, length=None):
    result=[float(v) for v in values]
    if not result or (length is not None and len(result)!=length) or not all(math.isfinite(v) for v in result):
        raise ValueError('finite numeric receptor vector of the configured dimension required')
    return result


def deficit(target, sensed):
    return [max(0.0,t-s) for t,s in zip(target,sensed)]


def energy(tension):
    return sum(x*x for x in tension)/2


def validate_object_binding(action):
    target = action.get('preference_object')
    companions = action.get('observable_companions', [])
    if target is not None and (not isinstance(target, str) or not target.strip()):
        raise ValueError('preference_object must be a nonempty object ID')
    if not isinstance(companions, list) or any(not isinstance(item, str) or not item.strip() for item in companions):
        raise ValueError('observable_companions must contain object IDs')
    if companions and target is None:
        raise ValueError('co-observation needs an identified contact object')


class PrimaryProcess:
    def __init__(self,kernel):
        self.kernel=kernel
        self.effectors={}

    def register_effector(self,name,callback):
        """Bind a real local adapter; bindings are not learned outcome tables."""
        self.effectors[name]=callback

    def configure(self,session,*,setpoints,cue_dim,actions,retention=.85,bandwidth=.35,concern=None):
        state=self.kernel.state(session)
        if state.get('primary'):
            raise ValueError('primary substrate already exists; preserve its learned history')
        targets=vector(setpoints)
        if cue_dim<1 or not 0<retention<=1 or bandwidth<=0:raise ValueError('invalid learning geometry')
        ids=[a['id'] for a in actions]
        if not ids or len(set(ids))!=len(ids):raise ValueError('distinct actuator IDs required')
        for action in actions:
            validate_object_binding(action)
        state['primary']={'setpoints':targets,'cue_dim':cue_dim,'actions':actions,
                          'retention':retention,'bandwidth':bandwidth,'traces':[],
                          'sequence':0,'frame':None,'pending':None,'tension':[0.0]*len(targets)}
        if concern is not None:
            from psyche.concern_dynamics import ConcernDynamics
            ConcernDynamics.configure(state['primary'],concern)
        state['needs'].append({'id':'primary_regulation','subject':'interoception','predicate':'regulation',
            'mode':'primary','status':'waiting','last_selected':0,'depends_on':[],'failures':[]})
        self.kernel.save(session,state,'primary_configured',{'action_ids':ids,'cue_dim':cue_dim,
            'need_dimensions':len(targets),'learned_outcomes_supplied':False})

    @staticmethod
    def need(state):
        return next(n for n in state['needs'] if n.get('mode')=='primary')

    def perceive(self,session,*,cue,sensed,observation_id,available=None,facts=None,evokes=(),
                 observation_window=None,passive_since=None):
        with self.kernel.lock:
            return self._perceive(session,cue,sensed,observation_id,available,facts,evokes,
                                  observation_window,passive_since)

    def _perceive(self,session,cue,sensed,observation_id,available,facts,evokes,
                  observation_window,passive_since):
        state=self.kernel.state(session);p=state['primary']
        cue=vector(cue,p['cue_dim']);sensed=vector(sensed,len(p['setpoints']))
        allowed=[a['id'] for a in p['actions']] if available is None else list(available)
        if not set(allowed).issubset({a['id'] for a in p['actions']}):raise ValueError('unknown actuator')
        if p.get('frame',{} ) and p['frame'].get('observation_id')==observation_id:
            return False
        if observation_id in p.get('passive_observations',{}):
            return False
        # Only a paired receptor sample over a declared comparable interval
        # can describe what happened while idle. Polling supplies no outcome.
        previous=p['frame']
        if passive_since is not None:
            if (not observation_window or not previous or previous.get('observation_id')!=passive_since
                    or previous.get('window')!=observation_window or p['pending']
                    or previous.get('undisturbed_sequence')!=p['sequence']):
                raise ValueError('passive interval must start at an undisturbed matching observation')
            history=p.setdefault('passive_observations',{})
            history[observation_id]={'start':passive_since,'window':observation_window,
                'order':len(history)+1,
                'cue':previous['cue'],'before':previous['sensed'],
                'facts':dict(p.get('concern',{}).get('facts',{})),
                'change':[a-b for a,b in zip(sensed,previous['sensed'])]}
        p['frame']={'cue':cue,'sensed':sensed,'observation_id':observation_id,'available':allowed}
        if observation_window:
            p['frame']['window']=observation_window
            if not p['pending']:p['frame']['undisturbed_sequence']=p['sequence']
        p['tension']=deficit(p['setpoints'],sensed)
        if 'concern' in p:
            from psyche.concern_dynamics import ConcernDynamics
            p['concern']['facts'].update(facts or {})
            p['concern']['fact_receipts'].update({k:observation_id for k in (facts or {})})
            for node in evokes:ConcernDynamics.evoke(p,node,observation_id)
        self.need(state)['status']='open' if energy(p['tension'])>1e-12 or p['pending'] else 'satisfied'
        if p.get('concern',{}).get('frontier'):self.need(state)['status']='open'
        self.kernel.save(session,state,'primary_perception',{'observation_id':observation_id,
            'tension':p['tension'],'pending_feedback':bool(p['pending'])})
        return True

    def evoke(self,session,node,event_id):
        """Resume a stored association from an identified internal/external event."""
        from psyche.concern_dynamics import ConcernDynamics
        state=self.kernel.state(session);p=state['primary']
        if not ConcernDynamics.evoke(p,node,event_id):return False
        self.need(state)['status']='open'
        self.kernel.save(session,state,'concern_evoked',{'node':node,'event_id':event_id,'owner':'kernel'})
        return True

    def offer(self,session,action,*,observation_id):
        """A newly perceived capability joins the same persisted choice set."""
        import copy
        state=self.kernel.state(session);p=state['primary']
        if not action.get('source_id') or not action.get('id') or not action.get('tool'):
            raise ValueError('a sourced operational affordance is required')
        validate_object_binding(action)
        if 'anticipation' in action:vector(action['anticipation'],len(p['setpoints']))
        existing=next((a for a in p['actions'] if a['id']==action['id']),None)
        frame=p.get('frame')
        if existing==action and (not frame or action['id'] in frame['available']):return False
        if existing:p['actions'].remove(existing)
        p['actions'].append(copy.deepcopy(action))
        if frame and action['id'] not in frame['available']:frame['available'].append(action['id'])
        self.need(state)['status']='open' if frame else 'waiting'
        self.kernel.save(session,state,'primary_affordance_encountered',{'action_id':action['id'],
            'source_id':action['source_id'],'observation_id':observation_id,'prediction_is_hypothetical':True})
        return True

    def evaluate(self,state):
        p=state['primary'];frame=p['frame']
        if p['pending']:return {'operation':'primary_recover','depends_on':[]}
        if 'concern' in p:
            from psyche.concern_dynamics import ConcernDynamics
            return ConcernDynamics.choose(p)
        return self.appraise(p,frame,p['actions'],preference_state=state)

    @staticmethod
    def appraise(p,frame,actions,*,preference_state=None):
        """The same nonlinguistic experience calculation for lab and live acts."""
        if not frame:return {'operation':'primary_wait','depends_on':[],'reason':'no_perception'}
        tension=deficit(p['setpoints'],frame['sensed']);pressure=energy(tension)
        if pressure<=1e-12:return {'operation':'primary_rest','depends_on':[],'tension':tension}
        candidates=[];awakened=[]
        other_context = None
        for action in actions:
            if action['id'] not in frame['available']:continue
            if action.get('resource_parameter'):continue
            total=0.0;familiarity=0.0;change=[0.0]*len(tension);recalled=[]
            for trace in p['traces']:
                # Multiple situated action IDs can bind to the same physical
                # route (e.g. approaching the same person about another topic).
                if trace['actuator_id'] not in action.get('experience_ids',[action['id']]):continue
                if 'experience_trace_ids' in action and trace['trace_id'] not in action['experience_trace_ids']:continue
                distance=sum((x-y)**2 for x,y in zip(frame['cue'],trace['cue']))
                similarity=math.exp(-distance/(2*p['bandwidth']**2))
                recency=p['retention']**(p['sequence']-trace['sequence'])
                # A measured null outcome is still evidence of familiarity.
                # Unlike affective recall, exposure evidence does not disappear
                # merely because other actuators were subsequently tried.
                familiarity+=similarity
                # Need-relevant episodes are preferentially reawakened. Both
                # relief and frustration remain active; valence isn't a label.
                resonance=sum(t*abs(d) for t,d in zip(tension,trace['change']))
                activation=similarity*recency*(pressure+resonance)
                if activation<=1e-12:continue
                total+=activation
                change=[v+activation*d for v,d in zip(change,trace['change'])]
                recalled.append({'trace_id':trace['trace_id'],'activation':activation,
                                 'receipt_id':trace['receipt_id']})
            # A neutral prior fades as supported experiences accumulate.
            predicted=[v/(total+.08) for v in change]
            future=[s+d for s,d in zip(frame['sensed'],predicted)]
            expected_relief=pressure-energy(deficit(p['setpoints'],future))
            exploration=.08*pressure/(1+familiarity)
            # Investment has an opportunity cost. This is a declared policy
            # parameter, not a fabricated physiological measurement or retry cap.
            effort_cost=float(action.get('effort_cost',.02))*pressure
            investment=expected_relief+exploration-effort_cost
            affect = None
            if preference_state is not None and action.get('preference_object'):
                # The forward model already uses this route's receipts. The
                # object term transfers only evidence not included there.
                exclude = {r['receipt_id'] for r in recalled}
                if other_context is None:
                    other_context = {trace['receipt_id'] for trace in p['traces']
                                     if trace.get('preference_object')
                                     and math.dist(trace['cue'], frame['cue']) > p['bandwidth']}
                exclude.update(other_context)
                affect = object_preference.appraise(preference_state, action['preference_object'], exclude=exclude)
                investment += pressure * affect['value']
            candidates.append({'actuator_id':action['id'],'predicted_change':predicted,
                'expected_relief':expected_relief,'exploration':exploration,
                'investment':investment,'effort_cost':effort_cost,
                'familiarity':familiarity,'recalled':recalled})
            if affect is not None:
                candidates[-1]['object_appraisal'] = affect
            awakened.extend(recalled)
        best=max(candidates,key=lambda c:c['investment']) if candidates else None
        if best is None or best['investment']<=0:
            return {'operation':'primary_wait','depends_on':[],'reason':'no_supported_relief',
                    'tension':tension,'candidates':candidates,'awakened':awakened}
        return {'operation':'primary_act','depends_on':[],'tension':tension,
                'selected':best,'candidates':candidates,'awakened':awakened}

    @staticmethod
    def learn(p,pending,after,receipt_id):
        """Append one measured episode; receipt identity makes recovery idempotent."""
        existing=next((t for t in p['traces'] if t['action_id']==pending['action_id']),None)
        if existing:return existing
        after=vector(after,len(p['setpoints']))
        change=[a-b for a,b in zip(after,pending['before'])]
        p['sequence']+=1
        trace={'trace_id':'trace_'+pending['action_id'],'sequence':p['sequence'],**pending,
            'after':after,'change':change,'prediction_error':[a-b for a,b in zip(change,pending['predicted_change'])],
            'receipt_id':receipt_id,'relief':energy(deficit(p['setpoints'],pending['before']))-energy(deficit(p['setpoints'],after))}
        p['traces'].append(trace)
        return trace

    def expose(self,session,actuator_id):
        """Controlled contact for training, explicitly distinct from free choice.

        The environment executes the contact and supplies measured feedback.
        No reward or desired action is written into learned state by this API.
        """
        state=self.kernel.state(session);p=state['primary']
        if not p['frame'] or p['pending']:raise ValueError('fresh observation with no unresolved action required')
        if actuator_id not in p['frame']['available']:raise ValueError('actuator not presented')
        choice=self.evaluate(state)
        candidate=next((c for c in choice.get('candidates',[]) if c['actuator_id']==actuator_id),
                       {'actuator_id':actuator_id,'predicted_change':[0.0]*len(p['setpoints'])})
        if 'concern' in p:
            from psyche.concern_dynamics import ConcernDynamics
            action=next(a for a in p['actions'] if a['id']==actuator_id)
            prediction=ConcernDynamics.prediction(p,action,p['frame']['cue'],p['concern']['facts'])
            candidate.update(predicted_change=prediction['change'],context=prediction['context'])
        return self._execute(session,state,{'operation':'primary_act','selected':candidate,
            'candidates':choice.get('candidates',[]),'training_exposure':True,'depends_on':[]})

    def advance(self,session,state,need,choice):
        if choice['operation']=='concern_recall':
            from psyche.concern_dynamics import ConcernDynamics
            record=ConcernDynamics.recall(state['primary'])
            self.kernel.save(session,state,'concern_association_followed',{'owner':'kernel',**record})
            return {'handled':True,'action':'concern_recall','record':record,'model_calls':0}
        if choice['operation']=='primary_recover':
            pending=state['primary']['pending']
            with self.kernel.db._get_connection() as conn:
                row=conn.execute('SELECT result_json FROM actions WHERE action_id=?',(pending['action_id'],)).fetchone()
            if row and row[0]:return self._integrate(session,json.loads(row[0]))
            need['status']='waiting'
            self.kernel.save(session,state,'primary_feedback_pending',{'action_id':pending['action_id']})
            return {'handled':True,'action':'await_primary_feedback','model_calls':0}
        if choice['operation'] in ('primary_wait','primary_rest'):
            need['status']='satisfied' if choice['operation']=='primary_rest' else 'waiting'
            self.kernel.save(session,state,'primary_quiescence',choice)
            return {'handled':True,'action':choice['operation'],'choice':choice,'model_calls':0}
        return self._execute(session,state,choice)

    def _execute(self,session,state,choice):
        k=self.kernel;p=state['primary'];selected=choice['selected']
        actuator=next(a for a in p['actions'] if a['id']==selected['actuator_id'])
        params=dict(actuator.get('params',{}))
        if actuator.get('resource_parameter'):
            resources=selected.get('bound_resources',[])
            if not resources or not set(resources).issubset(actuator['resource_pool']):
                return {'handled':False,'reason':'unbound_material','model_calls':0}
            params[actuator['resource_parameter']]=list(resources)
        action_id='primary_'+uuid.uuid4().hex
        budget=k.orch.budget_ledger.reserve(SimpleNamespace(task_id=None,
            actor_scope={'work_kind':'foreground','phase':'primary_operation'}),{'tool_calls':1},idempotency_key=action_id)
        if not budget.success:return {'handled':False,'reason':budget.reason}
        p['pending']={'action_id':action_id,'actuator_id':actuator['id'],'cue':p['frame']['cue'],
            'before':p['frame']['sensed'],'observation_id':p['frame']['observation_id'],
            'predicted_change':selected['predicted_change'],'training_exposure':choice.get('training_exposure',False)}
        if 'context' in selected:p['pending']['context']=selected['context']
        if actuator.get('preference_object'):
            p['pending']['preference_object']=actuator['preference_object']
            p['pending']['observable_companions']=list(actuator.get('observable_companions', ()))
        if 'bound_resources' in selected:p['pending']['bound_resources']=list(selected['bound_resources'])
        if p['frame'].get('window'):p['pending']['window']=p['frame']['window']
        self.need(state)['status']='open'
        k.save(session,state,'primary_investment_selected',{'action_id':action_id,**choice})
        with k.db._get_connection() as conn:
            conn.execute('''INSERT INTO actions(action_id,session_id,round_number,tool_name,params_json,status,timestamp)
                VALUES(?,?,0,?,?,'running',?)''',(action_id,session,actuator['tool'],json.dumps(params),time.time()))
        try:
            adapter=self.effectors.get(actuator['tool'])
            if adapter:
                receipt=adapter(params,action_id=action_id,session_id=session)
            else:
                receipt=k.orch.tools.execute(actuator['tool'],params,action_id=action_id,
                                             execution_context={'session_id':session})
        except Exception as exc:
            receipt={'success':False,'status':'failed','result':{'error':type(exc).__name__}}
        with k.db._get_connection() as conn:
            conn.execute('UPDATE actions SET status=?,result_json=? WHERE action_id=?',
                         (receipt.get('status','unknown'),json.dumps(receipt),action_id))
        for reservation in budget.reservations:k.orch.budget_ledger.settle(reservation.reservation_id,actual_units=1)
        result=self._integrate(session,receipt)
        result['choice']=choice
        return result

    def feedback(self,session,action_id,*,sensed,receipt_id,contacted_object=None,co_present_objects=None):
        """Resolve a particular outstanding act with an actual measurement."""
        state=self.kernel.state(session);pending=state['primary']['pending']
        if not pending or pending['action_id']!=action_id:raise ValueError('feedback does not match pending action')
        receipt={'success':True,'status':'success','result':{'interoception':sensed,'receipt_id':receipt_id}}
        if contacted_object is not None:
            receipt['result']['contacted_object'] = contacted_object
            if co_present_objects is not None:
                receipt['result']['co_present_objects'] = co_present_objects
        with self.kernel.db._get_connection() as conn:
            conn.execute('UPDATE actions SET status=?,result_json=? WHERE action_id=?',('success',json.dumps(receipt),action_id))
        return self._integrate(session,receipt)

    def _integrate(self,session,receipt):
        k=self.kernel;state=k.state(session);p=state['primary'];pending=p['pending']
        if pending is None:return {'handled':False,'reason':'no_pending_primary_action'}
        result=receipt.get('result',{})
        if 'interoception' not in result or not result.get('receipt_id'):
            self.need(state)['status']='waiting'
            k.save(session,state,'primary_feedback_pending',{'action_id':pending['action_id'],
                'acknowledged':bool(receipt.get('success')),'learning_applied':False})
            return {'handled':True,'action':'await_primary_feedback','action_id':pending['action_id'],'model_calls':0}
        after=vector(result['interoception'],len(p['setpoints']))
        change=[a-b for a,b in zip(after,pending['before'])]
        before_tension=deficit(p['setpoints'],pending['before']);after_tension=deficit(p['setpoints'],after)
        error=[actual-expected for actual,expected in zip(change,pending['predicted_change'])]
        trace=self.learn(p,pending,after,result['receipt_id']);p['pending']=None
        obj = pending.get('preference_object')
        if (obj and result.get('contacted_object') == obj and receipt.get('success') is True
                and isinstance(result['receipt_id'], str) and result['receipt_id'].strip()
                and not pending.get('training_exposure')):
            receipt_id = result['receipt_id']
            object_preference.record_experience(state, obj, receipt_id,
                pleasure=min(.25,max(0.,trace['relief'])), discomfort=min(.25,max(0.,-trace['relief'])),
                source_id=pending['action_id'], context={'kind':'measured_contact','cue':pending['cue']})
            companions = result.get('co_present_objects')
            if isinstance(companions, list):
                for companion in pending.get('observable_companions', ()):
                    if companion in companions:
                        object_preference.associate(state, companion, obj, receipt_id)
        if 'concern' in p:
            from psyche.concern_dynamics import ConcernDynamics
            ConcernDynamics.feedback(p,result,pending)
        # A delayed outcome belongs to its original contact. Preserve any newer
        # independent receptor reading rather than replacing present need with
        # the historical after-state of that contact.
        if p['frame']['observation_id']==pending['observation_id']:
            p['frame']['sensed']=after
        p['tension']=deficit(p['setpoints'],p['frame']['sensed'])
        self.need(state)['status']='open' if energy(p['tension'])>1e-12 else 'satisfied'
        if p.get('concern',{}).get('frontier'):self.need(state)['status']='open'
        k.save(session,state,'primary_experience_integrated',{'trace_id':trace['trace_id'],
            'receipt_id':result['receipt_id'],'tension_before':before_tension,'tension_after':after_tension,
            'relief':trace['relief'],'prediction_error':error,'training_exposure':pending['training_exposure']})
        return {'handled':True,'action':'primary_act','actuator_id':pending['actuator_id'],
            'action_id':pending['action_id'],'trace_id':trace['trace_id'],'relief':trace['relief'],
            'tension':p['tension'],'model_calls':0}
