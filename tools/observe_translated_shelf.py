"""Observe a continuing phi personality on a closed translated reading shelf."""

import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import time
from urllib.parse import urldefrag, urlsplit
from unittest.mock import patch

from psyche.information_intake import compile_graph
from psyche.kernel_social import digest
from psyche.object_preference import appraise
from tools.blackbox_cognition import ROOT, Subject
from tools.observe_native_hour import write


CARD_PATH = ROOT / "psyche/psyche_state.json"
COMPILATION = ROOT / "runtime_data/meaning-continuity-real-20261115/response-3.json"
SCOPE = "人类世界"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def material(card):
    return "\n".join(unit["text"] for unit in card["units"])


def fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()


def article_object(card):
    # Cards can contain different excerpts from the same article. An explicit
    # catalog identity also supports independently grounded mirror editions.
    return card.get("article_id") or "article:" + urldefrag(card["url"])[0]


def initialize(subject):
    kernel = subject.k
    stored = load_json(COMPILATION)
    proposal = json.loads(stored["choices"][0]["message"]["content"])
    persona = kernel.social.persona()
    source = "persona_" + digest(persona)
    persona_text = json.dumps(persona, ensure_ascii=False)
    if any(rel.get("source") == "personality_card" and rel["quote"] not in persona_text
           for rel in proposal["relations"]):
        raise ValueError("The existing persona card no longer grounds the cached compilation")
    kernel.adopt(subject.session, source, persona_text, proposal,
                 "meaning-continuity-real:3", configured_card=True)
    relations = kernel.state(subject.session)["relations"]
    if not any(r["predicate"] == "interested_in" for r in relations):
        raise ValueError("The existing persona compilation did not restore an interest")
    kernel.reasoning.enable(subject.session)
    return relations


def expose(subject, cards):
    workspace = Path(subject.orch.tools.workspace_root) / "translated-shelf"
    workspace.mkdir()
    resources = {}
    for card in cards:
        body = material(card)
        if not body.strip() or len(body) > 8000:
            raise ValueError(f"Card {card['id']} is empty or exceeds the file sensor's limit")
        path = workspace / (fingerprint(card["id"]) + ".txt")
        path.write_text(body, encoding="utf-8")
        resource = subject.k.continuity.encounter(
            subject.session, kind="file", location=str(path), topic_names=[SCOPE, card["topic"]],
            source_id="shelf-catalog:" + card["id"], label=card["title"],
            family=urlsplit(card["url"]).hostname, preference_object=article_object(card),
        )
        resources[resource] = card
    return resources


def anchored_packet(card):
    """Transcode only furnished positive triples whose words occur verbatim."""
    body = material(card)
    nodes, units, offset = [], [], 0
    for index, unit in enumerate(card["units"]):
        quote = unit["text"]
        fields = ("subject", "predicate", "object")
        usable = all(isinstance(unit.get(field), str) and unit[field].strip() and unit[field] in quote
                     for field in fields)
        roles = {}
        for field, role in (("subject", "agent"), ("predicate", None), ("object", "target")):
            if not usable:
                break
            term = unit[field]
            position = offset + quote.index(term)
            occurrences = sum(body.startswith(term, at) for at in range(position))
            token = f"{field}{index}"
            nodes.append({"id": token, "quote": term, "kind": "concept",
                          "occurrence": occurrences})
            if role:
                roles[role] = token
        units.append({"id": f"unit{index}", "act": "tell", "form": "relation" if usable else "unknown",
                      "predicate": f"predicate{index}" if usable else None, "mode": "plain",
                      "polarity": "positive" if usable else "open", "quote": quote,
                      "occurrence": sum(body.startswith(quote, at) for at in range(offset)),
                      "roles": roles, "links": {}})
        offset += len(quote) + 1
    return {"nodes": nodes, "units": units}


