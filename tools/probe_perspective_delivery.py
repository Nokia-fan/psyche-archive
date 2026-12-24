"""Let a real isolated worker decide whether to ask; only a stored question can get a reply."""
import argparse
import json
from pathlib import Path
import time
from unittest.mock import patch

from tools.blackbox_cognition import Subject
from tools.probe_kernel_complex import Trial
from tools.probe_implicit_concerns import adopt_claims


CASES = [
    ("open", "车票放回了纸袋里，又把封口折了一遍。", "自己选打开的时间", False),
    ("corrected", "排练表翻到背面以后，又把封口折了一遍。", "保留署名选择", False),
    ("revised_after_work", "排练表翻到背面以后，又把封口折了一遍。", "保留署名选择", False),
    ("silence", "合照放回了纸袋里，又把封口折了一遍。", "自己选打开的时间", True),
    ("no_history", "车票放回了纸袋里，又把封口折了一遍。", None, False),
    ("no_orientation", "车票放回了纸袋里，又把封口折了一遍。", "自己选打开的时间", False),
    ("unrelated_change", "车票放回了纸袋里，又把封口折了一遍。", "自己选打开的时间", False),
    ("cautious", "车票放回了纸袋里，又把封口折了一遍。", "自己选打开的时间", False),
]


def monitor(s, until, timeout):
    worker = s.orch.deliberation_worker
    worker.enabled = True
    worker.start()
    try:
        end = time.monotonic() + timeout
        while time.monotonic() < end and not until():
            time.sleep(.05)
        assert worker.is_alive() and not worker.errors_count, worker.last_error
    finally:
        worker.stop()


