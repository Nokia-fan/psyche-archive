"""Bounded, opt-in tracing of executed native kernel functions."""

from collections import deque
from contextlib import contextmanager
from copy import deepcopy
from itertools import islice
import json
from math import isfinite
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time

from tools.kernel_semantic_trace import semantic_operation


_FUNCTIONS = {
    "psyche.mind_blanking": {"opportunity":"检查注意是否暂时放空","finish":"核对这段放空的结束时间"},
    "psyche.private_study": {"advance":"选择一项私人学习活动","read_card":"读取有出处的书架材料",
                             "recall_excerpt":"按引文线索尝试回忆","solve_game":"推导自拟取子题的胜负规律",
                             "work_on_readings":"试着回忆或读取材料","compare_readings":"比较两篇已读材料",
                             "investigate":"检验自拟题的解法","revisit_question":"重新检查未解问题",
                             "compose":"尝试组合节拍和旋律"},
    "psyche.relational_expectation": {"appraise":"区分自己的期待和对方实际表达的意思",
                                      "revise":"重新考虑这次要不要开口","reflect_wait":"回看等待时的感受与对方后来的说法",
                                      "observe_companionship":"核对实际联系与原先期待",
                                      "reconcile_companionship":"根据来信原文回顾约定",
                                      "advance_companionship":"记录持续的陪伴落差",
                                      "observe_companionship_state":"回顾陪伴期待、持续时间与缓解"},
    "psyche.quiet_memory": {"advance": "安静时回想已有经历", "select": "按强弱选择当前可想起的记忆",
                           "perspective": "比较读过的内容和对方说过的话",
                           "review_recalled_premise": "用想起的前提在心里复核条件推论"},
    "psyche.waiting_attention": {"shift": "等待时注意力转向了哪里", "_recall": "从已有经历中联想"},
    "psyche.dialogue_time": {"begin": "开始期待下一次联系", "advance": "核对等待中的感受",
                             "receive": "感知对方来信的时间", "observation": "回看等待与释然"},
    "psyche.conversation_runtime": {"_graph": "读取本轮输入语义"},
    "psyche.conversation_reference": {"conversation_catalog": "核对同一说话人先前提到的对象"},
    "psyche.conversation_kernel": {"integrate": "采纳本轮输入"},
    "psyche.information_intake": {"compile_graph": "校验输入语义图"},
    "psyche.grounded_reasoning": {
        "incorporate": "纳入当前材料", "retrieve": "读取可用记忆",
        "think": "推理候选", "prove": "检查支持和冲突", "reference_catalog": "读取可指称对象",
        "strength": "计算这一条记忆当前有多容易想起",
    },
    "psyche.kernel_native_dialogue": {"admit": "接收会话语义", "step": "推进原生会话", "_integrate": "采纳会话语义",
                                      "_wording": "组织原生表达", "_express": "尝试表达已选意义"},
    "psyche.kernel_reasoning_cycle": {"publish": "提交已选推理结论"},
    "psyche.kernel_meaning": {
        "adopt": "采纳符号化结果", "evidence": "读取需要的依据", "frame": "组织依据和表达内容",
    },
    "psyche.kernel_current_understanding": {"object_evidence": "读取对象认知"},
    "psyche.kernel_self_observation": {"evidence": "读取自身状态"},
    "psyche.kernel_attention": {"choose": "选择注意对象", "update_understanding": "更新理解"},
    "psyche.kernel_social": {"choose": "选择社交意向", "identity_answer": "检索身份与关系依据",
                             "answer": "读取社交问题的依据"},
    "psyche.kernel_contact": {"reconcile": "核对是否有主动联系的理由", "advance": "决定开口或保留关切",
                             "consider_inquiry_contact": "考虑向对方询问未解问题",
                             "_native_interest": "从自己的兴趣中选择话题",
                             "_recalled_perspective": "判断是否值得向对方再问一点",
                             "native_contact_ready": "核对话题与交谈意愿"},
    "psyche.kernel_concern_process": {"attach": "关联关切与选择", "resolve": "推进关切",
                                      "feedback": "整合关切反馈"},
    "psyche.kernel_expression": {"meanings": "汇集可表达意义", "plan": "选择表达内容",
                                  "check_wording": "核对表达与依据"},
    "psyche.kernel_language_task": {"compile_task": "编译表达任务"},
    "psyche.local_symbolization": {"validate_coverage": "核对语义覆盖",
                                     "validate_structure": "核对符号化结构",
                                     "language_units": "切分当前材料"},
}
_DOMAIN_LABELS = {
    "grounded_reasoning": "根据依据推理", "local_cognitive_kernel": "认知内核",
    "information_intake": "输入语义", "concept_reference": "对象指代",
    "concern_dynamics": "关切变化", "relational_affect": "关系感受",
    "relational_concern": "关系关切", "relational_feedback": "关系反馈",
    "situated_attention": "情境注意", "situated_context": "当前情境",
    "conversation_recall": "会话回忆", "cognitive_learning": "认知学习",
    "situational_emotion": "情境感受", "experiential_continuity": "经历连续性",
    "primary_process": "初级过程", "production_concern": "关切",
    "production_desire": "欲望形成", "prospective_disclosure": "预期交流",
    "disclosure_aftermath": "表达后的情况", "dyadic_perspective": "双方视角",
    "kernel_attention": "注意", "kernel_meaning": "意义",
    "kernel_expression": "表达", "kernel_native_dialogue": "原生会话",
    "kernel_reasoning_cycle": "推理周期", "kernel_social": "社交",
    "kernel_self_observation": "自我观察", "kernel_recall": "回忆",
    "kernel_relational_affect": "关系感受", "kernel_relational_choice": "关系选择",
    "kernel_relational_planning": "关系计划", "kernel_requests": "请求",
}
_INFRASTRUCTURE_MODULES = {"kernel_language_jobs", "kernel_tool_jobs", "kernel_migration"}
_HELPERS = {
    "ident", "key", "digest", "serialize", "encode", "fields", "initial", "save", "load", "state", "enabled",
    "admitted", "owns", "connection", "columns", "table_exists", "run", "poll", "normalize",
    "normalized", "signature", "language_signature", "review_token", "request_material",
}
_ACTIVE_RETURNS = {("psyche.kernel_reasoning_cycle", "publish"),
                   ("psyche.kernel_concern_process", "feedback")}
