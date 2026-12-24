"""Controlled Chinese propositions for the local, source-grounded reasoning lab."""

import math
import unicodedata
from copy import deepcopy

from psyche import grounded_reasoning as kernel
from psyche.information_intake import compile_graph


WORLD = "native-language-lab"


def _label(value, field):
    if not isinstance(value, str):
        raise ValueError(f"{field}需要填写文字")
    label = unicodedata.normalize("NFC", value.strip())
    if not label or len(label) > 100 or any(unicodedata.category(c).startswith("C") for c in label):
        raise ValueError(f"{field}需填写 1 至 100 个可见字符")
    return label


def _atom(value):
    if not isinstance(value, dict) or set(value) - {"subject", "predicate", "negative"}:
        raise ValueError("每个命题需要主体、谓词和肯否")
    negative = value.get("negative", False)
    if not isinstance(negative, bool):
        raise ValueError("肯否字段需要布尔值")
    return {"subject": _label(value.get("subject"), "主体"),
            "predicate": _label(value.get("predicate"), "谓词"), "negative": negative}


def _normalize(statement):
    if not isinstance(statement, dict) or set(statement) - {"kind", "head", "conditions", "operator"}:
        raise ValueError("语句格式无效")
    kind = statement.get("kind")
    if kind not in ("observation", "question", "rule"):
        raise ValueError("语句类型必须是观察、问题或规则")
    operator = statement.get("operator", "all")
    if operator not in ("all", "any"):
        raise ValueError("请选择全部条件或任一条件")
    conditions = statement.get("conditions", [])
    if not isinstance(conditions, list) or len(conditions) not in ((1, 2) if kind == "rule" else (0,)):
        raise ValueError("规则需要一至两个条件，观察和问题无需条件")
    return {"kind": kind, "head": _atom(statement.get("head")),
            "conditions": [_atom(c) for c in conditions], "operator": operator}


def _compile(statement):
    # The form supplies explicit references: two identical field values in the
    # same role denote the same symbol. No natural-language coreference guess.
    nodes, units, catalog = [], [], {}
    anchors = []
    text = ""

    def node(role, kind, label, start):
        symbol = "term_" + kernel.ident([WORLD, role, label])
        catalog[symbol] = {"kind": kind, "label": label}
        local = {"id": f"n{len(nodes) + 1}", "kind": kind, "ref": symbol}
        nodes.append(local)
        anchors.append((local, label, start))
        return local["id"]

    def clause(atom, act):
        nonlocal text
        start = len(text)
        subject = node("subject", "object", atom["subject"], start)
        text += atom["subject"] + ("并非" if atom["negative"] else "")
        predicate = node("predicate", "concept", atom["predicate"], len(text))
        text += atom["predicate"]
        unit = {"id": f"u{len(units) + 1}", "act": act, "form": "state", "mode": "plain",
                "polarity": "negative" if atom["negative"] else "positive",
                "roles": {"patient": subject}, "predicate": predicate, "links": {}}
        units.append(unit)
        anchors.append((unit, text[start:], start))
        return unit["id"]

    if statement["kind"] == "rule":
        text = "如果"
        operator_node = node("operator", "concept", text, 0)
        conditions = []
        for atom in statement["conditions"]:
            if conditions:
                text += "，并且" if statement["operator"] == "all" else "，或者"
            conditions.append(clause(atom, "embedded"))
        text += "，那么"
        head = clause(statement["head"], "embedded")
        text += "。"
        units.append({"id": "rule", "act": "tell", "form": "regularity", "mode": "plain",
                      "polarity": "positive", "predicate": operator_node, "roles": {},
                      "links": {"condition": conditions, "consequence": [head]},
                      "condition_op": statement["operator"], "quote": text})
    else:
        question = statement["kind"] == "question"
        clause(statement["head"], "ask" if question else "tell")
        text += "吗？" if question else "。"
        # The root covers the question particle as well as the proposition.
        anchors[-1] = (units[-1], text, 0)

    for item, quote, offset in anchors:
        item["quote"] = quote
        item["occurrence"] = sum(text.startswith(quote, i) for i in range(offset))
    return text, compile_graph(text, {"nodes": nodes, "units": units}, "external", catalog)


