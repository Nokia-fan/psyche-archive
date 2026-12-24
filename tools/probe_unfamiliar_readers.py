"""Learn which physical file source works, with no alias mapping between tools."""
import argparse
import copy
import json
from pathlib import Path

from tools.blackbox_cognition import Subject


def trial(out, names, first):
    s=Subject(out)
    trace=[]
    try:
        for name,attr in zip(names,("tray_one","tray_two")):
            s.orch.tools.register_kernel_affordance({"id":name,"tool":"read_file","kind":"file",
                "predicate":"entry","operation":"observe","params":{"path":{"entity":attr}},
                "result_field":"content","cost":1.})
        for i in range(12):
            working=first if i<6 else 1-first
            entity=f"leaf-{i}"
            content=f"第 {i+1} 期展签已经校过。"
            paths=[out/"workspace"/f"tray-{index}-{i}.txt" for index in range(2)]
            paths[working].write_text(content,encoding="utf8")
            state=s.k.state(s.session)
            state["entities"][entity]={"id":entity,"kind":"file","tray_one":str(paths[0]),"tray_two":str(paths[1])}
            need={"id":f"grounded-request-{i}","subject":entity,"predicate":"entry","mode":"observe",
                  "source_id":f"visit-{i}","status":"open","quote":"看一下本期展签。","last_selected":0,
                  "depends_on":[],"failures":[]}
            state["needs"].append(need)
            s.k.save(s.session,state,"present_new_record",{"source":need["source_id"]})
            control=copy.deepcopy(state)
            control["means_experiences"]=[]
            without_history=None
            control_attempts=[]
            if i in (5,11):
                control_session=s.session+f"-without-history-{i}"
                s.k.save(control_session,control,"remove_only_means_experiences",{})
                for _ in range(12):
                    step=s.k.advance(control_session)
                    if step.get("choice",{}).get("method"):
                        control_attempts.append({"method":step["choice"]["method"]["id"],
                                                 "receipt":step.get("action_id"),"success":step.get("success")})
                    record=s.k.state(control_session)["observations"].get(s.k.slot(entity,"entry"),{})
                    if record.get("complete") and record.get("value")==content:break
                if not control_attempts or record.get("value")!=content:raise AssertionError(control_attempts)
                without_history=control_attempts[0]["method"]
            moves=[]
            for _ in range(12):
                step=s.k.advance(s.session)
                if step.get("choice",{}).get("method"):
                    moves.append({"method":step["choice"]["method"]["id"],"receipt":step.get("action_id"),
                                  "success":step.get("success")})
                st=s.k.state(s.session)
                record=st["observations"].get(s.k.slot(entity,"entry"),{})
                if record.get("complete") and record.get("value")==content:break
            trace.append({"correct_tray":working,"attempts":moves,"observed":record.get("value"),
                          "expected":content,"without_history":without_history,"ablated_actual_attempts":control_attempts})
        checks={"read_all_records":all(t["observed"]==t["expected"] for t in trace),
                "first_regime":trace[5]["attempts"][0]["method"]==names[first],
                "second_regime":trace[-1]["attempts"][0]["method"]==names[1-first],
                "history_causal":any(trace[i]["attempts"][0]["method"]!=trace[i]["without_history"] for i in (5,11)),
                "actual_failed_attempt":any(not a["success"] for row in trace for a in row["attempts"])}
        (out/"trace.json").write_text(json.dumps({"trace":trace,"checks":checks},ensure_ascii=False,indent=2),encoding="utf8")
        return checks
    finally:s.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,required=True)
    out=parser.parse_args().out.resolve()
    out.mkdir(parents=True,exist_ok=False)
    checks=[trial(out/("trial-"+str(i)),names,i%2) for i,names in enumerate(
        [("p7","q3"),("q3","p7"),("n1","v8"),("v8","n1")])]
    print(checks)
    (out/"summary.json").write_text(json.dumps(checks,indent=2),encoding="utf8")
    return int(any(not all(c.values()) for c in checks))


if __name__=="__main__":raise SystemExit(main())