_TERMS = {
    "clock_glance": "回头看时间", "count_seconds": "数秒", "number_association": "被数字勾起回忆",
    "topic_association": "顺着话题联想", "recall": "想起旧事", "body_notice": "觉察到紧张",
    "anticipating": "期待联系", "uneasy": "开始挂念", "anxious": "等得焦急",
    "settling": "挂念渐淡", "set_aside": "暂时放下", "elapsed_wait": "等待时长",
    "self": "接收者", "interlocutor": "当前说话人", "speaker": "说话者",
    "feeling": "感受", "current_state": "当前状态", "motivation": "动机",
    "greeting": "问候", "name": "名称", "relationship": "关系",
    "memory": "记忆", "conversation": "交谈", "interaction": "互动",
    "response_capability": "回应能力", "interested_in": "兴趣",
    "answer": "回答", "clarify": "澄清", "withdraw": "结束话题",
    "statement": "陈述", "question": "提问", "hypothesis": "假设",
    "reported": "转述内容", "supported": "有依据", "contradicted": "有反证",
    "positive": "肯定", "negative": "否定", "actor": "行动者",
    "missing_premise":"还缺少前提","single_source":"只有一个来源","conflict":"依据有冲突",
    "patient": "受事", "recipient": "接收方", "@speaker": "说话者",
    "@addressee": "受话者",
}
_SEMANTIC_FIELDS = ("subject", "role", "subject_role", "predicate", "mode", "kind", "act", "status", "polarity", "phase")
_SEMANTIC_CHILDREN = ("assertions", "needs", "relations", "coverage", "evidence", "speech_meanings",
                      "units", "nodes", "propositions")
_SENSITIVE = re.compile(
    r"(?i)(?:api[_ -]?key|authorization|bearer|password|passwd|cookie|secret|credential|"
    r"access[_ -]?token|private[_ -]?key|sk[-_][\w-]+|密钥|密码|口令|凭证|令牌|验证码)"
)
_SAFE_ID = re.compile(r"[A-Za-z0-9._:-]{1,120}\Z")
_SIGNED_ID = re.compile(r"\+?[A-Za-z0-9._:-]{1,120}\Z")
_DETAIL_LIMIT = 12


def _function_label(module, name):
    exact = _FUNCTIONS.get(module, {}).get(name)
    if exact:
        return exact
    if not isinstance(module, str) or not module.startswith("psyche.") or name.startswith(("<", "__")):
        return None
    domain = module.removeprefix("psyche.")
    if name in _HELPERS or domain in _INFRASTRUCTURE_MODULES:
        return None
    category = _DOMAIN_LABELS.get(domain)
    if category or domain.startswith("kernel_"):
        return f"{category or '认知内核'} · {name}"
    return None


def _local_quote(value, material):
    if (type(value) is str and 1 <= len(value) <= 72 and value in material and value.strip()
            and not _SENSITIVE.search(value)):
        return value.strip()
    return None


