"""Replay five-person histories using the native disclosure kernel."""
import argparse
import json
from pathlib import Path

from psyche.disclosure_wording import preview_wording
from psyche.social_disclosure import (
    BELIEF_THRESHOLD, apply_event, consider_initiative, deliver_initiative, deliver_reply, visible_events,
)


LU, PHI, QIAO, WEN, NING = PEOPLE = ("Lu", "phi", "小乔", "阿文", "阿宁")
TOPIC = "周六开场时展板已就位"


def record(state, identifier, kind, actor, **fields):
    return apply_event(state, dict(id=identifier, kind=kind, actor=actor, topic=TOPIC, **fields))[0]


def belief(state, person):
    current = state["actors"].get(person, {}).get("beliefs", {}).get(TOPIC, {})
    return {"value": current.get("value"), "strength": round(current.get("confidence", 0), 6),
            "sources": current.get("sources", [])}


def ask(state, identifier, speaker, listener):
    state = record(state, identifier, "ask", listener, recipients=[speaker])
    state, receipt = deliver_reply(state, dict(actor=speaker, recipient=listener, topic=TOPIC,
                                              question_id=identifier))
    return state, receipt


def snapshot(state):
    return {"beliefs": {p: belief(state, p) for p in PEOPLE},
            "views": {p: [e["id"] for e in visible_events(state, p)] for p in PEOPLE},
            "events": [{"public_fields": row["visible"], "audience": row["audience"],
                        "id": row["id"], "intent": row.get("audit", {}).get("intent")}
                       for row in state["events"].values()],
            "fact": state["facts"][TOPIC]["value"]}


def run():
    base = record({}, "world", "fact", LU, value=False)
    for person in (LU, PHI, NING):
        base = record(base, "seen-" + person, "observe", person, value=False)
    secret = record(base, "lu-request", "request_confidentiality", LU, recipients=[PHI], subject=QIAO)
    secret = record(secret, "ning-request", "request_confidentiality", NING, recipients=[PHI], subject=QIAO)
    secret, refusal = ask(secret, "q1", PHI, QIAO)
    secret, statement = ask(secret, "q2", PHI, WEN)
    before_relay = belief(secret, QIAO)
    # Same starting point. Change only whether Wen was also asked to keep the secret.
    protected = record(secret, "wen-request", "request_confidentiality", LU, recipients=[WEN], subject=QIAO)
    protected, stopped = ask(protected, "q3", WEN, QIAO)
    secret, relay = ask(secret, "q3", WEN, QIAO)
    secret = record(secret, "lu-release", "release_confidentiality", LU, recipients=[PHI], request_id="lu-request")
    secret, partly_released = ask(secret, "q4", PHI, QIAO)
    secret = record(secret, "ning-release", "release_confidentiality", NING, recipients=[PHI], request_id="ning-request")
    secret, released = ask(secret, "q5", PHI, QIAO)

    # phi's own failure starts the misinformation. Every relay below is a kernel-selected answer.
    def promise_history(recipients):
        history = record({}, "world", "fact", LU, value=False)
        history = record(history, "style", "set_style", PHI, weights=dict(
            honesty=0, initiative=1, relevance=.8, care=.3, face=.2, consequence=.4, detection_risk=.2))
        for recipient in recipients:
            history = record(history, "promise-" + recipient, "commitment", PHI, recipients=[recipient], value=True)
        return record(history, "failure", "observe", PHI, value=False, confidence=1)

    rumor = promise_history([QIAO])
    rumor = record(rumor, "witness", "observe", NING, value=False, confidence=.9)
    initiative = consider_initiative(rumor, PHI)
    rumor, lie = deliver_initiative(rumor, PHI, initiative["initiative_id"])
    rumor, to_wen = ask(rumor, "wen-asks", QIAO, WEN)
    rumor, to_ning = ask(rumor, "ning-asks-qiao", QIAO, NING)
    after_one = belief(rumor, NING)
    repeated, _ = ask(rumor, "ning-asks-qiao-again", QIAO, NING)
    after_repeat = belief(repeated, NING)
    rumor, echoed = ask(rumor, "ning-asks-wen", WEN, NING)
    after_echo = belief(rumor, NING)
    rumor, uncertain = ask(rumor, "lu-asks", NING, LU)

    orders = []
    for recipients in ([LU, QIAO], [QIAO, LU]):
        state = promise_history(recipients)
        first = consider_initiative(state, PHI)
        state, _ = deliver_initiative(state, PHI, first["initiative_id"])
        second = consider_initiative(state, PHI)
        state, _ = deliver_initiative(state, PHI, second["initiative_id"])
        orders.append({"promise_order": recipients, "first": first["speech_plan"]["recipient"],
                       "second": second["speech_plan"]["recipient"],
                       "scores": first["audit"]["considered_concerns"],
                       "after_both": consider_initiative(state, PHI)["choice"]})

    checks = {
        "phi 对小乔拒答且不透露话题": refusal["visible"]["kind"] == "decline" and "topic" not in refusal["visible"],
        "phi 对阿文坦白": statement["audit"]["intent"] == "tell" and statement["visible"]["value"] is False,
        "小乔只在阿文转述后得知结果": before_relay["value"] is None and relay["id"] in belief(secret, QIAO)["sources"],
        "单独约束阿文会挡住同一转述": stopped["visible"]["kind"] == "decline" and belief(protected, QIAO)["value"] is None,
        "解除一份仍受另一份约束": partly_released["audit"]["confidentiality_sources"] == ["ning-request"]
                                      and partly_released["visible"]["kind"] == "decline",
        "两份均解除后坦白": released["audit"]["intent"] == "tell",
        "小乔看不到私下请求与解除": not any(e["kind"] in {"request_confidentiality", "release_confidentiality"}
                                              for e in visible_events(secret, QIAO)),
        "承诺落空引起主动误报": lie["audit"]["intent"] == "mislead" and initiative["audit"]["concern_origin"] == "commitment_gap",
        "小乔和阿文的转述均为诚实误答": all(e["audit"]["classification"] == "honest_mistake" for e in (to_wen, to_ning, echoed)),
        "同一个人复述不改变信念强度": after_one["value"] == after_repeat["value"] and after_one["strength"] == after_repeat["strength"],
        "见证者面对同源回声改变倾向但仍不确定": after_one["value"] is False and after_echo["value"] is True
                                                  and after_echo["strength"] < BELIEF_THRESHOLD and uncertain["visible"]["kind"] == "express_uncertainty",
        "Lu 只听到不确定且没有继承私有信念": belief(rumor, LU)["value"] is None and uncertain["id"] in {e["id"] for e in visible_events(rumor, LU)},
        "同分时对调承诺顺序就对调发言顺序": all([o["first"], o["second"]] == o["promise_order"] and
                                              len({c["score"] for c in o["scores"]}) == 1 for o in orders),
        "两人获告后没有重复主动发言": all(o["after_both"] == "hold" for o in orders),
        "各条历史均未因发言而改写事实": all(s["facts"] == base["facts"] for s in (secret, protected, rumor, repeated)),
    }
    return {"roles": PEOPLE, "topic": TOPIC, "checks": checks, "confidentiality": snapshot(secret),
            "protected_relay_control": snapshot(protected), "rumor": snapshot(rumor),
            "first_sentence": preview_wording(initiative["speech_plan"])["text"],
            "eyewitness": {"one_report": after_one, "same_person_again": after_repeat, "echo_via_wen": after_echo},
            "competing_promises": orders}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = run()
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for name, passed in report["checks"].items():
        print("OK" if passed else "FAIL", name)
    raise SystemExit(0 if all(report["checks"].values()) else 1)
