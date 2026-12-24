"""Select verbal content and attach affect to its actual referents in kernel.

These are grounded lexical ingredients and dimensions, not response templates.
The complete appraisal stays in memory even when it colors speech implicitly.
"""
from copy import deepcopy
from psyche.kernel_native_foundation import active_relation


def compile_vocabulary(state,need,frame,catalog):
    own=state.get('self_id')
    values=[r for r in state.get('relations',[]) if active_relation(state, r)
            and r.get('subject')==own and r.get('predicate')=='values']
    orientations={r['value'] for r in values}
    affect=need.get('affective_basis') or {}
    basis=affect.get('basis',{});after=affect.get('after',{});disposition=affect.get('disposition',{})
    curiosity=basis.get('curiosity',1. if 'understanding' in orientations else 0.)
    connection=basis.get('connection',1. if 'connection' in orientations else 0.)
    dimensions={'valence':after.get('valence',0.),'energy':after.get('arousal',0.),
                'reserve':after.get('social_caution',0.),'affiliation':disposition.get('affiliation',0.),
                'interest':disposition.get('curiosity',0.)}
    explicit_self=(need.get('predicate') in ('feeling','motivation','current_state','activity','current_activity')
                   or need.get('response_kind') in ('relational_expression','initiate_contact')
                   or frame.get('intent') in ('initiate_contact',))
    grounded_ack=need.get('response_kind') in ('acknowledge_experience','continue_conversation') and bool(frame.get('evidence'))
    new_claims=set((need.get('appraisal') or {}).get('new_claim_ids',[]))
    revised=set(affect.get('revised_claim_ids',[]))
    replacements={a.get('superseded_by') for a in state.get('assertions',[]) if a.get('id') in revised}
    revised_fields={(a.get('subject'),a.get('predicate')) for a in state.get('assertions',[]) if a.get('id') in revised}
    correction_ids={a['id'] for a in state.get('assertions',[]) if grounded_ack and a.get('id') in new_claims
                    and a.get('status')=='active' and (a.get('subject'),a.get('predicate')) in revised_fields}
    current_ack=grounded_ack and any(m.get('claim_id') in new_claims and m.get('source_id')==need.get('source_id') for m in catalog)
    omitted=[];ranked=[];units=[]
    for index,meaning in enumerate(catalog):
        if (current_ack or correction_ids) and meaning['kind']=='utterance_history' and not meaning.get('required') and not need.get('recall'):
            omitted.append({'meaning_id':meaning['id'],'reason':'prior_utterance_retained_as_context_for_current_acknowledgment'})
            continue
        if meaning.get('claim_id') in correction_ids:
            meaning={**meaning,'required':True}
        from_appraisal=meaning.get('source_id','').startswith('appraisal:')
        if grounded_ack and not explicit_self and from_appraisal and not meaning.get('required'):
            omitted.append({'meaning_id':meaning['id'],'reason':'appraisal_modifies_expression_not_selected_self_report'})
            continue
        facts=meaning.get('propositions',[])
        object_fact=any(p.get('subject_role')=='other' for p in facts)
        person_fact=any(p.get('subject_role')=='interlocutor' for p in facts)
        substantive=meaning['kind'] in ('sourced_content','observation','self_knowledge','self_action','question','recommendation')
        score=(4. if meaning.get('required') else 0.)+float(substantive)+curiosity*object_fact+connection*person_fact
        claim_id=meaning.get('claim_id')
        if claim_id in new_claims:score+=curiosity
        if claim_id in replacements:score+=curiosity+dimensions['reserve']
        if meaning['kind']=='epistemic_boundary':score+=dimensions['reserve']
        terms=[]
        for p in facts:
            entity=state.get('entities',{}).get(p.get('subject_id'),{})
            name=next((a['value'] for a in state.get('assertions',[]) if a.get('subject')==p.get('subject_id')
                       and a.get('predicate')=='name' and a.get('status')=='active'),entity.get('name'))
            for term in (name,p.get('value')):
                if isinstance(term,str) and term and term not in terms:terms.append(term)
        if not terms:terms=[meaning['text']]
        unit={'meaning_id':meaning['id'],'terms':terms,'function':'standalone' if meaning['kind']=='self_appraisal' else 'content',
              'dimensions':deepcopy(dimensions),'emphasis':score,'source_id':meaning['source_id']}
        units.append(unit);ranked.append((score,index,meaning))
    ranked.sort(key=lambda row:(-row[0],row[1]));order={m['id']:i for i,(_,_,m) in enumerate(ranked)}
    units.sort(key=lambda u:order[u['meaning_id']])
    selected=[deepcopy(m) for _,_,m in ranked]
    primary=selected[0]['id'] if selected else None
    # The kernel-selected focus is an actual content obligation, not a score
    # which the wording model may ignore while choosing a different answer.
    if grounded_ack and selected and not any(m.get('required') for m in selected):selected[0]['required']=True
    program={'owner':'kernel','persona_sources':list(dict.fromkeys(r['source_id'] for r in values)),
             'affect_source':affect.get('ledger_source'),'persona_axes':{'understanding':curiosity,'connection':connection},
             'primary_meaning_id':primary,'units':units,'omitted':omitted,
             'scope':'dimensions shape wording; only selected meanings authorize substantive claims'}
    return selected,program
