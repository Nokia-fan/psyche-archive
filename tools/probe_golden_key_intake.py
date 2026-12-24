"""Compare unassisted intake and supplied source-bound readings of Grimm tale 200."""

import argparse
from copy import deepcopy
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import tempfile
from unittest.mock import patch
from urllib.request import Request, urlopen

from psyche.grounded_reasoning import ident, incorporate, initial, reference_catalog
from psyche.information_intake import compile_graph, read_information
from tools.blackbox_cognition import Subject


PAGE = ("https://en.wikisource.org/w/index.php?title=Page:Grimm%27s_household_tales,"
        "_volume_2_(1884).djvu/373&oldid=7786530")
WORLD = "fiction"


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def sentences():
    parser = PageText()
    with urlopen(Request(PAGE, headers={"User-Agent": "Psyche-text-analysis/1.0"}), timeout=20) as page:
        parser.feed(page.read().decode())
    text = " ".join("".join(parser.parts).split())
    start = text.index("In the winter time, when deep snow")
    ending = "lying in that box."
    end = text.index(ending, start) + len(ending)
    lines = re.split(r'(?<=\.)\s+|(?<=\.["”])\s+', text[start:end])
    if [len(s.split()) for s in lines] != [25, 34, 20, 23, 19, 7, 13, 9, 34]:
        raise ValueError("edition or sentence boundaries changed")
    return lines


# Each node points to words (zero-based, inclusive) of the pinned printing. Shared names
# mark our explicit cross-sentence coreference decisions, including pronouns.
# For each proposition: label, clause word range, predicate word, form, roles, modifiers.
def unit(label, first, last, verb, form, roles, *, act="tell", mode="plain", polarity="positive", **links):
    return (label, first, last, verb, form, roles, act, mode, polarity, links)


