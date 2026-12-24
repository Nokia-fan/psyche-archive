"""Ground the concern model in existing production aims and actual episodes.

No synthetic emotions, simulator frames, or made-up relationship rewards are
imported. Each root keeps its own recall state; learned outcomes remain shared.
"""
import copy
from psyche.concern_dynamics import ConcernDynamics


class ProductionConcern:
    def __init__(self,kernel):self.k=kernel

    @staticmethod
    def outcome(local,aid):
        decision=ConcernDynamics.choose(local)
        plans=[plan for plan in decision.get('plans',[]) if plan['steps'][0]['id']==aid]
        best=max(plans,key=lambda plan:plan['investment']) if plans else None
        if not best:return None
        first=best['steps'][0];stored=local['concern']
        replay={'concern':{k:copy.deepcopy(stored[k]) for k in ('awake','activation','facts','planning_horizon','anticipated_contexts','exploration_rate','source_ids')},
                'actions':copy.deepcopy(local['actions']),'frame':copy.deepcopy(local['frame']),'sequence':local['sequence']}
        replay['concern']['frontier']=[]
        return {'actuator_id':aid,'predicted_change':first['change'],'investment':best['investment'],
            'recalled':[{'receipt_id':s} for s in first['sources']] if first['basis']=='observed_outcomes' else [],
            'familiarity':first['familiarity'],'process':'persistent_concern_v1','activation':stored['activation'],
            'source_ids':stored['source_ids'],'selected_plan':best,'replay':replay,
            'epistemic_status':'operational_prediction_not_human_feeling'}

    @staticmethod
    def replay(p,score,*,ablate=False):
        saved=score['replay'];local={**p,**copy.deepcopy(saved)}
        local['traces']=[] if ablate else [t for t in p['traces'] if t['sequence']<=saved['sequence']]
        return ProductionConcern.outcome(local,score['actuator_id'])

    def reconcile(self,session):
        state=self.k.state(session)
        if not self.k.desire.substrate(session)[2]:return
        changed=[]
        for root in state['needs']:
            if root.get('mode') not in ('inquiry','relational','work') or root['status']=='superseded':continue
            if root.get('driving_concern'):continue
            sources=list(dict.fromkeys(root.get('evidence_refs',[])+[root.get('source_id')]))
            sources=[s for s in sources if s]
            if not sources:continue
            record=state.setdefault('concern_dynamics',{}).get(root['id'])
            if record is None:
                p={'setpoints':[1.]*5,'actions':[]}
                ConcernDynamics.configure(p,{'source_ids':sources,'anchor':root.get('topic',root['id']),
                    'nodes':{root.get('topic',root['id']):{}},'edges':[],'planning_horizon':3})
                record=p['concern'];record['awake']=True;record['exploration_rate']=.08
                state['concern_dynamics'][root['id']]=record;changed.append(root['id'])
            anchor=record['anchor'];p={'concern':record}
            # One local event per new source: attention to the associated
            # unfinished work, not an invented feeling about that person.
            for source in sources:
                node='source:'+source
                if node not in record['nodes']:
                    evokes=[0.,0.,0.,0.,0.]
                    evokes[4 if root.get('mode')=='work' else 1]=.15
                    record['nodes'][node]={'evokes':evokes}
                    record['edges'].append({'from':node,'to':anchor,'source_id':source,'strength':1.})
                    ConcernDynamics.evoke(p,node,source);changed.append(root['id'])
            if record['frontier']:
                recall=ConcernDynamics.recall(p);changed.append(root['id'])
                record['last_recall']=recall
            record['source_ids']=sources
        if changed:self.k.save(session,state,'production_concern_recalled',{'concerns':sorted(set(changed)),
            'owner':'kernel','model_calls':0,'measurement':'operational_attention_not_emotion'})

    def score(self,state,p,described):
        groups={}
        for nid,desc,choice in described:
            groups.setdefault(desc['concern_id'],[]).append((nid,desc,choice))
        result={}
        for root,items in groups.items():
            stored=state.get('concern_dynamics',{}).get(root)
            if not stored:continue
            local={**p,'actions':[],'concern':copy.deepcopy(stored)}
            local['concern']['frontier']=[]
            local['frame']={'cue':items[0][1]['cue'],'sensed':items[0][1]['sensed'],'available':[]}
            pressure=ConcernDynamics.pressure(local,local['frame']['sensed'])
            by_id={}
            for nid,desc,choice in items:
                aid=desc['actuator_id'];by_id.setdefault(aid,[]).append(nid)
                if aid in local['frame']['available']:continue
                local['frame']['available'].append(aid)
                local['actions'].append({'id':aid,'effort_cost':.02*pressure,
                    'experience_ids':desc['experience_ids'],'experience_trace_ids':desc['experience_trace_ids'],
                    'source_id':desc['source_ids'][0] if desc['source_ids'] else root})
            for aid,nids in by_id.items():
                score=self.outcome(local,aid)
                if not score:continue
                for nid in nids:result[(nid,aid)]=score
        return result