def run(out, name, cue, prior, pause, timeout, *, commissioned=True):
    t = Trial(out)
    try:
        t.bootstrap()
        if name=="no_orientation":
            state=t.s.k.state(t.s.session)
            state["relations"]=[r for r in state["relations"] if r.get("predicate")!="values"]
            t.s.k.save(t.s.session,state,"counterfactual_withhold_card_orientations",{})
        if name=="unrelated_change":
            adopt_claims(t,"weather","昨日","街灯亮着。",[("街灯","appearance","亮着",False)])
        def adopt(source, context, text, pred, value, obj=False):
            adopt_claims(t, source, context, text, [("Lu", pred, value, obj)])
        if prior:
            old = "临走时把入场券放回了纸袋里，又把封口折了一遍。"
            adopt("old", "曾经", old, "situated_observation", old)
            adopt("old-aim", "曾经", "那回我想要" + prior + "。", "preferred_outcome", prior, True)
        materials={"候读页":("自己选打开的时间","这页可以带回去，等你想读的时候再打开。"),
                   "签名页":("保留署名选择","署名可以空着，也可以填你愿意使用的名字。"),
                   "时间页":("辨认最新班次","周六加开的末班车是 20:40；旧表的 20:20 已停用。")}
        catalog=[("候场折页","beneficiary","Lu",True)]
        for sheet,(goal,_) in materials.items():
            catalog.extend([(sheet,"option_for","候场折页",True),(sheet,"content",goal,True)])
        adopt_claims(t,"shelf","散场","桌上的散页可用于整理候场折页。",catalog)
        stock=t.s.k.state(t.s.session)["entities"]
        pages={eid:materials[e["name"]][1] for eid,e in stock.items() if e.get("name") in materials}
        task=next(e for e in stock.values() if e.get("name")=="候场折页")
        instruction="请整理一张候场折页，选合适的散页放进去。"
        if commissioned:
            t.s.k.adopt(t.s.session,"commission",instruction,{"entities":[task],"needs":[{
                "subject":task["id"],"predicate":"select_option","mode":"answer","composition":True,
                "experiential":True,"execute_choice":True,"context":{"condition":"散场"},"quote":instruction}]},
                "typed-commission")
        t.s.k.primary.configure(t.s.session,setpoints=[1],cue_dim=1,actions=[{"id":"collect",
            "tool":"bench.collect","resource_parameter":"pages","resource_pool":list(pages),"source_id":"shelf"}])
        artifact=out/"候场折页.txt"
        writes=[]
        def collect(params,*,action_id,session_id):
            artifact.write_text("\n".join(pages[p] for p in params["pages"]),encoding="utf8")
            writes.append({"action_id":action_id,"pages":params["pages"],"readback":artifact.read_text(encoding="utf8")})
            return {"success":True,"result":{"receipt_id":action_id,"interoception":[1.]}}
        t.s.k.primary.register_effector("bench.collect",collect)
        t.s.k.primary.perceive(t.s.session,cue=[1],sensed=[.2],observation_id="desk-ready")
        if pause:
            text = "这会儿我想自己静一静。"
            t.s.k.adopt(t.s.session, "pause", text, {"entities":[
                {"id":"p","kind":"person","role":"interlocutor","name":"Lu"}],
                "relations":[{"subject":"p","predicate":"expression_preference","value":"silence",
                              "mode":"reported","quote":text}]}, "manual:pause")
        initial = "楼下传来风铃声。"
        if name=="cautious":
            from psyche.situation_engine import AffectState
            store=t.s.orch.situation_engine.store
            current=store.load_affect_state(time.time())
            store.save_affect_state(AffectState(current.valence,current.arousal,.95,time.time()))
        adopt("first-cue", "散场", initial, "situated_observation", initial)
        adopt("second-cue", "散场", cue, "situated_observation", cue)
        def episode():
            return next(e for e in t.s.k.state(t.s.session)["perspective_encounters"].values()
                        if e["context"]["condition"] == "散场")
        t.snapshot("两条可观察的线索", episode())
        expected = bool(prior) and not pause and name not in ("no_orientation","cautious")
        monitor(t.s, lambda: bool(t.s.messages()) if expected else False, timeout)
        messages = t.s.messages()
        first = dict(episode())
        verified = len(messages) == 1 and first.get("question") == messages[0]["content"]
        stored = first.get("question_id")
        state = t.s.k.state(t.s.session)
        need = next((n for n in state["needs"] if n["id"] == stored), {})
        t.snapshot("后台实际投递或保留", {"messages":messages, "need":need})
        result = {"messages": messages, "inference": first, "need_after_send": need,
                  "checks": {"actual_choice": (verified if expected else not messages),
                             "uncertainty_preserved": not any(a["predicate"]=="preferred_outcome" and
                                 a["context"].get("condition")=="散场" for a in state["assertions"])}}
        t.s.close()
        t.s = Subject(out / "subject", card=t.card)
        t.s.k.primary.register_effector("bench.collect",collect)
        monitor(t.s, lambda: False, min(1.2, timeout))
        result["checks"]["no_repeat_after_restart"] = t.s.messages() == messages
        result["checks"]["no_work_based_on_guess"] = not writes
        if expected:
            result["checks"]["waiting_for_answer"] = need.get("status") == "waiting" and bool(need.get("expression_receipt"))
            result["checks"]["decision_provenance"] = (need.get("motivation")=="understanding"
                and {"first-cue","second-cue","old","old-aim"}.issubset(need.get("expression_frame",{}).get("question_sources",[])))
            result["checks"]["peer_reply_grounded"] = False
        if expected and verified:
            actual = "辨认最新班次" if name=="corrected" else prior
            feedback = "刚刚其实是想" + actual + "。"
            t.s.k.db.add_message(t.s.session, "user", feedback, metadata={"in_reply_to":messages[0]["message_id"]})
            adopt("peer-answer", "散场", feedback, "preferred_outcome", actual, True)
            state = t.s.k.state(t.s.session)
            result["checks"]["peer_reply_grounded"] = any(n["id"]==stored and
                n.get("settled_by")=="peer-answer" for n in state["needs"])
            result["actual_feedback"] = feedback
            t.snapshot("实际收到核实答复后", episode())
            monitor(t.s,artifact.exists,timeout)
            result["artifact"]=artifact.read_text(encoding="utf8") if artifact.exists() else None
            result["commissioned"]=commissioned
            result["mailbox_after_feedback"]=t.s.messages()
            result["work_observation"]={"writes":list(writes),"window_seconds":timeout,
                "plans":[{k:n.get(k) for k in ("id","status","phase","assignment_source","execute_choice","experiential","choice_decision")}
                         for n in t.s.k.state(t.s.session)["needs"] if n.get("composition")]}
            result["checks"]["actual_work_follows_answer"]=result["artifact"]==next(text for goal,text in materials.values() if goal==actual)
            if name=="revised_after_work":
                text="我又想了想，还是需要辨认最新班次。"
                t.s.k.db.add_message(t.s.session,"user",text)
                adopt("second-answer","散场",text,"preferred_outcome","辨认最新班次",True)
                t.s.k.primary.perceive(t.s.session,cue=[1],sensed=[.2],observation_id="desk-ready-again")
                monitor(t.s,lambda:len(writes)>1,timeout)
                result["checks"]["revised_existing_work"]=len(writes)==2 and writes[-1]["readback"]==materials["时间页"][1]
                text="对，能辨认最新班次就好。"
                adopt("reaffirm","散场",text,"preferred_outcome","辨认最新班次",True)
                monitor(t.s,lambda:False,1.3)
                result["checks"]["reaffirmation_no_duplicate"]=len(writes)==2
                result["writing_receipts"]=writes
                t.snapshot("看到成品后改变主意，再次确认后核对执行次数",writes)
        t.report["result"] = result
        t.save()
        return result["checks"]
    finally:
        t.s.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--timeout", type=float, default=4)
    args=parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    with patch("socket.socket.connect", side_effect=AssertionError("no network")) as network, \
         patch("psyche.ego_agent.EgoAgent._try_model", side_effect=AssertionError("no model")) as model:
        results={name:run(args.out/name,name,cue,prior,pause,args.timeout) for name,cue,prior,pause in CASES}
    summary={"checks":results,"model_attempts":model.call_count,"network_attempts":network.call_count}
    (args.out/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(summary)
    return int(bool(network.call_count or model.call_count or any(not all(v.values()) for v in results.values())))


if __name__=="__main__":raise SystemExit(main())
