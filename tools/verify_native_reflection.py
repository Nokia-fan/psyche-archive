"""Run short offline observations on fresh SQLite copies and a resumed copy."""
import argparse
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from tools.blackbox_cognition import Subject
from tools.observe_native_hour import run, write


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=["reading", "numeric", "empty", "restart", "restart-numeric"])
    parser.add_argument("output", type=Path)
    parser.add_argument("--seconds", type=int, default=12)
    args = parser.parse_args()
    if args.seconds < 1:
        parser.error("seconds must be positive")

    attempts = Counter()

    def block(name):
        def blocked(*args, **kwargs):
            attempts[name] += 1
            raise AssertionError(f"offline experiment blocked {name}")
        return blocked

    lab = Path("runtime_data/native-kernel-web")
    case = args.case
    root = args.output
    root.mkdir(parents=True, exist_ok=True)
    source = {
        "reading": Path("runtime_data/unattended-concerns-20261119-release/reading-0/seed/subject"),
        "numeric": None,
        "empty": root / "empty-seed",
        "restart": root / "reading/instance",
        "restart-numeric": root / "numeric/instance",
    }[case]
    with (
        patch("socket.socket.connect", side_effect=block("socket.connect")),
        patch("socket.socket.connect_ex", side_effect=block("socket.connect_ex")),
        patch("socket.getaddrinfo", side_effect=block("socket.getaddrinfo")),
        patch("urllib.request.urlopen", side_effect=block("urllib.urlopen")),
        patch("psyche.ego_agent.EgoAgent._try_model", side_effect=block("language_model")),
    ):
        if case == "empty":
            subject = Subject(source)
            subject.close()
        run(lab, root / case, args.seconds, source, sample_seconds=2)
    write(root / case / "offline_checks.json", {"blocked_attempts": dict(attempts)})
    if attempts:
        raise RuntimeError(f"unexpected outbound attempts: {dict(attempts)}")


if __name__ == "__main__":
    main()