READINGS = [
    ("时地背景、人物处境、被迫承担的任务",
     {"winter": ("time", 2), "snow": ("object", 6), "ground": ("place", 10), "boy": ("person", 13),
      "sledge": ("object", 21), "wood": ("object", 24)},
     [unit("snowfall", 0, 10, 7, "state", {"patient":"snow","location":"ground","time":"winter"}),
      unit("poverty", 11, 13, 12, "state", {"patient":"boy"}),
      unit("obligation", 11, 24, 15, "state", {"experiencer":"boy"}, content=["go"]),
      unit("go", 16, 24, 17, "event", {"agent":"boy","instrument":"sledge"}, act="embedded", content=["fetch"]),
      unit("fetch", 22, 24, 23, "event", {"agent":"boy","patient":"wood"}, act="embedded")]),
    ("已完成的动作、身体感受、愿望及其内容",
     {"boy": ("person", 1), "wood": ("object", 4), "fire": ("object", 28), "home": ("place", 21)},
     [unit("gather", 0, 5, 3, "event", {"agent":"boy","patient":"wood"}, before=["wish"]),
      unit("pack", 6, 8, 7, "event", {"agent":"boy","patient":"wood"}, before=["wish"]),
      unit("wish", 9, 33, 10, "state", {"experiencer":"boy"}, content=["return","light","warm"]),
      unit("cold", 11, 17, 15, "state", {"experiencer":"boy"}),
      unit("return", 18, 23, 20, "event", {"agent":"boy","target":"home"}, act="embedded", mode="desired", polarity="negative"),
      unit("light", 24, 28, 26, "event", {"agent":"boy","patient":"fire"}, act="embedded", mode="desired"),
      unit("warm", 29, 33, 30, "event", {"agent":"boy","patient":"boy"}, act="embedded", mode="desired")]),
    ("动作及动作中发生的发现",
     {"boy": ("person", 1), "snow": ("object", 5), "ground": ("place", 13), "key": ("object", 19)},
     [unit("scrape", 0, 5, 2, "event", {"agent":"boy","patient":"snow"}),
      unit("clear", 6, 13, 11, "event", {"agent":"boy","patient":"ground"}),
      unit("find", 14, 19, 15, "event", {"agent":"boy","patient":"key"}),
      unit("size", 16, 19, 17, "state", {"patient":"key"}),
      unit("gold", 16, 19, 18, "state", {"patient":"key"})]),
    ("人物推断、实际行动、发现",
     {"boy": ("person", 1), "key": ("object", 6), "lock": ("object", 9), "ground": ("place", 17), "chest": ("object", 22)},
     [unit("infer", 0, 12, 2, "state", {"experiencer":"boy"}, content=["near"]),
      unit("near", 3, 12, 11, "relation", {"patient":"lock","target":"key"}, act="embedded"),
      unit("dig", 13, 17, 14, "event", {"agent":"boy","location":"ground"}, before=["find"]),
      unit("find", 18, 22, 19, "event", {"agent":"boy","patient":"chest"}),
      unit("iron", 20, 22, 21, "state", {"patient":"chest"})]),
    ("内心独白、愿望、人物确信的推测",
     {"boy": ("person", 8), "key": ("object", 2), "chest": ("object", 18), "treasure": ("object", 14)},
     [unit("thought", 0, 18, 7, "state", {"experiencer":"boy"}, content=["hope","conviction"]),
      unit("hope", 0, 6, 5, "relation", {"patient":"key","target":"chest"}, act="embedded", mode="desired"),
      unit("conviction", 9, 18, (9,10), "state", {"experiencer":"boy"}, act="embedded", content=["belief"]),
      unit("belief", 11, 18, 12, "state", {"patient":"treasure","location":"chest"}, act="embedded")]),
    ("寻找、当时未发现的结果",
     {"boy": ("person", 0), "hole": ("object", 4)},
     [unit("search", 0, 6, 1, "event", {"agent":"boy"}, content=["not_found"]),
      unit("not_found", 2, 6, 5, "state", {"patient":"hole"}, act="embedded", polarity="negative")]),
    ("后续发现、大小与可见性",
     {"boy": ("person", 2), "hole": ("object", 4)},
     [unit("discover", 0, 4, 3, "event", {"agent":"boy","patient":"hole"}),
      unit("size", 5, 7, 7, "state", {"patient":"hole"}),
      unit("visibility", 8, 12, (11,12), "state", {"patient":"hole"})]),
    ("试验动作、已叙明的匹配结果",
     {"boy": ("person", 0), "key": ("object", 5), "hole": ("object", 7)},
     [unit("try", 0, 2, 1, "event", {"agent":"boy","patient":"key"}, before=["fit"]),
      unit("fit", 3, 8, 6, "relation", {"patient":"key","target":"hole"})]),
    ("实际动作、叙述者面向读者、未来条件、开放结尾",
     {"boy": ("person", 1), "key": ("object", 3), "chest": ("object", 33), "lid": ("object", 20),
      "readers": ("group", 8), "contents": ("object", 28), "once": ("value", 4)},
     [unit("turn", 0, 5, 2, "event", {"agent":"boy","patient":"key","value":"once"}),
      unit("wait", 6, 33, 10, "intention", {"agent":"readers"}, mode="intended",
           condition=["unlock","open"], consequence=["learn"]),
      unit("unlock", 11, 16, 15, "event", {"agent":"boy","patient":"chest"}, act="embedded"),
      unit("open", 17, 20, 18, "event", {"agent":"boy","patient":"lid"}, act="embedded"),
      unit("learn", 21, 33, 25, "event", {"experiencer":"readers","target":"contents"}, act="embedded")]),
]


def packet_for(text, specification, known):
    words = list(re.finditer(r"\S+", text))
    nodes, units = [], []

    def span(first, last, *, trim=False):
        start, end = words[first].start(), words[last].end()
        if trim:
            while text[start] in ',.;:"!?':
                start += 1
            while text[end - 1] in ',.;:"!?':
                end -= 1
        quote = text[start:end]
        return {"quote":quote, "occurrence":text[:start].count(quote)}

    for key, (kind, index) in specification[1].items():
        node = {"id":key, "kind":kind, **span(index, index, trim=True)}
        if key == "lid":
            node["relative_to"] = "chest"
        if key in known:
            node["ref"] = known[key]
        nodes.append(node)
    for label, first, last, pred, form, roles, act, mode, polarity, links in specification[2]:
        pos = pred if isinstance(pred, tuple) else (pred,pred)
        predicate = "verb_" + label
        nodes.append({"id":predicate, "kind":"concept", **span(*pos, trim=True)})
        units.append({"id":label, **span(first,last), "act":act, "form":form, "mode":mode, "polarity":polarity,
                      "roles":roles, "predicate":predicate, "links":links})
    return {"nodes":nodes, "units":units}