def _source_id(value):
    if value is None:
        return "自主活动"
    if not isinstance(value, str) or not _SAFE_ID.fullmatch(value) or _SENSITIVE.search(value):
        return "(hidden)"
    return value


def _safe_material(value):
    return value if isinstance(value, str) and not _SENSITIVE.search(value) else ""


def _evidence_terms(source, material):
    """Take only fixed semantic labels and short, exact source-local quotes."""
    if type(source) is not dict:
        return []
    rows = [source]
    for field in _SEMANTIC_CHILDREN:
        children = source.get(field)
        if type(children) is list:
            rows.extend(child for child in children[:8] if type(child) is dict)
    spans, nodes, units = source.get("spans"), source.get("nodes"), source.get("units")
    if type(spans) is dict and type(nodes) is dict and type(units) is dict:
        for index, unit in enumerate(units.values()):
            if index == 8:
                break
            if type(unit) is dict:
                rows.append(unit)
                roles = unit.get("roles")
                refs = [unit.get("predicate"), *(roles.values() if type(roles) is dict else ())]
                for ref in refs:
                    span = spans.get(ref) if type(ref) is str and ref in nodes else None
                    if (type(span) in (tuple, list) and len(span) == 2 and
                            all(type(offset) is int for offset in span) and 0 <= span[0] < span[1] <= len(material)):
                        rows.append({"quote": material[span[0]:span[1]]})
    terms = []
    for row in rows:
        for field in _SEMANTIC_FIELDS:
            value = row.get(field)
            if type(value) is str and value in _TERMS:
                terms.append(_TERMS[value])
        roles = row.get("roles")
        if type(roles) is dict:
            for role in ("actor", "patient", "recipient"):
                participant = roles.get(role)
                if type(participant) is str:
                    terms.append(_TERMS[role])
                    if participant in ("@speaker", "@addressee"):
                        terms.append(_TERMS[participant])
        quote = _local_quote(row.get("quote"), material)
        if quote:
            terms.append(quote)
    return list(dict.fromkeys(terms))[:12]


def _detail_id(value):
    return value if type(value) is str and _SIGNED_ID.fullmatch(value) and not _SENSITIVE.search(value) else None


def _detail_text(value):
    if type(value) is str and not _SENSITIVE.search(value):
        return value.strip()[:160] or None
    return None


def _detail_ids(values):
    return list(dict.fromkeys(clean for value in islice(values, 48) if (clean := _detail_id(value))))[:_DETAIL_LIMIT]


def _concepts(refs, terms):
    concepts = []
    for ref in _detail_ids(refs):
        term = terms.get(ref, {})
        entry = {"id": ref}
        for key in ("label", "kind"):
            if value := _detail_text(term.get(key)):
                entry[key] = value
        concepts.append(entry)
    return concepts


def _record_detail(mid, memory, *, kind=None, atoms=None):
    body = memory.get("body", ())
    row = {"kind": kind or ("rule" if body else "fact")}
    if key := _detail_id(mid):
        row["id"] = key
    if head := _detail_id(memory.get("head")):
        row["head"] = head
    if body:
        row["premises"] = _detail_ids(body)
    source = memory.get("rule_quote_source") if body else memory.get("quote_source")
    sources = _detail_ids(memory.get("sources", ()))
    row["source_ids"] = _detail_ids((source,)) if source else sources if len(sources) == 1 else []
    refs = [ref for ref in sources if ref not in row["source_ids"]]
    if refs:
        row["source_refs"] = refs
    if quote := _detail_text(memory.get("rule_quote") if body else memory.get("quote")):
        row["quote"] = quote
    elif body and (excerpt := _detail_text(memory.get("quote"))):
        row["consequent_excerpt"] = excerpt
    refs = _detail_ids(_memory_refs(memory, atoms or {}))
    if refs:
        row["concept_ids"] = refs
    return row


def _conclusion(head, proof=(), *, quote=None, sources=(), status="supported", missing=(), conflicts=()):
    row = {"status": status, "evidence_ids": _detail_ids(proof), "source_ids": _detail_ids(sources)}
    if key := _detail_id(head):
        row["id"] = key
    if text := _detail_text(quote):
        row["quote"] = text
    if missing:
        row["missing"] = _detail_ids(missing)
    if conflicts:
        row["conflicts"] = _detail_ids(conflicts)
    return row


