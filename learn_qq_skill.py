"""Verify and activate an operator-approved QQ skill using two local test gateways."""
import argparse
import json
import os
from pathlib import Path

from psyche.onebot_learner import LocalOneBotTransport, OneBotLearner
from psyche.persistence import PsycheDatabase


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="SQLite database used by the intended Psyche instance")
    parser.add_argument("--docs", required=True, type=Path, help="OneBot operation documentation (UTF-8)")
    parser.add_argument("--bot-url", required=True)
    parser.add_argument("--bot-qq", required=True)
    parser.add_argument("--peer-url", required=True)
    parser.add_argument("--peer-qq", required=True)
    parser.add_argument("--verify-test-accounts", action="store_true", required=True,
                        help="Confirm these two test accounts can exchange verification messages")
    args = parser.parse_args()
    learner = OneBotLearner(PsycheDatabase(args.db))
    try:
        analysis = learner.learn_from_documentation(args.docs.read_text(encoding="utf-8-sig"))
        skill = learner.verify_and_activate(
            analysis,
            bot=LocalOneBotTransport(args.bot_url, os.getenv("PSYCHE_QQ_TOKEN", "")),
            peer=LocalOneBotTransport(args.peer_url, os.getenv("PSYCHE_QQ_TEST_PEER_TOKEN", "")),
            bot_qq=args.bot_qq, peer_qq=args.peer_qq,
        )
    except (OSError, ValueError, TypeError) as error:
        parser.exit(1, f"Verification stopped: {type(error).__name__}. Check documentation, gateway and test accounts.\n")
    print(json.dumps({"skill_id": skill.skill_id, "evidence": skill.verification}, ensure_ascii=False))


if __name__ == "__main__":
    main()
