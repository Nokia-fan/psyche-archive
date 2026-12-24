"""Blind article-reading evaluation. No evaluation text is ever submitted as a lesson."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from psyche.article_genre import ArticleGenreMemory
from psyche.article_reading import LESSONS
from psyche.article_semantics import ASSETS, MODEL_REVISION, get_article_encoder

DATA = Path(__file__).with_name("data") / "article_genre_holdout.json"
FACETS = ("fairy_tale", "popular_science")
VALUES = ("yes", "no", "unknown")


def model_identity():
    has_semantics = get_article_encoder() is not None
    return {"model_sha256": sha256((LESSONS.parents[1]/"article_genre.py").read_bytes()).hexdigest(),
            "reference_code_sha256": sha256((LESSONS.parents[1]/"article_reference.py").read_bytes()).hexdigest(),
            "encoder_code_sha256": sha256((LESSONS.parents[1]/"article_semantics.py").read_bytes()).hexdigest(),
            "encoder_revision": MODEL_REVISION if has_semantics else None,
            "encoder_weights_sha256": sha256((ASSETS/"model.onnx").read_bytes()).hexdigest() if has_semantics else None}


def evaluate(memory, cases, *, keep_evidence=False):
    rows = []
    for item in cases:
        result = memory.assess(item["text"])
        row = {"id": item["id"], "expected": {k: item[k] for k in FACETS},
               "actual": {k: result["facets"][k]["verdict"] for k in FACETS}}
        if keep_evidence:
            row["facets"] = result["facets"]
        for facet in FACETS:
            for e in result["facets"][facet].get("evidence", []):
                assert e["text"] == item["text"][e["start"]:e["end"]], (item["id"], e)
        rows.append(row)
    return rows


def metrics(rows):
    counts = {}
    for facet in FACETS:
        cells = Counter((r["expected"][facet], r["actual"][facet]) for r in rows)
        counts[facet] = {"n":len(rows), "correct":sum(cells[v,v] for v in VALUES),
                         "confusion":{a:{b:cells[a,b] for b in VALUES} for a in VALUES}}
    dual = [r for r in rows if all(r["expected"][k] == "yes" for k in FACETS)]
    counts["both_positive"] = {"n":len(dual), "correct":sum(r["actual"]==r["expected"] for r in dual)}
    return counts


def gates(results):
    # Abstentions on definite cases count as misses. Evaluated on a sealed split.
    fairy = results["fairy_tale"]
    matrix = fairy["confusion"]
    dual = results["both_positive"]
    return {"fairy_all_at_least_80_percent": fairy["correct"] >= .8 * fairy["n"],
            "fairy_yes_and_no_recall_at_least_75_percent": all(
                sum(matrix[v].values()) and matrix[v][v] >= .75 * sum(matrix[v].values()) for v in ("yes","no")),
            "ambiguous_fairy_abstains_majority": (matrix["unknown"]["unknown"] > .5 * sum(matrix["unknown"].values())
                                                   if sum(matrix["unknown"].values()) else None),
            "science_tales_recognized_on_both_facets_majority": dual["n"] > 0 and dual["correct"] > .5 * dual["n"]}


def teach_batch(memory, rows):
    for row in rows:
        memory.teach(row["id"],row["text"],{key:row[key] for key in FACETS})


def run(split, test_file=DATA):
    lessons = json.loads(LESSONS.read_text(encoding="utf-8"))
    cases = json.loads(test_file.read_text(encoding="utf-8"))[split]
    assert len({x["text"] for x in lessons+cases}) == len(lessons)+len(cases)
    assert not ({x["id"] for x in lessons} & {x["id"] for x in cases})
    with TemporaryDirectory() as folder:
        db_path = Path(folder)/"learner.sqlite"
        snapshots = []
        for batch in [0]+sorted({row["lesson"] for row in lessons}):
            start = perf_counter()
            conn = sqlite3.connect(db_path)
            try:
                with conn:
                    memory = ArticleGenreMemory(conn)
                    if batch:
                        teach_batch(memory,[r for r in lessons if r["lesson"] == batch])
                    rows = evaluate(memory,cases,keep_evidence=True)
                    snapshots.append({"lesson":batch,
                                      "cumulative_teaching_articles":sum(r["lesson"] <= batch for r in lessons),
                                      "seconds_including_assessment":round(perf_counter() - start, 3),
                                      "metrics":metrics(rows)})
            finally:
                conn.close()
        # Reopen in a fresh interpreter with no in-memory examples, vectors or model weights from the first.
        worker = (
            "from tools.probe_article_genre import *\n"
            "with sqlite3.connect(sys.argv[1]) as db:\n"
            "    cases = json.loads(Path(sys.argv[2]).read_text(encoding='utf-8'))[sys.argv[3]]\n"
            "    print(json.dumps(evaluate(ArticleGenreMemory(db), cases, keep_evidence=True)))"
        )
        replay = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", worker,
                                 str(db_path), str(test_file.resolve()), split],
                                check=True, stdout=subprocess.PIPE, cwd=LESSONS.parents[2])
        assert json.loads(replay.stdout) == rows, "fresh process produced different assessments"
        rng = random.Random(71833)
        shuffled = [{**r} for r in lessons]
        paired = [{k:r[k] for k in FACETS} for r in shuffled]
        rng.shuffle(paired)
        for row, labels in zip(shuffled, paired):
            row.update(labels)
        conn = sqlite3.connect(":memory:")
        try:
            memory = ArticleGenreMemory(conn)
            teach_batch(memory,shuffled)
            control = metrics(evaluate(memory,cases))
        finally:
            conn.close()
    return {"split":split,"teaching_articles":len(lessons),"holdout_articles":len(cases),
            "training_sha256":sha256(LESSONS.read_bytes()).hexdigest(),"holdout_sha256":sha256(test_file.read_bytes()).hexdigest(),
            **model_identity(), "fresh_interpreter_replay":True,
            "stages":snapshots, "shuffled_label_control":control,"after_reopen_identical":True,
            "gates":gates(metrics(rows)),"rows":rows}


def check_public_texts(directory):
    """Strip page chrome and bylines. The external publisher's metadata is for scoring only."""
    from lxml import html
    from psyche.article_reading import article_memory
    inputs = [
        ("yeseed","一粒种子","https://www.mj.org.cn/mjfc/mjyy/wxzp/202206/t20220601_252492.htm",
         "utf8",'//*[contains(@class,"TRS_Editor")]//p', 0, 20, "yes","no"),
        ("yescarecrow","稻草人","https://www.mj.org.cn/mjfc/mjzp/mjfcwx/201203/t20120308_136447.htm",
         "gb18030",'//*[@id="content1"]//p', 0, 35, "yes","no"),
        ("astronomy","历书科普问题解答·月食是怎样发生的",
         "https://pmo.cas.cn/xwdt2019/kpdt2019/202203/t20220317_6399980.html",
         "utf8",'//*[contains(@class,"TRS_Editor")]//p', 68, 69, "no","yes"),
        ("lotus","荷花是如何做到出淤泥而不染的？",
         "https://syb.cas.cn/kxpj_160542/kpwz/201912/t20191204_5448843.html",
         "utf8",'//*[contains(@class,"TRS_Editor")]//p', 0, 48, "no","yes"),
    ]
    conn = sqlite3.connect(":memory:")
    try:
        memory = article_memory(conn)
        rows = []
        for id,title,url,encoding,selector,first,end,fairy,science in inputs:
            path = directory / f"psyche-genre-{id}.html"
            root = html.fromstring(path.read_bytes().decode(encoding))
            selected = root.xpath(selector)[first:end]
            paragraphs = [content for p in selected if (content := p.text_content().strip())]
            if len(selected) != end - first or not paragraphs:
                raise ValueError("publisher page layout changed: " + id)
            text = "\n".join(paragraphs)
            result = memory.assess(text)
            rows.append({"title":title,"url":url,"characters":len(text),"paragraphs":len(paragraphs),
                         "text_sha256":sha256(text.encode()).hexdigest(),"expected":dict(zip(FACETS,(fairy,science))),
                         "actual":{facet:result["facets"][facet]["verdict"] for facet in FACETS}})
        return {**model_identity(),
                "training_sha256":sha256(LESSONS.read_bytes()).hexdigest(), "public_texts":rows}
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--split",choices=("development","final"))
    mode.add_argument("--public-html-dir",type=Path)
    parser.add_argument("--cases",type=Path,default=DATA)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    report = check_public_texts(args.public_html_dir) if args.public_html_dir else run(args.split,args.cases)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report["public_texts"] if args.public_html_dir else
                     {"final":report["stages"][-1], "gates":report["gates"]},ensure_ascii=False))
