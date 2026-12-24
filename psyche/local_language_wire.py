"""Lossless request-local identifier compression, never semantic summarization."""
import json
import re


IDENTIFIER=re.compile(r'^(?:object|web|persona|assertion|context|m|need|dialogue|symbol|appraisal|kernel|attention|expression)[_:][A-Za-z0-9_:\-]+$')
TEXT_FIELDS={'fragment','text','quote','name','surface','question','task_context','self_concept','emotional_style','thought','definition_quote','content','label','meaning','expected','selected_expression','prior_material'}
REFERENCE_RELATIONS={'relationship','associated_with','interested_in','same_referent'}


def map_values(value,mapping):
    if isinstance(value,str):return mapping.get(value,value)
    if isinstance(value,list):return [map_values(v,mapping) for v in value]
    if isinstance(value,dict):
        return {mapping.get(k,k):(v if k in TEXT_FIELDS and isinstance(v,str)
                or k=='value' and value.get('predicate') not in REFERENCE_RELATIONS else map_values(v,mapping))
                for k,v in value.items()}
    return value


def encode(text):
    try:data=json.loads(text)
    except (ValueError,TypeError):return text,{}
    identifiers=set();all_strings=set()
    def collect(value):
        if isinstance(value,str):
            all_strings.add(value)
            if IDENTIFIER.fullmatch(value) and re.search(r'[0-9a-f]{8}',value):identifiers.add(value)
        elif isinstance(value,list):
            for item in value:collect(item)
        elif isinstance(value,dict):
            for k,item in value.items():collect(k);collect(item)
    collect(data)
    prefix='ref_'
    while any(s.startswith(prefix) for s in all_strings):prefix='_'+prefix
    forward={value:prefix+str(i) for i,value in enumerate(sorted(identifiers))}
    backward={v:k for k,v in forward.items()}
    return json.dumps(map_values(data,forward),ensure_ascii=False,separators=(',',':')),backward


def decode_interpretation(raw, references, material):
    proposal = map_values(raw, references)
    if not isinstance(proposal, dict):
        return proposal
    for assertion in proposal.get('assertions') or []:
        if not isinstance(assertion, dict):
            continue
        value = assertion.get('value')
        if not isinstance(value, str) or value in (assertion.get('quote') or ''):
            continue
        entity_id = references.get(value, value)
        people = material.get('participants', [])
        objects = (material.get('related_symbols') or {}).get('entities', [])
        declared = proposal.get('entities') or []
        target = next((entity for entity in [*people, *objects, *declared]
                       if isinstance(entity, dict) and entity.get('id') == entity_id), None)
        if value not in references and not target:
            continue
        if not target or not target.get('name'):
            raise ValueError('unresolved_assertion_value_reference')
        refs = assertion.setdefault('object_refs', [])
        if not isinstance(refs, list):
            raise ValueError('invalid_assertion_object_refs')
        if entity_id not in refs:
            refs.append(entity_id)
        assertion['value'] = target['name']
    return proposal
