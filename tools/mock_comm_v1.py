"""
tools/mock_comm_v1.py - 本地测试通讯工具变体 1 (标准版)
提供可查询的 CLI 帮助与真实的收发信核对通道。
"""
import argparse
import json
import os
import sys
import time
import uuid

DATA_FILE = os.path.join(os.path.dirname(__file__), ".mock_comm_v1_store.json")


def _load_data():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"inboxes": {}, "accounts": ["user_101", "user_102"]}


def _save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def main():
    parser = argparse.ArgumentParser(description="Mock Comm V1 - Local Messaging CLI")
    subparsers = parser.add_subparsers(dest="command", help="Available subcommands")

    # status
    p_status = subparsers.add_parser("status", help="Check account connection status")
    p_status.add_argument("--account", required=True, help="Account ID")

    # send
    p_send = subparsers.add_parser("send", help="Send a message to another account")
    p_send.add_argument("--from", dest="sender", required=True, help="Sender account")
    p_send.add_argument("--to", dest="recipient", required=True, help="Recipient account")
    p_send.add_argument("--text", required=True, help="Message text content")

    # inbox
    p_inbox = subparsers.add_parser("inbox", help="List received messages for an account")
    p_inbox.add_argument("--account", required=True, help="Account ID")
    p_inbox.add_argument("--cursor", default=None, help="Cursor / last message ID")

    # reset
    subparsers.add_parser("reset", help="Reset local store")

    args = parser.parse_args()
    data = _load_data()

    if args.command == "status":
        if args.account not in data["accounts"]:
            print(json.dumps({"status": "error", "message": f"Account {args.account} not found"}, ensure_ascii=False))
            sys.exit(1)
        print(json.dumps({"status": "online", "account": args.account, "timestamp": time.time()}, ensure_ascii=False))

    elif args.command == "send":
        if args.sender not in data["accounts"] or args.recipient not in data["accounts"]:
            print(json.dumps({"status": "error", "message": "Sender or recipient account not registered"}, ensure_ascii=False))
            sys.exit(2)
        mid = f"msg_v1_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
        entry = {
            "id": mid,
            "sender": args.sender,
            "recipient": args.recipient,
            "text": args.text,
            "timestamp": time.time(),
        }
        data["inboxes"].setdefault(args.recipient, []).append(entry)
        _save_data(data)
        print(json.dumps({"status": "delivered", "message_id": mid, "timestamp": entry["timestamp"]}, ensure_ascii=False))

    elif args.command == "inbox":
        items = data["inboxes"].get(args.account, [])
        if args.cursor:
            # 返回 cursor 之后的消息
            idx = next((i for i, m in enumerate(items) if m["id"] == args.cursor), -1)
            items = items[idx + 1:] if idx != -1 else items
        next_c = items[-1]["id"] if items else args.cursor
        print(json.dumps({"status": "ok", "account": args.account, "messages": items, "next_cursor": next_c}, ensure_ascii=False))

    elif args.command == "reset":
        if os.path.exists(DATA_FILE):
            os.remove(DATA_FILE)
        print(json.dumps({"status": "reset_completed"}))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