class ShelfIntake:
    """Offer structured translation only to the native inbox after a read receipt."""

    def __init__(self, subject, resources):
        self.subject = subject
        self.resources = resources
        self.receipts = {}
        self.compilations = {}

    def offer_receipt(self, result):
        card = self.resources.get(result.get("resource"))
        if result.get("action") != "inquiry_contact" or not result.get("success") or not card:
            return None
        receipt = result["receipt_id"]
        with self.subject.k.db._get_connection() as db:
            row = db.execute("SELECT result_json FROM actions WHERE action_id=?", (receipt,)).fetchone()
        read = json.loads(row[0])["result"]
        body = read.get("content")
        if read.get("truncated") or body != material(card):
            raise RuntimeError(f"Reading receipt {receipt} differs from translated card")
        self.receipts[receipt] = card
        self.subject.k.reasoning.admit(self.subject.session, receipt, body, "contact_observation",
                                       None, card["topic"])
        return {"card_id": card["id"], "receipt_id": receipt, "content_sha256": fingerprint(body),
                "body": body, "source_url": card["url"]}

    def read(self, symbolizer, session, source, body, origin, speaker, world, *, catalog, feedback):
        card = self.receipts.get(source)
        if not card or body != material(card) or origin != "contact_observation" or world != card["topic"]:
            raise RuntimeError("Unexpected offline reasoning input")
        packet = deepcopy(card["packet"]) if "packet" in card else anchored_packet(card)
        for node in packet["nodes"]:
            if "ref" in node or "identity" in node:
                continue
            matches = [key for key, value in catalog.items()
                       if value["kind"] == node["kind"] and value["label"] == node["quote"]]
            if len(matches) == 1:
                node["ref"] = matches[0]
            elif matches and node["kind"] == "concept":
                node["identity"] = "unresolved"
        graph = compile_graph(body, packet, origin=origin, catalog=catalog)
        self.compilations[source] = {"card_id": card["id"], "mode": "provided_packet" if "packet" in card
                                     else "verbatim_positive_triples", "world": world, "packet": packet,
                                     "graph": graph}
        return {"status": "recorded", "graph": graph}


def snapshot(subject):
    kernel, session = subject.k, subject.session
    state = kernel.state(session)
    entities = state["entities"]
    reasoning = kernel.reasoning.state(session)
    with kernel.db._get_connection() as db:
        counts = {t: db.execute("SELECT COUNT(*) FROM " + t).fetchone()[0]
                  for t in ("actions", "messages", "model_calls", "kernel_inputs")}
        inbox = [dict(row) for row in db.execute(
            "SELECT source,world,status,error FROM reasoning_inbox WHERE session=? ORDER BY rowid", (session,))]
    return {"kernel_version": state.get("version"), "counts": counts, "inbox": inbox,
            "inquiries": [{**n, "topic_label": entities.get(n["topic"], {}).get("name")}
                          for n in state["needs"] if n.get("mode") == "inquiry"],
            "memories": reasoning["memories"], "terms": reasoning["terms"],
            "logical_queries": reasoning["inquiries"], "expressions": reasoning["expressions"],
            "object_preferences": {object_id: appraise(state, object_id)
                                   for object_id in sorted({e["preference_object"] for e in entities.values()
                                                            if e.get("preference_object")})},
            "internal_feeling": kernel.relational_affect.internal_feeling(session, time.time())}


def run(shelf, output, seconds):
    cards = load_json(shelf)["cards"]
    if not cards or len({c["id"] for c in cards}) != len(cards):
        raise ValueError("Expected unique, nonempty shelf card identifiers")
    output.mkdir(parents=True, exist_ok=False)
    persona_card = load_json(CARD_PATH)["personality"]
    isolated = output / "instance"
    guard_hits = Counter()

    def block(name):
        def blocked(*args, **kwargs):
            guard_hits[name] += 1
            raise RuntimeError(f"Offline observation blocked {name}")
        return blocked

    with (patch("socket.socket.connect", side_effect=block("socket.connect")),
          patch("socket.socket.connect_ex", side_effect=block("socket.connect_ex")),
          patch("socket.getaddrinfo", side_effect=block("socket.getaddrinfo")),
          patch("urllib.request.urlopen", side_effect=block("urllib.urlopen")),
          patch("psyche.ego_agent.EgoAgent._try_model", side_effect=block("language_model"))):
        subject = Subject(isolated, card=persona_card)
        try:
            result = observe(subject, cards, shelf, output, seconds)
        finally:
            subject.close()
        restarted = Subject(isolated, card=persona_card)
        try:
            reopened = snapshot(restarted)
            result["restart"] = {
                "state_loaded": {key: reopened[key] == result["end"][key] for key in (
                    "kernel_version", "counts", "inbox", "inquiries", "memories", "terms",
                    "logical_queries", "expressions", "object_preferences")},
                "session": restarted.session,
                "internal_feeling": reopened["internal_feeling"],
            }
        finally:
            restarted.close()
    result["blocked_calls"] = dict(guard_hits)
    write(output / "report.json", result)
    if guard_hits or not all(result["restart"]["state_loaded"].values()):
        raise RuntimeError("Offline boundary or restart verification failed")


