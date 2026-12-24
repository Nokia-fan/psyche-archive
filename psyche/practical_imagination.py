"""Construct possible means from effect contracts and lived outcomes.

This finite AND-graph search is an engineering hypothesis, not a clinical model
or an implementation of human imagination. Predicted facts never enter memory.
"""
import copy
import json
import math
from psyche.kernel_affordances import bind,contracts


class PracticalImagination:
    def __init__(self,kernel):self.k=kernel

    def plans(self,state,need,goal,trail=()):
        entity=state['entities'].get(goal.get('subject'),{})
        identity=(goal.get('subject'),goal.get('predicate'),goal['operation'],json.dumps(goal.get('value'),sort_keys=True))
        if identity in trail:return []
        plans=[]
        for spec in contracts(self.k.orch.tools):
            if (spec['kind'],spec['predicate'],spec['operation'])!=(entity.get('kind'),goal.get('predicate'),goal['operation']):continue
            if spec.get('provides') is not None and spec['provides']!=goal.get('value'):continue
            experiences=[e for e in state.get('means_experiences',[]) if e['method_id']==spec['id']
                and e['entity_kind']==entity.get('kind') and e['predicate']==goal.get('predicate')]
            # A concrete failed attempt is retained. New needs or actual new
            # observations may reopen a route; mere clock ticks do not.
            failed=[e for e in experiences if e['need_id']==need['id'] and e['subject']==goal['subject'] and e['status']=='failed'
                    and e.get('attempt_generation',0)==need.get('attempt_generation',0)]
            current=state['observations'].get(self.k.slot(goal['subject'],goal['predicate']),{})
            conditions=[state['observations'].get(self.k.slot(r.get('subject',goal['subject']),r['predicate']),{}).get('receipt_id') for r in spec.get('requires',[])]
            if failed and failed[-1].get('condition_receipts',[])==conditions and (not current.get('complete') or current.get('receipt_id')==failed[-1]['receipt_id']):continue
            weights=[.8**i for i in range(len(experiences)-1,-1,-1)]
            probability=(1+sum(w*float(e['effect_observed']) for e,w in zip(experiences,weights)))/(2+sum(weights))
            prefix=[];missing=[];possible=True
            for requirement in spec.get('requires',[]):
                subject=requirement.get('subject',goal['subject']);predicate=requirement['predicate']
                observation=state['observations'].get(self.k.slot(subject,predicate))
                met=bool(observation and observation.get('complete') and (
                    requirement.get('known') or observation['value']==requirement.get('value')))
                if met:continue
                subgoal={'operation':'observe' if requirement.get('known') else 'change',
                    'subject':subject,'predicate':predicate,'depends_on':[],
                    **({} if requirement.get('known') else {'value':requirement['value']})}
                alternatives=self.plans(state,need,subgoal,trail+(identity,))
                if not alternatives:possible=False;missing.append(subgoal);break
                prerequisite=min(alternatives,key=lambda p:p['cost'])
                prefix.extend(prerequisite['steps']);missing.append(subgoal)
            if not possible:continue
            try:params=bind(spec['params'],entity,goal,state['observations'])
            except KeyError:
                # A later operation cannot bind values not yet perceived.
                if not prefix:continue
                params=None
            step={'spec':copy.deepcopy(spec),'choice':copy.deepcopy(goal),'params':params,
                'condition_receipts':conditions,
                'probability':probability,'cost':-math.log(probability)+.05*spec.get('cost',1.),
                'recalled_receipts':[e['receipt_id'] for e in experiences]}
            steps=prefix+[step]
            plans.append({'steps':steps,'cost':sum(s['cost'] for s in steps),'missing_conditions':missing,
                'epistemic_status':'possible_not_observed','goal':copy.deepcopy(goal)})
        return plans

    def choose(self,state,need,choice):
        core={k:v for k,v in choice.items() if k not in ('preverbal','primary_episode','method','method_rehearsal','constructed_plans')}
        plans=self.plans(state,need,core)
        if not plans:return None
        selected=min(plans,key=lambda p:p['cost']);first=selected['steps'][0]
        original={k:copy.deepcopy(v) for k,v in choice.items() if k not in ('preverbal','primary_episode','method','method_rehearsal')}
        if len(selected['steps'])>1:
            need['instrumental_plan']={'goal':original,'steps':copy.deepcopy(selected['steps']),
                'status':'await_actual_prerequisite','hypothetical':True}
            choice.update(first['choice']);choice['instrumental_goal']=original
        else:need.pop('instrumental_plan',None)
        choice['method']=copy.deepcopy(first['spec'])
        choice['method_conditions']=first['condition_receipts']
        choice['constructed_plans']=plans
        choice['method_rehearsal']=[{'spec':s['spec'],'hypothesis':{'probability':s['probability'],
            'requires_observation':True},'recalled_receipts':s['recalled_receipts']} for s in selected['steps']]
        choice['prospective_steps']=[{'tool':s['spec']['tool'],'params':s['params'],
            'predicate':s['choice']['predicate']} for s in selected['steps']]
        if first['spec'].get('verify'):
            choice['prospective_steps'].append({'operation':first['spec']['verify'],
                'subject':choice['subject'],'predicate':choice['predicate']})
        return first['spec']['tool'],first['params']
