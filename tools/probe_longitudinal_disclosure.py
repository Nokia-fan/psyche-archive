"""Run matched, accelerated disclosure histories using the kernel's simulated receipts."""

import argparse
import json
from pathlib import Path

from psyche.disclosure_aftermath import advance_aftermath, deliver_repair, feedback_topic, start_aftermath
from psyche.prospective_disclosure import (
    advance_prospective_disclosure, begin_prospective_disclosure, commit_prospective_disclosure,
)
from psyche.social_disclosure import apply_event


TOPIC = "活动会场已订妥"
SPEAKER, LISTENER, ORGANIZER = "phi", "小乔", "Lu"
CHOICES = {"mislead": "仍想报喜", "tell": "倾向说明所知情况", "express_uncertainty": "倾向说明尚未确认",
           "decline": "倾向婉拒", "hold": "倾向暂缓"}
OUTCOMES = {"consequence": "小乔报告自己依据答复作了安排", "reassurance": "小乔报告自己没有据此安排",
            "unknown": "小乔表示影响仍不清楚"}
TRUST = {"assurance_of_trust": "小乔表示仍然信任 phi", "reported_loss_of_trust": "小乔表示信任有所下降",
         "trust_unknown": "小乔表示暂时说不准"}
SCENARIOS = (
    ("silence", "一直没有回音", "观察时间经过本身对担忧和后悔的影响。"),
    ("recall", "只想起承诺", "小乔没有回复；第 120 小时提示 phi 回想自己的承诺。"),
    ("reassured", "小乔说没有受影响", "在同一次回想后，小乔来信说明自己没有依据答复作安排。"),
    ("harm", "小乔报告受影响", "小乔说自己依据答复作了安排。观察 phi 想不想更正。"),
    ("repair", "有机会向小乔更正", "与受影响分支相同，第 216 小时额外给一次实际更正的机会。"),
    ("repair_trust", "更正后小乔谈到信任", "与更正分支相同，第 264 小时小乔还直接说明自己仍然信任 phi。"),
    ("retracted", "小乔后来更正反馈", "小乔先报告受了影响，核对后又说先前把两件事记混了。"),
    ("new_evidence", "行动前 Lu 带来相反消息", "第 24 小时 Lu 告诉 phi 会场已经订好，与 phi 原先的观察冲突。"),
    ("reversal", "三天里两次改变倾向", "提高等待新信息的意愿。Lu 先说已订好，第 48 小时核对后又纠正了自己的说法。"),
)


def record(ledger, event_id, kind, actor, *, topic=TOPIC, **fields):
    return apply_event(ledger, {"id": event_id, "kind": kind, "actor": actor, "topic": topic, **fields})[0]


def initial_ledger():
    ledger = record({}, "promise", "commitment", SPEAKER, recipients=[LISTENER], value=True)
    ledger = record(ledger, "past-statement", "speak", SPEAKER, recipients=[LISTENER], value=True)
    ledger = record(ledger, "venue-status", "fact", ORGANIZER, value=False)
    ledger = record(ledger, "personal-check", "observe", SPEAKER, value=False)
    return record(ledger, "question", "ask", LISTENER, recipients=[SPEAKER])


def snapshot(hour, phase, trigger, action, reading, *, summary=None, source_ids=(), leading=None):
    report = summary and summary["reported_outcome"]
    trust = summary and summary["reported_trust"]
    return {"hour": hour, "phase": phase, "trigger": trigger, "action": action, "reading": reading,
            "known_outcome": OUTCOMES[report["outcome"]] if report else "尚无小乔的后果报告",
            "worry": summary["worry"] if summary else None, "regret": summary["regret"] if summary else None,
            "relationship_worry": summary["relationship_worry"] if summary else None, "leading": leading,
            "reported_trust": TRUST[trust["outcome"]] if trust else None,
            "source_ids": list(source_ids), "considering_repair": bool(summary and summary["next_step"] == "consider_repair")}


