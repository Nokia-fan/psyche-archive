"""Compare contextual reference mapping with the previous reader on held-out nonfiction and fiction."""
import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from psyche.article_genre import ArticleGenreMemory
from tools.probe_article_genre import DATA, LESSONS, FACETS, model_identity, teach_batch

NEGATIVES = DATA.with_name("article_nonfairy_contexts.json")
TRANSFER = DATA.with_name("article_reference_transfer.json")
CONTROLS = DATA.with_name("article_genre_unseen.json")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def verify_mapping(text, mapping):
    spans = [("form", "start", "end"), ("evidence", "evidence_start", "evidence_end"),
             ("referent", "referent_start", "referent_end")]
    if mapping.get("source_role") is not None:
        spans.append(("source_role", "source_start", "source_end"))
    for field, start, end in spans:
        if mapping[field] is None:
            assert field == "referent" and mapping[start] is None and mapping[end] is None, mapping
        else:
            assert 0 <= mapping[start] < mapping[end] <= len(text) and text[mapping[start]:mapping[end]] == mapping[field], mapping


def compare(old, new, samples, *, published=False):
    rows = []
    for item in samples:
        text = item["text"]
        before = old.assess(text)
        after = new.assess(text)
        mappings = after["reference_mappings"]
        for mapping in mappings:
            verify_mapping(text, mapping)
        row = {"id": item["id"], "group": item.get("group"), "expected": {k: item[k] for k in FACETS},
               "before": {k: before["facets"][k]["verdict"] for k in FACETS},
               "after": {k: after["facets"][k]["verdict"] for k in FACETS},
               "fairy_reason": after["facets"]["fairy_tale"]["reason"],
               "body_sha256": sha256(text.encode()).hexdigest(), "mappings": len(mappings)}
        if published:
            row.update(title=item["title"], url=item["url"], characters=len(text))
        else:
            row["reference_mappings"] = mappings
        rows.append(row)
    counts = {}
    for version in ("before", "after"):
        cells = Counter((r["expected"]["fairy_tale"], r[version]["fairy_tale"]) for r in rows)
        counts[version] = {expected: {v: cells[expected, v] for v in ("yes","no","unknown")}
                           for expected in ("yes","no","unknown") if any(a == expected for a, _ in cells)}
    return {"articles": len(rows), "fairy_confusion": counts, "rows": rows}


def check_referents(rows, checks):
    by_id = {r["id"]: r for r in rows}
    results = []
    for check in checks:
        actual = [m["referent"] for m in by_id[check["id"]]["reference_mappings"] if m["form"] == check["form"]]
        expected = check["expected_referent"]
        results.append({**check, "returned": actual, "exact_match": expected in actual,
                        "longer_span_contains_expected": any(value and value != expected and expected in value for value in actual),
                        "only_expected_referent": set(actual) == {expected}})
    return results


def run(published_file, fresh_file=None, audit_file=None):
    lessons = load(LESSONS)
    corpus = load(NEGATIVES)
    transfer = load(TRANSFER)
    controls = load(CONTROLS)["final"]
    published = load(published_file)["final"] if published_file else []
    extra_sets = [(key, path, load(path)) for key, path in (("fresh", fresh_file), ("audit", audit_file)) if path]
    all_texts = [row["text"].strip() for row in lessons + corpus["final"] + transfer["final"] +
                 controls + published]
    for _, _, dataset in extra_sets:
        all_texts.extend(row["text"].strip() for row in dataset["final"])
    assert len(all_texts) == len(set(all_texts))
    with closing(sqlite3.connect(":memory:")) as db:
        old = ArticleGenreMemory(db, reference_mapping=False)
        teach_batch(old, lessons)
        new = ArticleGenreMemory(db)
        negatives = compare(old, new, corpus["final"])
        word_senses = compare(old, new, transfer["final"])
        checks = check_referents(negatives["rows"], corpus.get("mapping_checks", []))
        report = {**model_identity(),
                "training_articles": len(lessons), "training_sha256": sha256(LESSONS.read_bytes()).hexdigest(),
                "test_sha256": sha256(NEGATIVES.read_bytes()).hexdigest(),
                "sense_transfer_sha256": sha256(TRANSFER.read_bytes()).hexdigest(), "sense_transfer": word_senses,
                "sense_transfer_checks": check_referents(word_senses["rows"], transfer["mapping_checks"]),
                "negative_set": negatives, "mapping_checks": checks, "published": compare(old,new,published,published=True),
                "previous_mixed_controls": compare(old,new,controls)}
        for key, path, dataset in extra_sets:
            report[key + "_sha256"] = sha256(path.read_bytes()).hexdigest()
            report[key] = compare(old, new, dataset["final"])
            report[key + "_mapping_checks"] = check_referents(report[key]["rows"], dataset["mapping_checks"])
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--published", type=Path)
    parser.add_argument("--fresh", type=Path)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run(args.published, args.fresh, args.audit)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print({name: item["fairy_confusion"] for name, item in report.items()
           if isinstance(item, dict) and "fairy_confusion" in item})