def _head_query(graph, text, source, now):
    # Ask on a scratch state to let the kernel itself construct the signed
    # atom ID. This diagnostic neither stimulates nor asserts a real memory.
    root = next(u for u in graph["units"].values() if u["act"] != "embedded")
    key = root["links"]["consequence"][0] if root["form"] == "regularity" else next(iter(graph["units"]))
    unit = {**graph["units"][key], "act": "ask"}
    scratch = kernel.initial()
    kernel.incorporate(scratch, {**graph, "units": {key: unit}}, text, source, WORLD, None, now)
    return next(iter(scratch["questions"]))


def _evidence(state, query, now, status):
    retrieved = kernel.retrieve(state, now)
    proofs, conflicts = kernel.prove(retrieved, state["disputed"])
    opposite = ("+" if query[0] == "-" else "-") + query[1:]
    proof = set(proofs.get(query, ())) | set(proofs.get(opposite, ()))
    conflict = {}
    if status == "conflict":
        # Native closure deliberately suppresses conflicting proofs. Expose
        # each side's native witness by withholding rules/facts concluding
        # the opposite literal; direct recorded disputes survive retrieval loss.
        direct = state["disputed"].get(query[1:], ())
        other_disputes = set(state["disputed"]) - {query[1:]}
        for side, against in ((query, opposite), (opposite, query)):
            retained = {k: m for k, m in retrieved.items() if m["head"] != against}
            witnesses, _ = kernel.prove(retained, other_disputes)
            ids = set(witnesses.get(side, ()))
            ids.update(k for k in direct if state["memories"][k]["head"] == side)
            conflict[side] = sorted(ids)
            proof.update(ids)
    # For an unresolved rule retain its immediate premises, including their
    # derivation IDs when present. This is bounded by the kernel's retrieval limit.
    relevant = set(proof)
    premises = []
    for mid, memory in retrieved.items():
        if memory["head"] not in (query, opposite) or not memory["body"]:
            continue
        relevant.add(mid)
        for atom in memory["body"]:
            opposite_atom = ("+" if atom[0] == "-" else "-") + atom[1:]
            supporting = sorted(proofs.get(atom, ()))
            opposing = sorted(proofs.get(opposite_atom, ()))
            disputed = state["disputed"].get(atom[1:], [])
            premises.append({"rule": mid, "atom": atom, "supported_by": supporting,
                             "opposed_by": opposing, "conflict": atom[1:] in conflicts})
            relevant.update((*supporting, *opposing, *disputed))
    memories = state["memories"]
    evidence = {k: {f: memories[k][f] for f in ("head", "body", "quote", "sources")} for k in sorted(relevant)}
    sources = sorted({source for mid in proof for source in memories[mid]["sources"]})
    return sources, {"head_atom": query, "assessment": status, "retrieved_count": len(retrieved),
                     "proof": sorted(proof), "conflict": conflict, "premises": premises, "relevant_memories": evidence}


def interpret(previous_state, statement, source, now):
    statement = _normalize(statement)
    source = _label(source, "来源编号")
    try:
        valid_time = type(now) in (int, float) and math.isfinite(now)
    except OverflowError:
        valid_time = False
    if not valid_time:
        raise ValueError("观察时间应为有限数值")
    if previous_state is not None and not isinstance(previous_state, dict):
        raise ValueError("原有内核状态格式无效")
    state = deepcopy(previous_state) if previous_state else kernel.initial()
    if not all(isinstance(state.get(key), dict) for key in kernel.initial()):
        raise ValueError("原有内核状态缺少推理记录")
    text, graph = _compile(statement)
    ledger = state.setdefault("lab_sources", {})
    fingerprint = kernel.ident(statement)
    if source in ledger and ledger[source] != fingerprint:
        raise ValueError("同一来源编号已用于其他语句")
    if source not in ledger:
        kernel.incorporate(state, graph, text, source, WORLD, None, now)
        ledger[source] = fingerprint
    query = _head_query(graph, text, source, now)
    # Only explicit input questions persist. The observer also requests a
    # read-only assessment of the current head for observations and rules.
    view = {**state, "questions": {**state["questions"], query: {}}}
    kernel.think(view, now)
    state["assessments"] = {q: view["assessments"][q] for q in state["questions"]}
    status = view["assessments"][query]
    sources, raw = _evidence(state, query, now, status)
    return state, {"statement": statement, "text": text, "source": source, "status": status,
                   "proof_sources": sources, "raw": raw}
