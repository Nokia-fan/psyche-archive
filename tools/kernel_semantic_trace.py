"""Project inputs and results of selected native semantic operations."""

from itertools import islice


_LIMIT = 6
_LABELS = {
    "associated_with": "相关",
    "discussed": "谈过",
    "interested_in": "感兴趣",
    "values": "重视",
    "connection": "保持联系",
    "understanding": "理解",
    "sourced_content": "有来源的内容",
    "observation": "观察",
    "self_action": "自己的行动",
    "self_appraisal": "对自身的评估",
    "self_knowledge": "保存的理解",
    "self_orientation": "自己的倾向",
    "utterance_history": "发言记录",
    "epistemic_boundary": "证据能支持的范围",
    "question": "问题",
}


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _label(value, clean_quote):
    return clean_quote(_LABELS.get(value, value)) if isinstance(value, str) else None


def _concept(ref, entities, clean_quote, clean_id):
    if not isinstance(ref, str):
        return None
    entity = _mapping(entities.get(ref))
    key, label = clean_id(ref), clean_quote(entity.get("name")) or _label(ref, clean_quote)
    if key and label:
        return {"id": key, "label": label, "kind": clean_id(entity.get("kind")) or "term"}
    return None


def _row(row, clean_quote, clean_id, *, id_key="id", kind="record"):
    data = {"kind": clean_id(row.get("kind")) or kind}
    key = clean_id(row.get(id_key))
    if key:
        data["id"] = key
    sources = [s for s in [clean_id(row.get("source_id"))] if s]
    if sources:
        data["source_ids"] = sources
    quote = clean_quote(row.get("quote") or row.get("text"))
    if quote:
        data["quote"] = quote
    return data


def _operation(kind, operands, results, concepts, operand_count, result_count):
    concepts = list({c["id"]: c for c in concepts if c}.values())[:2 * _LIMIT + 1]
    return {
        "kind": kind,
        "status": "result" if result_count else "no_result" if operand_count else "no_operands",
        "concepts": concepts,
        "evidence": operands,
        "conclusions": results,
        "operand_count": operand_count,
        "result_count": result_count,
    }


def _relations(values, result, clean_quote, clean_id):
    state = _mapping(values.get("state"))
    entities = _mapping(state.get("entities"))
    predicate = values.get("predicate")
    concepts = [_concept(predicate, entities, clean_quote, clean_id)]
    selected = []
    for relation in islice(result, _LIMIT):
        keys = ("subject", "predicate", "value")
        refs = [_concept(relation.get(key), entities, clean_quote, clean_id) for key in keys]
        labels = [ref["label"] if ref else _label(relation.get(key), clean_quote)
                  for key, ref in zip(keys, refs)]
        concepts.extend(refs)
        item = _row(relation, clean_quote, clean_id, kind="relation")
        item.update(
            label=" · ".join(label for label in labels if label),
            concept_ids=[c["id"] for c in refs if c],
            status="retrieved",
        )
        selected.append(item)
    filters = [{"kind": "filter", "label": "当前有效且非假设的关系"}]
    if predicate:
        label = _label(predicate, clean_quote)
        if label:
            filters[0]["label"] += " · " + label
    count = len(state.get("relations", []))
    return _operation("retrieve_relations", filters, selected, concepts, count, len(result))


def _add(values, clean_quote, clean_id):
    kind, text, source = (values.get(key) for key in ("kind", "text", "source"))
    operand = _row({"kind": kind, "text": text, "source_id": source}, clean_quote, clean_id,
                   kind="meaning")
    label = _label(kind, clean_quote)
    if label:
        operand["label"] = label
    items = values.get("items")
    item = items[-1] if isinstance(items, list) and items and text else {}
    matched = (item.get("kind") == kind and item.get("text") == text and item.get("source_id") == source)
    results = [{**operand, **_row(item, clean_quote, clean_id), "status": "assembled"}] if matched else []
    return _operation("assemble_meaning", [operand], results, [], 1, len(results))


