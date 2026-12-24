"""Run matched exchanges and write an observer's audit without sending messages."""
import argparse
import json
from itertools import permutations, product
from pathlib import Path

from psyche.dyadic_perspective import GOALS, run_exchange


def summarize(run):
    actions = [r for r in run["trace"] if r["move"] in ("pause", "approach")]
    return {
        "gestures": len(actions),
        "misread": sum(r["error"] is True for r in actions),
        "suspended": sum(r["error"] is None for r in actions),
        "correct": sum(r["error"] is False for r in actions),
        "checks": sum(r["move"] == "check" for r in run["trace"]),
        "reports": len(run["revisions"]),
        "corrected": sum(r["old"]["hypothesis"] not in (r["actual"], "undetermined") and
                         r["new"]["hypothesis"] == r["actual"] for r in run["revisions"]),
        "settled": sum(r["old"]["hypothesis"] == "undetermined" and
                       r["new"]["hypothesis"] == r["actual"] for r in run["revisions"]),
    }


def run():
    caring = {"care": .85, "guard": .2, "contact": .55}
    torn = {"care": .25, "guard": .5, "contact": .58}
    profiles = [dict(zip(GOALS, p)) for values in ((.2, .5, .8), (.4, .48, .55))
                for p in permutations(values)]
    examples = {str(cost): run_exchange(caring, torn, cost) for cost in (.15, .85)}
    rows = []
    for lu, phi in product(profiles, repeat=2):
        cheap, costly = (run_exchange(lu, phi, cost, 8) for cost in (.15, .85))
        first, control = cheap["trace"][0], costly["trace"][0]
        assert first["private_goal"] == control["private_goal"] and first["estimate"] == control["estimate"]
        rows.append({"lu": lu, "phi": phi, "low": summarize(cheap), "high": summarize(costly),
                     "different_moves": [r["move"] for r in cheap["trace"]] !=
                                        [r["move"] for r in costly["trace"]]})
    totals = {condition: {k: sum(pair[condition][k] for pair in rows) for k in rows[0][condition]}
              for condition in ("low", "high")}
    return {"examples": examples, "totals": totals, "pairs": rows,
            "different_move_sequences": sum(x["different_moves"] for x in rows)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    path = parser.parse_args().output
    path.write_text(json.dumps(run(), ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
