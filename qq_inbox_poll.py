"""Recover missed private messages through the signed QQ inbound endpoint."""

import argparse
import hashlib
import hmac
import json
import time
from pathlib import Path
from urllib.request import Request, urlopen


def call(url, payload, headers, timeout=8):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(url, data=body, headers={"Content-Type": "application/json", **headers})
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path)
    parser.add_argument("--after", type=int, required=True, help="Oldest accepted Unix timestamp")
    args = parser.parse_args()
    network = json.loads(args.config.read_text(encoding="utf-8-sig"))["network"]
    listener = next(item for item in network["httpServers"] if item["name"] == "psyche-local")
    callback = next(item for item in network["httpClients"] if item["name"] == "psyche-inbound")
    onebot = f"http://127.0.0.1:{listener['port']}"
    auth = {"Authorization": "Bearer " + listener["token"]}
    with urlopen(callback["url"].rsplit("/", 1)[0] + "/status", timeout=8) as response:
        device = json.load(response)["device_status"]
    if device["is_mock"]:
        raise RuntimeError("QQ inbox requires a live device")
    contact, = device["allowed_users"]
    account = str(device["bot_qq"])
    seen = set()
    while True:
        try:
            result = call(onebot + "/get_friend_msg_history", {"user_id": int(contact), "count": 50}, auth)
            if result.get("status") != "ok":
                raise RuntimeError("OneBot history request failed")
            for message in sorted(result["data"]["messages"], key=lambda row: row["time"]):
                message_id = message.get("message_id")
                if (message_id is None or message_id in seen or message["time"] < args.after
                        or str(message.get("sender", {}).get("user_id")) != contact):
                    continue
                event = {**message, "post_type": "message", "message_type": "private",
                         "self_id": account, "user_id": contact}
                body = json.dumps(event, ensure_ascii=False).encode("utf-8")
                digest = hmac.new(callback["token"].encode(), body, hashlib.sha1).hexdigest()
                reply = call(callback["url"], event, {"X-Signature": "sha1=" + digest}, timeout=120)
                if reply.get("status") == "error":
                    raise RuntimeError("Kernel rejected recovered message")
                seen.add(message_id)
                print("QQ inbox", message_id, reply.get("status"), reply.get("delivery_status"), flush=True)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            print("QQ inbox poll failed:", type(exc).__name__, flush=True)
        time.sleep(3)


if __name__ == "__main__":
    main()
