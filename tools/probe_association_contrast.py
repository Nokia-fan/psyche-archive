"""Replay a measured model proposal and a forged citation on one frozen history."""
import argparse
import copy
import json
from pathlib import Path
import shutil
import time
from unittest.mock import patch

from psyche.kernel_perspective import consider_analogies
from tools.blackbox_cognition import ROOT, Subject
from tools.probe_implicit_concerns import cases, run, Visitor
from tools.probe_perspective_delivery import monitor


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,required=True)
    out=parser.parse_args().out.resolve()
    out.mkdir(parents=True,exist_ok=False)
    card=json.loads((ROOT/"psyche/psyche_state.json").read_bytes())["personality"]
    original=json.loads((ROOT/"runtime_data/implicit-dialogue-final/model.json").read_bytes())
    proposal=json.loads(original["content"])
    wrong=copy.deepcopy(proposal)
    for m in wrong["matches"]:m["prior"]="一段当时没有说过的话"
    title,history,cue,_=cases[-1]
    logs=[]
    with patch("socket.socket.connect",side_effect=AssertionError("offline")) as network, \
         patch("psyche.ego_agent.EgoAgent._try_model",side_effect=AssertionError("offline")) as model:
        run(out/"seed",title,history,cue,Visitor([]),[])
        for rep in range(2):
            for label,hint in [("off",None),("archive",proposal),("wrong",wrong)]:
                directory=out/f"{rep}-{label}"
                shutil.copytree(out/"seed/subject",directory)
                s=Subject(directory,card=card)
                try:
                    start=time.perf_counter()
                    refs=consider_analogies(s.k,s.session,"new",hint,"archived-or-counterfactual") if hint else []
                    elapsed=time.perf_counter()-start
                    monitor(s,lambda:bool(s.messages()) if label=="archive" else False,2)
                    state=s.k.state(s.session)
                    e=next(e for e in state["perspective_encounters"].values() if e["cue"]=="new")
                    assertions=[a for a in state["assertions"] if a["predicate"]=="preferred_outcome" and
                                a["context"].get("condition")=="现在"]
                    ok=(bool(refs)==(label=="archive") and len(s.messages())==int(label=="archive")
                        and not assertions and e["decision"]==("verify" if label=="archive" else "retain"))
                    logs.append({"label":label,"rep":rep,"references":refs,"episode":e,"messages":s.messages(),
                                 "seconds_to_check_proposal":elapsed,"passed":ok})
                finally:s.close()
    data={"results":logs,"archived_call_usage":original["usage"],"model_attempts":model.call_count,
          "network_attempts":network.call_count}
    (out/"report.json").write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    print([(r["label"],r["passed"]) for r in logs])
    return int(bool(network.call_count or model.call_count or any(not r["passed"] for r in logs)))


if __name__=="__main__":raise SystemExit(main())
