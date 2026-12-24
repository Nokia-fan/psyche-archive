"""
tools/mock_comm_v2.py - 本地测试通讯工具变体 2 (短参数风格)
命令名与参数均不同于变体 1 (ping/post/pull 与 -a/-s/-r/-m/-c)，用于检验陌生工具自适应能力。
"""
import argparse
import json
import os
import sys
import time
import uuid

DATA_FILE = os.path.join(os.path.dirname(__file__), ".mock_comm_v2_store.json")


def _load_data():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"mailbox": {}, "valid_nodes": ["node_alpha", "node_beta"]}


def _save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def main():
    parser = argparse.ArgumentParser(description="Mock Comm V2 - Alternate Node Protocol")
    subparsers = parser.add_subparsers(dest="action", help="Node Actions")

    # ping
    p_ping = subparsers.add_parser("ping", help="Probe node connectivity")
    p_ping.add_argument("-a", "--agent", required=True, help="Agent/Node ID")

    # post
    p_post = subparsers.add_parser("post", help="Post packet to node")
    p_post.add_argument("-s", "--source", required=True, help="Source node")
    p_post.add_argument("-r", "--remote", required=True, help="Remote node")
    p_post.add_argument("-m", "--msg", required=True, help="Packet body message")

    # pull
    p_pull = subparsers.add_parser("pull", help="Pull packets for node")
    p_pull.add_argument("-a", "--agent", required=True, help="Agent/Node ID")
    p_pull.add_argument("-c", "--cursor", default=None, help="Packet cursor")

    # purge
    subparsers.add_parser("purge", help="Purge node store")

    args = parser.parse_args()
    data = _load_data()

    if args.action == "ping":
        if args.agent not in data["valid_nodes"]:
            print(json.dumps({"res": "err", "detail": f"Unknown node {args.agent}"}, ensure_ascii=False))
            sys.exit(1)
        print(json.dumps({"res": "ready", "agent": args.agent, "epoch": time.time()}, ensure_ascii=False))

    elif args.action == "post":
        if args.source not in data["valid_nodes"] or args.remote not in data["valid_nodes"]:
            print(json.dumps({"res": "err", "detail": "Invalid node routing"}, ensure_ascii=False))
            sys.exit(2)
        pid = f"pkt_v2_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
        packet = {
            "packet_id": pid,
            "source": args.source,
            "remote": args.remote,
            "payload": args.msg,
            "ts": time.time(),
        }
        data["mailbox"].setdefault(args.remote, []).append(packet)
        _save_data(data)
        print(json.dumps({"res": "posted", "packet_id": pid, "ts": packet["ts"]}, ensure_ascii=False))

    elif args.action == "pull":
        items = data["mailbox"].get(args.agent, [])
        if args.cursor:
            idx = next((i for i, m in enumerate(items) if m["packet_id"] == args.cursor), -1)
            items = items[idx + 1:] if idx != -1 else items
        next_c = items[-1]["packet_id"] if items else args.cursor
        print(json.dumps({"res": "ok", "agent": args.agent, "packets": items, "next_cursor": next_c}, ensure_ascii=False))

    elif args.action == "purge":
        if os.path.exists(DATA_FILE):
            os.remove(DATA_FILE)
        print(json.dumps({"res": "purged"}))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