def _operation(kind, phase, operands, evidence=(), conclusions=(), concepts=(), result_count=None):
    count = len(conclusions) if result_count is None else result_count
    status = ("running" if phase == "call" else "result" if count else
              "no_operands" if operands == 0 else "no_result")
    return {"kind": kind, "status": status, "operand_count": operands, "result_count": count,
            "evidence": list(islice(evidence, _DETAIL_LIMIT)), "concepts": list(islice(concepts, _DETAIL_LIMIT)),
            "conclusions": list(islice(conclusions, _DETAIL_LIMIT))}


def _proof_detail(head, proof, memories, *, status="supported", atom=None):
    terminal = next((memories[mid] for mid in proof if mid in memories and memories[mid].get("head") == head), {})
    return _conclusion(head, proof, quote=terminal.get("quote") or (atom or {}).get("quote"),
                       sources=(source for mid in proof if mid in memories for source in memories[mid].get("sources", ())),
                       status=status)


def _memory_refs(memory, atoms):
    descriptors = [atoms.get(atom) for atom in (*memory.get("body", ()), memory.get("head"))]
    if not all(descriptors):
        yield from memory.get("term_refs", memory.get("cues", ()))
        return
    for atom in descriptors:
        yield from _atom_refs(atom)


def _atom_refs(atom):
    yield atom.get("predicate")
    yield from atom.get("roles", {}).values()


def _atom_details(ids, atoms, terms, questions=None):
    def label(ref):
        if type(ref) in (list, tuple) and len(ref) == 2 and ref[0] == "speaker":
            return _TERMS["@speaker"]
        if key := _detail_id(ref):
            return _detail_text(terms.get(key, {}).get("label")) or key
        return None

    rows = []
    for key in _detail_ids(ids):
        atom = atoms.get(key) or (questions or {}).get(key)
        if not atom or not (predicate := label(atom.get("predicate"))):
            continue
        roles = {role: text for role, ref in atom.get("roles", {}).items()
                 if _detail_id(role) and (text := label(ref))}
        row = {"id": key, "predicate": predicate, "roles": roles}
        if polarity := _detail_id(atom.get("polarity")):
            row["polarity"] = polarity
        if form := _detail_id(atom.get("form")):
            row["form"] = form
        rows.append(row)
    return rows