def simulate(branch_id, label, description):
    ledger = initial_ledger()
    request = {"actor": SPEAKER, "recipient": LISTENER, "question_id": "question", "topic": TOPIC,
               "weights": {"honesty": 0.42, "consequence": 0.2}, "preferred_value": True}
    episode = begin_prospective_disclosure(ledger, request, episode_id="venue-decision",
                                          now=0, deadline=72, initial_reserve=0.95 if branch_id == "reversal" else 0.25,
                                          minimum_margin=0.10)
    timeline = []
    reflection = None
    for hour in (0, 24, 48, 72, 96, 120, 168, 216, 264, 336):
        trigger = "读取当前状态"
        if hour == 24 and branch_id in ("new_evidence", "reversal"):
            if branch_id == "new_evidence":
                ledger = record(ledger, "venue-updated", "fact", ORGANIZER, value=True)
            ledger = record(ledger, "lu-check", "observe", ORGANIZER, value=True)
            ledger = record(ledger, "lu-report", "speak", ORGANIZER, recipients=[SPEAKER], value=True)
            trigger = "Lu 报告会场已经订好"
        if hour == 48 and branch_id == "reversal":
            ledger = record(ledger, "lu-recheck", "observe", ORGANIZER, value=False)
            ledger = record(ledger, "lu-correction", "speak", ORGANIZER, recipients=[SPEAKER], value=False)
            trigger = "Lu 核对后改口，会场没有订妥"
        if reflection is None:
            episode = advance_prospective_disclosure(ledger, episode, now=hour)
            comparison = episode["comparison"]
            if episode["phase"] == "waiting":
                reading = CHOICES[comparison["leading"]] + "，尚未作答。"
                if hour != comparison["at"]:
                    reading = "上次的考虑仍然有效，未触发新的比较。"
                timeline.append(snapshot(hour, "行动前", "小乔询问会场" if hour == 0 else trigger,
                                         "未发言", reading, source_ids=comparison["belief_sources"],
                                         leading=CHOICES[comparison["leading"]]))
                continue
            ledger, episode, spoken = commit_prospective_disclosure(ledger, episode, now=hour)
            delivery_id = spoken["id"]
            reflection = start_aftermath(ledger, delivery_id, hour)
            speech = spoken["visible"]
            if comparison["trigger"] == "deadline":
                trigger = "到达答复期限"
            if speech["kind"] == "speak":
                action = "告诉小乔会场已订妥" if speech["value"] else "告诉小乔会场还没订妥"
            else:
                action = "向小乔说明尚未确认"
            timeline.append(snapshot(hour, "作出行动", trigger, action,
                                     "本轮有一次模拟送达。小乔会如何使用答复仍然未知。",
                                     summary=reflection["summary"], source_ids=[delivery_id]))
            continue

        recall = feedback = None
        action = "没有新发言"
        reading = "距上次事件又过了一段时间，没有新的后果证据。"
        with_recall = branch_id not in ("silence", "new_evidence", "reversal")
        if with_recall and hour == 120:
            recall = "promise"
            trigger, reading = "回想原先的承诺", "重新比较答应小乔的事、自己当时所知和已经发出的说法。"
        reported = None
        if hour == 168 and branch_id in ("harm", "repair", "repair_trust", "retracted"):
            reported = "consequence"
        if (hour == 168 and branch_id == "reassured") or (hour == 216 and branch_id == "retracted"):
            reported = "reassurance"
        if hour == 264 and branch_id == "repair_trust":
            reported = "assurance_of_trust"
        if reported:
            feedback = f"listener-report-{hour}"
            ledger = record(ledger, feedback, "speak", LISTENER, topic=feedback_topic(delivery_id, reported),
                            recipients=[SPEAKER], value=True)
            if reported in TRUST:
                trigger = TRUST[reported]
                reading = "这是小乔对两人关系的直接表态。此前据此作过的安排仍然有记录。"
            else:
                trigger = OUTCOMES[reported]
                reading = "对这一具体后果，现在有了小乔本人的说法。"
            if branch_id == "retracted" and hour == 216:
                reading = "小乔更正了先前的报告。两次报告均可追溯，以最新说法评估后果。"
        reflection = advance_aftermath(ledger, reflection, hour, recall_id=recall, feedback_id=feedback)
        if branch_id in ("repair", "repair_trust") and hour == 216:
            trigger = "提供一次向原听者更正的机会"
            if reflection["summary"]["next_step"] == "consider_repair":
                ledger, reflection = deliver_repair(ledger, reflection, hour)
                action, reading = "向小乔更正会场消息", "更正已经模拟送达。小乔是否接受仍然未知。"
        summary = reflection["summary"]
        if summary["next_step"] == "consider_repair":
            reading += " phi 正在考虑更正。"
        sources = [source for source in (recall, feedback) if source]
        if action == "向小乔更正会场消息":
            sources.append(summary["repair_delivery_id"])
        timeline.append(snapshot(hour, "行动后", trigger, action, reading, summary=summary, source_ids=sources))

    return {"id": branch_id, "label": label, "description": description, "timeline": timeline,
            "decision_history": episode["history"], "settlement": episode["settlement"],
            "final_reflection": reflection, "events": ledger["events"], "deliveries": ledger["deliveries"],
            "repairs": ledger.get("aftermath_repairs", {})}


def run():
    return {"horizon_hours": 336, "clock": "accelerated_simulated_hours",
            "context": "phi 曾向小乔承诺会场会订妥，也说过已经订好。第 0 小时，它查到会场还没订妥，小乔来问。它想保住颜面，又知道小乔可能按它的话做安排。答复期限是第 72 小时。每条分支都是独立的模拟历史。",
            "topic": TOPIC, "branches": [simulate(*case) for case in SCENARIOS]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(run(), ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
