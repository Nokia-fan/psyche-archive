"""A choice over explicitly offered alternatives, using adopted object identities only."""
from psyche.concept_reference import applicable, context_of


def decide(state, need):
    if need.get('composition') is True:
        from psyche.kernel_relational_planning import plan
        return plan(state, need)
    group=need['subject']; entities=state['entities']; ctx=context_of(need,entities.get(group))
    rows=[a for a in state.get('assertions',[]) if a['status']=='active' and a.get('mode')=='reported'
          and a.get('state_scope')=='current' and applicable(a.get('context',{}),ctx)]
    def links(subject,predicate):
        return [(r,a) for a in rows if a['subject']==subject and a['predicate']==predicate
                for r in a.get('object_refs',[]) if r in entities]
    def record(status,claims,**kw):
        return dict(status=status,choice_set=group,owner='kernel',claim_ids=sorted({a['id'] for a in claims}),
                    source_ids=sorted({a['source_id'] for a in claims}),**kw)
    audience=links(group,'beneficiary'); audience_ids={r for r,a in audience}
    claims=[a for r,a in audience]
    if len(audience_ids)!=1:return record('beneficiary_unresolved',claims)
    beneficiary=next(iter(audience_ids)); goals=links(beneficiary,'preferred_outcome');claims += [a for r,a in goals]
    goal_ids={r for r,a in goals}
    if len(goal_ids)!=1:return record('preference_unresolved',claims,beneficiary=beneficiary)
    goal=next(iter(goal_ids)); options={}; ambiguous=False
    for a in rows:
        if a['predicate']!='option_for' or group not in a.get('object_refs',[]):continue
        option=a['subject'];features=links(option,'content'); ids={r for r,_ in features}
        claims += [a,*(f for _,f in features)];options[option]=sorted(ids)
        if len(ids)!=1 or entities.get(option,{}).get('reference_candidates'):ambiguous=True
    matches=[o for o,ids in options.items() if ids==[goal]]
    relevant=set(options)|{group,beneficiary,goal}|{x for ids in options.values() for x in ids}
    ambiguous=ambiguous or any(entities.get(x,{}).get('reference_candidates') for x in relevant)
    detail=dict(beneficiary=beneficiary,criterion=goal,alternatives=options)
    if ambiguous or len(options)<2:return record('alternatives_unresolved',claims,**detail)
    if len(matches)!=1:return record('tie' if matches else 'no_match',claims,**detail)
    return record('selected',claims,selected=matches[0],**detail)