def observe(subject, cards, shelf, output, seconds):
    subject.orch.tools.config.allow_web = False
    subject.orch.tools.config.allow_filesystem = True
    relations = initialize(subject)
    resources = expose(subject, cards)
    intake = ShelfIntake(subject, resources)
    worker = subject.orch.deliberation_worker
    original_turn = worker.run_single_turn
    original_choose = subject.k.continuity.choose
    start = baseline = cursor = None
    outcomes = Counter()
    opened = {}
    current_candidates = {}
    eligibility = Counter()

    def choose(state, need):
        result = original_choose(state, need)
        topic = state["entities"][need["topic"]]["name"]
        item = {"need_id": need["id"], "topic": topic, "question": need["question"], **result}
        signature = json.dumps(item, ensure_ascii=False, sort_keys=True)
        current_candidates[signature] = item
        for candidate in result.get("candidates", []):
            resource = candidate["resource"]
            if resource in resources:
                eligibility[resources[resource]["id"]] += 1
        return result

    def observed_turn():
        nonlocal cursor
        if time.monotonic() >= start + seconds:
            return {"handled": False, "reason": "observation_window_closed"}
        begin = time.monotonic()
        current_candidates.clear()
        step = original_turn()
        reading = intake.offer_receipt(step)
        if reading:
            opened[reading["card_id"]] = reading
        with subject.k.db._get_connection() as db:
            transitions = [dict(row) for row in db.execute(
                "SELECT rowid,session_id,kind,detail_json FROM kernel_transitions WHERE rowid>? ORDER BY rowid",
                (cursor,))]
        for row in transitions:
            row["detail"] = json.loads(row.pop("detail_json"))
            cursor = row["rowid"]
        outcomes[step.get("action") or step.get("reason", "unspecified")] += 1
        item = {"at": now(), "elapsed": round(time.monotonic() - start, 4),
                "turn_seconds": round(time.monotonic() - begin, 4), "step": step,
                "inquiry_appraisals": list(current_candidates.values()), "opened": reading,
                "transitions": transitions}
        with (output / "events.jsonl").open("a", encoding="utf8") as stream:
            stream.write(json.dumps(item, ensure_ascii=False) + "\n")
        return step

    catalog = {rid: {key: card[key] for key in ("id", "batch", "topic", "title", "source_title", "url")}
               for rid, card in resources.items()}
    write(output / "setup.json", {
        "shelf": str(shelf), "compiled_persona_source": str(COMPILATION), "persona_card": str(CARD_PATH),
        "persona_relations": relations, "session": subject.session, "catalog": catalog,
        "requested_seconds": seconds, "idle_poll_seconds": worker.poll_interval_sec,
        "resource_eligibility": "Existing inquiry plus directly tagged public human knowledge or supported association; every batch visible from start.",
        "equal_investment": "Existing inquiry choice compares (investment, resource ID).",
        "reading_signal": "A completed read, score, or repeated selection alone does not establish liking.",
    })
    baseline = snapshot(subject)
    with subject.k.db._get_connection() as db:
        cursor = db.execute("SELECT COALESCE(MAX(rowid), 0) FROM kernel_transitions").fetchone()[0]

    with (patch.object(subject.k.continuity, "choose", side_effect=choose),
          patch.object(worker, "run_single_turn", side_effect=observed_turn),
          patch("psyche.kernel_reasoning_cycle.read_information", side_effect=intake.read)):
        worker.enabled = True
        start = time.monotonic()
        worker.start()
        try:
            while time.monotonic() < start + seconds:
                time.sleep(min(5, max(0, start + seconds - time.monotonic())))
                write(output / "latest.json", {
                    "at": now(), "elapsed": time.monotonic() - start, "turns": dict(outcomes),
                    "opened_cards": list(opened), "worker_errors": worker.errors_count})
                if not worker.is_alive() or worker.errors_count:
                    raise RuntimeError(f"Deliberation worker unhealthy: {worker.last_error}")
        finally:
            worker.stop()
        if worker.thread.is_alive():
            raise RuntimeError("Deliberation worker did not stop")
    elapsed = time.monotonic() - start
    end = snapshot(subject)
    return {
        "requested_seconds": seconds, "elapsed_seconds": elapsed, "turns": dict(outcomes),
        "catalog": catalog, "eligible_counts": dict(eligibility), "opened": opened,
        "article_objects": {resource: article_object(card) for resource, card in resources.items()},
        "never_candidates": sorted({c["id"] for c in cards} - eligibility.keys()),
        "eligible_unopened": sorted(eligibility.keys() - opened.keys()),
        "structured_translation": intake.compilations, "baseline": baseline, "end": end,
        "inferences": {k: v for k, v in end["expressions"].items() if v.get("inferred")},
        "state_path": str(subject.path), "timeline": str(output / "events.jsonl"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shelf", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--seconds", type=float, required=True)
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("--seconds must be positive")
    run(args.shelf.resolve(), args.output_dir.resolve(), args.seconds)


if __name__ == "__main__":
    main()