def _grounded_operation(name, phase, frame, values, result):
    state = values.get("state", {})
    if name == "prove":
        # These call sites have a terms table for exactly the memories they pass to prove.
        caller = frame.f_back
        owner = (caller.f_globals.get("__name__"), caller.f_code.co_name) if caller else ()
        if owner == ("psyche.grounded_reasoning", "think"):
            state = caller.f_locals["state"]
        elif owner == ("psyche.quiet_memory", "review_recalled_premise"):
            state = caller.f_locals["reasoning"]
    terms, atoms = state.get("terms", {}), state.get("atoms", {})
    questions = {}
    if name == "strength":
        memory = values.get("memory", {})
        parent = frame.f_back
        parent_locals = parent.f_locals if parent is not None else {}
        mid = parent_locals.get("k") if parent_locals.get("m") is memory else None
        if parent_locals.get("item") is memory:
            mid = parent_locals.get("mid")
        caller = parent.f_back if parent is not None and parent.f_code.co_name == "<genexpr>" else parent
        owner = (caller.f_globals.get("__name__"), caller.f_code.co_name) if caller else ()
        operand = memory
        if owner and owner[0] == "psyche.grounded_reasoning":
            state = caller.f_locals.get("state", {})
        elif owner == ("psyche.private_study", "recall_excerpt") and parent_locals.get("m") is memory:
            state = parent_locals["reasoning"]
        elif owner == ("psyche.quiet_memory", "select") and mid is not None:
            assessment = caller.f_back
            if (assessment and (assessment.f_globals.get("__name__"), assessment.f_code.co_name) ==
                    ("psyche.quiet_memory", "assess") and assessment.f_locals.get("items") is parent_locals.get("items")):
                reasoning = assessment.f_locals["reasoning"]
                original = reasoning.get("memories", {}).get(mid)
                if original and original.get("traces") is memory.get("traces"):
                    state, operand = reasoning, original
        terms, atoms = state.get("terms", {}), state.get("atoms", {})
        row = _record_detail(mid, operand, atoms=atoms)
        finite = type(result) in (int, float) and isfinite(result)
        detail = _operation("accessibility", phase, 1, (row,),
                            concepts=_concepts(_memory_refs(operand, atoms), terms),
                            result_count=int(finite))
        if finite:
            detail["score"] = round(result, 6)
        detail["atoms"] = _atom_details((*operand.get("body", ()), operand.get("head")), atoms, terms)
        return detail
    if name == "retrieve":
        memories = result if type(result) is dict else {}
        count = len(state.get("memories", {}))
        conclusions = [_proof_detail(memory.get("head"), (mid,), memories, status="retrieved")
                       for mid, memory in islice(memories.items(), _DETAIL_LIMIT)]
        total = len(memories)
    elif name == "prove":
        memories = values.get("memories", {})
        count = len(memories) + len(values.get("disputed", ()))
        proofs, conflicts = result if type(result) is tuple else ({}, ())
        conclusions = [_proof_detail(head, sorted(proof), memories, atom=atoms.get(head))
                       for head, proof in islice(proofs.items(), _DETAIL_LIMIT)]
        all_heads = values.get("all_heads", {})
        disputed = values.get("disputed")
        for atom in islice(sorted(conflicts), _DETAIL_LIMIT):
            evidence = set(all_heads.get("+" + atom, ())) | set(all_heads.get("-" + atom, ()))
            if isinstance(disputed, dict):
                evidence.update(disputed.get(atom, ()))
            conclusions.append(_conclusion(atom, sorted(evidence), status="conflict", conflicts=(atom,)))
        total = len(proofs) + len(conflicts)
    elif name == "think":
        memories = values.get("memories", {})
        questions = state.get("questions", {})
        count = len(memories) + len(questions) if phase == "return" else None
        candidates = result if type(result) is dict else {}
        conclusions = [
            _conclusion(head, proposal.get("proof", ()), quote=proposal.get("quote"),
                        sources=proposal.get("sources", ()),
                        status="revision" if proposal.get("revision") else "inferred" if proposal.get("inferred") else "supported")
            for head, proposal in islice(candidates.items(), _DETAIL_LIMIT)
        ]
        assessments = values.get("assessments", {})
        for head, status in islice(assessments.items(), _DETAIL_LIMIT):
            verified_head = ("-" if head.startswith("+") else "+") + head[1:] if status == "contradicted" else head
            proof = values.get("proofs", {}).get(verified_head, ())
            question = questions.get(head, {})
            conclusions.append(_conclusion(head, sorted(proof), quote=question.get("quote"),
                                           sources=(question.get("source"),), status=status))
        total = len(candidates) + len(assessments)
    else:
        proposal = values.get("proposal", {})
        proof = proposal.get("proof", ())
        memories = {mid: state["memories"][mid] for mid in proof if mid in state.get("memories", {})}
        count = int(bool(proposal))
        conclusions = [_conclusion(proposal.get("head"), proof, quote=proposal.get("quote"),
                                   sources=proposal.get("sources", ()), status="published")] if result else []
        total = len(conclusions)
    selected = dict.fromkeys(ref for conclusion in conclusions[:_DETAIL_LIMIT] for ref in conclusion["evidence_ids"])
    selected.update(dict.fromkeys(islice(memories, _DETAIL_LIMIT)))
    relevant = [(mid, memories[mid]) for mid in selected if mid in memories][:_DETAIL_LIMIT]
    refs = (ref for _, memory in relevant for ref in _memory_refs(memory, atoms))
    question_refs = (ref for question in islice(questions.values(), _DETAIL_LIMIT) for ref in _atom_refs(question))
    kind = {"retrieve": "retrieval", "prove": "proof", "think": "inference", "publish": "publication"}[name]
    detail = _operation(kind, phase, count, (_record_detail(mid, memory, atoms=atoms) for mid, memory in relevant),
                        conclusions, _concepts((*islice(question_refs, 24), *islice(refs, 48)), terms), total)
    atom_ids = [row.get("id") for row in conclusions[:_DETAIL_LIMIT]]
    atom_ids.extend(atom for _, memory in relevant for atom in (*memory.get("body", ()), memory.get("head")))
    detail["atoms"] = _atom_details(atom_ids, atoms, terms, questions)
    return detail


_PRIVATE_OPERATIONS = {
    "work_on_readings": "study", "compare_readings": "comparison", "revisit_question": "inquiry_review",
    "investigate": "study", "compose": "study", "perspective": "comparison",
    "review_recalled_premise": "conditional_review", "select": "recall", "_recall": "recall",
    "recall_excerpt": "recall", "solve_game": "study",
}


def _study_detail(value):
    if type(value) is str:
        return _detail_text(value)
    if type(value) in (bool, int) or type(value) is float and isfinite(value):
        return value
    if type(value) in (list, tuple):
        return [clean for item in value[:_DETAIL_LIMIT] if (clean := _study_detail(item)) is not None]
    return None


