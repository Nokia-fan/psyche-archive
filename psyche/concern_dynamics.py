"""Event-grounded recall and prospective means for the primary process.

An executable engineering hypothesis, not a measure of human longing. Affordance
forecasts are hypotheses; only effector receipts update the perceived world.
No activity names, person names, or prescribed narrative stages are inspected.
"""
import copy
from psyche.primary_process import deficit, vector


class ConcernDynamics:
    @staticmethod
    def configure(p, spec):
        dimension = len(p['setpoints'])
        nodes = copy.deepcopy(spec['nodes'])
        for node in nodes.values():
            if 'evokes' in node:
                node['evokes'] = vector(node['evokes'], dimension)
        p['concern'] = {
            'source_ids': list(spec['source_ids']), 'anchor': spec['anchor'],
            'nodes': nodes, 'edges': copy.deepcopy(spec['edges']),
            'frontier': [], 'visited': [], 'recalls': [], 'events': [],
            'activation': [0.] * dimension, 'awake': False,
            'facts': copy.deepcopy(spec.get('facts', {})),
            'fact_receipts': {}, 'planning_horizon': spec.get('planning_horizon', 3),
            'anticipated_contexts': copy.deepcopy(spec.get('anticipated_contexts', [])),
        }
        for edge in p['concern']['edges']:
            if not edge.get('source_id') or edge['from'] not in nodes or edge['to'] not in nodes:
                raise ValueError('recall requires sourced edges between known nodes')
            if not 0 < edge.get('strength', 1.) <= 1:
                raise ValueError('association strength must be in (0, 1]')
        if spec['anchor'] not in nodes or not spec['source_ids']:
            raise ValueError('a grounded concern and its anchor are required')
        if not 1 <= p['concern']['planning_horizon'] <= 6:
            raise ValueError('planning horizon must be between 1 and 6')
        for action in p['actions']:
            if 'anticipation' in action:
                vector(action['anticipation'], dimension)
                if not action.get('source_id'):
                    raise ValueError('a forecast needs an explicit source')

    @staticmethod
    def evoke(p, node, event_id):
        c = p['concern']
        event = [node, event_id]
        if node not in c['nodes'] or event in c['events']:
            return False
        c['events'].append(event)
        c['frontier'].append({'node': node, 'strength': 1., 'event_id': event_id, 'path': []})
        return True

    @staticmethod
    def recall(p):
        c = p['concern']
        item = max(c['frontier'], key=lambda x: x['strength'])
        c['frontier'].remove(item)
        identity = [item['event_id'], item['node']]
        if identity in c['visited']:
            return {'duplicate_path': True, **item}
        c['visited'].append(identity)
        node = c['nodes'][item['node']]
        if item['node'] == c['anchor']:
            c['awake'] = True
        # Saturating salience is internal appraisal, never a new external fact.
        # Repeated scheduler evaluations do not change it. Actual recalled
        # events can strengthen OR weaken relevance, with a source path.
        before = list(c['activation'])
        c['activation'] = [max(0., min(1., a + item['strength'] * e * (1. - a if e > 0 else a)))
                           for a, e in zip(before, node.get('evokes', [0.] * len(before)))]
        for edge in c['edges']:
            if edge['from'] != item['node'] or [item['event_id'], edge['to']] in c['visited']:
                continue
            c['frontier'].append({'node': edge['to'], 'event_id': item['event_id'],
                'strength': item['strength'] * edge.get('strength', 1.),
                'path': item['path'] + [copy.deepcopy(edge)]})
        record = {**item, 'activation_before': before, 'activation_after': list(c['activation']),
                  'epistemic_status': 'internal_association_not_external_evidence'}
        c['recalls'].append(record)
        return record

    @staticmethod
    def holds(facts, requirements):
        return all(k in facts and facts[k] == v for k, v in requirements.items())

    @staticmethod
    def pressure(p, sensed):
        return sum((1. + a) * d * d / 2 for a, d in
                   zip(p['concern']['activation'], deficit(p['setpoints'], sensed)))

    @staticmethod
    def passive_comparison(p):
        frame=p['frame']
        if not frame.get('window'):return None
        samples=[(source,s) for source,s in p.get('passive_observations',{}).items()
                 if s['window']==frame['window'] and s['cue']==frame['cue']
                 and s['before']==frame['sensed'] and s['facts']==p['concern']['facts']]
        if not samples:return None
        samples.sort(key=lambda pair:pair[1]['order'])
        weights=[p['retention']**age for age in reversed(range(len(samples)))]
        return {'sources':[source for source,_ in samples],
                'change':[sum(w*s['change'][i] for w,(_,s) in zip(weights,samples))/sum(weights)
                          for i in range(len(frame['sensed']))]}

    @staticmethod
    def prediction(p, action, cue, facts):
        # Reuse the existing experience estimator. Contextual outcomes only
        # transfer when the declared discriminating conditions match.
        from psyche.primary_process import PrimaryProcess
        context = {k: facts.get(k) for k in action.get('context_keys', [])}
        traces = [t for t in p['traces'] if t['actuator_id'] in action.get('experience_ids',[action['id']])
                  and ('experience_trace_ids' not in action or t['trace_id'] in action['experience_trace_ids'])
                  and t.get('context', {}) == context]
        if p['frame'].get('window'):
            traces=[t for t in traces if t.get('window')==p['frame']['window']]
        local = {**p, 'traces': traces}
        result = PrimaryProcess.appraise(local, {'cue': cue, 'sensed': p['frame']['sensed'],
                                                'available': [action['id']]}, [action])
        candidate = next(iter(result.get('candidates', [])), {})
        if candidate.get('recalled'):
            change = candidate['predicted_change']
            sources = [r['receipt_id'] for r in candidate['recalled']]
            basis = 'observed_outcomes'
        else:
            change = list(action.get('anticipation', [0.] * len(p['setpoints'])))
            sources = [action['source_id']] if action.get('source_id') else []
            basis = 'affordance_hypothesis'
            for conflict in action.get('conflicts', []):
                if ConcernDynamics.holds(facts, conflict['when']):
                    change = [a + b for a, b in zip(change, conflict['change'])]
                    sources.append(conflict['source_id'])
        effects=action.get('effects',{})
        observed=[t for t in traces if effects and set(effects).issubset(t.get('observed_facts',{}))]
        weights=[p['retention']**(p['sequence']-t['sequence']) for t in observed]
        reliability=(1.+sum(w*float(ConcernDynamics.holds(t['observed_facts'],effects)) for t,w in zip(observed,weights)))/(1.+sum(weights))
        return {'change': change, 'sources': sources, 'basis': basis,
                'context': context, 'familiarity': candidate.get('familiarity', 0.),
                'effect_reliability':reliability,
                'effect_receipts':[t['receipt_id'] for t in observed]}

    @classmethod
    def choose(cls, p):
        c = p['concern']
        if not p['frame']:
            return {'operation': 'primary_wait', 'reason': 'no_perception', 'depends_on': []}
        if c['frontier']:
            return {'operation': 'concern_recall', 'depends_on': []}
        if not c['awake']:
            return {'operation': 'primary_wait', 'reason': 'latent_concern', 'depends_on': []}
        pressure = cls.pressure(p, p['frame']['sensed'])
        if pressure <= 1e-12:
            return {'operation': 'primary_rest', 'depends_on': []}
        paths = []
        passive=cls.passive_comparison(p)

        def explore(sensed, facts, steps, cost, confidence=1.):
            if len(steps) >= c['planning_horizon']:
                return
            for action in p['actions']:
                if action.get('resource_parameter'):continue
                if action['id'] not in p['frame']['available'] or action['id'] in [s['id'] for s in steps]:
                    continue
                contexts=[(facts, 1., None)]
                if steps:
                    contexts.extend(({**facts, **f['facts']}, f['confidence'], f['source_id'])
                                    for f in c['anticipated_contexts'] if f.get('source_id')
                                    and 0 < f['confidence'] <= 1.)
                eligible=[x for x in contexts if cls.holds(x[0], action.get('requires', {}))]
                if not eligible:continue
                for context, likelihood, source in eligible:
                    prediction = cls.prediction(p, action, p['frame']['cue'], context)
                    after = [v + d for v, d in zip(sensed, prediction['change'])]
                    step = {'id': action['id'], **prediction,
                            'assumed_context_source':source,
                            'assumed_facts': {k:v for k,v in context.items() if facts.get(k)!=v},
                            'requires':copy.deepcopy(action.get('requires',{})),
                            'effort_cost':float(action.get('effort_cost',.02)),
                            'effects': copy.deepcopy(action.get('effects', {}))}
                    sequence = steps + [step]
                    effort = cost + float(action.get('effort_cost', .02))
                    # Credit the first act only for its marginal contribution.
                    # Without this counterfactual, any pointless act could be
                    # justified by inserting a hoped-for future contact after it.
                    baseline=list(p['frame']['sensed']);base_facts=copy.deepcopy(c['facts']);base_cost=0.
                    if passive:
                        baseline=[s+d for s,d in zip(baseline,passive['change'])]
                    for later in sequence[1:]:
                        base_facts.update(later['assumed_facts'])
                        if not cls.holds(base_facts,later['requires']):continue
                        baseline=[s+d for s,d in zip(baseline,later['change'])]
                        base_facts.update(later['effects']);base_cost+=later['effort_cost']
                    value = (cls.pressure(p,baseline)-cls.pressure(p,after)) * (.85 ** len(steps)) * confidence * likelihood - (effort-base_cost)
                    value += c.get('exploration_rate',.02) * pressure / (1. + sequence[0]['familiarity'])
                    path={'steps': sequence, 'investment': value,'epistemic_status': 'possible_not_observed'}
                    if passive:path['without_first_action']=passive
                    paths.append(path)
                    explore(after, {**context, **step['effects']}, sequence, effort,
                            confidence * likelihood * prediction['effect_reliability'])

        explore(p['frame']['sensed'], c['facts'], [], 0.)
        best = max(paths, key=lambda x: x['investment']) if paths else None
        if not best or best['investment'] <= 0:
            return {'operation': 'primary_wait', 'reason': 'no_supported_means',
                    'depends_on': [], 'plans': paths}
        first = best['steps'][0]
        return {'operation': 'primary_act', 'depends_on': [], 'plans': paths,
                'selected_plan': best,
                'selected': {'actuator_id': first['id'], 'predicted_change': first['change'],
                             'context': first['context'], 'investment': best['investment'],
                             'prediction_basis': first['basis'], 'source_ids': first['sources']}}

    @classmethod
    def feedback(cls, p, result, pending):
        c = p['concern']
        trace=next(t for t in p['traces'] if t['action_id']==pending['action_id'])
        trace['observed_facts']=copy.deepcopy(result.get('facts',{}))
        # A late result teaches its original act but cannot replace a newer
        # present-context observation (same rule as the primary receptors).
        if p['frame']['observation_id'] == pending['observation_id']:
            c['facts'].update(copy.deepcopy(result.get('facts', {})))
            c['fact_receipts'].update({k: result['receipt_id'] for k in result.get('facts', {})})
        for node in result.get('evokes', []):
            cls.evoke(p, node, result['receipt_id'])
