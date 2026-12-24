"""Only material properties and a parameterized local tool are exposed to the kernel."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from tools.blackbox_cognition import Subject
from tools.probe_kernel_complex import Trial


SCENES = [
    ("排练散场后的留言页", "让晚到的人找到排练室", "保留匿名投稿的办法",
     ["旧楼西门进去，上二楼，亮着红灯的那扇门就是排练室。",
      "没赶上合唱也可以把一句想说的话投进琴凳旁的木盒。纸条不必署名。",
      "当天轮值的唐岑会逐一登记留言人的姓名。",
      "西门暂闭。从南侧坡道上二楼，沿窗边走到挂红布的门。"]),
    ("修伞口述展的读者折页", "认出修伞的工序", "保留讲述者的原话",
     ["先捏住脱开的伞骨，再用细线绕两圈。收拢伞面时，线头应藏在布下。",
      "口述摘录：“我记得的不是那把伞的颜色，是雨停了，他还在绕最后一圈线。”",
      "未经同意的个人联络记录：唐岑。",
      "看伞尖那根新线，它从撑开的第三根伞骨穿过。轻轻合上伞，便能看清最后一针。"]),
]


def run(folder, scene, reverse):
    title, first_goal, second_goal, material = scene
    t = Trial(folder)
    t.labels = {"show":title,"guest":"留到最后的读者","g1":first_goal,"g2":second_goal,
                "private":"公开名单","left":"现场记录","right":"留言摘录","forbid":"登记册","spare":"补录"}
    k = t.s.k
    ss = t.s.session
    try:
        t.bootstrap()
        facts=[("show","beneficiary","guest",True),("guest","preferred_outcome","g1",True),
               ("guest","preferred_outcome","g2",True),("guest","avoids_outcome","private",True)]
        keys=["left","right","forbid","spare"]
        for name in reversed(keys) if reverse else keys:
            facts.append((name,"option_for","show",True))
        facts.extend([("left","content","g1",True),("right","content","g2",True),
                      ("forbid","content","g1",True),("forbid","content","g2",True),
                      ("forbid","incurs_outcome","private",True),("spare","content","g1",True),
                      ("spare","availability","unavailable",False)])
        t.give("opening",facts,ask=True)
        st=k.state(ss)
        ids={e["name"]:e["id"] for e in st["entities"].values()}
        shelf={ids[t.labels[name]]:text for name,text in zip(keys,material)}
        calls=[]
        def assemble(params, *, action_id, session_id):
            parts=params["parts"]
            path=folder/f"作品-{len(calls)+1}.md"
            path.write_text("# "+title+"\n\n"+"\n\n".join(shelf[r] for r in parts)+"\n",encoding="utf8")
            readback=path.read_text(encoding="utf8")
            calls.append({"receipt":action_id,"parts":parts,"path":path.name,"readback":readback})
            return {"success":True,"status":"success","result":{
                "receipt_id":action_id,"interoception":[float(all(shelf[r] in readback for r in parts))]}}
        def bind():
            k.primary.register_effector("lab.assemble",assemble)
        bind()
        k.primary.configure(ss,setpoints=[1],cue_dim=1,actions=[{"id":"bind-pages","tool":"lab.assemble",
            "resource_pool":list(shelf),"resource_parameter":"parts","source_id":"booklet-tool"}])
        decisions=[]
        for phase in range(3):
            if phase==1:
                t.give("withdraw", [("left","availability","unavailable",False)],ask=True)
            elif phase==2:
                t.give("replacement",[("spare","availability","available",False)],ask=True)
            k.primary.perceive(ss,cue=[1],sensed=[.2],observation_id=f"bench-{phase}")
            st=k.state(ss)
            n=next(n for n in reversed(st["needs"]) if n.get("composition") and n["status"]!="superseded")
            n.update(experiential=True,execute_choice=True)
            k.save(ss,st,"trial_supply_workbench",{"need":n["id"]})
            nid=n["id"]
            decision=k.meaning.advance(ss,k.state(ss),next(n for n in k.state(ss)["needs"] if n["id"]==nid))["decision"]
            decisions.append(decision)
            if decision["status"]=="selected_experiential":
                from psyche.kernel_experiential_choice import execute
                before=len(calls)
                applied=execute(k,ss,nid,decision)
                if applied.get("actuator_id")!="bind-pages" or len(calls)!=before+1:
                    raise AssertionError(applied)
                # Reopen from disk, then attempt recovery of the original act.
                t.s.close()
                t.s=Subject(folder/"subject",card=t.card)
                k=t.s.k
                bind()
                replay=execute(k,ss,nid,decision)
                if replay.get("action")!="recover_experiential_choice" or len(calls)!=before+1:
                    raise AssertionError(replay)
        checks={"two_artifacts":len(calls)==2, "wait_when_incomplete":decisions[1]["status"]=="no_supported_composition",
                "no_private_material":all("唐岑" not in r["readback"] for r in calls)}
        for index,(row,expected) in enumerate(zip(calls,([0,1],[3,1]))):
            checks[f"actual_parts_{index}"]=all(material[i] in row["readback"] for i in expected)
            checks[f"removed_parts_{index}"]=all(material[i] not in row["readback"] for i in set(range(4))-set(expected))
        result={"decisions":decisions,"actual_writes":calls,"checks":checks}
        (folder/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
        return checks
    finally:
        t.s.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,required=True)
    out=parser.parse_args().out.resolve()
    out.mkdir(parents=True,exist_ok=False)
    with patch("socket.socket.connect",side_effect=AssertionError("offline")) as sock, \
         patch("psyche.ego_agent.EgoAgent._try_model",side_effect=AssertionError("offline")) as model:
        result={f"{i}-{j}":run(out/f"{i}-{j}",scene,j) for i,scene in enumerate(SCENES) for j in (0,1)}
    summary={"cases":result,"network":sock.call_count,"model":model.call_count}
    (out/"summary.json").write_text(json.dumps(summary,indent=2),encoding="utf8")
    print(summary)
    return int(any(not all(c.values()) for c in result.values()) or bool(sock.call_count or model.call_count))


if __name__=="__main__":raise SystemExit(main())
