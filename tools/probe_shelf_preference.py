"""Offline read and counterfactual choice checks on the translated phi shelf."""

from copy import deepcopy
from pathlib import Path
import hashlib
import json
import math
import sqlite3
import tempfile
from urllib.parse import urlsplit
from unittest.mock import patch

from tools.blackbox_cognition import ROOT, Subject
from psyche.local_cognitive_kernel import key
from tools.observe_translated_shelf import CARD_PATH, initialize, load_json, material


SHELF = ROOT / "tools/data/phi_open_reading_shelf.json"
PREVIOUS = ROOT / "runtime_data/phi-open-shelf-20261125"
OUTPUT = ROOT / "docs/verification/shelf_preference_20261125.json"
TARGETS = ("geo1", "geo3")
PROBES = ("geo1", "geo2", "geo3", "nature-moon-light")
TOPIC = "投影"


def label_choice(choice, identifiers):
    selected = choice.get("selected", {})
    return {
        "operation": choice["operation"], "reason": choice.get("reason"),
        "selected": identifiers.get(selected.get("resource")),
        "receipt_id": choice.get("receipt_id"),
        "candidates": {identifiers.get(item["resource"], item["resource"]): item
                       for item in choice.get("candidates", [])},
    }


def appraise(subject, state, need, identifiers):
    continuity = subject.k.continuity
    with patch.object(continuity, "contact_choice", wraps=continuity.contact_choice) as decide:
        choice = continuity.choose(state, need)
    if decide.called and "candidates" not in choice:
        choice = {**choice, "candidates": decide.call_args.args[3]}
    return label_choice(choice, identifiers)


def previous(subject):
    setup, report = (load_json(PREVIOUS / name) for name in ("setup.json", "report.json"))
    database = PREVIOUS / "instance/db/psyche_history.db"
    conn = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        raw = conn.execute("SELECT kernel_json FROM cognitive_sessions WHERE session_id=?",
                           (setup["session"],)).fetchone()[0]
    finally:
        conn.close()
    state = json.loads(raw)
    identifiers = {key: card["id"] for key, card in setup["catalog"].items()}
    needs = [need for need in state["needs"] if need["mode"] == "inquiry"]
    assert len(needs) == 1
    need, = needs
    return {
        "session": setup["session"], "topic": state["entities"][need["topic"]]["name"],
        "state_sha256": hashlib.sha256(raw.encode()).hexdigest(),
        "integrated_readings": len(report["end"]["inbox"]),
        "history": [{"card": identifiers[c["resource"]], "family": c["family"],
                     "receipt_id": c["receipt_id"], "gain": c["gain"],
                     "novel_observations": len(c["new_observations"])} for c in need["contacts"]],
        "terminal_choice": appraise(subject, state, need, identifiers),
    }


def setup_topic(subject):
    # A test fixture narrows an actual inquiry to expose both focal sentences.
    # This state edit occurs only in the disposable instance.
    initialize(subject)
    kernel, session = subject.k, subject.session
    state = kernel.state(session)
    interest, = [r for r in state["relations"] if r["predicate"] == "interested_in"]
    topic = "object_" + key(["concept", TOPIC])
    state["entities"][topic] = {**state["entities"][interest["value"]], "id": topic, "name": TOPIC}
    interest["value"] = topic
    kernel.save(session, state, "shelf_preference_test_scope", {"topic": topic})
    kernel.continuity.reconcile(session)