def _study_trace(kind, trace, result):
    operands = trace["inputs"]
    outcome = trace["result"]
    evidence, concepts = [], []
    for item in operands[:_DETAIL_LIMIT]:
        row = {"source_ids": _detail_ids((item.get("source_id"),))}
        for key in ("kind", "quote", "term", "title", "url"):
            if value := _detail_text(item.get(key)):
                row[key] = value
        if value := _detail_id(item.get("id")):
            row["id"] = value
        if refs := _detail_ids(item.get("source_refs", ())):
            row["source_refs"] = refs
        if term := row.get("term"):
            concept = {"label": term}
            if "id" in row:
                concept["id"] = row["id"]
            if concept not in concepts:
                concepts.append(concept)
        evidence.append(row)
    for term in outcome.get("rule_terms", ())[:_DETAIL_LIMIT]:
        if label := _detail_text(term):
            concept = {"label": label}
            if concept not in concepts:
                concepts.append(concept)
    status = _detail_id(outcome.get("status")) or "recorded"
    conclusions = []
    conclusion = result.get("conclusion") or outcome.get("answer")
    if conclusion is not None:
        conclusions.append(_conclusion(result.get("rule"), result.get("evidence", ()), quote=conclusion,
                                       sources=result.get("sources", ()), status=status,
                                       missing=outcome.get("missing_atoms", ()), conflicts=outcome.get("conflicted_atoms", ())))
    complete = status not in ("no_recall", "no_related_clue", "computation_limit")
    detail = _operation(kind, "return", len(operands), evidence, conclusions, concepts, int(complete))
    detail["outcome"] = status
    detail["details"] = {key: clean for key, value in islice(outcome.items(), 24)
                         if key != "status" and (clean := _study_detail(value)) is not None}
    return detail


def _private_operation(module, name, phase, values, result):
    kind = _PRIVATE_OPERATIONS[name]
    if phase == "call":
        return _operation(kind, phase, None)
    if type(result) is dict and type(result.get("operation_trace")) is dict:
        return _study_trace(kind, result["operation_trace"], result)
    if module == "psyche.quiet_memory":
        if name == "select":
            active, event = result if type(result) is tuple else ((), None)
            evidence = [_record_detail(mid, values["items"][mid], kind="recall_candidate")
                        for mid in active[:_DETAIL_LIMIT]]
            conclusions = [_conclusion(event.get("id"), (event.get("id"),), quote=event.get("quote"),
                                       sources=event.get("sources", ()), status="recalled")] if event else []
            return _operation(kind, phase, len(values["items"]), evidence, conclusions)
        if name == "perspective":
            items = values.get("items", {})
            relevant = [(mid, items[mid]) for mid in (values.get("first"), values.get("second")) if mid in items]
            evidence = [_record_detail(mid, item, kind="comparison_operand") for mid, item in relevant]
            return _operation(kind, phase, len(evidence), evidence)
        event = values["event"]
        return _operation(kind, phase, 1, (_record_detail(event.get("id"), event, kind="recalled_memory"),))
    if name == "_recall":
        best = values.get("best")
        if type(result) is dict and best:
            _, source, _, refs = best
            evidence = ({"kind": "recalled_memory", "source_ids": _detail_ids((source,))},)
            concepts = _concepts(refs, {})
            conclusions = [_conclusion(None, sources=result.get("refs", ()), quote=result.get("text"), status="recalled")]
            return _operation(kind, phase, 1, evidence, conclusions, concepts)
        return _operation(kind, phase, None)
    if name == "recall_excerpt":
        evidence = ({"kind": "recall_prompt", "source_ids": _detail_ids((values.get("source"),)),
                     "quote": _detail_text(values["left"] + "〔空〕" + values["right"])},)
        conclusions = [_conclusion(None, quote=result, status="recalled")] if result is not None else []
        return _operation(kind, phase, 1, evidence, conclusions)
    if name == "solve_game":
        moves = values.get("moves", ())
        detail = _operation(kind, phase, len(moves), result_count=int(bool(result)))
        detail["details"] = {"moves": _study_detail(moves)}
        if type(result) is dict:
            detail["details"].update(period_length=len(result["period"]), prefix_length=len(result["prefix"]))
        return detail
    count = len(values.get("reading", ())) if name == "compare_readings" else None
    if name == "compare_readings" and count < 2:
        count = 0
    return _operation(kind, phase, count)


