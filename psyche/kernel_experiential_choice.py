"""Connect sourced means to the existing receipt-based experiential regulator.

Other people's reported aims remain propositions about them. Feedback is a
measurement from an effector, not a sentiment or reward invented by language.
"""
import copy
from psyche.primary_process import PrimaryProcess
from psyche.concept_reference import context_of


def rank(state, need, plans):
    p = state.get('primary', {})
    frame = p.get('frame')
    base = {'owner': 'kernel', 'choice_set': need['subject'], 'claim_ids': [], 'source_ids': []}
    if not frame:
        return {**base, 'status': 'experience_observation_missing'}
    person = plans[0].get('beneficiary')
    # The trial/adapter must supply a discriminating situation, not an invented
    # similarity score. Another person's receipts are not this person's wishes.
    context = {'beneficiary': person, **context_of(need, state['entities'].get(need['subject']))}
    local = {**p, 'traces': [t for t in p['traces']
                            if {k: v for k, v in t.get('context', {}).items()
                                if k != 'choice_need_id'} == context]}
    actions, bindings = [], {}
    from psyche.local_cognitive_kernel import key
    for action in p['actions']:
        if action['id'] not in frame['available']:continue
        parameter=action.get('resource_parameter')
        for q in plans:
            resources=sorted(q['resources'])
            if parameter:
                if not set(resources).issubset(action.get('resource_pool',[])):continue
                # Different arguments to the same tool can have different
                # consequences. Preserve that distinction in episodic recall.
                bid='binding_'+key([action['id'],resources])
                refs=[t['trace_id'] for t in local['traces'] if t.get('bound_resources')==resources]
                actions.append({'id':bid,'experience_ids':[action['id']],'experience_trace_ids':refs,
                                'effort_cost':action.get('effort_cost',.02)})
            else:
                if resources!=sorted(action.get('resource_refs',[])):continue
                bid=action['id'];actions.append(action)
            bindings[bid]=(q,action)
    if not actions:
        return {**base, 'status': 'no_bound_means', 'context': context}
    forecast = PrimaryProcess.appraise(local, {**frame,'available':list(bindings)}, actions)
    if forecast['operation'] != 'primary_act':
        return {**base, 'status': 'experience_wait', 'forecast': forecast, 'context': context}
    selected = forecast['selected']
    plan,tool = bindings[selected['actuator_id']]
    if tool.get('resource_parameter'):
        ties=[c for c in forecast['candidates'] if c['investment']==selected['investment']
              and bindings[c['actuator_id']][0]['resources']!=plan['resources']]
        if ties:return {**base,'status':'tie','candidates':plans,'context':context}
        selected.update(actuator_id=tool['id'],bound_resources=sorted(plan['resources']))
    forecast['selected']['context'] = {**context, 'choice_need_id': need['id']}
    return {**plan, **base, 'claim_ids': plan['claim_ids'], 'source_ids': plan['source_ids'],
            'status': 'selected_experiential', 'context': context, 'forecast': forecast,
            'action_id': selected['actuator_id'], 'experience_basis': selected['recalled'],
            'selection_basis': 'observed_outcome_forecast' if selected['recalled'] else 'untried_means_exploration'}


def execute(kernel, session, need_id, decision):
    state = kernel.state(session)
    need = next(n for n in state['needs'] if n['id'] == need_id)
    if need.get('status') == 'superseded':
        return {'handled': False, 'reason': 'choice_not_actionable', 'model_calls': 0}
    p = state['primary']
    previous = [t for t in p['traces'] if t.get('context', {}).get('choice_need_id') == need_id]
    if previous:
        need.update(status='satisfied', action_receipt=previous[-1]['receipt_id'])
        kernel.save(session, state, 'experiential_choice_recovered', {'need_id': need_id, 'receipt': previous[-1]['receipt_id']})
        return {'handled': True, 'action': 'recover_experiential_choice', 'model_calls': 0}
    if need.get('status') == 'satisfied' or not need.get('execute_choice'):
        return {'handled': False, 'reason': 'choice_not_actionable', 'model_calls': 0}
    if p.get('pending'):
        if p['pending'].get('context', {}).get('choice_need_id') != need_id:
            return {'handled': False, 'reason': 'independent_action_pending', 'model_calls': 0}
        choice = {'operation': 'primary_recover'}
    else:
        # Recompute against the current adopted facts before acting. An old
        # selected plan cannot overrule a newly withdrawn affordance.
        from psyche.kernel_relational_choice import decide
        current = decide(state, need)
        if (current.get('status') != 'selected_experiential' or current['action_id'] != decision['action_id']
                or current['resources']!=decision['resources']):
            return {'handled': True, 'action': 'experiential_choice_changed', 'model_calls': 0}
        choice = copy.deepcopy(current['forecast'])
    result = kernel.primary.advance(session, state, PrimaryProcess.need(state), choice)
    state = kernel.state(session)
    need = next(n for n in state['needs'] if n['id'] == need_id)
    recorded = next((t for t in reversed(state['primary']['traces'])
                     if t.get('context', {}).get('choice_need_id') == need_id), None)
    if recorded and need['status'] != 'superseded':
        need.update(status='satisfied', action_receipt=recorded['receipt_id'])
        kernel.save(session, state, 'experiential_choice_feedback_bound',
                    {'need_id': need_id, 'trace_id': recorded['trace_id'], 'receipt': recorded['receipt_id']})
    return result
