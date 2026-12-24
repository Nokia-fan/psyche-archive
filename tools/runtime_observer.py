"""Read-only short observation of a local autonomy acceptance snapshot endpoint.

This utility records samples only. It is not an autonomy certification tool.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request


MAX_RESPONSE_BYTES = 1024 * 1024
SNAPSHOT_PATH = "/api/autonomy/acceptance/snapshot"


def _validate_url(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "http" or parsed.username is not None or parsed.password is not None:
        raise ValueError("url must be local http without userinfo")
    if parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise ValueError("url host must be 127.0.0.1 or localhost")
    try:
        if parsed.port is None or not 1 <= parsed.port <= 65535:
            raise ValueError("url must include a valid port")
    except ValueError as exc:
        raise ValueError("url must include a valid port") from exc
    if parsed.path != SNAPSHOT_PATH or parsed.query or parsed.fragment:
        raise ValueError("url must be the complete snapshot endpoint")


def _fetch(url):
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        response = urllib.request.urlopen(request, timeout=3)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        status = response.status
        data = response.read(MAX_RESPONSE_BYTES + 1)
    if len(data) > MAX_RESPONSE_BYTES:
        raise ValueError("response_too_large")
    if not 200 <= status < 300:
        raise urllib.error.HTTPError(url, status, "snapshot request failed", None, None)
    return status, json.loads(data.decode("utf-8"))


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def observe(url, duration_sec, interval_sec, out_dir, fetch=None, clock=None, sleep=None):
    """Collect local HTTP snapshot samples into a new directory and return summary."""
    _validate_url(url)
    try:
        duration = float(duration_sec)
        interval = float(interval_sec)
    except (TypeError, ValueError) as exc:
        raise ValueError("duration and interval must be positive numbers") from exc
    if duration <= 0 or interval <= 0:
        raise ValueError("duration and interval must be positive numbers")

    output = Path(out_dir)
    if output.exists():
        raise ValueError("output directory already exists")
    output.mkdir(parents=True)
    fetch = fetch or _fetch
    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    start = clock()
    samples = 0
    failures = 0
    expected = int((duration + 1e-9) // interval) + 1
    jsonl_path = output / "samples.jsonl"

    with jsonl_path.open("x", encoding="utf-8", newline="\n") as stream:
        while True:
            elapsed = max(0.0, clock() - start)
            if samples and elapsed > duration:
                break
            record = {
                "sampled_at": _utc_now(),
                "elapsed_monotonic": elapsed,
                "http_status": None,
                "snapshot": None,
                "error_type": None,
            }
            try:
                status, snapshot = fetch(url)
                record["http_status"] = status
                record["snapshot"] = snapshot
            except Exception as exc:  # Preserve each observation failure as a sample.
                failures += 1
                record["http_status"] = getattr(exc, "code", None)
                record["error_type"] = type(exc).__name__
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            stream.flush()
            samples += 1

            next_target = samples * interval
            final_wait = next_target > duration + 1e-9
            target_elapsed = duration if final_wait else next_target
            remaining = target_elapsed - (clock() - start)
            while remaining > 1e-9:
                segment = min(1.0, remaining)
                sleep(segment)
                remaining = target_elapsed - (clock() - start)
            if final_wait:
                break

    elapsed_total = max(0.0, clock() - start)
    summary = {
        "scope": "observation_only_not_behavior_certification",
        "elapsed_sec": elapsed_total,
        "sample_count": samples,
        "failed_sample_count": failures,
        "missing_samples": max(0, expected - samples),
        "status": "OBSERVATION_ERRORS" if failures else "OBSERVED",
    }
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--duration-sec", required=True, type=float)
    parser.add_argument("--interval-sec", required=True, type=float)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv)
    if args.duration_sec <= 0 or args.interval_sec <= 0:
        parser.error("duration-sec and interval-sec must be positive")
    try:
        summary = observe(args.url, args.duration_sec, args.interval_sec, args.out_dir)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if summary["failed_sample_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