def _event_operation(module, name, phase, frame, values, result):
    try:
        if (module == "psyche.grounded_reasoning" and name in ("retrieve", "prove", "think", "strength")
                or (module, name) == ("psyche.kernel_reasoning_cycle", "publish")):
            return _grounded_operation(name, phase, frame, values, result)
        if module in ("psyche.private_study", "psyche.quiet_memory", "psyche.waiting_attention") and name in _PRIVATE_OPERATIONS:
            detail = _private_operation(module, name, phase, values, result)
            if name == "review_recalled_premise" and type(result) is dict:
                reasoning = values.get("reasoning", {})
                rule = reasoning.get("memories", {}).get(result.get("rule"), {})
                detail["atoms"] = _atom_details((*rule.get("body", ()), rule.get("head")),
                                                reasoning.get("atoms", {}), reasoning.get("terms", {}))
            return detail
        if phase == "return":
            return semantic_operation(module, frame.f_code.co_qualname, values, result, _detail_text, _detail_id)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, ArithmeticError):
        # A diagnostic projection must leave the native call and its base trace intact.
        return None
    return None


class _Observation:
    def __init__(self, monitor, source_id, material, idle):
        self.monitor = monitor
        self.source_id = source_id
        self.material = material
        self.pending = deque(maxlen=monitor.capacity)
        self.active = not idle
        self.frames = {}

    def commit(self):
        """Expose pending work when the worker confirms meaningful progress."""
        if not self.active:
            self.active = True
            if self.pending:
                self.monitor._record(self.pending)
                self.pending.clear()

    def scope(self, frame, module, name, values):
        parent = frame.f_back
        while parent is not None and parent not in self.frames:
            parent = parent.f_back
        _, source, material = self.frames[parent] if parent else (None, self.source_id, self.material)
        if (module, name) == ("psyche.information_intake", "read_information"):
            return _source_id(values.get("source_id")), _safe_material(values.get("text"))
        if (module, name) == ("psyche.grounded_reasoning", "incorporate"):
            return _source_id(values.get("source")), _safe_material(values.get("material"))
        if module == "psyche.kernel_native_dialogue":
            if name == "step":
                return "自主活动" if not self.active else "会话调度", ""
            turn = values.get("turn")
            if name == "_integrate" and type(turn) is sqlite3.Row:
                return _source_id(turn["source_id"]), _safe_material(turn["text"])
            if name == "_express" and type(values.get("need")) is dict:
                actual = _source_id(values["need"].get("source_id"))
                known_material = self.material if actual == self.source_id else ""
                return actual, known_material
        need = values.get("need")
        if type(need) is dict and need.get("source_id") and source in ("会话调度", "自主活动"):
            actual = _source_id(need["source_id"])
            return actual, self.material if actual == self.source_id else ""
        return source, material

    def event(self, frame, phase, result):
        if phase not in ("call", "return"):
            return
        module = frame.f_globals.get("__name__")
        name = frame.f_code.co_name
        label = _function_label(module, name)
        if not label:
            return
        started = time.perf_counter()
        frame_locals = frame.f_locals
        if phase == "call":
            source, material = self.scope(frame, module, name, frame_locals)
            self.frames[frame] = (started, source, material)
        else:
            scope = self.frames.pop(frame, None)
            if scope is None:
                return
            begin, source, material = scope
        terms = []
        if phase == "return":
            terms.extend(_evidence_terms(result, material))
        for key in ("need", "proposal", "claim", "entity", "unit", "frame", "packet", "graph"):
            terms.extend(_evidence_terms(frame_locals.get(key), material))
        event = {
            "source_id": source,
            "function": f"{module}.{frame.f_code.co_qualname}",
            "label": label, "terms": list(dict.fromkeys(terms))[:12], "phase": phase,
            "timestamp": time.time(),
        }
        if phase == "return":
            event["elapsed_ms"] = round((started - begin) * 1000, 3)
        if operation := _event_operation(module, name, phase, frame, frame_locals, result):
            event["operation"] = operation
        if self.active:
            self.monitor._record((event,))
        else:
            self.pending.append(event)
            if phase == "return" and (module, name) in _ACTIVE_RETURNS and type(result) in (
                dict, str, list, tuple, bool,
            ) and result:
                self.commit()


