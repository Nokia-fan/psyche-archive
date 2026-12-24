"""Graded, source-bounded retrieval for ``grounded_reasoning`` snapshots.

Lexical candidates are only recall cues. The returned quote and source IDs are
the evidence; an association does not establish that an inferred fact is true.
"""
from __future__ import annotations

import re
import time
from collections import defaultdict
from collections.abc import Mapping
from psyche.grounded_reasoning import strength as exposure_strength


def _cues(query: str) -> list[str]:
    """Extract phrase and bounded CJK n-gram cues, without a phrase dictionary."""
    result = []
    for token in re.findall(r"[\u3400-\u9fff]+|[a-zA-Z0-9_'-]+", query.casefold()):
        if token and not re.fullmatch(r"[\u3400-\u9fff]+", token) and token not in result:
            # Keep complete alphabetic/numeric query tokens, including long ones.
            result.append(token)
        elif 1 <= len(token) <= 6 and token not in result:
            result.append(token)
        if re.fullmatch(r"[\u3400-\u9fff]+", token):
            # Attribute morphology (e.g. 蓝色 -> 蓝) is a weak candidate.
            for i, char in enumerate(token):
                if char == "色" and i and token[i-1] not in result:
                    result.append(token[i-1])
            # Long unspaced Chinese questions still expose short entity labels.
            if len(token) >= 3:
                for n in (3, 2):
                    for i in range(len(token)-n+1):
                        gram = token[i:i+n]
                        if gram not in result:
                            result.append(gram)
                        if gram.endswith("色") and len(gram) > 1 and gram[:-1] not in result:
                            result.append(gram[:-1])
    return result


def _match(label: str, cue: str) -> float:
    if cue and cue in label:
        # Substrings and morphology are always candidates; only a whole term
        # label match may be treated as an exact structured anchor.
        if cue == label:
            return .95
        return min(.52, .18 + .055 * len(cue))
    return 0.


def _source_owners(social_state) -> dict[str, set[str]]:
    owners = defaultdict(set)
    if not isinstance(social_state, Mapping):
        return owners
    for assertion in social_state.get("assertions", ()):
        if (assertion.get("status", "active") == "active"
                and assertion.get("mode") == "reported"
                and assertion.get("source_id") and assertion.get("attribution")):
            owners[str(assertion["source_id"])].add(str(assertion["attribution"]))
    return owners


