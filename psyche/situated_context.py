"""Project memory for one interpretation without changing the stored memory.

Salience offers possible referents; it does not make their entire knowledge
neighbourhood relevant. Quotations remain recoverable once per request.
"""
import copy
import hashlib


def grounded_candidate(basis):
    return bool(basis.get('expressions') or basis.get('shared_features', 0) > 0
                or basis.get('kind') == 'association')


def interpretation_context(material):
    if not material:
        return material
    result = copy.deepcopy(material)
    grounded = {e['id'] for e in result['entities']
                if grounded_candidate(e.get('retrieval_basis', {}))}
    for entity in result['entities']:
        if entity['id'] not in grounded:
            # Preserve descriptions for unfamiliar paraphrases. No graph
            # expansion or document bundle is justified by salience alone.
            entity.pop('expression_sources', None)
            entity['context_role'] = 'possible_referent_not_current_evidence'
    result['relations'] = [r for r in result.get('relations', [])
                           if r.get('subject') in grounded]
    result['observations'] = {k: v for k, v in result.get('observations', {}).items()
                              if k.split('::', 1)[0] in grounded}
    result['learned_facts'] = [f for f in result.get('learned_facts', [])
                              if f.get('subject') in grounded]
    quotations = {}

    def factor(value):
        if isinstance(value, list):
            return [factor(v) for v in value]
        if not isinstance(value, dict):
            return value
        out = {}
        for name, item in value.items():
            if name == 'quote' and isinstance(item, str) and len(item) > 160:
                ref = 'quote_' + hashlib.sha256(item.encode('utf-8')).hexdigest()[:16]
                quotations[ref] = item
                out['quote_ref'] = ref
            else:
                out[name] = factor(item)
        return out

    result = factor(result)
    if quotations:
        result['quotation_table'] = quotations
    return result