class KernelFunctionMonitor:
    """Expose live trace events and keep a bounded SQLite history between starts."""

    def __init__(self, path, *, capacity=2400):
        if type(capacity) is not int or capacity < 1:
            raise ValueError("capacity must be a positive integer")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.capacity = capacity
        self._lock = threading.RLock()
        self._persisted = threading.Condition(self._lock)
        self._wake = threading.Event()
        self._local = threading.local()
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS function_events (seq INTEGER PRIMARY KEY, event TEXT NOT NULL)")
            rows = db.execute("SELECT event FROM function_events ORDER BY seq DESC LIMIT ?", (capacity,)).fetchall()
        self._events = deque((json.loads(row[0]) for row in reversed(rows)), maxlen=capacity)
        self._seq = self._saved = self._events[-1]["seq"] if self._events else 0
        self._storage_error = False
        self._closing = False
        self._writer = threading.Thread(target=self._write, name="kernel-trace-writer", daemon=True)
        self._writer.start()

    @contextmanager
    def _db(self):
        connection = sqlite3.connect(self.path, timeout=4)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _record(self, events):
        with self._lock:
            if self._closing:
                return
            for event in events:
                self._seq += 1
                self._events.append({**event, "seq": self._seq})

    def _write(self):
        try:
            with self._db() as db:
                db.execute("PRAGMA synchronous=NORMAL")
                while True:
                    self._wake.wait(.10)
                    self._wake.clear()
                    with self._lock:
                        count = min(self._seq - self._saved, len(self._events))
                        pending = list(islice(reversed(self._events), count))
                        closing = self._closing
                    if pending:
                        pending.reverse()
                        last = pending[-1]["seq"]
                        try:
                            with db:
                                db.executemany("INSERT INTO function_events VALUES (?, ?)", (
                                    (e["seq"], json.dumps(e, ensure_ascii=False)) for e in pending
                                ))
                                db.execute("DELETE FROM function_events WHERE seq<=?", (last - self.capacity,))
                        except (OSError, sqlite3.Error):
                            with self._persisted:
                                self._storage_error = True
                                self._persisted.notify_all()
                        else:
                            with self._persisted:
                                self._saved = last
                                self._storage_error = False
                                self._persisted.notify_all()
                    if closing:
                        return
        except (OSError, sqlite3.Error):
            with self._persisted:
                self._storage_error = True
                self._persisted.notify_all()

    def flush(self, timeout=5):
        """Wait for the current watermark to persist from outside a traced operation."""
        with self._persisted:
            target = self._seq
            self._wake.set()
            return self._persisted.wait_for(lambda: self._saved >= target, timeout)

    def close(self, timeout=5):
        """Stop accepting trace events and attempt to persist the final batch."""
        with self._lock:
            self._closing = True
            self._wake.set()
        self._writer.join(timeout)
        with self._lock:
            return not self._writer.is_alive() and self._saved >= self._seq

    @contextmanager
    def observe(self, source_id, material="", *, idle=False):
        """Trace this worker thread until the context exits, including on failure."""
        current = getattr(self._local, "current", None)
        if current is not None:
            yield current
            return
        observer = _Observation(self, _source_id(source_id), _safe_material(material), idle)
        previous = sys.getprofile()
        if previous is not None and not callable(previous):
            yield observer
            return

        def profile(frame, phase, result):
            if previous is not None:
                previous(frame, phase, result)
            observer.event(frame, phase, result)

        self._local.current = observer
        sys.setprofile(profile)
        try:
            yield observer
        finally:
            sys.setprofile(previous)
            self._local.current = None

    def read(self, after=0, limit=150):
        """Return oldest-first events strictly after a cursor and the retained range."""
        if type(after) is not int or after < 0 or type(limit) is not int or limit < 1:
            raise ValueError("invalid trace cursor or limit")
        limit = min(limit, self.capacity)
        with self._lock:
            oldest = self._events[0]["seq"] if self._events else self._seq + 1
            rows = [e for e in self._events if e["seq"] > after][:limit]
            return _page(rows, after, oldest, self._seq, storage_error=self._storage_error)


def _page(rows, after, oldest, latest, *, storage_error=False):
    cursor = rows[-1]["seq"] if rows else min(after, latest)
    return {
        "events": [deepcopy(e) for e in rows],
        "cursor": cursor, "oldest": oldest, "latest": latest,
        "truncated": bool(latest and after + 1 < oldest),
        "has_more": cursor < latest, "storage_error": storage_error,
    }


class KernelFunctionMonitorReader:
    """Read the worker's current SQLite cursor and window from another process."""

    def __init__(self, path):
        self.path = Path(path).resolve()

    def read(self, after=0, limit=150):
        if type(after) is not int or after < 0 or type(limit) is not int or limit < 1:
            raise ValueError("invalid trace cursor or limit")
        if not self.path.is_file():
            return _page([], after, 1, 0)
        try:
            connection = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=1)
            try:
                connection.execute("BEGIN")
                oldest, latest = connection.execute("SELECT MIN(seq), MAX(seq) FROM function_events").fetchone()
                if latest is None:
                    return _page([], after, 1, 0)
                rows = connection.execute(
                    "SELECT event FROM function_events WHERE seq>? ORDER BY seq LIMIT ?",
                    (min(after, latest), min(limit, 2400)),
                ).fetchall()
                return _page([json.loads(row[0]) for row in rows], after, oldest, latest)
            finally:
                connection.close()
        except (OSError, sqlite3.Error, ValueError):
            return _page([], after, 1, 0, storage_error=True)
