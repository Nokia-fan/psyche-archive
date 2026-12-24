"""Two real worker processes per individual. Observer never schedules a turn."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

from psyche_acceptance.concern_scenarios import ScenarioWorld, install
from tools.blackbox_cognition import ROOT, Subject
from tools.probe_llm_module_whitebox import assert_offline
from tools.probe_waiting_continuity import prepare, snapshot


SCENES = ("reading", "preparing", "waiting")


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def child(out, scene, replicate, phase, seconds):
    base = out / f"{scene}-{replicate}"
    card = json.loads((ROOT / "psyche/psyche_state.json").read_bytes())["personality"]
    if phase == 0:
        base.mkdir()
    with patch("socket.socket.connect", side_effect=AssertionError("offline")) as network, \
         patch("psyche.ego_agent.EgoAgent._try_model", side_effect=AssertionError("offline")) as model:
        question = None
        if scene == "reading":
            qfile = base / "question.json"
            if phase == 0:
                write(qfile, prepare(base, card))
            question = json.loads(qfile.read_bytes())
            path = base / "seed" / "subject"
        else:
            path = base / "subject"
        s = Subject(path, card=card)
        w = s.orch.deliberation_worker
        try:
            entries = {}
            if question:
                offerings = ([("old", "植物叶片利用光能。" if replicate == 0 else "礼堂散场以后收好了椅子。")]
                             if phase == 0 else [("old", "植物根部吸收水分。"), ("new", "植物根部吸收水分。")])
                for family, text in offerings:
                    file = path / "workspace" / f"{phase}-{family}.txt"
                    file.write_text(text, encoding="utf8")
                    rid = s.k.continuity.encounter(s.session, kind="file", location=str(file),
                                                   topic_names=["植物"], source_id=file.name, family=family)
                    entries[rid] = family
            elif phase == 0:
                world = install(s.k, s.session, base / "world")
                if scene == "waiting":
                    s.k.primary.perceive(s.session, cue=[1.,0.], sensed=world.sensed,
                        observation_id="no-present-means", available=[])
            else:
                old = s.k.state(s.session)["primary"]
                world = ScenarioWorld(base / "world")
                world.sensed = list(old["frame"]["sensed"])
                world.facts = dict(old["concern"]["facts"])
                s.k.primary.register_effector("scenario.perform", world.act)
                if scene == "preparing":
                    world.facts["busy"] = False
                    s.k.primary.perceive(s.session, cue=[1.,0.], sensed=world.sensed,
                                         observation_id="peer-available", facts=world.facts)
            w.enabled = True
            w.start()
            start = time.monotonic()
            samples = []
            while True:
                elapsed = time.monotonic() - start
                state = s.k.state(s.session)
                with s.orch.db._get_connection() as c:
                    acts = c.execute("SELECT count(*) FROM actions").fetchone()[0]
                    calls = c.execute("SELECT count(*) FROM model_calls").fetchone()[0]
                sample = {"seconds": round(elapsed, 3), "actions": acts, "messages": len(s.messages()),
                          "alive": w.is_alive(), "errors": w.errors_count, "model_calls": calls}
                samples.append(sample)
                write(base / f"phase-{phase}.json", {"scene": scene, "pid": os.getpid(), "samples": samples})
                if not sample["alive"] or sample["errors"]: raise RuntimeError(str(sample))
                if elapsed >= seconds: break
                time.sleep(min(15, seconds - elapsed))
            w.stop()
            if question:
                end = snapshot(s, question)
                contacts = [c for n in end["inquiries"] for c in n["contacts"] or []]
                observed = [entries[c["resource"]] for c in contacts if c["resource"] in entries]
                prior = [] if not phase else json.loads((base / "result-0.json").read_bytes())["receipts"]
                receipts = [c["receipt_id"] for c in contacts]
                ok = (end["question_status"] == "waiting" and len(end["messages"]) == 1 and
                      (observed == ["old"] and sum(len(n["knowledge"] or {}) for n in end["inquiries"]) == 1-replicate
                       if phase == 0 else len(observed) >= 1 and observed[0] == ("new" if replicate else "old"))
                      and receipts[:len(prior)] == prior and len(receipts) == len(set(receipts)))
                effect = {"end": end, "family_order": observed, "receipts": receipts}
            else:
                p = s.k.state(s.session)["primary"]
                rows = [json.loads(line) for line in (base / "world/receipts.jsonl").read_text(encoding="utf8").splitlines()] if (base / "world/receipts.jsonl").exists() else []
                routes = [row["route"] for row in rows]
                prepared = base / "world/prepared-work.txt"
                ok = ((not routes and p["concern"]["awake"]) if scene == "waiting" else
                      (prepared.exists() and prepared.read_text(encoding="utf8") == world.story and
                       ("d" in world.calls if phase else "c" in routes and not {"d","e"}.intersection(routes))))
                ids = [row["action_id"] for row in rows]
                ok = ok and len(ids) == len(set(ids))
                effect = {"actions_this_phase": world.calls, "receipts": ids, "prepared": prepared.exists(),
                          "sensed": p["frame"]["sensed"], "awake": p["concern"]["awake"], "routes": routes}
            result = {"passed": bool(ok and not network.call_count and not model.call_count and not calls),
                      "elapsed": elapsed, "pid": os.getpid(), "network_attempts": network.call_count,
                      "model_attempts": model.call_count, "session": s.session, **effect}
            write(base / f"result-{phase}.json", result)
            return int(not result["passed"])
        finally:
            w.stop()
            s.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--phase-seconds", default=900, type=float)
    parser.add_argument("--child", nargs=3)
    args = parser.parse_args()
    out = args.out.resolve()
    if args.child:
        scene, replicate, phase = args.child
        return child(out, scene, int(replicate), int(phase), args.phase_seconds)
    assert_offline(ROOT)
    out.mkdir(parents=True, exist_ok=False)
    def run(case):
        scene, rep = case
        results = []
        for phase in range(2):
            proc = subprocess.run([sys.executable, "-X", "utf8", "-m", "tools.probe_unattended_concerns",
                "--out", str(out), "--phase-seconds", str(args.phase_seconds), "--child", scene, str(rep), str(phase)])
            if proc.returncode: return {"case":case, "failed_phase":phase, "passed":False}
            results.append(json.loads((out / f"{scene}-{rep}" / f"result-{phase}.json").read_bytes()))
        return {"case":case, "elapsed":sum(r["elapsed"] for r in results),
                "passed":results[0]["pid"] != results[1]["pid"] and results[0]["session"] == results[1]["session"]}
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(run, [(s, i) for s in SCENES for i in range(2)]))
    write(out / "summary.json", results)
    print(json.dumps(results), flush=True)
    return int(any(not r["passed"] for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