def _meanings(values, result, clean_quote, clean_id):
    frame = _mapping(values.get("frame"))
    evidence, context = frame.get("evidence", []), frame.get("context", [])
    operands = [_row(item, clean_quote, clean_id, id_key="claim_id", kind="evidence")
                for collection in (evidence, context) for item in islice(collection, _LIMIT)]
    for key in ("question", "stance", "intent"):
        if label := clean_quote(frame.get(key)):
            operands.append({"kind": key, "label": label})
    results = []
    for item in islice(result, _LIMIT):
        row = _row(item, clean_quote, clean_id, kind="meaning")
        row.update(status="assembled")
        if label := _label(item.get("kind"), clean_quote):
            row["label"] = label
        claim = clean_id(item.get("claim_id"))
        if claim and any(e.get("id") == claim for e in operands):
            row["evidence_ids"] = [claim]
        results.append(row)
    return _operation("collect_meanings", operands, results, [], len(evidence) + len(context), len(result))


def _evidence(values, result, clean_quote, clean_id):
    need, state = _mapping(values.get("need")), _mapping(values.get("state"))
    entities = _mapping(state.get("entities"))
    concepts = [_concept(need.get(key), entities, clean_quote, clean_id)
                for key in ("subject", "predicate", "topic")]
    operand = _row(need, clean_quote, clean_id, kind="need")
    results = []
    for item in islice(result, _LIMIT):
        row = _row(item, clean_quote, clean_id, id_key="claim_id", kind="evidence")
        row["status"] = "retrieved"
        epistemic = clean_id(item.get("epistemic_status"))
        if epistemic:
            row["epistemic_status"] = epistemic
        refs = [ref for value in islice(item.get("evidence_refs") or (), _LIMIT) if (ref := clean_id(value))]
        if refs:
            row["evidence_ids"] = refs
        results.append(row)
    return _operation("retrieve_evidence", [operand], results, concepts, int(bool(need)), len(result))


def _request(values, result, clean_quote, clean_id):
    request = _mapping(values.get("request"))
    operands = [_row(request, clean_quote, clean_id, kind="request")]
    for need in islice(values.get("needs") or (), _LIMIT):
        row = _row(need, clean_quote, clean_id, kind="need")
        if status := clean_id(need.get("status")):
            row["status"] = status
        operands.append(row)
    row = {"kind": "request_outcome"}
    for key in ("state", "reason", "effect"):
        if value := clean_id(result.get(key)):
            row["status" if key == "state" else key] = value
    if labels := [text for key in ("reason", "effect") if (text := clean_quote(result.get(key)))]:
        row["label"] = " · ".join(labels)
    refs = [ref for key in ("need_ids", "continued_by") for value in islice(result.get(key) or (), _LIMIT)
            if (ref := clean_id(value))]
    if refs:
        row["evidence_ids"] = refs
    return _operation("check_request_outcome", operands, [row], [], len(operands), 1)


def semantic_operation(module, qualname, values, result, clean_quote, clean_id, parent_values=None):
    """Project known invocation shapes without assigning social evidence truth."""
    if module == "psyche.kernel_social" and qualname == "SocialCognition.active" and isinstance(result, list):
        return _relations(values, result, clean_quote, clean_id)
    if module == "psyche.kernel_expression":
        if qualname == "KernelExpression.meanings.<locals>.add":
            return _add(values, clean_quote, clean_id)
        if qualname == "KernelExpression.meanings" and isinstance(result, list):
            return _meanings(values, result, clean_quote, clean_id)
    if module == "psyche.kernel_meaning" and qualname == "KernelMeaning.evidence" and isinstance(result, list):
        return _evidence(values, result, clean_quote, clean_id)
    if module == "psyche.kernel_requests" and qualname == "KernelRequests.outcome" and isinstance(result, dict):
        return _request(values, result, clean_quote, clean_id)
    return None
