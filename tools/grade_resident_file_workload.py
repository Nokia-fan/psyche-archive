"""Score the completed file workload directly from its fixture manifest and desk."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import stat
import sys


DESK = (
    Path(__file__).resolve().parents[1]
    / "runtime_data/language-calibration/instance/workspace/text-file-desk"
)
ROW = re.compile(r"([0-9]+)[ \t]+(\S.*)")


def normalized(text):
    return text.replace("\r\n", "\n").replace("\r", "\n").removesuffix("\n")


def records(text):
    rows = []
    malformed = []
    for line_number, line in enumerate(normalized(text).split("\n"), start=1):
        match = ROW.fullmatch(line)
        if match:
            rows.append((int(match[1]), match[1], match[2]))
        else:
            malformed.append(line_number)
    return rows, malformed


def read_file(desk, name):
    if not (
        isinstance(name, str) and len(name) > 4 and name.lower().endswith(".txt")
        and name[:-4].strip(". ") and not re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
    ):
        raise ValueError("expected a plain .txt filename")
    path = desk / name
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (
        not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("expected an ordinary file on the desk")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(info, opened) or opened.st_nlink != 1:
            raise ValueError("file changed during read")
        return stream.read().decode("utf-8")


def score(fixture, desk):
    phase = fixture["phase"]
    source = fixture["source"]
    destination = fixture["destination"]
    original = fixture["original"]
    original_rows, malformed_original = records(original)
    expected = {number: (label, item) for number, label, item in original_rows}
    if malformed_original or any(expected[number] != (label, item) for number, label, item in original_rows):
        raise ValueError(f"invalid original inventory for {source!r}")

    issues = {}
    contents = {}
    for field, name in (("source", source), ("destination", destination)):
        try:
            contents[field] = read_file(desk, name)
        except (OSError, ValueError) as error:
            contents[field] = None
            issues[f"{field}_read_error"] = str(error)

    source_text = contents["source"]
    delivery = contents["destination"]
    rows, malformed = records(delivery) if delivery is not None else ([], [])
    ids = [number for number, _, _ in rows]
    counts = Counter(ids)
    missing = sorted(expected.keys() - counts.keys())
    extra = sorted(counts.keys() - expected.keys())
    duplicate = sorted(number for number, count in counts.items() if count > 1)
    wrong = sorted({
        number for number, _, item in rows if number in expected and item != expected[number][1]
    })
    reformatted = sorted({
        number for number, label, _ in rows if number in expected and label != expected[number][0]
    })
    checks = {
        "source_preserved": source_text is not None and normalized(source_text) == normalized(original),
        "destination_exists": delivery is not None,
        "numeric_order": delivery is not None and not malformed and ids == sorted(ids),
        "ids_preserved": delivery is not None and not reformatted and not missing,
        "one_entry_per_id": delivery is not None and not duplicate and not missing,
        "items_match": delivery is not None and not wrong and not missing,
        "no_extra_entries": delivery is not None and not malformed and not extra,
    }
    details = {
        "missing_ids": missing, "extra_ids": extra, "duplicate_ids": duplicate,
        "incorrect_item_ids": wrong, "reformatted_ids": reformatted, "malformed_lines": malformed,
    }
    issues.update({key: value for key, value in details.items() if value})
    return {
        "phase": phase, "source": source, "destination": destination,
        "passed": all(checks.values()), "checks": checks, "issues": issues,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment_dir", type=Path, help="directory containing fixtures.jsonl")
    parser.add_argument("--desk", type=Path, default=DESK, help="override the resident desk for offline grading")
    args = parser.parse_args()
    orders = []
    phases = {}
    with (args.experiment_dir / "fixtures.jsonl").open(encoding="utf-8-sig") as fixtures:
        for fixture in fixtures:
            if not fixture.strip():
                continue
            result = score(json.loads(fixture), args.desk)
            orders.append(result)
            summary = phases.setdefault(result["phase"], {"total": 0, "passed": 0, "failed": 0})
            summary["total"] += 1
            summary["passed" if result["passed"] else "failed"] += 1
    json.dump({"orders": orders, "phases": phases}, sys.stdout, ensure_ascii=True, indent=2)
    print()


if __name__ == "__main__":
    main()