def branch(root, cards, target, outcome):
    subject = Subject(root, card=load_json(CARD_PATH)["personality"])
    try:
        subject.orch.tools.config.allow_web = False
        subject.orch.tools.config.allow_filesystem = True
        setup_topic(subject)
        kernel, session = subject.k, subject.session
        workspace = Path(subject.orch.tools.workspace_root)
        identifiers = {}

        def offer(name, body, family=None, template=None):
            card = cards[template or name]
            path = workspace / (name + ".txt")
            if body is not None:
                path.write_text(body, encoding="utf-8")
            resource = kernel.continuity.encounter(
                session, kind="file", location=str(path), topic_names=[TOPIC],
                source_id="shelf-probe:" + name, label=card["title"],
                family=family or urlsplit(card["url"]).hostname)
            identifiers[resource] = name
            return resource

        def read_expected(resource):
            for _ in range(12):
                result = kernel.advance(session)
                if result.get("action") == "inquiry_contact":
                    assert result["resource"] == resource, result
                    return result
            state = kernel.state(session)
            raise RuntimeError(f"No local contact: {result}; needs={state['needs']}; relations={state['relations']}")

        card = cards[target]
        body = material(card)
        # Match the setup and authored bodies. Neutral uses the first verbatim
        # focused sentence as known context so half of two focal units are novel.
        focused = [unit["text"] for unit in card["units"] if TOPIC in unit["text"]]
        assert len(focused) == 2, focused
        seed_body = focused[0] if outcome == "neutral" else TOPIC + "是这次阅读先前的检索词。"
        context = read_expected(offer("_context", seed_body, "same-context-fixture", template=target))
        resource = offer(target, None if outcome == "low" else body)
        experienced = read_expected(resource)
        for name in PROBES:
            if name != target:
                offer(name, material(cards[name]))
        state = kernel.state(session)
        need, = [need for need in state["needs"] if need["mode"] == "inquiry"]
        normal = appraise(subject, state, need, identifiers)

        # Let the actual evaluated question consider the already encountered
        # object again, using an in-memory state only. contact_choice can recall
        # an actual receipt; it returns no candidate list for a recall.
        reopened = deepcopy(need)
        reopened["contacts"] = [contact for contact in need["contacts"]
                                if contact["resource"] != resource]
        direct = appraise(subject, state, reopened, identifiers)

        # Keep receipt, topic, family, gain, evidence and timing fixed while
        # changing only the attributed object on the historical contact.
        exchanged = deepcopy(state)
        sibling = next(r for r, identifier in identifiers.items() if identifier in TARGETS and r != resource)
        for contact in exchanged["contact_experiences"]:
            if contact["receipt_id"] == experienced["receipt_id"]:
                contact["resource"] = sibling
        swapped = appraise(subject, exchanged, need, identifiers)
        assert normal["candidates"] == swapped["candidates"], (normal, swapped)
        assert normal["selected"] == swapped["selected"], (normal, swapped)

        with kernel.db._get_connection() as conn:
            receipt = json.loads(conn.execute("SELECT result_json FROM actions WHERE action_id=?",
                                             (experienced["receipt_id"],)).fetchone()[0])
            calls = conn.execute("SELECT COUNT(*) FROM model_calls").fetchone()[0]
        assert calls == 0
        assert experienced["gain"] == {"high": 1.0, "neutral": .5, "low": 0.0}[outcome], experienced
        assert experienced["success"] == (outcome != "low"), experienced
        assert target not in normal["candidates"] and target in direct["candidates"]
        assert math.isclose(normal["candidates"]["nature-moon-light"]["investment"], .55)
        for name in set(PROBES) - {target, "nature-moon-light"}:
            expected = {"high": .70, "neutral": .45, "low": .20}[outcome]
            assert math.isclose(normal["candidates"][name]["investment"], expected), normal
            assert math.isclose(direct["candidates"][target]["investment"], expected), direct
        assert (normal["selected"] == "nature-moon-light") == (outcome != "high"), normal
        return {
            "target": target, "outcome": outcome, "context": context, "contact": experienced,
            "receipt": receipt, "same_question": normal, "object_reoffered_in_memory": direct,
            "object_attribution_exchanged_in_history": swapped, "model_calls": calls,
            "production_substrate": bool(kernel.desire.substrate(session)[2]),
        }
    finally:
        subject.close()


def run(work):
    cards = {card["id"]: card for card in load_json(SHELF)["cards"]}
    subject = Subject(work / "audit")
    try:
        subject.orch.tools.config.allow_web = False
        historical = previous(subject)
    finally:
        subject.close()
    # Restore the same workspace location between cases so hashed resource IDs
    # and the kernel tie-break are identical for each target across treatments.
    active = work / "active"
    branches = {}
    for target in TARGETS:
        branches[target] = {}
        for outcome in ("high", "neutral", "low"):
            branches[target][outcome] = branch(active, cards, target, outcome)
            active.rename(work / f"{target}-{outcome}")
    return {
        "historical_observation": historical, "isolated_branches": branches,
        "method": {
            "history": "Read the prior Web shelf state from its database in read-only mode.",
            "setup": "Narrow the real persona interest to 投影 only in a disposable Web instance. "
                     "Offer each training object alone and then present the same untried alternatives. "
                     "Tag every probe candidate to 投影, including the cross-family moonlight control.",
            "outcomes": {"high": "Original card after a non-overlapping context sentence.",
                         "neutral": "Same original card, after reading its first sentence as context.",
                         "low": "Same resource metadata and non-overlapping context, with the file missing."},
            "counterfactuals": "Give the already encountered object another in-memory opportunity and "
                               "exchange the object identity on the historical receipt in an independent "
                               "in-memory check. Neither alteration is persisted.",
            "tie_break": "The temporary path is shared within a run so identifiers stay fixed across "
                         "treatments. A different temporary path can change equal-score tie-breaks.",
            "scope": "The scores measure expected support for inquiry. This test does not establish "
                     "hedonic value, spontaneous interest in projection, or QQ runtime behavior.",
        },
    }


if __name__ == "__main__":
    def blocked(*args, **kwargs):
        raise AssertionError("network or model access attempted")

    with (patch("socket.socket.connect", side_effect=blocked) as connects,
          patch("socket.socket.connect_ex", side_effect=blocked) as connects_ex,
          patch("socket.getaddrinfo", side_effect=blocked) as dns,
          patch("urllib.request.urlopen", side_effect=blocked) as url,
          patch("psyche.ego_agent.EgoAgent._try_model", side_effect=blocked) as llm,
          tempfile.TemporaryDirectory(prefix="shelf-preference-", dir=ROOT / "runtime_data") as work):
        result = run(Path(work))
        assert not any(mock.called for mock in (connects, connects_ex, dns, url, llm))
        result["blocked_calls"] = {}
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
