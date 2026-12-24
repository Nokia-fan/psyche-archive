import socket
import hashlib
import base64
import json
import urllib.request
import time
import struct
import os

def simple_ws_connect(ws_url):
    # parse ws://127.0.0.1:9222/devtools/page/...
    url_clean = ws_url.replace("ws://", "")
    host_port, path = url_clean.split("/", 1)
    host, port = host_port.split(":")
    port = int(port)
    path = "/" + path

    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.connect((host, port))

    sec_key = base64.b64encode(os.urandom(16)).decode('utf-8')
    headers = [
        f"GET {path} HTTP/1.1",
        f"Host: {host}:{port}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {sec_key}",
        "Sec-WebSocket-Version: 13",
        "\r\n"
    ]
    s.sendall("\r\n".join(headers).encode('utf-8'))

    # Read response
    resp = b""
    while b"\r\n\r\n" not in resp:
        data = s.recv(4096)
        if not data:
            break
        resp += data

    if b"101 " not in resp:
        raise Exception(f"WS handshake failed: {resp.decode('utf-8', errors='ignore')}")

    return s

def send_ws_text(sock, text):
    payload = text.encode('utf-8')
    length = len(payload)
    mask_key = os.urandom(4)
    header = bytearray()
    header.append(0x81) # FIN + text opcode

    if length <= 125:
        header.append(0x80 | length)
    elif length <= 65535:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))

    header.extend(mask_key)
    masked = bytearray(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    sock.sendall(header + masked)

def main():
    # 1. 获取现有页面 Targets
    targets_data = urllib.request.urlopen("http://127.0.0.1:9222/json").read().decode('utf-8')
    targets = json.loads(targets_data)
    page_target = next((t for t in targets if t.get("type") == "page"), None)
    
    if not page_target:
        print("No page target found")
        return

    ws_url = page_target["webSocketDebuggerUrl"]
    print("Connecting to:", ws_url)
    ws = simple_ws_connect(ws_url)

    # 发送一个 Runtime.evaluate
    cmd = {
        "id": 1,
        "method": "Runtime.evaluate",
        "params": {
            "expression": "document.title = 'AI & Human Shared Workspace (Active)';"
        }
    }
    send_ws_text(ws, json.dumps(cmd))
    print("Sent command successfully!")
    time.sleep(1)
    ws.close()

if __name__ == "__main__":
    main()