def associative_recall(reasoning_state, social_state=None, query="", now=None,
                       world=None, speaker=None, limit=10):
    """Retrieve grounded memories with term, source, scope and activation paths.

    ``reasoning_state`` is the state created by ``grounded_reasoning.initial``.
    ``social_state`` is the current kernel social state, used only to enforce
    source ownership for a requested speaker. Results are read-only.
    """
    if (not isinstance(reasoning_state, Mapping) or not query or limit <= 0
            or not isinstance(reasoning_state.get("terms"), Mapping)
            or not isinstance(reasoning_state.get("memories"), Mapping)):
        return []
    terms = reasoning_state["terms"]
    surface = str(query).casefold()
    cues = _cues(surface)
    if not cues:
        return []
    now = float(now) if isinstance(now, (int, float)) else time.time()
    owners = _source_owners(social_state)

    # Apply attribution scope before building any traversable edge or citation.
    memories = {}
    for mid, memory in reasoning_state["memories"].items():
        if not isinstance(memory, Mapping) or not memory.get("sources"):
            continue
        if speaker is None:
            memories[mid] = memory
            continue
        allowed_sources = [str(s) for s in memory.get("sources", ())
                           if str(speaker) in owners.get(str(s), set())]
        if not allowed_sources:
            continue
        quote_source = memory.get("quote_source")
        if quote_source is not None and str(quote_source) not in allowed_sources:
            continue
        # Keep only source IDs owned by this speaker on results and paths.
        memories[mid] = {**memory, "sources": allowed_sources}
    memories_by_head = {}
    memories_by_term = defaultdict(list)
    for mid, memory in memories.items():
        if (memory.get("head") and not memory.get("body")
                and memory["head"][1:] not in reasoning_state.get("disputed", {})):
            memories_by_head.setdefault(memory["head"], (mid, memory))
        for ref in set(memory.get("cues", ())):
            memories_by_term[ref].append((mid, memory))

    # Term activation is grounded in an actual registered label and world.
    activation = {}
    matches_by_term = {}
    for term_id, term in terms.items():
        if not isinstance(term, Mapping) or term.get("unresolved"):
            continue
        if world is not None and term.get("world") != world:
            continue
        label = str(term.get("label", "")).casefold()
        if len(label) > 1 and re.search(r'[\u3400-\u9fff]', label) and label in surface:
            cue, strength = label, .95
        else:
            cue, strength = max(((cue, _match(label, cue)) for cue in cues),
                                key=lambda pair: pair[1], default=("", 0.))
        if strength:
            activation[term_id] = strength
            matches_by_term[term_id] = {"term_id": term_id, "label": term.get("label", ""),
                "kind": term.get("kind"), "cue": cue, "strength": round(strength, 3),
                "match": "structured_term" if cue.casefold() == str(term.get("label", "")).casefold() else "lexical_candidate"}

    # Propagate through co-arguments in sourced grounded atoms, including
    # memories whose cue term differs from the query term.
    neighbors = defaultdict(list)
    atoms = reasoning_state.get("atoms", {})
    for atom_id, atom in atoms.items():
        if not isinstance(atom, Mapping) or (world is not None and atom.get("world") != world):
            continue
        role_refs = [ref for ref in atom.get("roles", {}).values()
                     if isinstance(ref, str) and ref in terms and not terms[ref].get("unresolved")
                     and terms[ref].get("world") == atom.get("world")]
        evidence_pair = memories_by_head.get(atom_id)
        evidence = evidence_pair[1] if evidence_pair else None
        if evidence is None or (world is not None and evidence.get("world") != world):
            continue
        for start in role_refs:
            for end in role_refs:
                if start != end:
                    neighbors[start].append((end, .68, list(dict.fromkeys(evidence["sources"])), atom_id))
    paths = {ref: [{"kind": "term_match", "term_kind": match["kind"], "term_id": ref,
                    "label": match["label"], "cue": match["cue"], "match": match["match"]}]
             for ref, match in matches_by_term.items()}
    frontier = [(ref, value, 0) for ref, value in activation.items()]
    cursor = 0
    while cursor < len(frontier):
        ref, value, depth = frontier[cursor]
        cursor += 1
        if depth >= 3:
            continue
        for target, weight, sources, atom_id in neighbors.get(ref, ()):
            propagated = value * weight
            if propagated <= activation.get(target, 0) or propagated < .12:
                continue
            activation[target] = propagated
            paths[target] = paths[ref] + [{"kind": "grounded_relation", "from_term_id": ref,
                "to_term_id": target, "atom_id": atom_id, "source_refs": sources,
                "weight": weight}]
            frontier.append((target, propagated, depth+1))

    ranked = []
    candidate_ids = {mid for ref in activation for mid, _ in memories_by_term.get(ref, ())}
    for memory_id in candidate_ids:
        memory = memories[memory_id]
        if not isinstance(memory, Mapping) or not memory.get("sources") or not memory.get("traces"):
            continue
        memory_world = memory.get("world")
        if world is not None and memory_world != world:
            continue
        head = memory.get("head", "")
        disputed_key = head[1:] if isinstance(head, str) and head[:1] in "+-" else head
        if disputed_key in reasoning_state.get("disputed", {}):
            continue
        refs = [ref for ref in memory.get("cues", ()) if ref in activation
                and terms.get(ref, {}).get("world") == memory_world]
        if not refs:
            continue
        sources = list(dict.fromkeys(str(s) for s in memory["sources"]))
        matched = [matches_by_term.get(ref, {"term_id": ref, "label": terms[ref].get("label", ""),
                    "kind": terms[ref].get("kind"), "cue": "", "strength": round(activation[ref], 3),
                    "match": "propagated_candidate"}) for ref in refs]
        lexical = max(activation[ref] for ref in refs)
        access = exposure_strength(memory, now)
        # Keep an old distinctive cue reachable. Repeated real exposures can
        # outweigh a more recent encounter even when both labels match exactly.
        score = lexical * (.4 + .6 * access / (1. + access))
        # Other memories sharing an activated term are surfaced as source-backed
        # cross-experience paths, not collapsed into a single fact.
        shared_by_id = {}
        for ref in refs:
            for other_id, other in memories_by_term.get(ref, ()):
                if other_id == memory_id or other.get("world") != memory_world:
                    continue
                item = shared_by_id.setdefault(other_id, {"memory_id": other_id,
                    "term_ids": [], "source_refs": list(dict.fromkeys(other.get("sources", ())))})
                if ref not in item["term_ids"]:
                    item["term_ids"].append(ref)
        shared = list(shared_by_id.values())
        ranked.append((score, str(memory_id), memory, matched, shared))

    ranked.sort(key=lambda row: (-row[0], row[1]))
    output = []
    for score, memory_id, memory, matched, shared in ranked[:int(limit)]:
        sources = list(dict.fromkeys(str(s) for s in memory.get("sources", ())))
        quote_source = memory.get("quote_source")
        source_id = quote_source if quote_source in sources else (sources[0] if len(sources) == 1 else None)
        strongest = max(matched, key=lambda item: activation[item["term_id"]])
        path = paths[strongest["term_id"]]
        output.append({"memory_id": memory_id, "source_id": source_id,
            "source_refs": sources, "quote": memory.get("quote", ""),
            "score": round(score, 4), "path": path, "matched_cues": matched,
            "shared_term_memories": shared[:8],
            "epistemic_status": "source_grounded_association_not_verified_fact"})
    return output