def run():
    lines = sentences()
    rows, known, state = [], {}, initial()
    with tempfile.TemporaryDirectory() as directory:
        subject = Subject(Path(directory))
        try:
            for i, (text, spec) in enumerate(zip(lines, READINGS), 1):
                source = f"golden-key-{i:02d}"
                k, session = subject.k, subject.session
                raw = k.ingest(session,source,text,origin="document",intake_only=True,world=WORLD)
                with k.db._get_connection() as conn:
                    stored = conn.execute("SELECT material,graph_json FROM information_intake_v1 WHERE session_id=? AND source_id=?",
                                          (session,source)).fetchone()
                assert stored[0] == text and stored[1] is None and raw["status"] == "model_paused"
                catalog = reference_catalog(state,WORLD,i)
                packet = packet_for(text,spec,known)
                # Any exactly repeated predicate label here is a previous predicate only
                # if it has an explicitly established reference; otherwise leave it local.
                for node in packet["nodes"]:
                    if node["id"].startswith("verb_") and any(t["label"] == node["quote"] and
                            "roles_seen" in t for t in catalog.values()):
                        node["identity"] = "new"
                def supplied(*args):
                    args[-1](packet)
                    return {"status":"interpreted","proposal":packet,"call_id":"supplied-annotation-"+source}
                with patch.object(k.symbolizer,"_request",side_effect=supplied):
                    result = read_information(k.symbolizer,session,source,text,"document",None,WORLD,catalog=catalog)
                graph = result["graph"]
                handled = incorporate(state,graph,text,source,WORLD,None,i)
                for j, name in enumerate(spec[1], 1):
                    known.setdefault(name,"term_"+ident([source,f"n{j}"]))
                replay = k.ingest(session,source,text,origin="document",intake_only=True,world=WORLD)
                assert replay["graph"] == graph and replay["model_calls"] == 0
                rows.append({"sentence":i,"type":spec[0],"sentence_sha256":sha256(text.encode()).hexdigest(),
                             "verbatim_source_stored":True,"unassisted_status":raw["status"],
                             "supplied_annotation_status":result["status"],"world":WORLD,"graph":graph,
                             "unit_labels":[u["id"] for u in packet["units"]],
                             "reasoning_handled":sorted(handled),"replay_model_calls":replay["model_calls"]})
                if i == 5:
                    incorrect = deepcopy(packet)
                    units = {unit["id"]:unit for unit in incorrect["units"]}
                    del units["conviction"]["links"]["content"]
                    units["belief"]["act"] = "tell"
                    wrong_graph = compile_graph(text,incorrect,"document",catalog)
                    control_state = initial()
                    promoted = incorporate(control_state,wrong_graph,text,"wrong-scope-control",WORLD,None,i)
                    belief_id = "p" + str(list(units).index("belief") + 1)
                    assert belief_id not in handled and belief_id in promoted
                    invented = deepcopy(packet)
                    invented["nodes"][3]["quote"] = "diamonds"
                    try:
                        compile_graph(text,invented,"document",catalog)
                    except ValueError as error:
                        invented_error = str(error)
                    else:
                        raise AssertionError("unattested word accepted")
            assert all(m["world"] == WORLD for m in state["memories"].values())
            return {"source":PAGE,"edition":"Margaret Hunt, 1884, vol. 2, printed p. 359, tale 200",
                    "method":"Original English, offline default intake, then supplied annotations and explicit coreference bindings. No provider or cognitive worker ticks.",
                    "sentences":rows,"memory_count":len(state["memories"]),"outgoing_messages":len(subject.messages()),
                    "negative_controls":{"invented_diamonds_error":invented_error,"misattributed_treasure_passed_structure_check":True,
                                         "misattributed_treasure_entered_fiction_memory_in_separate_control":belief_id in promoted}}
        finally:
            subject.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(run(),ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
